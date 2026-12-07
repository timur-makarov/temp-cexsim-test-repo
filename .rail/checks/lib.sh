# shellcheck shell=bash disable=SC2034
# Shared by the product scripts: where this checkout's running backend keeps its state. Each worktree has a git
# folder of its own, so two tickets' products never share a port, a database or a pid file.
root="$(git rev-parse --show-toplevel)"
state="$(git rev-parse --absolute-git-dir)/rail-product"
base_url() { echo "http://127.0.0.1:$(cat "$state/port")"; }
