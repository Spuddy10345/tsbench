#!/bin/bash
#
# Run tsbench in a dedicated tmux pane every time you log in (macOS).
#
#   tsbench-tmux-at-login.sh install [CHECK] [SWITCH] [--now] [--accept-ookla-license]
#   tsbench-tmux-at-login.sh uninstall | status | print [CHECK] [SWITCH] [--accept-ookla-license]
#
# CHECK and SWITCH are those of integrations/raycast/tsbench-tmux.sh (default:
# watch, if-better). `watch` keeps a dedicated pane open in the "tsbench" tmux
# session (`tmux attach -t tsbench`) running a full check daily (24h) and quick
# checks every 3 hours in between, both applying changes per SWITCH. `install`
# writes a launchd user agent that starts that script at login after waiting
# for Tailscale to come up first.
#
# A user agent runs at login, not at power-on: on a Mac that logs in
# automatically the two are the same moment. `install` does not start a run now
# (it would reroute your traffic); pass --now to load it, and so run it, at once.
#
# Environment (recorded into the agent at install time when set):
#   TSBENCH_BIN, TSBENCH_HOME, TSBENCH_ACCEPT_OOKLA_LICENSE,
#   TSBENCH_TMUX_SESSION (default: tsbench),
#   TSBENCH_FULL_EVERY (default: 86400), TSBENCH_QUICK_EVERY (default: 10800)
#
# The agent records absolute paths: re-run `install` after moving this checkout
# or the tsbench installation.

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

LABEL="io.github.spuddy10345.tsbench.tmux-login"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
launcher="$(cd "$here/../raycast" && pwd)/tsbench-tmux.sh"
agents="${TSBENCH_LAUNCH_AGENTS:-$HOME/Library/LaunchAgents}"
plist="$agents/$LABEL.plist"
state="${TSBENCH_HOME:-$HOME/.local/state/tsbench}"
domain="gui/$(id -u)"
launchctl="${TSBENCH_LAUNCHCTL:-launchctl}"   # overridable for tests

usage() {
  sed -n '5,6p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
}

xml() {   # escape for a plist <string>
  local s="$1"
  s="${s//&/&amp;}"; s="${s//</&lt;}"; s="${s//>/&gt;}"
  printf '%s' "$s"
}

resolve_tsbench() {
  local t="${TSBENCH_BIN:-$(command -v tsbench || true)}"
  if [ -z "$t" ] && [ -x "$here/../../.venv/bin/tsbench" ]; then
    t="$(cd "$here/../../.venv/bin" && pwd)/tsbench"
  fi
  printf '%s' "$t"
}

render() {   # CHECK SWITCH TSBENCH ACCEPT_OOKLA
  local env_extra=""
  local session="${TSBENCH_TMUX_SESSION:-tsbench}"
  if [ -n "${TSBENCH_HOME:-}" ]; then
    env_extra+="		<key>TSBENCH_HOME</key>
		<string>$(xml "$TSBENCH_HOME")</string>
"
  fi
  if [ "$4" = 1 ]; then
    env_extra+="		<key>TSBENCH_ACCEPT_OOKLA_LICENSE</key>
		<string>1</string>
"
  fi
  for var in TSBENCH_FULL_EVERY TSBENCH_QUICK_EVERY; do
    if [ -n "${!var:-}" ]; then
      env_extra+="		<key>$var</key>
		<string>$(xml "${!var}")</string>
"
    fi
  done
  cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>$LABEL</string>
	<key>ProgramArguments</key>
	<array>
		<string>/bin/bash</string>
		<string>$(xml "$launcher")</string>
		<string>$(xml "$1")</string>
		<string>$(xml "$2")</string>
	</array>
	<key>RunAtLoad</key>
	<true/>
	<key>LimitLoadToSessionType</key>
	<string>Aqua</string>
	<key>ProcessType</key>
	<string>Background</string>
	<!-- tmux keeps running after this job exits. -->
	<key>AbandonProcessGroup</key>
	<true/>
	<key>EnvironmentVariables</key>
	<dict>
		<key>PATH</key>
		<string>$(xml "$PATH")</string>
		<key>LANG</key>
		<string>$(xml "${LANG:-en_US.UTF-8}")</string>
		<key>TSBENCH_BIN</key>
		<string>$(xml "$3")</string>
		<key>TSBENCH_TMUX_SESSION</key>
		<string>$(xml "$session")</string>
		<key>TSBENCH_WAIT_FOR_TAILSCALE</key>
		<string>180</string>
${env_extra}	</dict>
	<key>StandardOutPath</key>
	<string>$(xml "$state/tmux-login.log")</string>
	<key>StandardErrorPath</key>
	<string>$(xml "$state/tmux-login.log")</string>
</dict>
</plist>
EOF
}

validate() {   # CHECK SWITCH
  case "$1" in
    watch|watch-librespeed|quick|full|full-librespeed|refresh|screen|dry-run|status) ;;
    *) echo "unknown check '$1' (watch, watch-librespeed, quick, full, full-librespeed, refresh, screen, dry-run, status)" >&2
       exit 2 ;;
  esac
  case "$2" in
    if-better|winner|never) ;;
    *) echo "unknown switch policy '$2' (if-better, winner, never)" >&2; exit 2 ;;
  esac
  for var in TSBENCH_FULL_EVERY TSBENCH_QUICK_EVERY; do
    val="${!var:-}"
    if [ -n "$val" ]; then
      case "$val" in
        *[!0-9]*|0) echo "$var must be a positive integer (seconds), got '$val'" >&2; exit 2 ;;
      esac
    fi
  done
}

action="${1:-}"
[ $# -gt 0 ] && shift
now=0
accept_ookla=0
if [ -n "${TSBENCH_ACCEPT_OOKLA_LICENSE:-}" ] && [ "${TSBENCH_ACCEPT_OOKLA_LICENSE}" != "0" ]; then
  accept_ookla=1
fi
pos=()
for a in "$@"; do
  case "$a" in
    --now) now=1 ;;
    --accept-ookla-license) accept_ookla=1 ;;
    -h|--help) usage ;;
    *) pos+=("$a") ;;
  esac
done
check="${pos[0]:-watch}"
switch="${pos[1]:-if-better}"

case "$action" in
  install|print)
    validate "$check" "$switch"
    tsbench="$(resolve_tsbench)"
    if [ -z "$tsbench" ]; then
      echo "tsbench not found. Install it, or set TSBENCH_BIN to its full path." >&2
      exit 1
    fi
    if [ "$action" = print ]; then
      render "$check" "$switch" "$tsbench" "$accept_ookla"
      exit 0
    fi
    if ! command -v tmux >/dev/null; then
      echo "tmux not found. Install it first (brew install tmux)." >&2
      exit 1
    fi
    mkdir -p "$agents"
    mkdir -p "$state" && chmod 700 "$state"
    render "$check" "$switch" "$tsbench" "$accept_ookla" >"$plist.tmp" || exit 1
    if ! plutil -lint -s "$plist.tmp"; then
      command rm -f "$plist.tmp"
      echo "the generated agent did not pass plutil -lint; nothing installed" >&2
      exit 1
    fi
    chmod 644 "$plist.tmp"                      # launchd rejects group/world-writable agents
    command mv -f "$plist.tmp" "$plist"
    "$launchctl" bootout "$domain/$LABEL" >/dev/null 2>&1   # replace an older copy
    session="${TSBENCH_TMUX_SESSION:-tsbench}"
    echo "installed $plist"
    echo "at each login: tsbench $check (switch: $switch) in tmux session '$session'"
    if [ "$accept_ookla" = 0 ]; then
      case "$check" in
        watch|full)
          echo "note: full runs use Ookla and need --accept-ookla-license (or TSBENCH_ACCEPT_OOKLA_LICENSE=1),"
          echo "      or install with 'watch-librespeed' / 'full-librespeed' instead." ;;
      esac
    fi
    if [ "$now" = 1 ]; then
      if "$launchctl" bootstrap "$domain" "$plist"; then
        echo "loaded now; the first run has started (tmux attach -t $session)"
      else
        echo "written, but launchctl could not load it; it will load at next login" >&2
        exit 1
      fi
    else
      echo "it takes effect at your next login (pass --now to load and run it now)"
    fi
    ;;
  uninstall)
    "$launchctl" bootout "$domain/$LABEL" >/dev/null 2>&1
    if [ -f "$plist" ]; then
      command rm -f "$plist"
      echo "removed $plist"
    else
      echo "not installed"
    fi
    ;;
  status)
    if [ ! -f "$plist" ]; then
      echo "not installed"
      exit 0
    fi
    echo "installed: $plist"
    /usr/libexec/PlistBuddy -c 'Print :ProgramArguments' "$plist" 2>/dev/null \
      | sed -n '4,5p' | tr -d ' ' | paste -sd ' ' - | sed 's/^/runs:      /'
    if "$launchctl" print "$domain/$LABEL" >/dev/null 2>&1; then
      echo "loaded:    yes"
    else
      echo "loaded:    not yet (loads at next login)"
    fi
    ;;
  *) usage ;;
esac
