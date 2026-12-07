#!/usr/bin/env bash
# Stops the backend start.sh started; leaves its log and database for whoever reads them.
set -uo pipefail
# shellcheck source=.rail/checks/lib.sh
. "$(dirname "$0")/lib.sh"
[ -f "$state/pid" ] || exit 0
pid="$(cat "$state/pid")"
kill "$pid" 2>/dev/null || exit 0
for _ in $(seq 20); do kill -0 "$pid" 2>/dev/null || exit 0; sleep 0.25; done
kill -9 "$pid" 2>/dev/null || true
