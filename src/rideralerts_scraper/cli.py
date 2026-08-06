import logging
import sqlite3
import time
from pathlib import Path

import click
import sqlite_tg

from rideralerts_scraper import scraper

out_option = click.option(
    "-o", "--out", "out", default="vehicle_positions.sqlite", show_default=True,
    metavar="FILE.sqlite", help="SQLite database path.",
)
within_option = click.option(
    "--within", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    metavar="FILE.geojson", default=None,
    help="Only include positions inside this GeoJSON geometry (Feature or "
    "bare geometry; WKT/WKB also accepted).",
)

AGENCY_HELP = (
    "Agency to poll: a known name (montebello/mbl, norwalk/nts), a bare "
    "rideralerts.com subdomain, or an InfoPoint base URL "
    "(e.g. https://nts.rideralerts.com/InfoPoint)."
)


def resolve_agency(spec: str) -> scraper.Agency:
    try:
        return scraper.resolve_agency(spec)
    except ValueError as e:
        raise click.BadParameter(str(e), param_hint="--agency")


@click.group()
def app() -> None:
    """Poll rideralerts.com InfoPoint vehicle positions into SQLite and
    query the result."""


@app.command()
@out_option
@click.option(
    "-a", "--agency", "agency_specs", multiple=True, required=True,
    metavar="AGENCY", help=AGENCY_HELP + " Repeat to poll several agencies "
    "into the same database.",
)
@click.option(
    "--routes", default=None, metavar="IDS",
    help="Comma-separated route ids to poll (e.g. '10,40,90' — MBL and NTS "
    "route ids are the rider-facing line numbers). Defaults to every route "
    "GetVisibleRoutes publishes at startup. Only valid with a single "
    "--agency, since route ids are per-agency.",
)
@within_option
@click.option(
    "--every", type=float, default=scraper.POLL_INTERVAL, show_default=True,
    metavar="SECONDS", help="Poll interval.",
)
@click.option(
    "--bucket", type=float, default=None, metavar="SECONDS",
    help="Instead of logging every poll, log one aggregated line every "
    "SECONDS (plus running database totals).",
)
@click.option(
    "-v", "--verbose", is_flag=True,
    help="Log at DEBUG level (with --bucket, shows per-poll lines too).",
)
def run(out: str, agency_specs: tuple[str, ...], routes: str | None,
        within: Path | None, every: float, bucket: float | None,
        verbose: bool) -> None:
    """Poll vehicle statuses into SQLite until interrupted.

    --within only stores positions inside the given GeoJSON geometry
    (Feature or bare geometry; WKT/WKB also accepted).
    """
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # httpxyz logs one INFO line per request; our per-poll insert lines
    # already say the poll happened.
    logging.getLogger("httpxyz").setLevel(logging.WARNING)
    agencies: list[scraper.Agency] = []
    for spec in agency_specs:
        agency = resolve_agency(spec)
        if agency.slug not in {a.slug for a in agencies}:
            agencies.append(agency)
    if routes is not None and len(agencies) > 1:
        raise click.BadParameter(
            "route ids are per-agency; --routes needs a single --agency",
            param_hint="--routes",
        )
    try:
        route_set = (
            {int(r) for r in (part.strip() for part in routes.split(",")) if r}
            if routes else None
        )
    except ValueError:
        raise click.BadParameter(
            f"route ids must be integers, got {routes!r}", param_hint="--routes",
        )
    try:
        scraper.run(
            out,
            agencies,
            boundary=within.read_text() if within else None,
            bucket=bucket,
            routes=route_set,
            every=every,
        )
    except KeyboardInterrupt:
        pass


@app.command()
@out_option
@click.option(
    "-a", "--agency", "agency_spec", default=None, metavar="AGENCY",
    help="Only list this agency's vehicles. " + AGENCY_HELP,
)
@within_option
def vehicles(out: str, agency_spec: str | None, within: Path | None) -> None:
    """List the latest known position of each vehicle.

    --within only lists vehicles inside the given GeoJSON geometry
    (Feature or bare geometry; WKT/WKB also accepted).
    """
    conn = sqlite3.connect(f"file:{out}?mode=ro", uri=True)
    # This query can't live in procedures.sql: solite's codegen validates
    # against a stock SQLite and has no way to load the tg extension, so
    # tg_* functions fail to prepare there.
    sql = """
        select agency, route_id, vehicle_id, name, latitude, longitude,
               speed, deviation, display_status, observed_at
        from vehicle
        where latitude is not null
    """
    params: list[str] = []
    if agency_spec is not None:
        sql += " and agency = ?"
        params.append(resolve_agency(agency_spec).slug)
    if within is not None:
        conn.enable_load_extension(True)
        sqlite_tg.load(conn)
        conn.enable_load_extension(False)
        sql += " and tg_within(tg_point(longitude, latitude), tg_geom(?))"
        params.append(within.read_text())
    sql += " order by agency, route_id, vehicle_id"
    rows = conn.execute(sql, params).fetchall()
    now = time.time()
    for agency, route_id, vehicle_id, name, lat, lon, speed, deviation, status, observed_at in rows:
        age = max(0, int(now - observed_at))
        click.echo(
            f"{agency:<4} route {route_id or '-':>3}  vehicle {name or vehicle_id:<5} "
            f"{lat:>9.5f},{lon:>10.5f}  {speed if speed is not None else 0:3.0f} mph  "
            f"{deviation if deviation is not None else 0:+3d} min  "
            f"{status or '-':<8}  {age:>4}s ago"
        )
    suffix = f" within {within}" if within is not None else ""
    click.echo(f"{len(rows)} vehicles{suffix}")


@app.command()
@out_option
def stats(out: str) -> None:
    """Print per-agency row counts and the overall time range."""
    conn = sqlite3.connect(f"file:{out}?mode=ro", uri=True)
    counts: dict[str, dict[str, int]] = {}
    for table, key in (("vehicle_status", "statuses"), ("vehicle", "vehicles"),
                       ("route", "routes")):
        for agency, n in conn.execute(
            f"select agency, count(*) from {table} group by agency"
        ):
            counts.setdefault(agency, {"statuses": 0, "vehicles": 0, "routes": 0})[key] = n
    for agency in sorted(counts):
        c = counts[agency]
        click.echo(
            f"{agency:<4} statuses {c['statuses']}  vehicles {c['vehicles']}  "
            f"routes {c['routes']}"
        )
    if not counts:
        click.echo("statuses 0  vehicles 0  routes 0")
    t_min, t_max = conn.execute(
        "select min(received_at), max(received_at) from vehicle_status"
    ).fetchone()
    if t_min is not None:
        click.echo(f"received_at {t_min:.0f} .. {t_max:.0f} ({t_max - t_min:.0f}s span)")


if __name__ == "__main__":
    app()
