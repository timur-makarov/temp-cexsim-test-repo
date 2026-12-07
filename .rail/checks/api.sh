#!/usr/bin/env bash
# The HTTP API as a trader uses it: one user rests a sell, another buys part of it, and both the trades
# endpoint and the order book must show the result. Writes each request and answer into $RAIL_EVIDENCE.
set -euo pipefail
# shellcheck source=.rail/checks/lib.sh
. "$(dirname "$0")/lib.sh"
python3 - "$(base_url)" "$state/users.json" "${RAIL_EVIDENCE:?RAIL_EVIDENCE is not set}" <<'PY'
import json, sys, urllib.error, urllib.request
base, users_file, evidence = sys.argv[1:4]
users = json.load(open(users_file))
log = open(f"{evidence}/api.txt", "w")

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
    log.write(f"$ {method} {path}" + (f" {json.dumps(body)}" if body is not None else "") + f"\n{status} {text}\n\n")
    return status, json.loads(text) if text else None

def expect(ok, what):
    log.write(("ok: " if ok else "FAILED: ") + what + "\n")
    if not ok:
        log.close()
        sys.exit(f"api check failed: {what} (see api.txt)")

seller, buyer, symbol, price = users["rail_seller"], users["rail_buyer"], "BTC-USD", 6000000
status, _ = call("GET", "/api/v1/health")
expect(status == 200, "health answers 200")
status, sell = call("POST", "/api/v1/orders", seller,
                    {"symbol": symbol, "side": "SELL", "order_type": "LIMIT", "price": price, "quantity": 2})
expect(status == 201, "the seller's limit sell is accepted (201)")
status, buy = call("POST", "/api/v1/orders", buyer,
                   {"symbol": symbol, "side": "BUY", "order_type": "LIMIT", "price": price, "quantity": 1})
expect(status == 201, "the buyer's limit buy is accepted (201)")
status, trades = call("GET", f"/api/v1/trades/{symbol}")
expect(status == 200, "the trades endpoint answers 200")
rows = trades if isinstance(trades, list) else trades.get("trades", [])
match = [t for t in rows if t.get("price") == price and t.get("quantity") == 1
         and t.get("buyer_user_id") == buyer and t.get("seller_user_id") == seller]
expect(len(match) == 1, f"exactly one trade of 1 at {price} from seller to buyer: {match}")
status, book = call("GET", f"/api/v1/orderbook/{symbol}")
expect(status == 200, "the order book answers 200")
asks = [(a.get("price"), a.get("quantity")) for a in book.get("asks", [])]
bids = book.get("bids", [])
expect(asks == [(price, 1)], f"the book holds the seller's remaining 1 at {price} and nothing else on the ask side: {asks}")
expect(bids == [], f"the bid side is empty, the buy was filled: {bids}")
status, order = call("GET", f"/api/v1/orders/{sell['order']['id'] if 'order' in sell else sell['id']}", seller)
expect(status == 200 and order.get("remaining_quantity") == 1 and order.get("filled_quantity") == 1,
       f"the seller reads the order back as partly filled: {order}")
log.close()
print(open(f"{evidence}/api.txt").read())
PY
