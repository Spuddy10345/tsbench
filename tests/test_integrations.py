"""The launcher scripts under integrations/ run against a stand-in `tsbench`."""

import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RAYCAST = ROOT / "integrations" / "raycast"
LINUX = ROOT / "integrations" / "linux"
MACOS = ROOT / "integrations" / "macos"
TMUX_SCRIPT = RAYCAST / "tsbench-tmux.sh"
LOGIN_SCRIPT = MACOS / "tsbench-tmux-at-login.sh"
CHECKS = ["watch", "watch-librespeed", "quick", "full", "full-librespeed",
          "refresh", "screen", "dry-run", "status"]

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash scripts")


def fake_tsbench(tmp_path, body):
    exe = tmp_path / "tsbench"
    exe.write_text("#!/bin/bash\n" + body)
    exe.chmod(0o755)
    return exe


def run_script(name, tmp_path, fake_body):
    env = dict(os.environ, TSBENCH_BIN=str(fake_tsbench(tmp_path, fake_body)),
               TSBENCH_HOME=str(tmp_path / "state"))
    return subprocess.run(["bash", str(RAYCAST / name)], capture_output=True, text=True,
                          env=env, timeout=30)


def test_every_script_declares_valid_raycast_metadata_and_is_executable():
    scripts = sorted(RAYCAST.glob("*.sh"))
    assert len(scripts) == 4
    for s in scripts:
        text = s.read_text()
        assert text.startswith("#!/bin/bash")
        assert re.search(r"^# @raycast\.schemaVersion 1$", text, re.M)
        assert re.search(r"^# @raycast\.title .+", text, re.M)
        assert re.search(r"^# @raycast\.mode (silent|compact)$", text, re.M)
        assert s.stat().st_mode & stat.S_IXUSR, f"{s.name} is not executable"


def test_scripts_set_their_own_path_because_raycast_has_a_minimal_one():
    for s in RAYCAST.glob("*.sh"):
        assert 'export PATH="' in s.read_text()


def test_apply_best_shows_only_the_last_line_and_keeps_the_exit_code(tmp_path):
    r = run_script("tsbench-apply-best.sh", tmp_path,
                   'echo chatter; echo "switched a -> b: best remembered node"; exit 0\n')
    assert r.returncode == 0 and r.stdout.strip() == "switched a -> b: best remembered node"
    r = run_script("tsbench-apply-best.sh", tmp_path, 'echo "No history yet"; exit 4\n')
    assert r.returncode == 4 and r.stdout.strip() == "No history yet"


def test_apply_best_is_a_plain_apply_not_a_hysteresis_one(tmp_path):
    r = run_script("tsbench-apply-best.sh", tmp_path, 'echo "$*"\n')
    assert r.stdout.split() == ["apply", "--no-colour"]


def test_show_best_is_one_instant_status_line(tmp_path):
    r = run_script("tsbench-show-best.sh", tmp_path, 'echo "args: $*"\n')
    assert r.stdout.strip() == "args: status --oneline --no-colour"


def test_quick_retest_returns_at_once_and_runs_detached(tmp_path):
    r = run_script("tsbench-quick-retest.sh", tmp_path, 'sleep 3\n')
    assert r.returncode == 0 and "started" in r.stdout


def test_quick_retest_reports_a_run_that_dies_immediately(tmp_path):
    r = run_script("tsbench-quick-retest.sh", tmp_path,
                   'echo "an automatic run (pid 7) is already changing the exit node" >&2; '
                   'exit 11\n')
    assert r.returncode == 11 and "already changing the exit node" in r.stdout
    assert "started" not in r.stdout


def test_quick_retest_state_directory_is_private(tmp_path):
    run_script("tsbench-quick-retest.sh", tmp_path, 'exit 0\n')
    assert ((tmp_path / "state").stat().st_mode & 0o077) == 0


def test_quick_retest_uses_the_documented_flags(tmp_path):
    run_script("tsbench-quick-retest.sh", tmp_path, 'echo "$*"; exit 0\n')
    log = (tmp_path / "state" / "raycast.log").read_text()
    assert "--quick --apply --quiet --no-colour" in log


def test_systemd_units_are_complete_and_tolerate_the_skip_exit_codes():
    service = (LINUX / "tsbench-auto.service").read_text()
    assert "ExecStart=" in service and "Type=oneshot" in service
    assert "SuccessExitStatus=10 11" in service
    assert "ACCEPT_OOKLA" in service and "# Environment=TSBENCH_ACCEPT_OOKLA" in service
    timer = (LINUX / "tsbench-auto.timer").read_text()
    assert "OnCalendar=hourly" in timer and "Persistent=true" in timer
    assert "WantedBy=timers.target" in timer


def test_crontab_example_uses_full_paths():
    lines = [ln for ln in (LINUX / "crontab.example").read_text().splitlines()
             if ln and not ln.startswith("#")]
    job = [ln for ln in lines if "tsbench" in ln]
    assert job and "$HOME/.local/bin/tsbench" in job[0] and " auto" in job[0]


# --- tsbench-tmux.sh -----------------------------------------------------------

def raycast_arguments(path):
    """The JSON of each `# @raycast.argumentN` line, in order."""
    return [json.loads(m.group(1)) for m in
            re.finditer(r"^# @raycast\.argument\d (.+)$", path.read_text(), re.M)]


def test_tmux_dropdowns_offer_exactly_the_checks_and_policies_the_script_accepts():
    check, switch, extra = raycast_arguments(TMUX_SCRIPT)
    assert check["type"] == "dropdown" and not check.get("optional")
    assert [d["value"] for d in check["data"]] == CHECKS
    assert switch["type"] == "dropdown" and switch["optional"] is True
    assert [d["value"] for d in switch["data"]] == ["if-better", "winner", "never"]
    assert extra["type"] == "text" and extra["optional"] is True


def fake_tmux(tmp_path, attached_session=""):
    """A tmux that logs each call on one line; it has only `attached_session`, if any."""
    log = tmp_path / "tmux.log"
    exe = tmp_path / "tmux"
    exe.write_text("#!/bin/bash\n"
                   'call="$*"\n'
                   f'printf "%s\\n" "${{call//$\'\\n\'/ }}" >>"{log}"\n'
                   'case "$1" in\n'
                   f'  list-clients) [ -n "{attached_session}" ] && '
                   f'echo "100 {attached_session}" ;;\n'
                   f'  has-session) [ -n "{attached_session}" ] || exit 1 ;;\n'
                   'esac\n'
                   'exit 0\n')
    exe.chmod(0o755)
    return exe, log


def run_tmux_script(tmp_path, *args, attached_session="", extra_env=None):
    tmux, log = fake_tmux(tmp_path, attached_session)
    env = dict(os.environ, TSBENCH_BIN="/opt/fake/tsbench", TSBENCH_TMUX_BIN=str(tmux))
    for k in ("TSBENCH_TMUX_SESSION", "TMUX", "TSBENCH_FULL_EVERY", "TSBENCH_QUICK_EVERY"):
        env.pop(k, None)
    env.update(extra_env or {})
    r = subprocess.run(["bash", str(TMUX_SCRIPT), *args], capture_output=True, text=True,
                       env=env, timeout=30)
    calls = log.read_text().splitlines() if log.exists() else []
    return r, calls


def tsbench_argv(call):
    """The tsbench argv at the end of a logged new-window/new-session call."""
    words = call.split()
    return words[words.index("/opt/fake/tsbench") + 1:]


@pytest.mark.parametrize("check,switch,expected", [
    ("watch", "", ["--apply"]),
    ("watch", "winner", ["--apply-best"]),
    ("watch-librespeed", "if-better", ["--apply"]),
    ("quick", "", ["--quick", "--apply"]),
    ("full", "winner", ["--apply-best"]),
    ("full-librespeed", "never", ["--tester", "librespeed"]),
    ("refresh", "if-better", ["--quick", "--remembered", "3", "--apply"]),
    ("screen", "never", ["--screen-only"]),
    ("dry-run", "winner", ["--dry-run"]),
    ("status", "if-better", ["status"]),
])
def test_tmux_maps_each_check_and_policy_to_tsbench_flags(tmp_path, check, switch, expected):
    r, calls = run_tmux_script(tmp_path, check, switch)
    assert r.returncode == 0, r.stdout + r.stderr
    launch = [c for c in calls if c.startswith("new-")]
    assert len(launch) == 1 and tsbench_argv(launch[0]) == expected
    if check == "watch-librespeed":
        assert "-e TSBENCH_WATCH_TESTER=librespeed" in launch[0]


def test_tmux_defaults_to_watch_mode_applying_changes_in_dedicated_pane(tmp_path):
    r, calls = run_tmux_script(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    launch = [c for c in calls if c.startswith("new-")][0]
    assert launch.startswith("new-session -d -s tsbench -n tsbench-watch ")
    assert tsbench_argv(launch) == ["--apply"]


def test_tmux_forwards_watch_intervals_and_rejects_invalid_ones(tmp_path):
    r, calls = run_tmux_script(tmp_path, "watch", extra_env={
        "TSBENCH_FULL_EVERY": "43200", "TSBENCH_QUICK_EVERY": "7200"})
    assert r.returncode == 0, r.stdout + r.stderr
    launch = [c for c in calls if c.startswith("new-")][0]
    assert "-e TSBENCH_FULL_EVERY=43200" in launch
    assert "-e TSBENCH_QUICK_EVERY=7200" in launch

    for i, bad in enumerate(("0", "-5", "abc")):
        sub = tmp_path / f"bad-{i}"
        sub.mkdir()
        r, calls = run_tmux_script(sub, "watch", extra_env={"TSBENCH_QUICK_EVERY": bad})
        assert r.returncode == 2 and "positive integer" in r.stdout
        assert not [c for c in calls if c.startswith("new-")]


def test_tmux_appends_extra_flags(tmp_path):
    _, calls = run_tmux_script(tmp_path, "quick", "never", "--cities London  --reps 2")
    launch = [c for c in calls if c.startswith("new-")][0]
    assert tsbench_argv(launch) == ["--quick", "--cities", "London", "--reps", "2"]


def test_tmux_with_nobody_attached_makes_a_detached_tsbench_session(tmp_path):
    r, calls = run_tmux_script(tmp_path, "quick")
    launch = [c for c in calls if c.startswith("new-")][0]
    assert launch.startswith("new-session -d -s tsbench -n tsbench-quick ")
    assert "tmux attach -t tsbench" in r.stdout


def test_tmux_opens_the_window_in_the_session_being_watched(tmp_path):
    r, calls = run_tmux_script(tmp_path, "full", attached_session="work")
    launch = [c for c in calls if c.startswith("new-")][0]
    assert launch.startswith("new-window -t =work: -n tsbench-full ")
    assert r.stdout.strip() == "tsbench full check started in tmux window work:tsbench-full"


def test_tmux_honours_a_fixed_session_and_passes_settings_into_the_window(tmp_path):
    _, calls = run_tmux_script(tmp_path, "quick", attached_session="work", extra_env={
        "TSBENCH_TMUX_SESSION": "bench", "TSBENCH_HOME": "/x/state",
        "TSBENCH_ACCEPT_OOKLA_LICENSE": "1"})
    launch = [c for c in calls if c.startswith("new-")][0]
    assert launch.startswith("new-window -t =bench: ")
    assert "-e TSBENCH_HOME=/x/state" in launch
    assert "-e TSBENCH_ACCEPT_OOKLA_LICENSE=1" in launch
    assert "-e PATH=" in launch


@pytest.mark.parametrize("args,needle", [
    (["sometimes"], "unknown check"),
    (["quick", "maybe"], "unknown switch policy"),
])
def test_tmux_rejects_unknown_choices_without_touching_tmux(tmp_path, args, needle):
    r, calls = run_tmux_script(tmp_path, *args)
    assert r.returncode == 2 and needle in r.stdout
    assert not [c for c in calls if c.startswith("new-")]


def test_tmux_reports_a_failure_to_open_the_window(tmp_path):
    tmux = tmp_path / "tmux"
    tmux.write_text('#!/bin/bash\n[ "$1" = new-session ] && { echo "no server"; exit 1; }\n'
                    'exit 1\n')
    tmux.chmod(0o755)
    env = dict(os.environ, TSBENCH_BIN="/opt/fake/tsbench", TSBENCH_TMUX_BIN=str(tmux))
    env.pop("TSBENCH_TMUX_SESSION", None)
    r = subprocess.run(["bash", str(TMUX_SCRIPT), "quick"], capture_output=True, text=True,
                       env=env, timeout=30)
    assert r.returncode == 1 and "tmux could not open a window: no server" in r.stdout


@pytest.fixture
def private_tmux():
    """A real tmux server on its own socket, so the user's sessions are untouched."""
    if not shutil.which("tmux"):
        pytest.skip("tmux is not installed")
    sock = f"tsbench-test-{uuid.uuid4().hex[:8]}"
    yield sock
    subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True)


def pane_text(sock, target, want, timeout=10.0):
    deadline = time.monotonic() + timeout
    text = ""
    while time.monotonic() < deadline:
        text = subprocess.run(["tmux", "-L", sock, "capture-pane", "-p", "-t", target],
                              capture_output=True, text=True).stdout
        if want in text:
            return text
        time.sleep(0.2)
    return text


def test_tmux_runs_tsbench_in_a_real_window_and_keeps_it_open(tmp_path, private_tmux):
    exe = fake_tsbench(tmp_path, 'echo "ran with: $*"; exit 3\n')
    env = dict(os.environ, TSBENCH_BIN=str(exe), TSBENCH_TMUX_SOCKET=private_tmux)
    env.pop("TSBENCH_TMUX_SESSION", None)
    env.pop("TMUX", None)
    r = subprocess.run(["bash", str(TMUX_SCRIPT), "quick", "never", "--cities 'St Albans'"],
                       capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    text = pane_text(private_tmux, "tsbench:tsbench-quick", "Press Enter")
    assert "ran with: --quick --cities 'St Albans'" in text
    assert "exited with code 3" in text


def test_tmux_waits_for_tailscale_before_running(tmp_path, private_tmux):
    # --dry-run (the readiness check) fails twice, then succeeds.
    counter = tmp_path / "tries"
    exe = fake_tsbench(tmp_path,
                       f'if [ "$1" = --dry-run ]; then n=$(cat "{counter}" 2>/dev/null || echo 0)\n'
                       f'  echo $((n+1)) >"{counter}"; [ "$n" -ge 2 ]; exit $?; fi\n'
                       'echo "benchmark ran"\n')
    env = dict(os.environ, TSBENCH_BIN=str(exe), TSBENCH_TMUX_SOCKET=private_tmux,
               TSBENCH_WAIT_FOR_TAILSCALE="60")
    env.pop("TSBENCH_TMUX_SESSION", None)
    env.pop("TMUX", None)
    subprocess.run(["bash", str(TMUX_SCRIPT), "refresh"], env=env, timeout=30,
                   capture_output=True)
    text = pane_text(private_tmux, "tsbench:tsbench-refresh", "benchmark ran", timeout=20)
    assert "Waiting up to 60s for Tailscale" in text and "benchmark ran" in text
    assert counter.read_text().strip() == "3"


def wait_for_lines(path, count, timeout=15.0):
    deadline = time.monotonic() + timeout
    lines = []
    while time.monotonic() < deadline:
        if path.exists():
            lines = path.read_text().splitlines()
            if len(lines) >= count:
                return lines
        time.sleep(0.2)
    return lines


def test_tmux_watch_runs_full_then_quick_checks_and_repeats_daily(tmp_path, private_tmux):
    runs = tmp_path / "runs.log"
    exe = fake_tsbench(tmp_path,
                       'if [ "$1" = status ]; then exit 4; fi\n'
                       f'printf "%s\\n" "$*" >>"{runs}"\n'
                       'echo "ran: $*"\n')
    env = dict(os.environ, TSBENCH_BIN=str(exe), TSBENCH_TMUX_SOCKET=private_tmux,
               TSBENCH_FULL_EVERY="3", TSBENCH_QUICK_EVERY="1")
    env.pop("TSBENCH_TMUX_SESSION", None)
    env.pop("TMUX", None)
    r = subprocess.run(["bash", str(TMUX_SCRIPT)], capture_output=True, text=True,
                       env=env, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = wait_for_lines(runs, 4, timeout=15.0)
    assert len(lines) >= 4, f"expected >= 4 runs, got {lines}"
    assert lines[0] == "--apply"
    assert "--quick --apply" in lines[1:3]
    assert lines.count("--apply") >= 2
    text = pane_text(private_tmux, "tsbench:tsbench-watch", "tsbench watch:")
    assert "Enter to run now" in text


def test_tmux_watch_respects_recent_full_run_from_history(tmp_path, private_tmux):
    runs = tmp_path / "runs.log"
    recent = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 30))
    status_json = json.dumps({"last_full_run": recent})
    exe = fake_tsbench(
        tmp_path,
        f'if [ "$1" = status ]; then printf \'%s\\n\' \'{status_json}\'; exit 0; fi\n'
        f'printf "%s\\n" "$*" >>"{runs}"\n',
    )
    env = dict(os.environ, TSBENCH_BIN=str(exe), TSBENCH_TMUX_SOCKET=private_tmux,
               TSBENCH_FULL_EVERY="3600", TSBENCH_QUICK_EVERY="60")
    env.pop("TSBENCH_TMUX_SESSION", None)
    env.pop("TMUX", None)
    r = subprocess.run(["bash", str(TMUX_SCRIPT), "watch"], capture_output=True, text=True,
                       env=env, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = wait_for_lines(runs, 1, timeout=10.0)
    assert lines == ["--quick --apply"]


def test_tmux_watch_librespeed_uses_librespeed_only_for_full_runs(tmp_path, private_tmux):
    runs = tmp_path / "runs.log"
    exe = fake_tsbench(tmp_path,
                       'if [ "$1" = status ]; then exit 4; fi\n'
                       f'printf "%s\\n" "$*" >>"{runs}"\n')
    env = dict(os.environ, TSBENCH_BIN=str(exe), TSBENCH_TMUX_SOCKET=private_tmux,
               TSBENCH_FULL_EVERY="60", TSBENCH_QUICK_EVERY="1")
    env.pop("TSBENCH_TMUX_SESSION", None)
    env.pop("TMUX", None)
    r = subprocess.run(["bash", str(TMUX_SCRIPT), "watch-librespeed", "winner"],
                       capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = wait_for_lines(runs, 2, timeout=10.0)
    assert lines[:2] == ["--tester librespeed --apply-best", "--quick --apply-best"]


def test_tmux_watch_reuses_single_dedicated_pane(tmp_path, private_tmux):
    exe = fake_tsbench(tmp_path, 'if [ "$1" = status ]; then exit 4; fi\nsleep 30\n')
    env = dict(os.environ, TSBENCH_BIN=str(exe), TSBENCH_TMUX_SOCKET=private_tmux,
               TSBENCH_FULL_EVERY="3600", TSBENCH_QUICK_EVERY="60")
    env.pop("TSBENCH_TMUX_SESSION", None)
    env.pop("TMUX", None)
    r1 = subprocess.run(["bash", str(TMUX_SCRIPT), "watch"], capture_output=True, text=True,
                        env=env, timeout=30)
    assert r1.returncode == 0, r1.stdout + r1.stderr
    r2 = subprocess.run(["bash", str(TMUX_SCRIPT), "watch"], capture_output=True, text=True,
                        env=env, timeout=30)
    assert r2.returncode == 0
    assert "already running in tmux window tsbench:tsbench-watch" in r2.stdout
    windows = subprocess.run(["tmux", "-L", private_tmux, "list-windows", "-t", "=tsbench",
                              "-F", "#{window_name}"],
                             capture_output=True, text=True).stdout.splitlines()
    assert windows == ["tsbench-watch"]


# --- tsbench-tmux-at-login.sh --------------------------------------------------

def login(tmp_path, *args, extra_env=None):
    fake_launchctl = tmp_path / "launchctl"
    fake_launchctl.write_text(f'#!/bin/bash\nprintf "%s\\n" "$*" >>"{tmp_path}/launchctl.log"\n')
    fake_launchctl.chmod(0o755)
    env = dict(os.environ, TSBENCH_BIN="/opt/fake/tsbench",
               TSBENCH_LAUNCH_AGENTS=str(tmp_path / "LaunchAgents"),
               TSBENCH_HOME=str(tmp_path / "state"), TSBENCH_LAUNCHCTL=str(fake_launchctl))
    for k in ("TSBENCH_ACCEPT_OOKLA_LICENSE", "TSBENCH_TMUX_SESSION",
              "TSBENCH_FULL_EVERY", "TSBENCH_QUICK_EVERY"):
        env.pop(k, None)
    env.update(extra_env or {})
    return subprocess.run(["bash", str(LOGIN_SCRIPT), *args], capture_output=True, text=True,
                          env=env, timeout=30)


def test_login_agent_runs_the_tmux_launcher_at_login_and_survives_it(tmp_path):
    r = login(tmp_path, "print", "full-librespeed", "winner")
    assert r.returncode == 0, r.stderr
    agent = plistlib.loads(r.stdout.encode())
    assert agent["ProgramArguments"] == ["/bin/bash", str(TMUX_SCRIPT),
                                         "full-librespeed", "winner"]
    assert agent["RunAtLoad"] is True and agent["AbandonProcessGroup"] is True
    assert agent["LimitLoadToSessionType"] == "Aqua"
    env = agent["EnvironmentVariables"]
    assert env["TSBENCH_BIN"] == "/opt/fake/tsbench"
    assert env["TSBENCH_TMUX_SESSION"] == "tsbench"
    assert int(env["TSBENCH_WAIT_FOR_TAILSCALE"]) > 0
    assert "/opt/homebrew/bin" in env["PATH"]
    assert "TSBENCH_ACCEPT_OOKLA_LICENSE" not in env


def test_login_agent_defaults_to_watch_mode_applying_changes_if_better(tmp_path):
    agent = plistlib.loads(login(tmp_path, "print").stdout.encode())
    assert agent["ProgramArguments"][-2:] == ["watch", "if-better"]
    assert agent["EnvironmentVariables"]["TSBENCH_TMUX_SESSION"] == "tsbench"


def test_login_agent_forwards_ookla_acceptance_and_intervals_when_explicit(tmp_path):
    r = login(tmp_path, "print", "watch", "if-better", "--accept-ookla-license",
              extra_env={"TSBENCH_FULL_EVERY": "86400", "TSBENCH_QUICK_EVERY": "10800"})
    assert r.returncode == 0, r.stderr
    env = plistlib.loads(r.stdout.encode())["EnvironmentVariables"]
    assert env["TSBENCH_ACCEPT_OOKLA_LICENSE"] == "1"
    assert env["TSBENCH_FULL_EVERY"] == "86400"
    assert env["TSBENCH_QUICK_EVERY"] == "10800"


def test_login_agent_rejects_unknown_choices(tmp_path):
    assert login(tmp_path, "print", "sometimes").returncode == 2
    assert login(tmp_path, "install", "quick", "maybe").returncode == 2
    assert login(tmp_path, "print", "watch", extra_env={"TSBENCH_QUICK_EVERY": "0"}).returncode == 2
    assert not (tmp_path / "LaunchAgents").exists()


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("tmux"),
                    reason="installs with plutil and needs tmux")
def test_login_install_writes_but_does_not_run_unless_asked(tmp_path):
    r = login(tmp_path, "install")
    assert r.returncode == 0, r.stderr
    plist = tmp_path / "LaunchAgents" / "io.github.spuddy10345.tsbench.tmux-login.plist"
    assert plistlib.loads(plist.read_bytes())["RunAtLoad"] is True
    assert (plist.stat().st_mode & 0o022) == 0
    calls = (tmp_path / "launchctl.log").read_text()
    assert "bootout" in calls and "bootstrap" not in calls      # no run at install time

    r = login(tmp_path, "install", "--now")
    assert r.returncode == 0 and "bootstrap" in (tmp_path / "launchctl.log").read_text()

    r = login(tmp_path, "uninstall")
    assert r.returncode == 0 and not plist.exists()
