#!/usr/bin/env python3
"""Terminal routing and click-to-focus for Codex CLI and Claude Code notifications.

hook.py imports this module to build a notification. A click on a delivered
notification runs a stable copy of it as `notify.py --focus <target>`.
Standard library only; Python 3.9+; macOS.
"""

import base64
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
IN_PLUGIN = any((HERE.parent / manifest / "plugin.json").is_file()
                for manifest in (".claude-plugin", ".codex-plugin"))


def configure_host(host):
    """Both plugin hosts use the same click code with independent app identities and state."""
    global AGENT, DEFAULT_APP, STATE_DIR, ROUTE_LOG, NOTIFIER
    if host == "codex":
        AGENT = "Codex"
        DEFAULT_APP = Path.home() / "Applications/Agent Notifier for Codex.app"
        plugin_state = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "notification-support/agent-notifier"
    else:
        AGENT = "Claude Code"
        DEFAULT_APP = Path.home() / "Applications/Claude Notifications.app"
        plugin_state = Path(os.environ.get("AGENT_NOTIFIER_HOME") or Path.home() / "Library/Application Support/agent-notifier")
    STATE_DIR = plugin_state.expanduser() if IN_PLUGIN else HERE
    ROUTE_LOG = STATE_DIR / "routing.jsonl"
    try:
        settings = json.loads((STATE_DIR / "settings.json").read_text())
    except (OSError, ValueError):
        settings = {}
    NOTIFIER = Path(settings.get("notifier") or DEFAULT_APP / "Contents/MacOS/terminal-notifier")


configure_host("claude")

ITERM_SESSIONS = '''tell application "iTerm2"
    set sessionRows to ""
    repeat with aWindow in windows
        repeat with aTab in tabs of aWindow
            repeat with aSession in sessions of aTab
                set sessionRows to sessionRows & (unique ID of aSession) & "|" & (tty of aSession) & linefeed
            end repeat
        end repeat
    end repeat
    return sessionRows
end tell'''

ITERM_SELECT = '''on run argv
    set wantedID to item 1 of argv
    tell application "iTerm2"
        repeat with aWindow in windows
            repeat with aTab in tabs of aWindow
                repeat with aSession in sessions of aTab
                    if (unique ID of aSession) is wantedID then
                        set wantedWindowID to id of aWindow
                        select aSession
                        select aTab
                        if miniaturized of window id wantedWindowID then
                            set miniaturized of window id wantedWindowID to false
                        end if
                        select window id wantedWindowID
                        return wantedWindowID as text
                    end if
                end repeat
            end repeat
        end repeat
    end tell
    error "The original iTerm session has closed."
end run'''

ITERM_CURRENT = '''tell application "iTerm2"
    return (id of current window as text) & "|" & (unique ID of current session of current window)
end tell'''

WINDOW_STATE = '''ObjC.import('AppKit');
ObjC.import('CoreGraphics');
const windows = ObjC.deepUnwrap(ObjC.castRefToObject(
    $.CGWindowListCopyWindowInfo($.kCGWindowListOptionOnScreenOnly, $.kCGNullWindowID)));
const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier('com.googlecode.iterm2');
const pid = apps.count ? apps.objectAtIndex(0).processIdentifier : -1;
JSON.stringify({frontmost_bundle: ObjC.unwrap($.NSWorkspace.sharedWorkspace.frontmostApplication.bundleIdentifier),
    iterm_windows: windows.filter(w => w.kCGWindowOwnerPID === pid && w.kCGWindowLayer === 0)
        .map(w => w.kCGWindowNumber)});'''


def run(args, *, input=None, timeout=3, env=None):
    return subprocess.run(args, input=input, text=True, capture_output=True,
                          timeout=timeout, check=True, env=env).stdout.strip()


def compact(value, limit):
    text = " ".join(str(value or "").split())
    text = "".join(c for c in text if c.isprintable())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def find_binary(name):
    # Skip relative PATH entries: they resolve inside the project directory,
    # which would let a repository supply the binary.
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(p))
    found = shutil.which(name, path=path) if path else None
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", "/usr/bin"):
        candidate = Path(prefix) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def tmux(target, *args):
    # A click has no shell PATH, so prefer the binary found when the hook ran.
    binary = target.get("tmux_bin") or find_binary("tmux")
    if not binary or not os.path.isabs(binary):
        raise ValueError("tmux was not found.")
    return run([binary, "-S", target["socket"], *args])


def pane_info(target):
    fields = tmux(target, "display-message", "-p", "-t", target["pane"],
                  "#{pid}|#{pane_id}|#{pane_pid}|#{session_id}|#{window_id}").split("|")
    if len(fields) != 5 or fields[1] != target["pane"]:
        raise ValueError("The original tmux pane has closed.")
    return dict(zip(("server_pid", "pane", "pane_pid", "session", "window"), fields))


def clients(target):
    rows = tmux(target, "list-clients", "-F",
                "#{client_tty}|#{session_id}|#{client_activity}")
    result = []
    for row in rows.splitlines():
        fields = row.split("|")
        if len(fields) == 3 and fields[0].startswith("/dev/"):
            result.append(dict(zip(("tty", "session", "activity"), fields)))
    return sorted(result, key=lambda c: int(c["activity"] or 0), reverse=True)


def capture_target(environ=None, tmux_bin=None):
    environ = os.environ if environ is None else environ
    target = {"iterm_id": environ.get("ITERM_SESSION_ID", "").rsplit(":", 1)[-1]}
    tmux_env = environ.get("TMUX", "").rsplit(",", 2)
    pane = environ.get("TMUX_PANE", "")
    if len(tmux_env) != 3 or not re.fullmatch(r"%\d+", pane):
        return target
    target.update(socket=tmux_env[0], pane=pane, tmux_bin=tmux_bin or find_binary("tmux") or "")
    target.update(pane_info(target))
    attached = [c for c in clients(target) if c["session"] == target["session"]]
    # A unique attached client is more reliable than ITERM_SESSION_ID, which
    # tmux can retain from an old terminal after detaching and reattaching.
    target["client_tty"] = attached[0]["tty"] if len(attached) == 1 else ""
    return target


def route_log(action, target=None, **fields):
    """Small local diagnostic log: identifiers only, never answer/prompt text."""
    try:
        ROUTE_LOG.parent.mkdir(parents=True, exist_ok=True)
        if ROUTE_LOG.exists() and ROUTE_LOG.stat().st_size > 256 * 1024:
            ROUTE_LOG.replace(ROUTE_LOG.with_suffix(".previous.jsonl"))
        record = {"time": datetime.now(timezone.utc).isoformat(), "action": action,
                  "target": target or {}, **fields}
        fd = os.open(ROUTE_LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as stream:
            stream.write(json.dumps(record, separators=(",", ":")) + "\n")
    except OSError:
        pass


def parse_process_args(raw):
    """Decode macOS KERN_PROCARGS2 without shell splitting or logging its contents."""
    argc = int.from_bytes(raw[:4], sys.byteorder, signed=True)
    if not 0 < argc < 65536:
        raise ValueError("Invalid process argument count.")
    offset = raw.index(b"\0", 4) + 1  # executable path, followed by padding
    while offset < len(raw) and raw[offset] == 0:
        offset += 1
    parts = raw[offset:].split(b"\0")
    argv = [os.fsdecode(part) for part in parts[:argc]]
    wanted = {b"TMUX", b"TMUX_PANE", b"ITERM_SESSION_ID"}
    environ = {}
    for part in parts[argc:]:
        key, separator, value = part.partition(b"=")
        if separator and key in wanted:
            environ[os.fsdecode(key)] = os.fsdecode(value)
    return argv, environ


def process_args(pid):
    libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    mib = (ctypes.c_int * 3)(1, 49, int(pid))  # CTL_KERN, KERN_PROCARGS2, PID
    buffer = ctypes.create_string_buffer(1024 * 1024)
    size = ctypes.c_size_t(len(buffer))
    if libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0) != 0:
        raise OSError(ctypes.get_errno(), "Cannot read terminal process arguments.")
    return parse_process_args(buffer.raw[:size.value])


def process_identity(pid):
    # Hooks inherit the terminal locale; notification clicks inherit the GUI
    # locale. Keep lstart's format and field count identical in both contexts.
    row = run(["/bin/ps", "-p", str(pid), "-o", "pid=,ppid=,tty=,lstart=,comm="],
              env={**os.environ, "LC_ALL": "C"})
    fields = row.split(None, 8)
    if len(fields) != 9 or fields[0] != str(pid):
        raise ValueError("The originating terminal process has exited.")
    return {"pid": fields[0], "ppid": fields[1],
            "tty": "/dev/" + fields[2] if fields[2] not in ("?", "??") else "",
            "started": " ".join(fields[3:8]), "command": fields[8]}


def is_claude_process(process, argv):
    if Path(process["command"]).name == "claude" or (argv and Path(argv[0]).name == "claude"):
        return True
    # Also support the npm-installed CLI when it runs under node.
    return bool(len(argv) > 1 and Path(argv[0]).name == "node" and
                argv[1].replace("\\", "/").endswith("/@anthropic-ai/claude-code/cli.js"))


def validate_terminal_tty(target, tty):
    if not tty.startswith("/dev/"):
        raise ValueError("The originating agent has no terminal.")
    if target.get("socket"):
        rows = tmux(target, "list-panes", "-a", "-F", "#{pane_id}|#{pane_tty}")
        panes = {row.split("|", 1)[0] for row in rows.splitlines()
                 if row.partition("|")[2] == tty}
        if len(panes) != 1 or target["pane"] not in panes:
            raise ValueError("The terminal does not match its captured tmux pane.")
    elif not target.get("iterm_id"):
        raise ValueError("The terminal has no local iTerm destination.")


def capture_claude_target(pid=None, tmux_bin=None):
    """Capture the launching Claude ancestor before the Stop helper detaches.

    An explicit PID is for diagnostics and revalidating an already captured
    click target. Hook delivery never scans unrelated Claude processes.
    A click passes the tmux binary found by the hook, because it has no PATH.
    """
    explicit = pid is not None
    current = str(pid if explicit else os.getppid())
    visited = set()
    for _ in range(24):
        if current in visited or current in ("0", "1"):
            break
        visited.add(current)
        process = process_identity(current)
        argv, environ = process_args(current)
        if is_claude_process(process, argv):
            target = capture_target(environ, tmux_bin)
            validate_terminal_tty(target, process["tty"])
            # Detect a process exit/restart while its environment was read.
            if process_identity(current) != process:
                raise ValueError("The originating Claude process changed during capture.")
            target.update(claude_pid=current, claude_tty=process["tty"], claude_started=process["started"])
            return target
        if explicit:
            break
        current = process["ppid"]
    raise ValueError("No originating Claude terminal process found.")


def codex_terminals():
    rows = run(["/bin/ps", "-U", str(os.getuid()), "-o", "pid=,tty=,lstart=,comm="],
               env={**os.environ, "LC_ALL": "C"})
    result = []
    for row in rows.splitlines():
        fields = row.split(None, 7)
        if len(fields) != 8 or fields[1] in ("??", "?") or Path(fields[7]).name != "codex":
            continue
        try:
            argv, environ = process_args(fields[0])
        except (OSError, ValueError):
            continue  # process may have exited between ps and sysctl
        result.append({"pid": fields[0], "tty": "/dev/" + fields[1],
                       "started": " ".join(fields[2:7]), "argv": argv, "environ": environ})
    return result


CODEX_VALUE_OPTIONS = {
    "-a", "--ask-for-approval", "-c", "--config", "-C", "--cd", "-i", "--image",
    "-m", "--model", "-p", "--profile", "-s", "--sandbox", "--add-dir", "--disable",
    "--enable", "--env", "--local-provider", "--remote", "--remote-auth-token-env",
}
CODEX_FLAGS = {
    "--approve-for-me", "--cloud", "--dangerously-bypass-approvals-and-sandbox",
    "--dangerously-bypass-hook-trust", "--full-auto", "--no-alt-screen", "--no-daemon",
    "--oss", "--search", "--strict-config", "--worktree",
}


def resumed_session(argv):
    """Read only an explicit resume UUID. An unknown option may change its meaning."""
    positionals = []
    index = 1
    while index < len(argv):
        arg = argv[index]
        index += 1
        if arg == "--":
            if not positionals:
                return None
            positionals.extend(argv[index:])
            break
        if not arg.startswith("-"):
            if not positionals and arg != "resume":
                return None
            positionals.append(arg)
            continue
        if arg in CODEX_FLAGS or (positionals and arg in {"--all", "--include-non-interactive"}):
            continue

        # Long options accept --key=value. Short ones also accept -kvalue.
        name = arg.partition("=")[0] if arg.startswith("--") else arg[:2]
        if name not in CODEX_VALUE_OPTIONS:
            return None  # includes --last, where the CLI chooses the session
        if arg != name:
            continue
        if index == len(argv) or argv[index].startswith("-"):
            return None
        index += 1
        if arg in {"-i", "--image"}:
            # A separate image list consumes every following word up to an option.
            while index < len(argv) and not argv[index].startswith("-"):
                index += 1

    if len(positionals) in (2, 3):
        session = positionals[1]
        if re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", session):
            return session.lower()
    return None


def capture_codex_target(event, tmux_bin=None):
    session_id = str(event.get("session_id") or "").lower()
    matches = [p for p in codex_terminals() if resumed_session(p["argv"]) == session_id]
    if len(matches) != 1:
        raise ValueError("No unique Codex terminal for this conversation. Resume it with its explicit session ID.")
    process = matches[0]
    target = capture_target(process["environ"], tmux_bin)
    validate_terminal_tty(target, process["tty"])
    target.update(codex_session_id=session_id, codex_pid=process["pid"],
                  codex_tty=process["tty"], codex_started=process["started"])
    return target


def iterm_sessions():
    rows = run(["/usr/bin/osascript", "-"], input=ITERM_SESSIONS, timeout=30)
    return [dict(zip(("id", "tty"), row.split("|", 1)))
            for row in rows.splitlines() if "|" in row]


def choose_session(target, attached, sessions, current_session):
    by_tty = {s["tty"]: s for s in sessions}
    connected = {c["tty"] for c in attached}
    original = target.get("client_tty")
    if original in connected and original in by_tty:
        return by_tty[original]
    for session in sessions:
        if session["id"] == target.get("iterm_id") and session["tty"] in connected:
            return session
    for client in attached:
        if client["session"] == current_session and client["tty"] in by_tty:
            return by_tty[client["tty"]]
    raise ValueError("No iTerm client is attached to the original tmux session.")


def resolve_target(target):
    if not target.get("socket"):
        origin_tty = target.get("codex_tty") or target.get("claude_tty")
        for session in iterm_sessions():
            if session["id"] == target.get("iterm_id") and (
                    not origin_tty or session["tty"] == origin_tty):
                return session
        raise ValueError("The original iTerm session has closed.")
    if not os.path.isabs(target["socket"]) or not re.fullmatch(r"%\d+", target.get("pane", "")):
        raise ValueError("Invalid tmux target.")
    info = pane_info(target)
    if any(info[k] != target.get(k) for k in ("server_pid", "pane_pid")):
        raise ValueError("The original tmux server or pane has restarted.")
    return choose_session(target, clients(target), iterm_sessions(), info["session"])


def focus_iterm(session_id):
    # Select the exact window before asking LaunchServices to activate iTerm.
    # Plain AppleScript `activate` can leave its window on another Space.
    window_id = int(run(["/usr/bin/osascript", "-", session_id], input=ITERM_SELECT, timeout=30))
    run(["/usr/bin/open", "-b", "com.googlecode.iterm2"], timeout=6)
    # Reassert the target after the reopen event, which can select a different
    # iTerm window. References use the stable window ID across ordering changes.
    selected = int(run(["/usr/bin/osascript", "-", session_id], input=ITERM_SELECT, timeout=30))
    if selected != window_id:
        raise ValueError("The iTerm session moved to another window during focus.")
    deadline = time.monotonic() + 3
    state = {}
    while True:
        state = json.loads(run(["/usr/bin/osascript", "-l", "JavaScript", "-"], input=WINDOW_STATE, timeout=3))
        if state.get("frontmost_bundle") == "com.googlecode.iterm2" and window_id in state.get("iterm_windows", []):
            break
        if time.monotonic() >= deadline:
            route_log("window_focus_failed", window_id=window_id, **state)
            raise ValueError("iTerm selected the pane, but its window did not become visible on the current desktop.")
        time.sleep(0.15)
    current = run(["/usr/bin/osascript", "-"], input=ITERM_CURRENT, timeout=30)
    if current != str(window_id) + "|" + session_id:
        raise ValueError("iTerm did not make the requested window and session current.")
    return {"window_id": window_id, "window_on_screen": True, "app_frontmost": True}


def focus(target):
    if target.get("codex_session_id"):
        current = capture_codex_target({"session_id": target["codex_session_id"]}, tmux_bin=target.get("tmux_bin"))
        if any(current.get(key) != target.get(key) for key in
               ("codex_pid", "codex_tty", "codex_started", "socket", "server_pid", "pane", "pane_pid")):
            raise ValueError("The original Codex terminal has changed; use a newer notification.")
    if target.get("claude_pid"):
        current = capture_claude_target(pid=target["claude_pid"], tmux_bin=target.get("tmux_bin"))
        if any(current.get(key) != target.get(key) for key in
               ("claude_pid", "claude_tty", "claude_started", "socket", "server_pid", "pane", "pane_pid")):
            raise ValueError("The original Claude terminal has changed; use a newer notification.")
    session = resolve_target(target)
    actual_pane = None
    if target.get("socket"):
        # A pane ID selects its current session, window and pane atomically;
        # it survives renaming or moving the window. -E preserves environment.
        tmux(target, "switch-client", "-E", "-c", session["tty"], "-t", target["pane"])
        rows = tmux(target, "list-clients", "-F", "#{client_tty}|#{pane_id}")
        selected = [row.partition("|")[2] for row in rows.splitlines()
                    if row.partition("|")[0] == session["tty"]]
        if selected != [target["pane"]]:
            route_log("focus_mismatch", target, actual_panes=selected)
            raise ValueError("tmux did not select the requested pane.")
        actual_pane = selected[0]
    window = focus_iterm(session["id"])
    route_log("focused", target, iterm_id=session["id"], actual_pane=actual_pane, **window)
    print("Selected " + session["id"] + (" tmux " + target["pane"] if target.get("pane") else ""))


def encode_target(target):
    return base64.urlsafe_b64encode(json.dumps(target, separators=(",", ":")).encode()).decode()


def stable_runtime():
    """Return the copy of this file that a click should run.

    A notification can be clicked long after a plugin update has replaced the
    plugin directory, so its command must not point into that directory.
    """
    source = Path(__file__).resolve()
    if not IN_PLUGIN:
        return source
    stable = STATE_DIR / "notify.py"
    try:
        content = source.read_bytes()
        if not stable.is_file() or stable.read_bytes() != content:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            temporary = stable.with_name(".notify.%d.tmp" % os.getpid())
            temporary.write_bytes(content)
            os.chmod(temporary, 0o700)
            os.replace(temporary, stable)
        return stable
    except OSError:
        return source


def literal(text):
    # The notifier reads values through NSUserDefaults, which tries to parse
    # text starting with [ ( { " as a property list. It strips one leading
    # backslash, so that prefix keeps any text a plain string.
    return "\\" + text


def notification_args(event, message, target):
    """Build the notifier command. `message` is never placed in a shell string."""
    attention = event.get("hook_event_name") == "Notification"
    project = os.path.basename((event.get("cwd") or "").rstrip("/")) or AGENT
    prefix = "codex:" if AGENT == "Codex" else "claude:"
    group = prefix + (compact(event.get("session_id"), 100) or "default") + ":" + target.get("pane", "")
    if attention:
        group += ":attention"
    args = [str(NOTIFIER),
            "-title", literal(AGENT + " · " + ("Needs attention" if attention else "Answer ready")),
            "-subtitle", literal(compact(project, 100)),
            "-message", literal(compact(message, 240) or "Task complete"),
            "-group", group]
    if target.get("pane") or target.get("iterm_id"):
        args.extend(["-execute", shlex.join(
            [sys.executable, str(stable_runtime()), "--focus", encode_target(target)])])
    return args


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--focus":
        focus(json.loads(base64.urlsafe_b64decode(sys.argv[2])))
        return 0
    print("usage: notify.py --focus <target>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        route_log("failed", error=type(exc).__name__,
                  detail=compact(getattr(exc, "stderr", None) or str(exc), 600))
        print("agent-notifier: " + str(exc), file=sys.stderr)
        raise SystemExit(1)
