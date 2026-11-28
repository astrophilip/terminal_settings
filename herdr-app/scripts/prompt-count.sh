#!/bin/bash
# prompt-count.sh DIR: "ID N" (prompts sent to its agent since the paste) or "ID gone", per entry.
# prompt-count.sh --probe TERMINAL: "TURN<tab>BUSY<tab>SESSION" for paste-catch.sh.
HC=$(command -v hc 2>/dev/null) || HC=$HOME/.local/bin/hc
# Seconds a remote machine gets per call.
GET_SECS=3 EXEC_SECS=4

# Run "$@" for at most $1 seconds (perl alarm; unbounded without perl).
bounded() {
  local s=$1
  shift
  if [ -x /usr/bin/perl ]; then /usr/bin/perl -e 'alarm shift; exec @ARGV or exit 127' "$s" "$@"; else "$@"; fi
}

# Run on the terminal's machine ("" = here).
on() {
  local m=$1
  shift
  if [ -z "$m" ]; then "$@"; else "$HC" exec --on "$m" --timeout "$EXEC_SECS" -- "$@"; fi
}

# sh scripts run there: a Claude pid's session id; "SESSION TIME" (UTC ISO) per human message.
SESSION_SH='cd "$HOME" || exit 0
sed -n "s/.*\"sessionId\" *: *\"\([^\"]*\)\".*/\1/p" ".claude/sessions/$1.json" 2>/dev/null; exit 0'
TIMES_SH='cd "$HOME/.claude/projects" 2>/dev/null || exit 0
for s in "$@"; do for f in ./*/"$s".jsonl; do
  [ -f "$f" ] && grep -F "\"origin\":{\"kind\":\"human\"}" "$f" | sed -n "s/.*\"timestamp\":\"\([^\"]*\)\".*/$s \1/p"
done; done
exit 0'

valid_sid() { case "$1" in '' | - | *[!0-9A-Za-z-]*) return 1 ;; esac; }

# Fields of `hc get`, tab-separated, "-" when absent: error kind, state, status, app, turn, pid.
INFO_JQ='[(.error.kind // "-"), (.state // "-"), (.status.state // "-"), (.status.app // "-"),
  ((.turn // "-") | tostring), ((.foreground.pid // "-") | tostring)] | @tsv'

# Sets KIND STATE STATUS APP TURN PID MACH for terminal $1; fails if hc gave nothing usable.
info() {
  local out
  # Errors come as JSON on stderr; any other line is skipped.
  out=$(bounded "$GET_SECS" "$HC" get "$1" --json 2>&1 | jq -rR "fromjson? | $INFO_JQ" 2>/dev/null | head -n 1)
  [ -n "$out" ] || return 1
  IFS=$'\t' read -r KIND STATE STATUS APP TURN PID <<<"$out"
  MACH=""
  case "$1" in */*) MACH=${1%%/*} ;; esac
  return 0
}

# Sets CUR to this terminal's Claude session id ("" if none); fails if its machine didn't answer.
current_session() {
  local s
  CUR=""
  [ "$APP" = claude-code ] || return 0
  case "$PID" in '' | *[!0-9]*) return 0 ;; esac
  s=$(on "$MACH" /bin/sh -c "$SESSION_SH" sh "$PID" 2>/dev/null) || return 1
  s=$(printf '%s\n' "$s" | head -n 1)
  valid_sid "$s" && CUR=$s
  return 0
}

busy_now() { case "$STATUS" in working | blocked) echo 1 ;; *) echo 0 ;; esac; }

if [ "$1" = "--probe" ]; then
  if info "$2" && [ "$KIND" = "-" ]; then
    current_session
    printf '%s\t%s\t%s\n' "$TURN" "$(busy_now)" "${CUR:--}"
  else
    printf '%s\t%s\t%s\n' - 0 -
  fi
  exit 0
fi

DIR=$1
[ -d "$DIR" ] || exit 0

# Entries as "id terminal since turn busy session"; since = paste time, UTC ISO with ms.
ENTRY_JQ='fromjson? | select(type == "object")
  | select((.id | type) == "string" and (.id | test("^[0-9]+-[0-9]{3}$")))
  | select((.terminal | type) == "string" and (.terminal | test("^[A-Za-z0-9_.:@-]+(/[A-Za-z0-9_.:@-]+)?$")))
  | (if (.at | type) == "number" then .at elif (.time | type) == "number" then .time * 1000 else empty end | floor) as $ms
  | [.id, .terminal,
     (($ms / 1000 | floor | strftime("%Y-%m-%dT%H:%M:%S")) + "." + ("00" + ($ms % 1000 | tostring))[-3:] + "Z"),
     (if (.turn | type) == "number" then .turn | floor | tostring else "-" end),
     (if .busy == 1 or .busy == true then "1" else "0" end),
     (if (.session | type) == "string" and (.session | test("^[0-9A-Za-z-]+$")) then .session else "-" end)]
  | @tsv'
set -- "$DIR"/*.json
[ -e "$1" ] || exit 0
ENTRIES=$(awk 1 "$@" 2>/dev/null | jq -rR "$ENTRY_JQ" 2>/dev/null)
[ -n "$ENTRIES" ] || exit 0

# Local terminals first; a machine that failed or timed out is skipped for the rest of the run.
TERMS=$(printf '%s\n' "$ENTRIES" | cut -f2 | sort -u)
SLOW=" "
for T in $(printf '%s\n' "$TERMS" | grep -v /) $(printf '%s\n' "$TERMS" | grep /); do
  case "$T" in */*) MACH=${T%%/*} ;; *) MACH="" ;; esac
  if [ -n "$MACH" ]; then case "$SLOW" in *" $MACH "*) continue ;; esac; fi
  MINE=$(printf '%s\n' "$ENTRIES" | awk -F'\t' -v t="$T" '$2 == t')
  info "$T" || { [ -n "$MACH" ] && SLOW="$SLOW$MACH "; continue; }
  GONE=0
  case "$KIND" in
    not_found) GONE=1 ;;
    -) [ "$STATE" = finished ] || [ "$STATUS" = "-" ] && GONE=1 ;;
    *) continue ;;
  esac
  if [ "$GONE" = 1 ]; then
    printf '%s\n' "$MINE" | awk -F'\t' '{print $1 " gone"}'
    continue
  fi

  # Claude Code: per entry, its session at the paste, the ones listed in DIR/<id>.sessions, and the current one.
  if [ "$APP" = claude-code ]; then
    current_session || { [ -n "$MACH" ] && SLOW="$SLOW$MACH "; continue; }
    SETS=$(printf '%s\n' "$MINE" | while IFS=$'\t' read -r id _ since _ _ sess; do
      f="$DIR/$id.sessions"
      if [ -n "$CUR" ] && [ "$CUR" != "$sess" ] && [ -f "$DIR/$id.json" ] && ! grep -qxF "$CUR" "$f" 2>/dev/null; then
        printf '%s\n' "$CUR" >>"$f"
      fi
      l=$( (printf '%s\n' "$sess" "$CUR"; awk 1 "$f" 2>/dev/null) | while read -r s; do
        valid_sid "$s" && printf '%s\n' "$s"
      done | sort -u | tr '\n' ' ')
      printf '%s\t%s\t%s\n' "$id" "$since" "$l"
    done)
    SIDS=$(printf '%s\n' "$SETS" | cut -f3 | tr ' ' '\n' | grep . | sort -u)
    TIMES=""
    if [ -n "$SIDS" ]; then
      # shellcheck disable=SC2086
      TIMES=$(on "$MACH" /bin/sh -c "$TIMES_SH" sh $SIDS) || { [ -n "$MACH" ] && SLOW="$SLOW$MACH "; continue; }
    fi
    # No session known: unknown (Claude's turn counter also counts turns no human started).
    printf '%s\n' "$SETS" | while IFS=$'\t' read -r id since l; do
      [ -n "$l" ] || continue
      printf '%s\n' "$TIMES" | awk -v id="$id" -v s="$since" -v l=" $l" 'index(l, " " $1 " ") && $2 > s {n++} END {print id, n + 0}'
    done
    continue
  fi

  # Others: turns started since the paste, from the core's count of finished turns.
  case "$TURN" in '' | *[!0-9]*) continue ;; esac
  B=$(busy_now)
  printf '%s\n' "$MINE" | while IFS=$'\t' read -r id _ _ turn busy _; do
    [ "$turn" = "-" ] && continue
    n=$((TURN - turn + B - busy))
    [ "$n" -lt 0 ] && n=0
    echo "$id $n"
  done
done
exit 0
