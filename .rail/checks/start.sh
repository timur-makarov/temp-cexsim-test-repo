#!/usr/bin/env bash
# Starts the backend in the background on a free port, with an empty database of its own, and returns.
set -euo pipefail
# shellcheck source=.rail/checks/lib.sh
. "$(dirname "$0")/lib.sh"
cd "$root"
[ -f "$state/pid" ] && kill "$(cat "$state/pid")" 2>/dev/null || true
rm -rf "$state" && mkdir -p "$state"
cargo build --locked -p market --bin market
bin="${CARGO_TARGET_DIR:-$root/target}/debug/market"
port="$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
echo "$port" > "$state/port"
# No chain: the spot exchange needs none. An RPC address nothing listens on keeps the prediction market
# domain from reaching a chain some other process left running on the default port.
HOST=127.0.0.1 PORT="$port" DATABASE_URL="sqlite://$state/market.db?mode=rwc" RUST_LOG=market=info \
  POLYGON_RPC_URL=http://127.0.0.1:9 setsid "$bin" > "$state/market.log" 2>&1 < /dev/null &
echo $! > "$state/pid"
echo "backend started: pid $(cat "$state/pid"), port $port, log $state/market.log"
