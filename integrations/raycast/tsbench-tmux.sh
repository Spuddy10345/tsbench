#!/bin/bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title tsbench: run in tmux
# @raycast.mode silent

# Optional parameters:
# @raycast.icon 🛰️
# @raycast.packageName tsbench
# @raycast.argument1 { "type": "dropdown", "placeholder": "Check", "data": [{"title": "Watch: daily full + quick every 3h", "value": "watch"}, {"title": "Watch with LibreSpeed: daily full + quick every 3h", "value": "watch-librespeed"}, {"title": "Quick check (~3 min)", "value": "quick"}, {"title": "Full check (~20 min, Ookla)", "value": "full"}, {"title": "Full check with LibreSpeed (no Ookla licence)", "value": "full-librespeed"}, {"title": "Refresh remembered nodes (~1 min)", "value": "refresh"}, {"title": "Latency screen only (~2 min)", "value": "screen"}, {"title": "Dry run: list matching nodes", "value": "dry-run"}, {"title": "Status from history", "value": "status"}] }
# @raycast.argument2 { "type": "dropdown", "placeholder": "Switch node", "optional": true, "data": [{"title": "Switch if clearly better", "value": "if-better"}, {"title": "Stay on the winner", "value": "winner"}, {"title": "Do not switch", "value": "never"}] }
# @raycast.argument3 { "type": "text", "placeholder": "extra flags", "optional": true }

# Runs tsbench in a tmux window so you can watch it and scroll back afterwards.
#
#   tsbench-tmux.sh [CHECK] [SWITCH] [EXTRA FLAGS]
#
# CHECK   watch (default: daily full + quick every 3h in a dedicated pane) |
#         watch-librespeed | quick | full | full-librespeed | refresh |
#         screen | dry-run | status
# SWITCH  if-better (default: --apply) | winner (--apply-best) | never
# EXTRA   more tsbench flags, split on spaces, e.g. "--cities London --reps 2"
#
# The window opens in the tmux session you are looking at (the most recently
# active attached client); with nobody attached it goes in a detached session
# called "tsbench" (`tmux attach -t tsbench`). One-shot checks stay open when
# the run ends until you press Enter. `watch` and `watch-librespeed` keep a
# single dedicated pane ("tsbench-watch") running continuously: a full check
# daily (default 24h) and quick checks every 3 hours in between, both applying
# according to SWITCH.
#
# Environment:
#   TSBENCH_BIN                  full path to tsbench
#   TSBENCH_TMUX_SESSION         always use this session
#   TSBENCH_WAIT_FOR_TAILSCALE   seconds to wait for Tailscale first (login agent)
#   TSBENCH_FULL_EVERY           seconds between full checks in watch mode (default 86400)
#   TSBENCH_QUICK_EVERY          seconds between quick checks in watch mode (default 10800)
#   TSBENCH_HOME, TSBENCH_ACCEPT_OOKLA_LICENSE   passed through to tsbench
#   TSBENCH_TMUX_BIN, TSBENCH_TMUX_SOCKET        which tmux binary / server (-L)

# Raycast and launchd start scripts with a minimal PATH.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

check="${1:-watch}"
switch="${2:-if-better}"
extra="${3:-}"

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TSBENCH="${TSBENCH_BIN:-$(command -v tsbench || true)}"
if [ -z "$TSBENCH" ] && [ -x "$here/../../.venv/bin/tsbench" ]; then
  TSBENCH="$(cd "$here/../../.venv/bin" && pwd)/tsbench"   # a development checkout
fi
if [ -z "$TSBENCH" ]; then
  echo "tsbench not found. Install it, or set TSBENCH_BIN to its full path."
  exit 1
fi
TMUX_BIN="${TSBENCH_TMUX_BIN:-$(command -v tmux || true)}"
if [ -z "$TMUX_BIN" ]; then
  echo "tmux not found. Install it (brew install tmux) or set TSBENCH_TMUX_BIN."
  exit 1
fi
tmux_cmd=("$TMUX_BIN")
if [ -n "${TSBENCH_TMUX_SOCKET:-}" ]; then
  tmux_cmd+=(-L "$TSBENCH_TMUX_SOCKET")
fi

is_watch=0
watch_tester=""
case "$check" in
  watch)            args=();                        label="watch";               is_watch=1 ;;
  watch-librespeed) args=();                        label="watch (LibreSpeed)";  is_watch=1; watch_tester="librespeed" ;;
  quick)            args=(--quick);                 label="quick check" ;;
  full)             args=();                        label="full check" ;;
  full-librespeed)  args=(--tester librespeed);     label="full check (LibreSpeed)" ;;
  refresh)          args=(--quick --remembered 3);  label="refresh" ;;
  screen)           args=(--screen-only);           label="latency screen" ;;
  dry-run)          args=(--dry-run);               label="dry run" ;;
  status)           args=(status);                  label="status" ;;
  *) echo "unknown check '$check' (watch, watch-librespeed, quick, full, full-librespeed, refresh, screen, dry-run, status)"
     exit 2 ;;
esac

# Dry runs and status change nothing, so a switch policy means nothing to them.
case "$check" in
  dry-run|status) ;;
  *)
    case "$switch" in
      if-better) args+=(--apply) ;;
      winner)    args+=(--apply-best) ;;
      never)     ;;
      *) echo "unknown switch policy '$switch' (if-better, winner, never)"; exit 2 ;;
    esac ;;
esac

for var in TSBENCH_FULL_EVERY TSBENCH_QUICK_EVERY; do
  val="${!var:-}"
  if [ -n "$val" ]; then
    case "$val" in
      *[!0-9]*|0) echo "$var must be a positive integer (seconds), got '$val'"; exit 2 ;;
    esac
  fi
done

if [ -n "$extra" ]; then
  read -r -a extra_args <<<"$extra"
  args+=("${extra_args[@]}")
fi

# What runs inside the window. The tsbench command arrives as "$@", so nothing is
# re-parsed by a shell on the way in.
# shellcheck disable=SC2016  # expanded inside the window, not here
runner='
wait_s="${TSBENCH_WAIT_FOR_TAILSCALE:-0}"
if [ "$wait_s" -gt 0 ] 2>/dev/null; then
  echo "Waiting up to ${wait_s}s for Tailscale..."
  deadline=$((SECONDS + wait_s))
  until "$1" --dry-run --quiet --no-colour >/dev/null 2>&1; do
    if [ "$SECONDS" -ge "$deadline" ]; then
      echo "Tailscale is still not ready; trying anyway."
      break
    fi
    sleep 5
  done
fi
printf "\$ tsbench"
if [ "$#" -gt 1 ]; then
  printf " %q" "${@:2}"
fi
printf "\n\n"
"$@"
rc=$?
echo
echo "[tsbench exited with code $rc at $(date +%H:%M:%S)] Press Enter to close this window."
read -r _
exit "$rc"
'

# Dedicated-pane recurring runner: a full check daily, quick checks every 3h in between.
# shellcheck disable=SC2016  # expanded inside the window, not here
watch_runner='
tsbench="$1"
shift
full_every="${TSBENCH_FULL_EVERY:-86400}"
quick_every="${TSBENCH_QUICK_EVERY:-10800}"
full_tester="${TSBENCH_WATCH_TESTER:-}"

trap '\''echo; echo "[tsbench watch stopped at $(date +%H:%M:%S)]"; exit 130'\'' INT TERM

fmt_duration() {
  local s="$1"
  if [ "$s" -ge 3600 ] && [ $((s % 3600)) -eq 0 ]; then
    printf "%dh" "$((s / 3600))"
  elif [ "$s" -ge 60 ] && [ $((s % 60)) -eq 0 ]; then
    printf "%dm" "$((s / 60))"
  else
    printf "%ds" "$s"
  fi
}

fmt_clock() {
  date -r "$1" +%H:%M:%S 2>/dev/null \
    || date -d "@$1" +%H:%M:%S 2>/dev/null \
    || printf "+%s" "$(fmt_duration "$(( $1 - $(date +%s) ))")"
}

last_full_from_history() {
  local out py
  out="$("$tsbench" status --json --no-current 2>/dev/null)" || return 0
  [ -n "$out" ] || return 0
  py="$(dirname "$tsbench")/python3"
  [ -x "$py" ] || py="$(command -v python3 || true)"
  [ -n "$py" ] || return 0
  printf "%s" "$out" | "$py" -c "import datetime, json, sys
try:
    ts = (json.load(sys.stdin) or {}).get(\"last_full_run\")
    if ts:
        dt = datetime.datetime.fromisoformat(ts.replace(\"Z\", \"+00:00\"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        print(int(dt.timestamp()))
except Exception:
    pass" 2>/dev/null
}

echo "tsbench watch: full check every $(fmt_duration "$full_every"), quick check every $(fmt_duration "$quick_every")"
echo "Press Enter during the wait to run a check early, or Ctrl-C to stop."
echo

wait_s="${TSBENCH_WAIT_FOR_TAILSCALE:-0}"
if [ "$wait_s" -gt 0 ] 2>/dev/null; then
  echo "Waiting up to ${wait_s}s for Tailscale..."
  deadline=$((SECONDS + wait_s))
  until "$tsbench" --dry-run --quiet --no-colour >/dev/null 2>&1; do
    if [ "$SECONDS" -ge "$deadline" ]; then
      echo "Tailscale is still not ready; trying anyway."
      break
    fi
    sleep 5
  done
fi

last_full=0
while true; do
  now=$(date +%s)
  hist_full=$(last_full_from_history)
  if [ -n "$hist_full" ] && [ "$hist_full" -gt "$last_full" ] 2>/dev/null; then
    last_full="$hist_full"
  fi

  if [ "$last_full" -eq 0 ] || [ $((now - last_full)) -ge "$full_every" ]; then
    kind="full"
    cmd=("$tsbench")
    if [ -n "$full_tester" ]; then
      cmd+=(--tester "$full_tester")
    fi
    cmd+=("$@")
  else
    kind="quick"
    cmd=("$tsbench" --quick "$@")
  fi

  echo "=== [$(date "+%Y-%m-%d %H:%M:%S")] $kind check ==="
  printf "\$ tsbench"
  if [ "${#cmd[@]}" -gt 1 ]; then
    printf " %q" "${cmd[@]:1}"
  fi
  printf "\n\n"
  "${cmd[@]}"
  rc=$?
  if [ "$rc" -eq 130 ]; then
    echo
    echo "[tsbench watch stopped at $(date +%H:%M:%S)]"
    exit 130
  fi
  finished=$(date +%s)
  if [ "$kind" = "full" ] && [ "$rc" -eq 0 ]; then
    last_full="$now"
  fi

  next_at=$((finished + quick_every))
  if [ "$last_full" -eq 0 ] || [ $((next_at - last_full)) -ge "$full_every" ]; then
    next_kind="full"
  else
    next_kind="quick"
  fi

  echo
  echo "[tsbench $kind check exited with code $rc at $(date +%H:%M:%S); next ($next_kind) at $(fmt_clock "$next_at") — Enter to run now, Ctrl-C to stop]"
  if [ -t 0 ]; then
    read -r -t "$quick_every" _ || true
  else
    sleep "$quick_every"
  fi
  echo
done
'

env_args=(-e "PATH=$PATH")
for var in TSBENCH_HOME TSBENCH_ACCEPT_OOKLA_LICENSE TSBENCH_WAIT_FOR_TAILSCALE \
           TSBENCH_FULL_EVERY TSBENCH_QUICK_EVERY; do
  if [ -n "${!var:-}" ]; then
    env_args+=(-e "$var=${!var}")
  fi
done
if [ -n "$watch_tester" ]; then
  env_args+=(-e "TSBENCH_WATCH_TESTER=$watch_tester")
fi

if [ "$is_watch" = 1 ]; then
  window="tsbench-watch"
  active_runner="$watch_runner"
else
  window="tsbench-$check"
  active_runner="$runner"
fi

session="${TSBENCH_TMUX_SESSION:-}"
if [ -z "$session" ]; then
  # The session someone is looking at: the most recently active attached client.
  session="$("${tmux_cmd[@]}" list-clients -F '#{client_activity} #{session_name}' 2>/dev/null \
             | sort -rn | head -n 1 | cut -d ' ' -f 2-)"
fi
session="${session:-tsbench}"

window_cmd=(bash -c "$active_runner" tsbench-tmux "$TSBENCH" "${args[@]}")
if "${tmux_cmd[@]}" has-session -t "=$session" 2>/dev/null; then
  if [ "$is_watch" = 1 ] && "${tmux_cmd[@]}" list-windows -t "=$session" -F '#{window_name}' 2>/dev/null | grep -Fxq "$window"; then
    pane_dead=$("${tmux_cmd[@]}" list-panes -t "=$session:=$window" -F '#{pane_dead}' 2>/dev/null | head -n 1)
    if [ "$pane_dead" = "1" ]; then
      out=$("${tmux_cmd[@]}" respawn-pane -k -t "=$session:=$window" -c "$HOME" \
            "${env_args[@]}" "${window_cmd[@]}" 2>&1)
      rc=$?
    else
      echo "tsbench $label is already running in tmux window $session:$window"
      exit 0
    fi
  else
    out=$("${tmux_cmd[@]}" new-window -t "=$session:" -n "$window" -c "$HOME" \
          "${env_args[@]}" "${window_cmd[@]}" 2>&1)
    rc=$?
  fi
else
  out=$("${tmux_cmd[@]}" new-session -d -s "$session" -n "$window" -c "$HOME" \
        "${env_args[@]}" "${window_cmd[@]}" 2>&1)
  rc=$?
fi
if [ "$rc" -ne 0 ]; then
  echo "tmux could not open a window: ${out:-exit code $rc}"
  exit 1
fi

if [ -n "$("${tmux_cmd[@]}" list-clients -t "=$session" 2>/dev/null)" ]; then
  echo "tsbench $label started in tmux window $session:$window"
else
  echo "tsbench $label started in tmux; attach with: tmux attach -t $session"
fi
