#!/bin/sh
# One-shot: migrate the metadata DB, create the admin if missing, initialise roles/permissions.
set -e
superset db upgrade
superset fab create-admin \
    --username "$SUPERSET_ADMIN_USER" --password "$SUPERSET_ADMIN_PASSWORD" \
    --firstname Admin --lastname User --email admin@ledgerflow.local \
    || echo "admin already exists"
superset init
echo "superset initialised"
