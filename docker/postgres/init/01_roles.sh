#!/bin/sh
set -eu

psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    -v "database_name=$POSTGRES_DB" \
    -v "app_password=$APP_DB_PASSWORD" \
    -v "migrator_password=$MIGRATOR_DB_PASSWORD" <<'SQL'
CREATE ROLE fitness_app LOGIN PASSWORD :'app_password';
CREATE ROLE fitness_migrator LOGIN PASSWORD :'migrator_password';

GRANT CONNECT ON DATABASE :"database_name" TO fitness_app, fitness_migrator;
GRANT CREATE ON DATABASE :"database_name" TO fitness_migrator;

GRANT USAGE, CREATE ON SCHEMA public TO fitness_migrator;
GRANT USAGE ON SCHEMA public TO fitness_app;

ALTER DEFAULT PRIVILEGES FOR ROLE fitness_migrator
IN SCHEMA public GRANT SELECT ON TABLES TO fitness_app;
SQL
