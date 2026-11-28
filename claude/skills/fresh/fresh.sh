#!/usr/bin/env bash
# /fresh handoff files: fresh.sh save|resume <session id>; save reads the sections on stdin.
set -u

mode=${1:-}
id=${2:-}
usage() { echo "usage: fresh.sh save|resume <session id>" >&2; exit 2; }
[ -n "$id" ] || usage

root=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
dir="$HOME/.handoffs/$(basename "$root")"
cur="$dir/current.md"
trail="$dir/trail.md"
now=$(date '+%Y-%m-%d %H:%M')
ingit() { git rev-parse --git-dir >/dev/null 2>&1; }

log() {
  [ -f "$trail" ] || printf '# Session trail: %s\n\n' "$root" > "$trail"
  printf '%s  %-11s%s\n' "$now" "$1" "$id" >> "$trail"
}

if [ "$mode" = resume ]; then
  [ -f "$cur" ] || { echo "No handoff at $cur"; exit 1; }
  cat "$cur"
  log "picked up"
  if ingit; then
    echo
    echo "--- git: branch $(git branch --show-current)"
    git status --short
    echo "--- last 10 commits"
    git log --oneline -10
  fi
  exit 0
fi
[ "$mode" = save ] || usage

mkdir -p "$dir/archive"
old=
[ -f "$cur" ] && old=$cur
transcript=$(ls "$HOME"/.claude/projects/*/"$id".jsonl 2>/dev/null | head -1)

{
  echo "# Handoff (updated $now)"
  echo "Saved by session $id; transcript ${transcript:-not found}"
  echo "Project: $root"
  if ingit; then
    changes=$(git status --short | awk 'NR <= 10 { printf "%s%s", (NR > 1 ? ", " : ""), $0 } END { if (NR > 10) printf ", and %d more", NR - 10 }')
    echo "Git: branch $(git branch --show-current), last commit $(git log -1 --format='%h %s' 2>/dev/null); uncommitted: ${changes:-none}"
  fi
  # Sections whose body is just "keep" come from the old handoff.
  awk -v old="$old" '
    BEGIN {
      if (old != "") while ((getline l < old) > 0) {
        if (l ~ /^## /) k = l
        else if (k != "") prev[k] = prev[k] l "\n"
      }
    }
    /^## / { flush(); h = $0; body = ""; next }
    { body = body $0 "\n" }
    END { flush() }
    function flush(  t) {
      t = body; gsub(/[ \t\n]/, "", t)
      if (h != "" && t == "keep") {
        if (h in prev) body = prev[h]
        else { print "fresh.sh: no earlier \"" h "\" to keep" | "cat >&2"; body = "none\n" }
      }
      sub(/\n+$/, "\n", body)
      if (h != "") printf "\n%s\n", h
      printf "%s", body
    }'
} > "$cur.new" || exit 1

if [ -n "$old" ]; then
  stamp=$(sed -n '1s/^# Handoff (updated \([0-9-]*\) \([0-9]*\):\([0-9]*\)).*/\1-\2\3/p' "$old")
  wid=$(sed -n '2s/^Saved by session \(.\{8\}\).*/\1/p' "$old")
  dest="$dir/archive/${stamp:-undated}-${wid:-unknown}.md"
  [ -e "$dest" ] && dest="${dest%.md}-$$.md"
  mv "$old" "$dest"
fi
mv "$cur.new" "$cur"
log saved

lines=$(wc -l < "$cur" | tr -d ' ')
echo "$cur: $lines lines"
[ "$lines" -le 60 ] || echo "fresh.sh: over 60 lines; shorten it" >&2
