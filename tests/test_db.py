import json

from conftest import insert, make_status


def test_insert_decomposes_payload(db):
    result = insert(db, make_status())
    assert [r.vehicle_id for r in result] == [2024]
    row = db.connection.execute(
        "select agency, vehicle_id, observed_at, received_at, latitude, route_id,"
        " destination, deviation, op_status, speed from vehicle_status"
    ).fetchone()
    assert row == ("mbl", 2024, 100, 1000.0, 34.03, 20, "20 San Gabriel", 3, "LATE", 26)


def test_last_updated_wire_format_normalized_to_unix_seconds(db):
    # Live value observed 2026-08: /Date(1785905601000-0700)/ — the ms
    # prefix is UTC; the offset suffix must not shift the result.
    insert(db, make_status(ts=1785905601))
    assert db.connection.execute(
        "select observed_at from vehicle_status"
    ).fetchone() == (1785905601,)


def test_duplicate_snapshot_ignored(db):
    insert(db, make_status(ts=100))
    assert insert(db, make_status(ts=100)) == []
    assert insert(db, make_status(ts=101)) != []


def test_same_snapshot_under_two_agencies_is_not_a_duplicate(db):
    # Vehicle/route ids are only meaningful per agency; the same
    # (vehicle_id, observed_at) from different agencies must coexist.
    insert(db, make_status(ts=100), agency="mbl")
    assert insert(db, make_status(ts=100), agency="nts") != []
    assert db.connection.execute(
        "select agency, vehicle_id from vehicle order by agency"
    ).fetchall() == [("mbl", 2024), ("nts", 2024)]


def test_stop_id_zero_sentinel_normalized_to_null(db):
    insert(db, make_status(stop_id=0), make_status(vehicle_id=2036, stop_id=1026))
    assert db.connection.execute(
        "select vehicle_id, stop_id from vehicle_status order by vehicle_id"
    ).fetchall() == [(2024, None), (2036, 1026)]


def test_vehicle_trigger_keeps_latest_and_guards_out_of_order(db):
    insert(db, make_status(ts=200, lat=34.0))
    insert(db, make_status(ts=150, lat=33.0))  # stale snapshot arrives late
    observed_at, first, lat = db.connection.execute(
        "select observed_at, first_observed_at, latitude from vehicle"
    ).fetchone()
    assert (observed_at, lat) == (200, 34.0)  # not clobbered by the stale row
    assert first == 200  # first_observed_at fixed at first insert
    insert(db, make_status(ts=300, lat=35.0))
    assert db.connection.execute(
        "select observed_at, first_observed_at from vehicle"
    ).fetchone() == (300, 200)


def test_insert_routes_upserts_directory(db):
    directory = [
        {"RouteId": 10, "ShortName": "10 Whittier Blv", "LongName": "10 Whittier Blvd",
         "RouteAbbreviation": "10", "Color": "61B3E4", "TextColor": "FFFFFF",
         "IsVisible": True, "SortOrder": 1, "RouteTraceFilename": "Route10.kml"},
        {"RouteId": 20, "ShortName": "20 San Gabriel", "LongName": "20 San Gabriel",
         "RouteAbbreviation": "20", "Color": "0C572C", "TextColor": "FFFFFF",
         "IsVisible": True, "SortOrder": 2, "RouteTraceFilename": "Route20.kml"},
    ]
    result = db.insert_routes(agency="mbl", blob=json.dumps(directory))
    assert [r.id for r in result] == [10, 20]
    assert db.connection.execute(
        "select id, short_name, color from route order by id"
    ).fetchall() == [(10, "10 Whittier Blv", "61B3E4"), (20, "20 San Gabriel", "0C572C")]
    # Re-inserting replaces rather than duplicating.
    db.insert_routes(agency="mbl", blob=json.dumps(directory))
    assert db.connection.execute("select count(*) from route").fetchone() == (2,)
    # The same route id under another agency is a distinct row.
    db.insert_routes(agency="nts", blob=json.dumps(directory[:1]))
    assert db.connection.execute("select count(*) from route").fetchone() == (3,)


def test_database_created_in_wal_mode(tmp_path, db):
    from rideralerts_scraper._queries import Db
    file_db = Db(str(tmp_path / "t.sqlite"))
    assert file_db.connection.execute("pragma journal_mode").fetchone() == ("wal",)
