#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
. scripts/env.sh
docker compose up -d --wait db
