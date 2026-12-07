#!/usr/bin/env python3
"""macOS notifications for Codex CLI and Claude Code.

In Claude Code, a Stop hook fires on every stop attempt, and another Stop hook may block that
stop so Claude keeps working. To notify only for the final answer, the Stop
path starts a detached child that waits for Claude Code to append its
`stop_hook_summary` transcript entry, and notifies only when that entry does
not report `preventedContinuation`. The entry is not a documented interface,
so the child notifies anyway if none appears within SUMMARY_WAIT_SECONDS.
"""

import json
import os
import subprocess
import sys
import time

import notify as native

BODY_LIMIT = 240
SUMMARY_WAIT_SECONDS = 3.0
SUMMARY_POLL_SECONDS = 0.1
# Attention types that repeat what the Stop notification already said.
SKIP_NOTIFICATION_TYPES = {"idle_prompt", "auth_success"}
NOT_AUTHORIZED = 3  # terminal-notifier exit status when macOS denies its notifications
SETUP_HINT = "Basic mode is on. Run /notifier:setup for the Claude icon and click-to-focus."
LOG_PATH = os.environ.get("AGENT_NOTIFIER_LOG")  # set only when debugging


def log(message):
    if not LOG_PATH:
        return
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as stream:
            stream.write(time.strftime("%H:%M:%S") + " " + message + "\n")
    except OSError:
        pass


def applescript_string(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def iter_json_lines(raw):
    for line in raw.split(b"\n"):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def last_assistant_text_from_transcript(path):
    """Fallback for builds whose Stop payload lacks last_assistant_message."""
    try:
        with open(path, "rb") as stream:
            raw = stream.read()
    except OSError:
        return ""
    for entry in reversed(list(iter_json_lines(raw))):
        if entry.get("type") != "assistant":
            continue
        content = (entry.get("message") or {}).get("content") or []
        texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        if any(t.strip() for t in texts):
            return "\n".join(texts)
    return ""


def capture_target(codex_event=None):
    try:
        target = native.capture_claude_target() if codex_event is None else native.capture_codex_target(codex_event)
        native.route_log("captured", target)
        return target
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        native.route_log("capture_failed", error=str(exc))
        # Keep the alert, but give it no click action: never guess a terminal.
        return {}


def basic_notification(message, title, subtitle=""):
    statement = "display notification " + applescript_string(message) + " with title " + applescript_string(title)
    if subtitle:
        statement += " subtitle " + applescript_string(subtitle)
    try:
        subprocess.run(["/usr/bin/osascript", "-e", statement], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


def hint_once():
    """Say once that setup adds the icon and click-to-focus."""
    stamp = native.STATE_DIR / "setup-hint-shown"
    try:
        native.STATE_DIR.mkdir(parents=True, exist_ok=True)
        os.close(os.open(stamp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except OSError:
        return  # already shown, or the state directory is not writable
    basic_notification(SETUP_HINT, native.AGENT + " notifications")


def notify(message, event, target):
    if native.NOTIFIER.is_file():
        try:
            native.run(native.notification_args(event, message, target), timeout=6)
            return
        except subprocess.CalledProcessError as exc:
            if exc.returncode == NOT_AUTHORIZED:
                # The user turned these notifications off in System Settings: stay silent.
                log("notifications are turned off for the notifier app; nothing sent")
                return
            log("native delivery failed; using the basic notification: " + str(exc))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            log("native delivery failed; using the basic notification: " + str(exc))
    elif native.AGENT == "Claude Code":
        hint_once()
    project = os.path.basename((event.get("cwd") or "").rstrip("/"))
    basic_notification(message, native.AGENT, project)


def wait_for_stop_summary(path, offset):
    """Return the first stop_hook_summary appended after `offset`, or None on timeout."""
    deadline = time.monotonic() + SUMMARY_WAIT_SECONDS
    while True:
        try:
            with open(path, "rb") as stream:
                stream.seek(offset)
                raw = stream.read()
        except OSError:
            raw = b""
        # Only parse complete lines; a partial trailing line is still being written.
        complete = raw[: raw.rfind(b"\n") + 1] if b"\n" in raw else b""
        for entry in iter_json_lines(complete):
            if entry.get("type") == "system" and entry.get("subtype") == "stop_hook_summary":
                return entry
        if time.monotonic() >= deadline:
            return None
        time.sleep(SUMMARY_POLL_SECONDS)


def deferred_stop(spec):
    summary = wait_for_stop_summary(spec.get("transcript_path") or "", int(spec.get("offset") or 0))
    if summary is None:
        log("stop: no summary within timeout -> notify")
    elif summary.get("preventedContinuation"):
        log("stop: another hook continued the turn -> skip")
        return 0
    else:
        log("stop: final -> notify")
    notify(spec["body"], spec.get("event") or {}, spec.get("target") or {})
    return 0


def spawn_deferred(spec):
    try:
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "--deferred", json.dumps(spec)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, close_fds=True)
    except OSError:
        notify(spec["body"], spec["event"], spec["target"])


def main():
    if sys.platform != "darwin":
        return 0
    if len(sys.argv) >= 3 and sys.argv[1] == "--deferred":
        try:
            return deferred_stop(json.loads(sys.argv[2]))
        except (ValueError, KeyError):
            return 0
    try:
        event = json.load(sys.stdin)
    except (TypeError, ValueError):
        return 0
    if not isinstance(event, dict):
        return 0
    if sys.argv[1:] == ["--codex"]:
        if event.get("hook_event_name") != "Stop":
            return 0
        native.configure_host("codex")
        body = native.compact(event.get("last_assistant_message"), BODY_LIMIT) or "Task complete"
        notify(body, event, capture_target(codex_event=event))
        return 0
    # Only the fields a notification needs travel to the detached child.
    kind = event.get("hook_event_name", "")
    brief = {"hook_event_name": kind, "session_id": event.get("session_id"), "cwd": event.get("cwd")}

    if kind == "Stop":
        transcript = event.get("transcript_path") or ""
        if "last_assistant_message" in event:
            message = event.get("last_assistant_message")
        else:
            message = last_assistant_text_from_transcript(transcript)
        body = native.compact(message, BODY_LIMIT)
        if not body:
            return 0  # nothing to say (e.g. /clear, interrupted turn)
        # Capture the terminal now: the detached child has no Claude ancestor.
        target = capture_target()
        try:
            offset = os.path.getsize(transcript)
        except OSError:
            log("stop: no transcript -> notify immediately")
            notify(body, brief, target)
            return 0
        spawn_deferred({"transcript_path": transcript, "offset": offset, "body": body,
                        "target": target, "event": brief})
        return 0

    if kind == "Notification":
        if event.get("notification_type") in SKIP_NOTIFICATION_TYPES:
            return 0
        body = native.compact(event.get("message") or event.get("title"), BODY_LIMIT)
        if body:
            notify(body, brief, capture_target())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
