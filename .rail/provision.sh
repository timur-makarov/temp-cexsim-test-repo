#!/usr/bin/env bash
# [commands] provision: what the checks need that a cloud machine or a CI runner lacks. Runs as root.
set -euo pipefail
# Foundry (forge, anvil, cast) from npm: GitHub release downloads are blocked on the cloud machines.
npm install -g @foundry-rs/forge@1.7.1 @foundry-rs/anvil@1.7.1 @foundry-rs/cast@1.7.1
# npm's launcher for these (bin.mjs) runs the real binary and always exits 0, so a failing `forge test` would pass.
# Point each command at the real binary instead.
for tool in forge anvil cast; do
  real="$(find "$(npm root -g)/@foundry-rs/$tool" -path "*/bin/$tool" -type f -perm -u+x | head -n 1)"
  [ -n "$real" ] || { echo "no $tool binary under $(npm root -g)/@foundry-rs/$tool"; exit 1; }
  ln -sf "$real" "$(npm prefix -g)/bin/$tool"
done
forge --version | head -n 1
# The shellcheck program for scripts/, from PyPI (shellcheck-py ships the binary)
python3 -m pip install --quiet --break-system-packages shellcheck-py==0.11.0.1
