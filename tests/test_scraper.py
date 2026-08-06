import json

import pytest

from conftest import make_status
from rideralerts_scraper import scraper
from rideralerts_scraper._queries import Db
from rideralerts_scraper.scraper import (
    Agency, BoundaryFilter, Stats, describe, resolve_agency,
)

SQUARE = json.dumps({
    "type": "Feature", "properties": {},
    "geometry": {"type": "Polygon",
                 "coordinates": [[[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]]]},
})


def test_resolve_agency_known_names_and_aliases():
    mbl = Agency("mbl", "https://mbl.rideralerts.com/InfoPoint")
    nts = Agency("nts", "https://nts.rideralerts.com/InfoPoint")
    assert resolve_agency("montebello") == mbl
    assert resolve_agency("mbl") == mbl
    assert resolve_agency("Norwalk") == nts
    assert resolve_agency("nts") == nts


def test_resolve_agency_bare_subdomain_and_hostname():
    assert resolve_agency("sta") == Agency(
        "sta", "https://sta.rideralerts.com/InfoPoint")
    assert resolve_agency("sta.rideralerts.com") == Agency(
        "sta", "https://sta.rideralerts.com/InfoPoint")


def test_resolve_agency_base_urls():
    assert resolve_agency("https://nts.rideralerts.com/InfoPoint") == Agency(
        "nts", "https://nts.rideralerts.com/InfoPoint")
    # Trailing slash normalized; bare origin gets the InfoPoint app root.
    assert resolve_agency("https://nts.rideralerts.com/InfoPoint/") == Agency(
        "nts", "https://nts.rideralerts.com/InfoPoint")
    assert resolve_agency("https://nts.rideralerts.com") == Agency(
        "nts", "https://nts.rideralerts.com/InfoPoint")


def test_resolve_agency_rejects_garbage():
    with pytest.raises(ValueError):
        resolve_agency("not a name")
    with pytest.raises(ValueError):
        resolve_agency("https:///InfoPoint")


def test_describe_hides_zero_drop_reasons():
    assert describe(5, 5, 0, 0, 0) == "inserted 5 of 5 statuses"
    assert describe(1, 10, 4, 3, 0) == (
        "inserted 1 of 10 statuses (4 duplicate, 3 outside boundary)"
    )
    assert describe(0, 0, 0, 0, 1) == "inserted 0 of 0 statuses (1 invalid)"


def test_stats_take_returns_and_resets():
    stats = Stats()
    stats.statuses, stats.inserted = 10, 4
    assert stats.take() == (10, 4, 0, 0)
    assert stats.take() == (0, 0, 0, 0)


def test_boundary_filter_accepts_feature_and_classifies_points():
    bf = BoundaryFilter(SQUARE)
    inside = bf.within([(0.0, 0.0), (2.0, 2.0), (0.5, -0.5)])
    assert inside == {0, 2}


def test_boundary_filter_rejects_garbage_upfront():
    with pytest.raises(Exception):
        BoundaryFilter("not a geometry")


def test_poll_once_inserts_and_counts_duplicates(monkeypatch):
    payload = json.dumps([make_status(vehicle_id=2024), make_status(vehicle_id=2036)])
    monkeypatch.setattr(scraper, "fetch", lambda url: payload)
    db, stats = Db(":memory:"), Stats()
    scraper.poll_once(db, "mbl", "unused", stats, boundary=None, quiet=True)
    assert (stats.statuses, stats.inserted) == (2, 2)
    scraper.poll_once(db, "mbl", "unused", stats, boundary=None, quiet=True)  # unchanged poll
    assert (stats.statuses, stats.inserted) == (4, 2)


def test_poll_once_tags_rows_with_its_agency(monkeypatch):
    payload = json.dumps([make_status(vehicle_id=2024)])
    monkeypatch.setattr(scraper, "fetch", lambda url: payload)
    db, stats = Db(":memory:"), Stats()
    scraper.poll_once(db, "nts", "unused", stats, boundary=None, quiet=True)
    assert db.connection.execute(
        "select agency from vehicle_status"
    ).fetchall() == [("nts",)]


def test_poll_once_boundary_drops_outside_statuses(monkeypatch):
    payload = json.dumps([
        make_status(vehicle_id=1, lat=0.5, lon=0.5),
        make_status(vehicle_id=2, lat=40.0, lon=-70.0),
        make_status(vehicle_id=3, lat=None, lon=None),
    ])
    monkeypatch.setattr(scraper, "fetch", lambda url: payload)
    db, stats = Db(":memory:"), Stats()
    scraper.poll_once(db, "mbl", "unused", stats, boundary=BoundaryFilter(SQUARE), quiet=True)
    assert (stats.statuses, stats.inserted, stats.outside) == (3, 1, 2)
    assert db.connection.execute(
        "select vehicle_id from vehicle_status"
    ).fetchall() == [(1,)]


def test_poll_once_survives_bad_response(monkeypatch):
    monkeypatch.setattr(scraper, "fetch", lambda url: "<html>oops</html>")
    db, stats = Db(":memory:"), Stats()
    scraper.poll_once(db, "mbl", "unused", stats, boundary=None, quiet=True)
    assert (stats.statuses, stats.inserted, stats.invalid) == (0, 0, 1)
