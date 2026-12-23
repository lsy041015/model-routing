#!/bin/sh
# Install the model-routing role files for Codex. A plugin cannot register agents,
# so this copies codex/agents/*.toml into $CODEX_HOME/agents (default ~/.codex) and
# prints the [agents] tables to add to config.toml. It never edits config.toml and
# never deletes files; on an upgrade it lists what to change by hand.
# Usage: sh codex/install.sh [--force]
#   --force  also replace role files that differ from this version; the old file is kept as <file>.bak-<time>
set -eu
here=$(CDPATH= cd "$(dirname "$0")" && pwd)
home=${CODEX_HOME:-$HOME/.codex}
cfg=$home/config.toml
retired="implementer-xhigh reviewer-xhigh"  # roles older versions installed; add a name here when a role is dropped

force=
for arg in "$@"; do
  case $arg in
    --force) force=1 ;;
    -h|--help) sed -n '2,/^set -eu/{/^#/s/^# \{0,1\}//p;}' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (usage: sh codex/install.sh [--force])" >&2; exit 2 ;;
  esac
done

mkdir -p "$home/agents"
echo "The astra roles use gpt-6.3-astra: Codex CLI 0.177.0 or later (see README if /model does not list it)."
for f in "$here"/agents/*.toml; do
  dst="$home/agents/$(basename "$f")"
  if [ ! -e "$dst" ]; then
    cp "$f" "$dst"
    echo "installed $dst"
  elif cmp -s "$f" "$dst"; then
    echo "up to date $dst"
  elif [ -n "$force" ]; then
    old="$dst.bak-$(date +%Y%m%d%H%M%S)"
    cp -p "$dst" "$old"
    cp "$f" "$dst"
    echo "updated $dst (your old file: $old)"
  else
    echo "kept existing $dst, which differs from this version (--force replaces it and keeps a backup)"
  fi
done

# table FILE NAME: the lines of table [NAME] in a TOML file, header included
table() {
  [ -f "$1" ] || return 0
  awk -v want="[$2]" '
    { sub(/\r$/, "") }
    /^[ \t]*\[/ { head = $0; gsub(/[ \t"\047]/, "", head); on = index(head, want) == 1 }
    on && NF && !/^[ \t]*#/' "$1"
}

add= replace= remove=
for name in $(sed -n 's/^\[agents\.\([A-Za-z0-9_-]*\)\].*/\1/p' "$here/agents.toml"); do
  have=$(table "$cfg" "agents.$name")
  if [ -z "$have" ]; then add="$add $name"
  elif [ "$have" != "$(table "$here/agents.toml" "agents.$name")" ]; then replace="$replace $name"
  fi
done
for name in $retired; do
  [ -z "$(table "$cfg" "agents.$name")" ] || remove="$remove [agents.$name]"
  [ ! -e "$home/agents/$name.toml" ] || echo "No longer used, delete it if you did not write it: $home/agents/$name.toml"
done
settings=$(table "$cfg" agents)
# agents.max_threads = 3 or agents = { ... } above the first table also define [agents]
oneline=
[ ! -f "$cfg" ] || oneline=$(awk '/^[ \t]*\[/ { exit } /^[ \t]*agents[ \t]*[.=]/' "$cfg")
settings=$settings$oneline

echo
if [ -z "$add$replace$remove" ] && [ -n "$settings" ]; then
  echo "$cfg already has every role; nothing to change."
  exit 0
fi
echo "To finish, edit $cfg yourself (this script does not). Keep your own [agents.<name>] roles and other settings."
if printf '%s\n' "$oneline" | grep -Eq '^[[:space:]]*agents[[:space:]]*(=|\.[^.=]*\.)'; then
  echo "- First rewrite the agents lines above your first table as [agents] and [agents.<name>] tables; TOML cannot mix the two forms"
fi
[ -z "$remove" ] || echo "- Remove:$remove"
[ -z "$replace" ] || echo "- Replace the tables of these roles with the ones below:$replace"
[ -z "$add" ] || echo "- Add the tables of these roles:$add"
case $settings in
  ''|*max_threads*) ;;
  *) [ -n "$oneline" ] && echo "- Next to your other agents. lines, set agents.max_threads = 5" || echo "- In your [agents] table, set max_threads = 5" ;;
esac
echo
if [ -z "$settings" ]; then
  table "$here/agents.toml" agents
  echo
fi
for name in $replace $add; do
  table "$here/agents.toml" "agents.$name"
  echo
done
