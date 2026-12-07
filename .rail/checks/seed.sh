#!/usr/bin/env bash
# Creates the test identities in seed/users.json and keeps their ids where the checks read them.
set -euo pipefail
# shellcheck source=.rail/checks/lib.sh
. "$(dirname "$0")/lib.sh"
python3 - "$(base_url)" "$(dirname "$0")/seed/users.json" "$state/users.json" <<'PY'
import json, sys, urllib.request
base, seed, out = sys.argv[1:4]
users = {}
for user in json.load(open(seed)):
    req = urllib.request.Request(f"{base}/api/v1/users", data=json.dumps(user).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        body = json.load(r)
    users[user["username"]] = body["id"]
    print(f"seeded user {user['username']}: {body['id']}")
json.dump(users, open(out, "w"))
PY
