#!/usr/bin/env bash
# Exits 0 once the backend answers its health endpoint; changes nothing.
set -euo pipefail
# shellcheck source=.rail/checks/lib.sh
. "$(dirname "$0")/lib.sh"
[ -f "$state/port" ] || exit 1
curl -sf --max-time 2 "$(base_url)/api/v1/health" > /dev/null
