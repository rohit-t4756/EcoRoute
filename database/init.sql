-- EcoRoute PostGIS schema (country-neutral).
-- The previous schema is kept as init.sql.bak. Its road_cat enum followed one
-- country's road taxonomy; edges now store the OpenStreetMap `highway` class
-- directly (motorway, primary, residential, ...), which is defined worldwide.

-- A. Enable PostGIS's spatial features
create extension if not exists postgis;

-- B. Custom data types
create type road_t as ENUM('paved', 'unpaved', 'dirt');

-- C. Schema
create table nodes (
    -- identification
    id bigint primary key,
    name varchar(100),
    -- attributes
    elevation float,
    location geometry(Point, 4326) not null    -- NOTE: postgis expects (longitude, latitude)
);

create table edges (
    -- identification
    id bigint primary key,
    -- start and end node IDs (Foreign Keys)
    source_id bigint,
    foreign key (source_id) references nodes(id),
    target_id bigint,
    foreign key (target_id) references nodes(id),
    -- attributes
    distance float not null,
    speed_limit int,
    -- categorisation
    highway varchar(32),                       -- OSM highway tag, first value; NULL if untagged
    road_type road_t default 'unpaved',
    geometry geometry(LineString, 4326)
);
