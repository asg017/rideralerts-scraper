"""Poll rideralerts.com InfoPoint vehicle statuses over HTTP into SQLite."""
import json
import logging
import re
import sqlite3
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpxyz
import sqlite_tg

from rideralerts_scraper._queries import Db

log = logging.getLogger("rideralerts_scraper")

USER_AGENT = "rideralerts-scraper/0.1 (contact: https://github.com/asg017/rideralerts-scraper)"

# Bound every fetch so a hung socket (laptop sleep/wake, dropped TCP)
# eventually surfaces as an exception we can catch and skip past.
HTTP_TIMEOUT_S = 30.0

POLL_INTERVAL = 10.0

# Friendly names for known InfoPoint tenants, mapped to their
# rideralerts.com subdomain (which doubles as the `agency` slug stored
# in the database).
KNOWN_AGENCIES = {
    "montebello": "mbl",
    "mbl": "mbl",
    "norwalk": "nts",
    "nts": "nts",
}


@dataclass(frozen=True)
class Agency:
    """One InfoPoint tenant: the slug stored in the `agency` columns
    and the base URL its /rest/... endpoints hang off."""
    slug: str
    base_url: str


def resolve_agency(spec: str) -> Agency:
    """Resolve a user-supplied --agency value into an Agency.

    Accepts a known name or alias (montebello/mbl, norwalk/nts), a bare
    rideralerts.com subdomain ('sta'), a hostname
    ('sta.rideralerts.com'), or a full base URL
    ('https://sta.rideralerts.com/InfoPoint'). Raises ValueError on
    anything else.
    """
    spec = spec.strip()
    lowered = spec.lower()
    if slug := KNOWN_AGENCIES.get(lowered):
        return Agency(slug, f"https://{slug}.rideralerts.com/InfoPoint")
    if lowered.startswith(("http://", "https://")):
        parts = urlsplit(spec)
        if not parts.hostname:
            raise ValueError(f"agency base URL {spec!r} has no hostname")
        base = spec.rstrip("/")
        # A bare origin means the InfoPoint app root wasn't spelled out.
        if not parts.path.strip("/"):
            base += "/InfoPoint"
        return Agency(parts.hostname.split(".")[0], base)
    if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", lowered):  # bare hostname
        return Agency(lowered.split(".")[0], f"https://{lowered}/InfoPoint")
    if re.fullmatch(r"[a-z0-9-]+", lowered):  # bare subdomain
        return Agency(lowered, f"https://{lowered}.rideralerts.com/InfoPoint")
    raise ValueError(
        f"can't interpret agency {spec!r}: expected a known name "
        f"({', '.join(sorted(set(KNOWN_AGENCIES)))}), a rideralerts.com "
        "subdomain, or a base URL"
    )


class Stats:
    """Counters accumulated between bucketed reports.

    A status is one vehicle object from a poll response. Statuses drop
    for three reasons: `duplicate` (the API returns each vehicle's full
    current state on every poll, and the primary key ignores
    re-inserts), `outside` (position outside the --within boundary, or
    missing when a boundary is set), and `invalid` (unparseable
    response). Failed polls (network errors, HTTP 5xx) are logged but
    contribute no statuses.
    """

    def __init__(self) -> None:
        self.statuses = self.inserted = self.outside = self.invalid = 0

    def take(self) -> tuple[int, int, int, int]:
        counts = (self.statuses, self.inserted, self.outside, self.invalid)
        self.statuses = self.inserted = self.outside = self.invalid = 0
        return counts


def describe(inserted: int, statuses: int, duplicate: int, outside: int, invalid: int) -> str:
    dropped = []
    if duplicate:
        dropped.append(f"{duplicate} duplicate")
    if outside:
        dropped.append(f"{outside} outside boundary")
    if invalid:
        dropped.append(f"{invalid} invalid")
    msg = f"inserted {inserted} of {statuses} statuses"
    return f"{msg} ({', '.join(dropped)})" if dropped else msg


class BoundaryFilter:
    """Point-in-boundary test evaluated by sqlite-tg on an in-memory db.

    The filter can't live in the insert statement in procedures.sql:
    solite's codegen validates against a stock SQLite that can't load the
    tg extension.
    """

    def __init__(self, boundary: str) -> None:
        self.boundary = boundary
        self.connection = sqlite3.connect(":memory:")
        self.connection.enable_load_extension(True)
        sqlite_tg.load(self.connection)
        self.connection.enable_load_extension(False)
        # Fail fast on an unparseable boundary, before any scraping starts.
        self.connection.execute("select tg_geom(?)", (boundary,))

    def within(self, points: list[tuple[float, float]]) -> set[int]:
        """Return the indexes of the (lon, lat) points inside the boundary."""
        rows = self.connection.execute(
            """
            select j.key from json_each(?) as j
            where tg_within(tg_point(j.value ->> 0, j.value ->> 1), tg_geom(?))
            """,
            (json.dumps(points), self.boundary),
        ).fetchall()
        return {key for (key,) in rows}


def fetch(url: str) -> str:
    return httpxyz.get(
        url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT_S
    ).raise_for_status().text


def visible_routes(base_url: str) -> list[dict]:
    """Fetch GetVisibleRoutes: the route directory the agency currently
    publishes."""
    return json.loads(fetch(f"{base_url}/rest/Routes/GetVisibleRoutes"))


def poll_once(
    db: Db,
    agency: str,
    url: str,
    stats: Stats,
    boundary: BoundaryFilter | None,
    quiet: bool,
) -> None:
    received_at = time.time()
    try:
        statuses = json.loads(fetch(url))
    except (httpxyz.HTTPError, ValueError) as e:
        stats.invalid += 1
        log.warning("%s: poll failed: %s: %s", agency, type(e).__name__, e)
        return
    candidates = []
    outside = 0
    for status in statuses:
        if boundary is None:
            candidates.append((status, None))
            continue
        lon, lat = status.get("Longitude"), status.get("Latitude")
        # A status with no position can't be shown to be inside.
        if lon is None or lat is None:
            outside += 1
            continue
        candidates.append((status, (lon, lat)))
    if boundary is None:
        entries = [status for status, _ in candidates]
    else:
        inside = boundary.within([point for _, point in candidates])
        entries = [status for i, (status, _) in enumerate(candidates) if i in inside]
        outside += len(candidates) - len(entries)
    inserted = 0
    if entries:
        with db:
            inserted = len(
                db.insert_vehicle_statuses(
                    agency=agency, blobs=json.dumps(entries), received_at=received_at
                )
                or []
            )
    stats.statuses += len(statuses)
    stats.inserted += inserted
    stats.outside += outside
    log.log(
        logging.DEBUG if quiet else logging.INFO,
        "%s: %s",
        agency,
        describe(inserted, len(statuses), len(entries) - inserted, outside, 0),
    )


def report(db: Db, stats: Stats, interval: float) -> None:
    statuses, inserted, outside, invalid = stats.take()
    if statuses == 0:
        log.warning("no vehicle statuses received in the last %.0fs", interval)
        return
    positions, vehicles = db.connection.execute(
        "select (select count(*) from vehicle_status),"
        " (select count(*) from vehicle)"
    ).fetchone()
    duplicate = statuses - inserted - outside
    log.info(
        "last %.0fs: %s | db: %s statuses, %s vehicles",
        interval,
        describe(inserted, statuses, duplicate, outside, invalid),
        f"{positions:,}", f"{vehicles:,}",
    )


def run(
    db_path: str,
    agencies: list[Agency],
    boundary: str | None = None,
    bucket: float | None = None,
    routes: set[int] | None = None,
    every: float = POLL_INTERVAL,
) -> None:
    db = Db(db_path)
    bfilter = BoundaryFilter(boundary) if boundary is not None else None
    filters = [f for f, on in [("routes", routes), ("boundary", bfilter)] if on]
    log.info(
        "writing to %s%s", db_path,
        f" (only statuses matching: {', '.join(filters)})" if filters else "",
    )
    # One GetVisibleRoutes fetch per agency at startup refreshes the
    # route directory and decides the default polling set. The route
    # lists are frozen for the life of the run.
    targets = []
    for agency in agencies:
        directory = visible_routes(agency.base_url)
        with db:
            db.insert_routes(agency=agency.slug, blob=json.dumps(directory))
        published = {r["RouteId"] for r in directory}
        if routes is not None:
            if unknown := routes - published:
                log.warning(
                    "%s: route(s) %s not in the published directory %s; polling anyway",
                    agency.slug,
                    ",".join(map(str, sorted(unknown))), sorted(published),
                )
            route_ids = sorted(routes)
        else:
            route_ids = sorted(published)
        ids = ",".join(str(r) for r in route_ids)
        targets.append(
            (agency.slug,
             f"{agency.base_url}/rest/Vehicles/GetAllVehiclesForRoutes?routeIDs={ids}")
        )
        log.info(
            "%s: polling %d routes (%s) every %.0fs",
            agency.slug, len(route_ids), ids, every,
        )
    stats = Stats()
    last_report = time.monotonic()
    while True:
        for slug, url in targets:
            poll_once(db, slug, url, stats, bfilter, quiet=bucket is not None)
        if bucket is not None and time.monotonic() - last_report >= bucket:
            report(db, stats, time.monotonic() - last_report)
            last_report = time.monotonic()
        time.sleep(every)
