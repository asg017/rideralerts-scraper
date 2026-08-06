-- schema: ./schema.sql

-- name: insert_vehicle_statuses
-- Inserts a batch of vehicle status snapshots polled from one
-- agency's InfoPoint GetAllVehiclesForRoutes endpoint. :agency is
-- the agency slug the poll came from (every row in one call belongs
-- to the same agency); :blobs is a JSON array of raw vehicle objects
-- exactly as the API returns them; :received_at is the wallclock unix
-- time the poll response arrived (the same value for every row in one
-- call). Duplicate `(agency, vehicle_id, observed_at)` snapshots are
-- silently skipped via the PK — the API returns each vehicle's full
-- current state on every poll, so this is the hot path. LastUpdated
-- arrives as a .NET-style "/Date(<epoch_ms><±hhmm>)/" string; we
-- slice out the 13-digit ms portion and divide down to unix seconds
-- (the ms prefix is already UTC; the trailing offset is
-- display-only). The upstream StopId 0 sentinel ("between stops") is
-- normalized to null.
insert or ignore into vehicle_status (
  agency,
  vehicle_id,
  observed_at,
  received_at,
  block_farebox_id,
  comm_status,
  destination,
  deviation,
  direction,
  direction_long,
  display_status,
  stop_id,
  current_status,
  driver_name,
  driver_farebox_id,
  vehicle_farebox_id,
  gps_status,
  heading,
  last_stop,
  latitude,
  longitude,
  name,
  occupancy_status,
  on_board,
  op_status,
  route_id,
  run_id,
  speed,
  trip_id,
  seating_capacity,
  total_capacity,
  property_name,
  occupancy_status_report_label
)
select
  :agency,
  v.value ->> 'VehicleId',
  cast(substr(v.value ->> 'LastUpdated', 7, 13) as integer) / 1000,
  :received_at,
  v.value ->> 'BlockFareboxId',
  v.value ->> 'CommStatus',
  v.value ->> 'Destination',
  v.value ->> 'Deviation',
  v.value ->> 'Direction',
  v.value ->> 'DirectionLong',
  v.value ->> 'DisplayStatus',
  nullif(v.value ->> 'StopId', 0),
  v.value ->> 'CurrentStatus',
  v.value ->> 'DriverName',
  v.value ->> 'DriverFareboxId',
  v.value ->> 'VehicleFareboxId',
  v.value ->> 'GPSStatus',
  v.value ->> 'Heading',
  v.value ->> 'LastStop',
  v.value ->> 'Latitude',
  v.value ->> 'Longitude',
  v.value ->> 'Name',
  v.value ->> 'OccupancyStatus',
  v.value ->> 'OnBoard',
  v.value ->> 'OpStatus',
  v.value ->> 'RouteId',
  v.value ->> 'RunId',
  v.value ->> 'Speed',
  v.value ->> 'TripId',
  v.value ->> 'SeatingCapacity',
  v.value ->> 'TotalCapacity',
  v.value ->> 'PropertyName',
  v.value ->> 'OccupancyStatusReportLabel'
from json_each(:blobs) as v
returning vehicle_id;

-- name: insert_routes
-- Upserts one agency's route directory from a GetVisibleRoutes
-- response bound as :blob (the raw JSON array of route objects), with
-- :agency the slug the directory was fetched from. Each `run` calls
-- this once per agency at startup so `route` reflects the latest
-- fetch.
insert or replace into route (
  agency,
  id,
  short_name,
  long_name,
  route_abbreviation,
  color,
  text_color,
  is_visible,
  sort_order,
  route_trace_filename
)
select
  :agency,
  r.value ->> 'RouteId',
  r.value ->> 'ShortName',
  r.value ->> 'LongName',
  r.value ->> 'RouteAbbreviation',
  r.value ->> 'Color',
  r.value ->> 'TextColor',
  r.value ->> 'IsVisible',
  r.value ->> 'SortOrder',
  r.value ->> 'RouteTraceFilename'
from json_each(:blob) as r
returning id;
