#!/usr/bin/env bash
# The trading page as a browser first loads it: the backend serves the built frontend, and every script and
# stylesheet the page names must load. It does not run the page's scripts (no browser here).
set -euo pipefail
# shellcheck source=.rail/checks/lib.sh
. "$(dirname "$0")/lib.sh"
cd "$root/frontend"
[ -d node_modules ] || npm ci --ignore-scripts --legacy-peer-deps
npm run build > "$RAIL_EVIDENCE/build.txt" 2>&1 || { cat "$RAIL_EVIDENCE/build.txt"; exit 1; }
python3 - "$(base_url)" "${RAIL_EVIDENCE:?RAIL_EVIDENCE is not set}" <<'PY'
import re, sys, urllib.request
base, evidence = sys.argv[1:3]
log = open(f"{evidence}/web.txt", "w")

def get(path):
    with urllib.request.urlopen(base + path, timeout=10) as r:
        body = r.read()
    log.write(f"$ GET {path}\n{r.status} {r.headers.get('Content-Type')} {len(body)} bytes\n")
    return r.status, r.headers.get("Content-Type", ""), body

def expect(ok, what):
    log.write(("ok: " if ok else "FAILED: ") + what + "\n\n")
    if not ok:
        log.close()
        sys.exit(f"web check failed: {what} (see web.txt)")

status, kind, page = get("/")
html = page.decode()
expect(status == 200 and "text/html" in kind, "the page answers 200 with HTML")
expect("Makar Exchange Terminal" in html and 'id="app"' in html, "it is the trading terminal page")
assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)
expect(any(a.endswith(".js") for a in assets), f"the page names its built scripts: {assets}")
for asset in assets:
    status, kind, body = get(asset)
    want = "javascript" if asset.endswith(".js") else "css" if asset.endswith(".css") else ""
    expect(status == 200 and want in kind and len(body) > 0, f"{asset} loads as {want or kind}")
status, kind, page = get("/some/deep/link")
expect(status == 200 and 'id="app"' in page.decode(), "an unknown path falls back to the page (the app routes itself)")
log.close()
print(open(f"{evidence}/web.txt").read())
PY
