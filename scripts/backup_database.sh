#!/usr/bin/env bash
set -euo pipefail
: "${DATABASE_URL:?DATABASE_URL is required}"
mkdir -p backups
stamp=$(date -u +%Y%m%dT%H%M%SZ)
pg_dump "$DATABASE_URL" --format=custom --file="backups/organic-$stamp.dump"
sha256sum "backups/organic-$stamp.dump" > "backups/organic-$stamp.dump.sha256"
echo "Backup created. Perform a restore test before treating it as valid."
