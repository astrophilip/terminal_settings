#!/bin/bash
# paste-catch.sh [--fg] DIR TERMINAL APP [AT [BUSY]]: save a clipboard image to DIR for the widget.
if [ "$1" != "--fg" ]; then
  /bin/bash "$0" --fg "$@" </dev/null >/dev/null 2>&1 &
  exit 0
fi
shift
DIR=$1 TERM_ADDR=$2 APP=$3 AT=$4 BUSY_AT=$5
[ -n "$DIR" ] || exit 0
mkdir -p "$DIR" 2>/dev/null || exit 0

# Clipboard must hold a PNG and no files or text (terminal.paste pastes those instead).
INFO=$(osascript -e 'clipboard info' 2>/dev/null)
case "$INFO" in *'«class PNGf»'*) ;; *) exit 0 ;; esac
case "$INFO" in *'«class furl»'* | *'«class utf8»'*) exit 0 ;; esac

# Paste moment (ms) and the agent's state then, for prompt-count.sh.
case "$AT" in '' | *[!0-9]*) AT="$(date +%s)000" ;; esac
IFS=$'\t' read -r TURN BUSY SESS <<<"$(/bin/bash "$(dirname "$0")/prompt-count.sh" --probe "$TERM_ADDR" 2>/dev/null)"
case "$TURN" in '' | *[!0-9]*) TURN=null ;; esac
[ "$BUSY" = 1 ] || BUSY=0
# Busy at the key press beats the probe, which runs later.
case "$BUSY_AT" in 0 | 1) BUSY=$BUSY_AT ;; esac
case "$SESS" in '' | - | *[!0-9A-Za-z-]*) SESS=null ;; *) SESS="\"$SESS\"" ;; esac

# Temp names carry the time, so the widget can date leftovers.
STAMP=$(date +%s)-$$
TMP="$DIR/.tmp-$STAMP.png"
TMPJ="$DIR/.tmp-$STAMP.json"
LOCK="$DIR/.lock"
HELD=0
cleanup() {
  rm -f "$TMP" "$TMPJ"
  [ "$HELD" = 1 ] && rmdir "$LOCK" 2>/dev/null
}
trap cleanup EXIT
trap 'exit 0' HUP INT TERM

osascript -e 'on run argv' \
  -e 'set f to open for access (POSIX file (item 1 of argv)) with write permission' \
  -e 'try' \
  -e 'set eof f to 0' \
  -e 'write (the clipboard as «class PNGf») to f' \
  -e 'on error' \
  -e 'close access f' \
  -e 'return' \
  -e 'end try' \
  -e 'close access f' \
  -e 'end run' "$TMP" >/dev/null 2>/dev/null
[ -s "$TMP" ] || exit 0

SHA=$(shasum -a 256 "$TMP" | awk '{print $1}')
[ -n "$SHA" ] || exit 0
SIPS=$(sips -g pixelWidth -g pixelHeight -g dpiWidth "$TMP" 2>/dev/null)
W=$(echo "$SIPS" | awk '/pixelWidth/{print $2}')
H=$(echo "$SIPS" | awk '/pixelHeight/{print $2}')
SCALE=$(echo "$SIPS" | awk '/dpiWidth/{s=int($2/72+0.5); if (s<1) s=1; if (s>2) s=2; print s}')
case "$W" in ''|*[!0-9]*) exit 0 ;; esac
case "$H" in ''|*[!0-9]*) exit 0 ;; esac
case "$SCALE" in ''|*[!0-9]*) SCALE=1 ;; esac

# JSON-escape the free-text fields.
esc() { printf '%s' "$1" | tr -d '\000-\037' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
T_ESC=$(esc "$TERM_ADDR")
A_ESC=$(esc "$APP")

mtime() { stat -f %m "$1" 2>/dev/null || stat -c %Y "$1" 2>/dev/null; }

# Take the lock: wait up to 2 s, break one older than 5 s.
i=0
while ! mkdir "$LOCK" 2>/dev/null; do
  m=$(mtime "$LOCK")
  if [ -n "$m" ] && [ $(( $(date +%s) - m )) -gt 5 ]; then
    # Atomic break: only one waiter wins the mv.
    if mv "$LOCK" "$LOCK.stale-$$" 2>/dev/null; then rm -rf "$LOCK.stale-$$"; fi
  fi
  i=$((i + 1))
  [ "$i" -gt 20 ] && break
  sleep 0.1
done
[ "$i" -le 20 ] && HELD=1

# Newest existing meta for this terminal, by name order.
NEWEST=""
for f in "$DIR"/*.json; do
  [ -f "$f" ] || continue
  grep -qF "\"terminal\":\"$T_ESC\"," "$f" 2>/dev/null && NEWEST=$f
done
# A double cmd-v: same image, pasted within 10 s of that one.
if [ -n "$NEWEST" ]; then
  OLD=$(sed -n 's/.*"sha":"\([0-9a-f]*\)".*/\1/p' "$NEWEST" | head -n 1)
  OLD_AT=$(sed -n 's/.*"at":\([0-9][0-9]*\).*/\1/p' "$NEWEST" | head -n 1)
  if [ "$OLD" = "$SHA" ] && [ -n "$OLD_AT" ]; then
    d=$((10#$AT - 10#$OLD_AT))
    [ "${d#-}" -lt 10000 ] && exit 0
  fi
fi

# First free NNN in this second; ln never overwrites.
NOW=$(date +%s)
n=0
while :; do
  ID=$(printf '%d-%03d' "$NOW" "$n")
  if [ ! -e "$DIR/$ID.json" ] && ln "$TMP" "$DIR/$ID.png" 2>/dev/null; then break; fi
  n=$((n + 1))
  [ "$n" -gt 999 ] && exit 0
done
rm -f "$TMP"

printf '{"id":"%s","file":"pasted-images/%s.png","terminal":"%s","app":"%s","time":%s,"width":%s,"height":%s,"scale":%s,"sha":"%s","at":%s,"turn":%s,"busy":%s,"session":%s}\n' \
  "$ID" "$ID" "$T_ESC" "$A_ESC" "$NOW" "$W" "$H" "$SCALE" "$SHA" "$AT" "$TURN" "$BUSY" "$SESS" > "$TMPJ" \
  && ln "$TMPJ" "$DIR/$ID.json" 2>/dev/null || rm -f "$DIR/$ID.png"
exit 0
