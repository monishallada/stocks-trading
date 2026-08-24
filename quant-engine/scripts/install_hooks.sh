#!/usr/bin/env bash
# Install pre-commit hooks into the enclosing git repository.
#
# The project root and the git root are not necessarily the same directory, so
# the config path is computed relative to the git root and baked into the hook.
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
git_root="$(git -C "$project_dir" rev-parse --show-toplevel)"
config_rel="$(python3 -c 'import os,sys; print(os.path.relpath(sys.argv[1], sys.argv[2]))' \
    "$project_dir/.pre-commit-config.yaml" "$git_root")"

echo "project root : $project_dir"
echo "git root     : $git_root"
echo "hook config  : $config_rel"

cd "$git_root"
"$project_dir/.venv/bin/pre-commit" install --config "$config_rel" --install-hooks
