#!/usr/bin/env bash
set -euo pipefail

# Use only disposable local clusters, never connection settings from the caller.
unset PGHOSTADDR PGSERVICE PGSERVICEFILE PGOPTIONS PGDATABASE PGUSER PGHOST PGPORT
export LC_ALL=C
work=$(mktemp -d /tmp/board-restore.XXXXXXXX)
cleanup() {
  for name in source target; do
    if [[ -f "$work/$name/postmaster.pid" ]]; then
      pg_ctl -D "$work/$name" -m fast -w stop || return 1
    fi
  done
  rm -rf "$work"
}
trap cleanup EXIT
for name in source target; do
  initdb -D "$work/$name" -U postgres -A trust -E UTF8 >/dev/null
  pg_ctl -D "$work/$name" -l "$work/$name.log" -o "-h '' -k $work/$name" -w start
  export PGHOST="$work/$name"
  psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres <<'SQL'
CREATE ROLE migrator LOGIN;
CREATE ROLE api LOGIN;
CREATE DATABASE boardgames OWNER migrator;
SQL
done
export PGDATABASE=boardgames PGUSER=migrator PGHOST="$work/source"
psql -X -v ON_ERROR_STOP=1 <<'SQL'
CREATE SCHEMA app;
CREATE TABLE app.places(owner_id int, id int, PRIMARY KEY(owner_id,id));
CREATE TABLE app.copies(owner_id int, id int, place_id int, PRIMARY KEY(owner_id,id),
  FOREIGN KEY(owner_id,place_id) REFERENCES app.places(owner_id,id));
INSERT INTO app.places VALUES (1,10),(2,20);
INSERT INTO app.copies VALUES (1,1,10),(1,2,NULL),(2,1,20);
GRANT USAGE ON SCHEMA app TO api;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO api;
SQL
pg_dump -Fc -f "$work/fixture.dump"
pg_ctl -D "$work/source" -m fast -w stop
export PGHOST="$work/target"
pg_restore --exit-on-error --single-transaction -d boardgames "$work/fixture.dump"
psql -X -v ON_ERROR_STOP=1 -U api <<'SQL'
DO $$
BEGIN
  IF (SELECT count(*) FROM app.places) <> 2 OR
     (SELECT count(*) FROM app.copies) <> 3 OR
     (SELECT count(*) FROM app.copies WHERE (owner_id,id,coalesce(place_id,0)) IN ((1,1,10),(1,2,0),(2,1,20))) <> 3 THEN
    RAISE EXCEPTION 'fixture mismatch';
  END IF;
  IF has_schema_privilege('app','CREATE') THEN RAISE EXCEPTION 'unexpected DDL grant'; END IF;
  BEGIN
    UPDATE app.copies SET place_id=20 WHERE owner_id=1 AND id=2;
    RAISE EXCEPTION 'foreign place accepted';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END $$;
SQL
printf 'Isolated restore check passed\n'
