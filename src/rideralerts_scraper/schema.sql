pragma foreign_keys = on;

-- WAL survives in the database file once set, but running this on every
-- connect keeps a fresh database in WAL from its very first write.
pragma journal_mode = wal;

create table if not exists vehicle_status(
  --! One row per vehicle status snapshot polled from a transit
  --! agency's InfoPoint (Avail AVL) REST API on rideralerts.com
  --! (e.g. Montebello Bus Lines at mbl.rideralerts.com, Norwalk
  --! Transit at nts.rideralerts.com). Each row captures a single
  --! bus's position, schedule adherence, and occupancy at one AVL
  --! reporting instant. The API returns the full current state on
  --! every poll, so unchanged snapshots repeat across polls —
  --! de-duplicating on `(agency, vehicle_id, observed_at)` keeps the
  --! table compact.

  --- Agency slug this row was polled from: the rideralerts.com
  --- subdomain (e.g. 'mbl', 'nts'), or the first hostname label of a
  --- custom base URL. One database can hold several agencies;
  --- vehicle/route ids are only meaningful within one agency.
  agency text not null,

  --- Internal agency vehicle identifier from VehicleId. Stable across
  --- days.
  vehicle_id integer not null,

  --- Timestamp the AVL system last reported this vehicle, normalized
  --- from the upstream .NET-style "/Date(<epoch_ms><±hhmm>)/" wire
  --- format in LastUpdated into unix seconds (the epoch-ms prefix is
  --- already UTC; the trailing offset is display-only). This is the
  --- AVL-side reporting time, not when we polled.
  observed_at integer not null,

  --- Wallclock unix seconds when the poll response was received by
  --- the scraper. Useful for measuring feed staleness
  --- (received_at - observed_at).
  received_at real not null,

  --- Farebox-side identifier for the schedule "block" this vehicle is
  --- on. A block is a sequence of trips a single bus operates in one
  --- shift.
  block_farebox_id integer,

  --- AVL telemetry communication status (e.g. 'GOOD').
  comm_status text,

  --- Headsign / destination text shown to riders on this trip.
  destination text,

  --- Schedule deviation in minutes; positive = late, negative = early,
  --- 0 = on time.
  deviation integer,

  --- One-letter cardinal direction of travel ('N', 'S', 'E', 'W').
  direction text,

  --- Human-readable direction matching `direction` (e.g. 'Eastbound').
  direction_long text,

  --- Rider-facing on-time status string (e.g. 'On Time', 'Late').
  display_status text,

  --- ID of the stop the vehicle is currently at; null when between
  --- stops (the upstream 0 sentinel is normalized to null at insert).
  stop_id integer,

  --- Current operational sub-status; usually null in observed payloads.
  current_status text,

  --- Driver surname as reported by the farebox login.
  driver_name text,

  --- Driver's farebox login id; 0 when not reported.
  driver_farebox_id integer,

  --- Farebox-side identifier for the vehicle.
  vehicle_farebox_id integer,

  --- AVL GPS fix status code.
  gps_status integer,

  --- Compass heading of the vehicle, in degrees. 0 = N, 90 = E.
  heading integer,

  --- Name of the most recently served stop.
  last_stop text,

  --- WGS84 latitude of the last reported position.
  latitude real,

  --- WGS84 longitude of the last reported position.
  longitude real,

  --- Vehicle display name; typically the fleet number as a string.
  name text,

  --- GTFS-realtime OccupancyStatus enum code (0 = Empty … 6 = Full).
  occupancy_status integer,

  --- Passengers currently on board, per the APC (auto passenger
  --- counter); null when the vehicle doesn't report one.
  on_board integer,

  --- Operations-facing trip status; more granular than
  --- `display_status` (e.g. 'LOGGED IN', 'TRIP START', 'ONTIME',
  --- 'LATE').
  op_status text,

  --- Agency route id from RouteId (MBL and NTS publish the
  --- rider-facing line number itself: 10, 20, ..., 90).
  route_id integer,

  --- Scheduled run identifier (a "run" is one driver's daily duty
  --- piece).
  run_id integer,

  --- Instantaneous ground speed, in miles per hour.
  speed integer,

  --- Scheduled trip identifier this vehicle is currently operating.
  trip_id integer,

  --- Number of seated passenger positions on this vehicle.
  seating_capacity integer,

  --- Maximum legal capacity including standees.
  total_capacity integer,

  --- Transit property name as the multi-tenant AVL system reports it
  --- (e.g. 'Montebello', 'Norwalk Transit') — the upstream cousin of
  --- our `agency` slug.
  property_name text,

  --- Human-readable label for `occupancy_status` (e.g. 'Empty',
  --- 'Many Seats Available').
  occupancy_status_report_label text,

  primary key (agency, vehicle_id, observed_at)
);

create index if not exists vehicle_status_time
  on vehicle_status (observed_at);

create table if not exists vehicle(
  --! Current ("latest known") state of each vehicle, one row per
  --! (agency, vehicle_id). Maintained by an AFTER INSERT trigger on
  --! vehicle_status: each newly-inserted history row upserts into
  --! this table, but only when the incoming observed_at is strictly
  --! newer — so an out-of-order insert (e.g. a backfilled older
  --! snapshot) can't make `vehicle` stale. `first_observed_at` is
  --! set on first insert and never updated, so it doubles as a "first
  --! seen in this DB" timestamp.

  --- Agency slug; see vehicle_status.agency.
  agency text not null,

  --- Internal agency vehicle identifier.
  vehicle_id integer not null,

  --- observed_at of the most recent snapshot applied, in unix
  --- seconds. Updated only when an incoming snapshot has a strictly
  --- greater value.
  observed_at integer not null,

  --- First observed_at we ever saw for this (agency, vehicle_id). Set
  --- on insert; the trigger never overwrites it.
  first_observed_at integer not null,

  --- Wallclock unix seconds when the latest applied snapshot was
  --- received by the scraper.
  received_at real not null,

  --- Latest status. See vehicle_status for column meanings.
  block_farebox_id integer,
  comm_status text,
  destination text,
  deviation integer,
  direction text,
  direction_long text,
  display_status text,
  stop_id integer,
  driver_name text,
  gps_status integer,
  heading integer,
  last_stop text,
  latitude real,
  longitude real,
  name text,
  occupancy_status integer,
  on_board integer,
  op_status text,
  route_id integer,
  run_id integer,
  speed integer,
  trip_id integer,
  seating_capacity integer,
  total_capacity integer,
  occupancy_status_report_label text,

  primary key (agency, vehicle_id)
);

create table if not exists route(
  --! Directory of the routes each agency publishes, one row per
  --! (agency, id). Refreshed from GetVisibleRoutes at the start of
  --! each `run` (and whenever route metadata rides along), so it
  --! reflects the last fetch rather than a historical union.

  --- Agency slug; see vehicle_status.agency.
  agency text not null,

  --- Route id as published by the InfoPoint feed; MBL and NTS publish
  --- the rider-facing line number itself (10, 20, ..., 90).
  id integer not null,

  --- Short rider-facing name (e.g. '10 Whittier Blv'; the upstream
  --- system truncates at ~15 chars).
  short_name text,

  --- Full rider-facing route name (e.g. '10 Whittier Blvd').
  long_name text,

  --- Route abbreviation shown on signage and apps (e.g. '10').
  route_abbreviation text,

  --- Hex color (no leading '#') used as the route's brand background.
  color text,

  --- Hex color (no leading '#') used for text overlaid on `color`.
  text_color text,

  --- Whether the route is currently shown to riders in InfoPoint
  --- (0 = no, 1 = yes).
  is_visible integer,

  --- Display order used to sort routes in agency-wide route lists.
  sort_order integer,

  --- Filename of the KML trace that draws this route on the map
  --- (e.g. 'Route10.kml'); resolves under InfoPoint/Resources/Traces/.
  route_trace_filename text,

  primary key (agency, id)
);

create trigger if not exists vehicle_status_to_vehicle
after insert on vehicle_status
begin
  insert into vehicle (
    agency, vehicle_id, observed_at, first_observed_at, received_at,
    block_farebox_id, comm_status, destination, deviation,
    direction, direction_long, display_status, stop_id,
    driver_name, gps_status, heading, last_stop,
    latitude, longitude, name,
    occupancy_status, on_board, op_status,
    route_id, run_id, speed, trip_id,
    seating_capacity, total_capacity, occupancy_status_report_label
  )
  values (
    new.agency, new.vehicle_id, new.observed_at, new.observed_at, new.received_at,
    new.block_farebox_id, new.comm_status, new.destination, new.deviation,
    new.direction, new.direction_long, new.display_status, new.stop_id,
    new.driver_name, new.gps_status, new.heading, new.last_stop,
    new.latitude, new.longitude, new.name,
    new.occupancy_status, new.on_board, new.op_status,
    new.route_id, new.run_id, new.speed, new.trip_id,
    new.seating_capacity, new.total_capacity, new.occupancy_status_report_label
  )
  on conflict(agency, vehicle_id) do update set
    observed_at = excluded.observed_at,
    received_at = excluded.received_at,
    block_farebox_id = excluded.block_farebox_id,
    comm_status = excluded.comm_status,
    destination = excluded.destination,
    deviation = excluded.deviation,
    direction = excluded.direction,
    direction_long = excluded.direction_long,
    display_status = excluded.display_status,
    stop_id = excluded.stop_id,
    driver_name = excluded.driver_name,
    gps_status = excluded.gps_status,
    heading = excluded.heading,
    last_stop = excluded.last_stop,
    latitude = excluded.latitude,
    longitude = excluded.longitude,
    name = excluded.name,
    occupancy_status = excluded.occupancy_status,
    on_board = excluded.on_board,
    op_status = excluded.op_status,
    route_id = excluded.route_id,
    run_id = excluded.run_id,
    speed = excluded.speed,
    trip_id = excluded.trip_id,
    seating_capacity = excluded.seating_capacity,
    total_capacity = excluded.total_capacity,
    occupancy_status_report_label = excluded.occupancy_status_report_label
  where excluded.observed_at > vehicle.observed_at;
end;
