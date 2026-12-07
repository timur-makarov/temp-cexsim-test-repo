#!/usr/bin/env bash
# The way market-maker bots and other programs use the exchange: they read the OpenAPI document, sign in with a
# bot token (Authorization: Bearer bot:NAME) and trade. Writes each request and answer into $RAIL_EVIDENCE.
set -euo pipefail
# shellcheck source=.rail/checks/lib.sh
. "$(dirname "$0")/lib.sh"
python3 - "$(base_url)" "${RAIL_EVIDENCE:?RAIL_EVIDENCE is not set}" <<'PY'
import json, sys, urllib.error, urllib.request
base, evidence = sys.argv[1:3]
log = open(f"{evidence}/bots.txt", "w")

def call(method, path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + path, method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            status, text = r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        status, text = e.code, e.read().decode()
    shown = text if len(text) < 2000 else text[:2000] + f"... ({len(text)} bytes)"
    log.write(f"$ {method} {path}" + (f" {json.dumps(body)}" if body is not None else "") + f"\n{status} {shown}\n\n")
    return status, json.loads(text) if text else None

def expect(ok, what):
    log.write(("ok: " if ok else "FAILED: ") + what + "\n")
    if not ok:
        log.close()
        sys.exit(f"bots check failed: {what} (see bots.txt)")

status, doc = call("GET", "/api-docs/openapi.json")
expect(status == 200, "the OpenAPI document answers 200")
paths = doc.get("paths", {})
for path, method in [("/api/v1/orders", "post"), ("/api/v1/orders", "get"), ("/api/v1/orderbook/{symbol}", "get"),
                     ("/api/v1/trades/{symbol}", "get"), ("/api/v1/health", "get")]:
    expect(method in paths.get(path, {}), f"the document describes {method.upper()} {path}")
bot, symbol = "bot:rail-check", "RAIL-USD"
status, placed = call("POST", "/api/v1/orders", bot,
                      {"symbol": symbol, "side": "BUY", "order_type": "LIMIT", "price": 100000, "quantity": 3})
expect(status == 201, "a bot's limit buy is accepted (201)")
status, mine = call("GET", f"/api/v1/orders?symbol={symbol}", bot)
expect(status == 200 and [o.get("id") for o in mine] == [placed["order"]["id"]],
       "the bot lists its own orders and finds exactly the one it placed")
status, _ = call("GET", "/api/v1/orders", None)
expect(status == 401, "without a token the orders endpoint answers 401")
log.close()
print(open(f"{evidence}/bots.txt").read())
PY
