CREATE ROLE boardgames_api LOGIN PASSWORD 'fixture-api';
CREATE ROLE migrator LOGIN PASSWORD 'fixture-migrate';
CREATE DATABASE boardgames OWNER migrator;
