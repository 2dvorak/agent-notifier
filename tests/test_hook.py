import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from isolate import ROOT
import hook  # noqa: E402


def run_main(event):
    with patch("sys.argv", ["hook.py"]), patch("sys.stdin", io.StringIO(json.dumps(event))), \
         patch.object(hook.sys, "platform", "darwin"):
        return hook.main()


class StopTests(unittest.TestCase):
    def test_stop_captures_the_terminal_before_detached_delivery(self):
        event = {"hook_event_name": "Stop", "transcript_path": "/tmp/transcript",
                 "last_assistant_message": "Done", "session_id": "s", "cwd": "/work/project"}
        target = {"pane": "%19", "claude_pid": "123", "claude_started": "start-time"}
        with patch.object(hook.os.path, "getsize", return_value=12), \
             patch.object(hook, "capture_target", return_value=target), \
             patch.object(hook, "spawn_deferred") as spawn:
            run_main(event)
        spec = spawn.call_args.args[0]
        self.assertEqual((spec["target"], spec["offset"], spec["body"]), (target, 12, "Done"))
        self.assertEqual(spec["event"], {"hook_event_name": "Stop", "session_id": "s", "cwd": "/work/project"})

    def test_stop_without_transcript_notifies_immediately(self):
        event = {"hook_event_name": "Stop", "transcript_path": "/nonexistent/t.jsonl", "last_assistant_message": "Done"}
        with patch.object(hook, "capture_target", return_value={}), patch.object(hook, "notify") as send, \
             patch.object(hook, "spawn_deferred") as spawn:
            run_main(event)
        send.assert_called_once()
        spawn.assert_not_called()

    def test_empty_answer_is_silent(self):
        with patch.object(hook, "notify") as send, patch.object(hook, "spawn_deferred") as spawn:
            run_main({"hook_event_name": "Stop", "last_assistant_message": "  "})
        send.assert_not_called()
        spawn.assert_not_called()

    def test_stop_continued_by_another_hook_never_sends(self):
        with patch.object(hook, "wait_for_stop_summary", return_value={"preventedContinuation": True}), \
             patch.object(hook, "notify") as send:
            hook.deferred_stop({"body": "Still working"})
        send.assert_not_called()

    def test_final_stop_sends_with_the_original_target(self):
        spec = {"body": "Done", "target": {"pane": "%7"}, "event": {"session_id": "origin"}}
        for summary in ({"preventedContinuation": False}, None):
            with patch.object(hook, "wait_for_stop_summary", return_value=summary), \
                 patch.object(hook, "notify") as send:
                hook.deferred_stop(spec)
            send.assert_called_once_with("Done", spec["event"], spec["target"])

    def test_summary_reader_ignores_summaries_from_before_this_stop(self):
        with tempfile.TemporaryDirectory() as path:
            transcript = Path(path) / "session.jsonl"
            old = b'{"type":"system","subtype":"stop_hook_summary","preventedContinuation":false}\n'
            new = b'{"type":"system","subtype":"stop_hook_summary","preventedContinuation":true}\n'
            transcript.write_bytes(old + new)
            self.assertTrue(hook.wait_for_stop_summary(str(transcript), len(old))["preventedContinuation"])

    def test_summary_reader_waits_for_a_line_that_is_still_being_written(self):
        with tempfile.TemporaryDirectory() as path:
            transcript = Path(path) / "session.jsonl"
            # Valid JSON, but no newline yet: Claude Code may still be appending to it.
            transcript.write_bytes(b'{"type":"system","subtype":"stop_hook_summary","preventedContinuation":true}')
            with patch.object(hook, "SUMMARY_WAIT_SECONDS", 0):
                self.assertIsNone(hook.wait_for_stop_summary(str(transcript), 0))

    def test_older_payload_falls_back_to_the_transcript_text(self):
        with tempfile.TemporaryDirectory() as path:
            transcript = Path(path) / "session.jsonl"
            transcript.write_text(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "text", "text": "From transcript"}]}}) + "\n")
            with patch.object(hook, "capture_target", return_value={}), \
                 patch.object(hook, "spawn_deferred") as spawn:
                run_main({"hook_event_name": "Stop", "transcript_path": str(transcript)})
            self.assertEqual(spawn.call_args.args[0]["body"], "From transcript")


class AttentionTests(unittest.TestCase):
    def test_duplicate_attention_types_and_subagents_are_silent(self):
        for kind, expected in (("idle_prompt", 0), ("auth_success", 0), ("permission_prompt", 1)):
            event = {"hook_event_name": "Notification", "notification_type": kind, "message": "Attention"}
            with patch.object(hook, "capture_target", return_value={"pane": "%9"}), \
                 patch.object(hook, "notify") as send:
                run_main(event)
            self.assertEqual(send.call_count, expected, kind)
        with patch.object(hook, "notify") as send:
            run_main({"hook_event_name": "SubagentStop", "last_assistant_message": "done"})
        send.assert_not_called()

    def test_other_platforms_do_nothing(self):
        with patch.object(hook.sys, "platform", "linux"), patch("sys.argv", ["hook.py"]), \
             patch("sys.stdin", io.StringIO('{"hook_event_name":"Notification","message":"x"}')), \
             patch.object(hook, "notify") as send:
            self.assertEqual(hook.main(), 0)
        send.assert_not_called()


class DeliveryTests(unittest.TestCase):
    def test_capture_failure_keeps_the_alert_without_a_click_action(self):
        with patch.object(hook.native, "capture_claude_target", side_effect=ValueError("no origin")), \
             patch.object(hook.native, "route_log"):
            target = hook.capture_target()
        self.assertEqual(target, {})
        command = hook.native.notification_args({}, "Ready", target)
        self.assertNotIn("-execute", command)
        self.assertNotIn("-activate", command)

    def test_missing_app_uses_basic_banner_and_hints_only_once(self):
        with tempfile.TemporaryDirectory() as path:
            with patch.object(hook.native, "NOTIFIER", Path(path) / "missing"), \
                 patch.object(hook.native, "STATE_DIR", Path(path) / "state"), \
                 patch.object(hook.native, "run") as native_run, \
                 patch.object(hook, "basic_notification") as basic:
                hook.notify("First", {"cwd": "/work/project"}, {})
                hook.notify("Second", {"cwd": "/work/project"}, {})
            native_run.assert_not_called()
            messages = [call.args[0] for call in basic.call_args_list]
            self.assertEqual(messages, [hook.SETUP_HINT, "First", "Second"])
            self.assertEqual(basic.call_args_list[1].args[1:], ("Claude Code", "project"))

    def test_native_failure_falls_back_to_basic_banner_without_hint(self):
        with tempfile.TemporaryDirectory() as path:
            notifier = Path(path) / "notifier"
            notifier.write_text("")
            with patch.object(hook.native, "NOTIFIER", notifier), \
                 patch.object(hook.native, "run", side_effect=subprocess.CalledProcessError(1, "notifier")), \
                 patch.object(hook, "basic_notification") as basic, patch.object(hook, "hint_once") as hint:
                hook.notify("Ready", {}, {})
            basic.assert_called_once_with("Ready", "Claude Code", "")
            hint.assert_not_called()

    def test_notifications_turned_off_in_system_settings_stay_silent(self):
        with tempfile.TemporaryDirectory() as path:
            notifier = Path(path) / "notifier"
            notifier.write_text("")
            with patch.object(hook.native, "NOTIFIER", notifier), \
                 patch.object(hook.native, "run", side_effect=subprocess.CalledProcessError(3, "notifier")), \
                 patch.object(hook, "basic_notification") as basic, patch.object(hook, "hint_once") as hint:
                hook.notify("Ready", {}, {})
            basic.assert_not_called()
            hint.assert_not_called()

    def test_applescript_text_cannot_break_out_of_its_string(self):
        self.assertEqual(hook.applescript_string('a "b" \\ c'), '"a \\"b\\" \\\\ c"')


class PackagingTests(unittest.TestCase):
    def test_hook_command_is_inert_off_macos_and_points_into_the_plugin(self):
        hooks = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]
        self.assertEqual(set(hooks), {"Stop", "Notification"})
        for groups in hooks.values():
            command = groups[0]["hooks"][0]["command"]
            self.assertTrue(command.startswith('[ "$(uname -s)" = Darwin ] || exit 0;'))
            self.assertTrue(command.endswith('exec "$p" "${CLAUDE_PLUGIN_ROOT}/scripts/hook.py"'))

    def test_hook_command_never_runs_the_developer_tools_install_stub(self):
        # Without Command Line Tools, /usr/bin/python3 only opens an install dialog.
        command = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]["Stop"][0]["hooks"][0]["command"]
        with tempfile.TemporaryDirectory() as path:
            marker = Path(path) / "ran"
            script = Path(path) / "scripts"
            script.mkdir()
            (script / "hook.py").write_text("import sys; open(sys.argv[1], 'w').close()")
            fake_bin = Path(path) / "bin"
            fake_bin.mkdir()

            def run(shell_functions, search_path):
                marker.unlink() if marker.exists() else None
                wrapped = shell_functions + command + ' "' + str(marker) + '"'
                subprocess.run(["/bin/sh", "-c", wrapped], check=True, capture_output=True,
                               env={"PATH": search_path, "CLAUDE_PLUGIN_ROOT": path})
                return marker.exists()

            darwin = "uname() { echo Darwin; }; "
            real = os.path.dirname(os.path.realpath(sys.executable))
            self.assertFalse(run("uname() { echo Linux; }; ", real))
            self.assertFalse(run(darwin, str(fake_bin)))  # no python3 at all
            # Stand in for a Mac without the tools: python3 is the stub, xcode-select fails.
            no_tools = fake_bin / "xcode-select"
            no_tools.write_text("#!/bin/sh\nexit 2\n")
            no_tools.chmod(0o755)
            self.assertEqual(command.count("/usr/bin/xcode-select"), 1)
            original, command = command, command.replace("/usr/bin/xcode-select", str(no_tools))
            self.assertFalse(run(darwin + "command() { echo /usr/bin/python3; }; ", real))
            command = original
            (fake_bin / "python3").symlink_to(sys.executable)
            self.assertTrue(run(darwin, str(fake_bin)))

    def test_manifest_names_match_and_avoid_the_reserved_prefix(self):
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])
        self.assertFalse(plugin["name"].startswith(("claude-", "anthropic-")))
        self.assertIn("/" + plugin["name"] + ":setup", hook.SETUP_HINT)

    @unittest.skipUnless(sys.platform == "darwin", "Runs the real hook process")
    def test_real_hook_process_ignores_unrelated_events_quietly(self):
        with tempfile.TemporaryDirectory() as path:
            result = subprocess.run([sys.executable, str(ROOT / "scripts/hook.py")], text=True, capture_output=True,
                                    input='{"hook_event_name":"SubagentStop"}',
                                    env={**os.environ, "AGENT_NOTIFIER_HOME": path})
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
            self.assertEqual(os.listdir(path), [])


if __name__ == "__main__":
    unittest.main()
