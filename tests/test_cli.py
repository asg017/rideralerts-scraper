from click.testing import CliRunner

from conftest import insert, make_status
from rideralerts_scraper._queries import Db
from rideralerts_scraper.cli import app


def test_run_requires_agency():
    result = CliRunner().invoke(app, ["run"])
    assert result.exit_code != 0
    assert "--agency" in result.output


def test_run_rejects_unintelligible_agency():
    result = CliRunner().invoke(app, ["run", "-a", "not a name"])
    assert result.exit_code != 0
    assert "can't interpret agency" in result.output


def test_non_integer_routes_rejected_before_connecting():
    result = CliRunner().invoke(app, ["run", "-a", "mbl", "--routes", "10,A"])
    assert result.exit_code != 0
    assert "route ids must be integers" in result.output


def test_routes_rejected_with_multiple_agencies():
    result = CliRunner().invoke(
        app, ["run", "-a", "mbl", "-a", "norwalk", "--routes", "10"])
    assert result.exit_code != 0
    assert "single --agency" in result.output


def test_stats_and_vehicles_commands(tmp_path):
    path = str(tmp_path / "t.sqlite")
    db = Db(path)
    insert(db, make_status(vehicle_id=2024), make_status(vehicle_id=2036, ts=200))
    insert(db, make_status(vehicle_id=7001), agency="nts")
    runner = CliRunner()

    result = runner.invoke(app, ["stats", "-o", path])
    assert result.exit_code == 0
    assert "mbl  statuses 2  vehicles 2  routes 0" in result.output
    assert "nts  statuses 1  vehicles 1  routes 0" in result.output

    result = runner.invoke(app, ["vehicles", "-o", path])
    assert result.exit_code == 0
    assert result.output.strip().endswith("3 vehicles")
    assert "2024" in result.output and "7001" in result.output

    # --agency filters, and accepts the friendly alias for the slug.
    result = runner.invoke(app, ["vehicles", "-o", path, "-a", "norwalk"])
    assert result.exit_code == 0
    assert "7001" in result.output and "2024" not in result.output
    assert "1 vehicles" in result.output


def test_vehicles_within_filters(tmp_path):
    import json
    path = str(tmp_path / "t.sqlite")
    insert(Db(path),
           make_status(vehicle_id=1111, lat=0.5, lon=0.5),
           make_status(vehicle_id=2222, lat=40.0, lon=-70.0))
    boundary = tmp_path / "b.geojson"
    boundary.write_text(json.dumps({
        "type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]],
    }))
    result = CliRunner().invoke(app, ["vehicles", "-o", path, "--within", str(boundary)])
    assert result.exit_code == 0
    assert "1111" in result.output and "2222" not in result.output
    assert "1 vehicles" in result.output
