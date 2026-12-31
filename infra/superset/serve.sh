#!/bin/sh
# Start the Superset web server, then provision database/datasets/charts/dashboard through its API.
# The container only turns healthy once provisioning has finished, so `up --wait` means "dashboard ready".
set -u
rm -f /tmp/provisioned
/usr/bin/run-server.sh &
SERVER=$!
if python /provision/provision.py && python /provision/provision_serving.py; then
    touch /tmp/provisioned
else
    echo "provisioning failed; stopping" >&2
    kill "$SERVER" 2>/dev/null
    exit 1
fi
wait "$SERVER"
