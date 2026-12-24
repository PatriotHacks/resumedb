#!/bin/sh
# Writes locks/: every package the app, its tests and its checks install, with the exact version (constraints.txt) and the
# hash of each file. Run after changing a requirements file or constraints.txt. Needs uv.
set -e
cd "$(dirname "$0")/.."
for name in requirements requirements-dev requirements-audit; do
  uv pip compile --quiet --universal --python-version 3.11 --generate-hashes --no-annotate --no-emit-index-url \
    --custom-compile-command "scripts/lock.sh" "$name.txt" -o "locks/$name.txt"
done
