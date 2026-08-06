import json

import pytest

from rideralerts_scraper._queries import Db


def make_status(vehicle_id=2024, ts=100, route=20, lat=34.03, lon=-118.08,
                stop_id=0, on_board=None):
    """One raw vehicle object as GetAllVehiclesForRoutes returns it,
    trimmed to the fields the tests assert on plus the wire-format
    LastUpdated (.NET '/Date(<epoch_ms><±hhmm>)/')."""
    return {
        "BlockFareboxId": 2006,
        "CommStatus": "GOOD",
        "Destination": "20 San Gabriel",
        "Deviation": 3,
        "Direction": "S",
        "DirectionLong": "Southbound",
        "DisplayStatus": "Late",
        "StopId": stop_id,
        "CurrentStatus": None,
        "DriverName": "Quiroz",
        "DriverFareboxId": 0,
        "VehicleFareboxId": vehicle_id,
        "GPSStatus": 2,
        "Heading": 198,
        "LastStop": "Montebello/Robinsons May",
        "LastUpdated": f"/Date({ts * 1000}-0700)/",
        "Latitude": lat,
        "Longitude": lon,
        "Name": str(vehicle_id),
        "OccupancyStatus": 0,
        "OnBoard": on_board,
        "OpStatus": "LATE",
        "RouteId": route,
        "RunId": 10032,
        "Speed": 26,
        "TripId": 2131,
        "VehicleId": vehicle_id,
        "SeatingCapacity": 38,
        "TotalCapacity": 48,
        "PropertyName": "Montebello",
        "OccupancyStatusReportLabel": "Empty",
    }


def insert(db, *statuses, agency="mbl", received_at=1000.0):
    # `with db` commits on exit, exactly like the scraper's flush path —
    # a bare insert would sit in sqlite3's implicit transaction and roll
    # back when a throwaway Db is garbage-collected.
    with db:
        return db.insert_vehicle_statuses(
            agency=agency, blobs=json.dumps(list(statuses)), received_at=received_at
        )


@pytest.fixture
def db():
    return Db(":memory:")
