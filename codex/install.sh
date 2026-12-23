#!/bin/sh
# Install the model-routing role files for Codex. A plugin cannot register agents,
# so this copies codex/agents/*.toml into $CODEX_HOME/agents (default ~/.codex) and
# prints the [agents] block to add to config.toml. It never edits config.toml and
# never deletes files; on an upgrade it lists what to change by hand.
# Usage: sh codex/install.sh [--force]   (--force overwrites existing role files)
set -eu
here=$(cd "$(dirname "$0")" && pwd)
home=${CODEX_HOME:-$HOME/.codex}
cfg=$home/config.toml
mkdir -p "$home/agents"
echo "The astra roles use gpt-6.3-astra: Codex CLI 0.177.0 or later (see README if /model does not list it)."
for f in "$here"/agents/*.toml; do
  dst="$home/agents/$(basename "$f")"
  if [ -e "$dst" ] && [ "${1:-}" != "--force" ]; then
    echo "kept existing $dst (use --force to overwrite)"
  else
    cp "$f" "$dst" && echo "installed $dst"
  fi
done
if ! grep -q '^\[agents\]' "$cfg" 2>/dev/null; then
  echo "Add this to $cfg:"; echo; cat "$here/agents.toml"
  exit 0
fi
echo
echo "$cfg already has [agents]; it is left unchanged."
missing=
for name in $(sed -n 's/^\[agents\.\([A-Za-z0-9_-]*\)\].*/\1/p' "$here/agents.toml"); do
  grep -q "^\[agents\.$name\]" "$cfg" || missing="$missing $name"
done
if [ -n "$missing" ]; then
  echo "Roles missing from config.toml:$missing"
fi
stale=
for f in "$home"/agents/*.toml; do
  [ -e "$f" ] || continue
  [ -e "$here/agents/$(basename "$f")" ] || stale="$stale '$f'"
done
if [ -n "$stale" ]; then
  echo "Role files not in this version (stale if an older model-routing installed them):"
  echo "  rm$stale"
fi
echo "Replace the whole old [agents] block (the [agents] table and every [agents.<name>] table) in $cfg with:"
echo
cat "$here/agents.toml"
