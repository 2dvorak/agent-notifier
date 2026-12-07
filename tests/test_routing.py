import base64
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from isolate import ROOT
import notify  # noqa: E402


class NotificationCommandTests(unittest.TestCase):
    def test_click_command_keeps_message_out_of_shell(self):
        target = {"pane": "%8", "socket": "/tmp/path with 'quotes'/socket"}
        message = '$(touch /tmp/do-not-execute) ; "quoted"'
        with patch.object(notify, "stable_runtime", return_value=Path("/state dir/notify.py")):
            args = notify.notification_args({}, message, target)
        command = args[args.index("-execute") + 1]
        self.assertNotIn(message, command)
        self.assertEqual(args[args.index("-message") + 1], "\\" + message)
        parts = shlex.split(command)
        self.assertEqual(parts[1:3], ["/state dir/notify.py", "--focus"])
        self.assertEqual(json.loads(base64.urlsafe_b64decode(parts[-1])), target)
        self.assertNotIn("-activate", args)

    def test_unknown_target_gets_no_click_action(self):
        args = notify.notification_args({}, "Ready", {})
        self.assertNotIn("-execute", args)
        self.assertNotIn("-activate", args)

    def test_text_fields_are_escaped_against_property_list_parsing(self):
        # The notifier rejects an unescaped value starting with [ ( { or a quote.
        args = notify.notification_args({"cwd": "/work/[proj]"}, '["a", "b"] is the answer', {})
        for flag in ("-title", "-subtitle", "-message"):
            self.assertTrue(args[args.index(flag) + 1].startswith("\\"), flag)
        self.assertEqual(args[args.index("-subtitle") + 1], "\\[proj]")

    def test_titles_and_groups_separate_answers_from_attention(self):
        answer = notify.notification_args({"hook_event_name": "Stop", "session_id": "same"}, "x", {"pane": "%7"})
        attention = notify.notification_args({"hook_event_name": "Notification", "session_id": "same"}, "x", {})
        self.assertEqual(answer[answer.index("-title") + 1], "\\Claude Code · Answer ready")
        self.assertEqual(answer[answer.index("-group") + 1], "claude:same:%7")
        self.assertEqual(attention[attention.index("-title") + 1], "\\Claude Code · Needs attention")
        self.assertEqual(attention[attention.index("-group") + 1], "claude:same::attention")

    def test_long_messages_are_flattened_and_truncated(self):
        args = notify.notification_args({}, "line one\n\tline two " + "x" * 400, {})
        message = args[args.index("-message") + 1]
        self.assertTrue(message.startswith("\\line one line two xxx"))
        self.assertEqual(len(message), 241)
        self.assertTrue(message.endswith("…"))


class StableRuntimeTests(unittest.TestCase):
    def test_click_runtime_is_copied_out_of_the_plugin_and_refreshed(self):
        with tempfile.TemporaryDirectory() as path:
            state = Path(path) / "state dir"
            with patch.object(notify, "STATE_DIR", state), patch.object(notify, "IN_PLUGIN", True):
                stable = notify.stable_runtime()
                self.assertEqual(stable, state / "notify.py")
                self.assertEqual(stable.read_bytes(), (ROOT / "scripts/notify.py").read_bytes())
                stable.write_text("# an older plugin version\n")
                notify.stable_runtime()
                self.assertEqual(stable.read_bytes(), (ROOT / "scripts/notify.py").read_bytes())
                self.assertEqual(sorted(p.name for p in state.iterdir()), ["notify.py"])

    def test_unwritable_state_directory_falls_back_to_the_plugin_copy(self):
        with tempfile.NamedTemporaryFile() as blocker:
            with patch.object(notify, "STATE_DIR", Path(blocker.name) / "state"), \
                 patch.object(notify, "IN_PLUGIN", True):
                self.assertEqual(notify.stable_runtime(), ROOT / "scripts/notify.py")

    @unittest.skipUnless(sys.platform == "darwin", "Runs the copied runtime")
    def test_copied_runtime_keeps_its_state_beside_itself(self):
        # A click runs with a GUI environment: no shell PATH and no override variable.
        with tempfile.TemporaryDirectory() as path:
            state = Path(path).resolve()
            shutil.copy2(ROOT / "scripts/notify.py", state / "notify.py")
            (state / "settings.json").write_text(json.dumps({"notifier": "/custom/notifier"}))
            code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import notify; "
                    "print(json.dumps([notify.IN_PLUGIN, str(notify.STATE_DIR), str(notify.NOTIFIER), str(notify.stable_runtime())]))")
            output = subprocess.run([sys.executable, "-c", code, str(state)], text=True, capture_output=True,
                                    check=True, env={"PATH": "/usr/bin:/bin"}).stdout
            self.assertEqual(json.loads(output), [False, str(state), "/custom/notifier", str(state / "notify.py")])


class TmuxTargetTests(unittest.TestCase):
    def test_restarted_server_is_rejected_before_iterm_selection(self):
        target = {"socket": "/tmp/socket", "pane": "%8", "server_pid": "1", "pane_pid": "2"}
        with patch.object(notify, "pane_info", return_value={"server_pid": "3", "pane_pid": "2"}), \
             patch.object(notify, "iterm_sessions") as sessions:
            with self.assertRaises(ValueError):
                notify.resolve_target(target)
            sessions.assert_not_called()

    def test_reattached_client_takes_precedence_over_stale_iterm_environment(self):
        target = {"iterm_id": "old-id", "client_tty": "/dev/new"}
        sessions = [{"id": "old-id", "tty": "/dev/old"}, {"id": "new-id", "tty": "/dev/new"}]
        clients = [{"tty": "/dev/old", "session": "$1"}, {"tty": "/dev/new", "session": "$2"}]
        self.assertEqual(notify.choose_session(target, clients, sessions, "$2")["id"], "new-id")

    def test_click_uses_the_tmux_binary_found_when_the_hook_ran(self):
        target = {"socket": "/tmp/socket", "tmux_bin": "/nix/profile/bin/tmux"}
        with patch.object(notify, "run", return_value="") as run, patch.object(notify, "find_binary") as find:
            notify.tmux(target, "list-clients")
        self.assertEqual(run.call_args.args[0], ["/nix/profile/bin/tmux", "-S", "/tmp/socket", "list-clients"])
        find.assert_not_called()

    def test_click_revalidation_uses_the_recorded_tmux_binary_without_a_path(self):
        # A click has a GUI environment; tmux from Nix or mise is not in any default location.
        recorded = "/nix/profile/bin/tmux"
        process = {"pid": "100", "ppid": "1", "tty": "/dev/ttys019", "started": "start", "command": "claude"}
        environ = {"TMUX": "/tmp/socket,10,2", "TMUX_PANE": "%19"}
        target = {"socket": "/tmp/socket", "pane": "%19", "tmux_bin": recorded, "server_pid": "10",
                  "pane_pid": "20", "claude_pid": "100", "claude_tty": "/dev/ttys019", "claude_started": "start"}
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args[0])
            if "display-message" in args:
                return "10|%19|20|$1|@1"
            if "list-panes" in args:
                return "%19|/dev/ttys019"
            if args[-1] == "#{client_tty}|#{pane_id}":
                return "/dev/ttys000|%19"
            return ""

        with patch.object(notify, "find_binary", return_value=None), \
             patch.object(notify, "process_identity", return_value=process), \
             patch.object(notify, "process_args", return_value=(["claude"], environ)), \
             patch.object(notify, "run", side_effect=fake_run), \
             patch.object(notify, "resolve_target", return_value={"id": "iterm", "tty": "/dev/ttys000"}), \
             patch.object(notify, "focus_iterm", return_value={"window_id": 42}) as select, \
             patch.object(notify, "route_log"), patch("builtins.print"):
            notify.focus(target)
        select.assert_called_once_with("iterm")
        self.assertTrue(calls)
        self.assertEqual(set(calls), {recorded})

    def test_relative_path_entries_cannot_supply_a_binary(self):
        with tempfile.TemporaryDirectory() as path:
            planted = Path(path) / "node_modules/.bin"
            planted.mkdir(parents=True)
            (planted / "agent-notifier-probe").write_text("#!/bin/sh\n")
            (planted / "agent-notifier-probe").chmod(0o755)
            previous = os.getcwd()
            os.chdir(path)
            try:
                with patch.dict(os.environ, {"PATH": "node_modules/.bin"}):
                    self.assertIsNone(notify.find_binary("agent-notifier-probe"))
                with patch.dict(os.environ, {"PATH": "node_modules/.bin" + os.pathsep + str(planted.resolve())}):
                    self.assertEqual(notify.find_binary("agent-notifier-probe"),
                                     str(planted.resolve() / "agent-notifier-probe"))
            finally:
                os.chdir(previous)

    def test_missing_or_relative_tmux_binary_is_rejected(self):
        for target, found in (({"socket": "/s"}, None), ({"socket": "/s", "tmux_bin": "tmux"}, "/usr/bin/tmux")):
            with patch.object(notify, "find_binary", return_value=found), patch.object(notify, "run") as run:
                with self.assertRaises(ValueError):
                    notify.tmux(target, "list-clients")
                run.assert_not_called()

    def test_terminal_without_tmux_captures_only_the_iterm_session(self):
        self.assertEqual(notify.capture_target({"ITERM_SESSION_ID": "w0t0p0:ABC-123"}), {"iterm_id": "ABC-123"})
        self.assertEqual(notify.capture_target({}), {"iterm_id": ""})


class ClaudeTerminalRoutingTests(unittest.TestCase):
    def process(self, pid="100", ppid="1", tty="/dev/ttys019", command="claude"):
        return {"pid": pid, "ppid": ppid, "tty": tty, "started": "Wed Sep 30 23:22:01 2026", "command": command}

    def test_process_args_preserve_boundaries_and_discard_unrelated_environment(self):
        args = [b"claude", b"--resume", b"prompt with spaces", b""]
        raw = len(args).to_bytes(4, sys.byteorder) + b"/path/claude\0\0\0" + b"\0".join(args)
        raw += b"\0TMUX=/tmp/path with spaces,10,0\0TMUX_PANE=%2\0SECRET=discard\0"
        argv, environ = notify.parse_process_args(raw)
        self.assertEqual(argv[-2:], ["prompt with spaces", ""])
        self.assertEqual(environ, {"TMUX": "/tmp/path with spaces,10,0", "TMUX_PANE": "%2"})

    @unittest.skipUnless(sys.platform == "darwin", "Uses macOS ps date formatting")
    def test_process_identity_matches_between_korean_hook_and_english_click(self):
        identities = []
        for locale in ("ko_KR.UTF-8", "C"):
            with patch.dict(os.environ, {"LANG": locale, "LC_ALL": locale, "LC_TIME": locale}):
                identities.append(notify.process_identity(os.getpid()))
        self.assertEqual(identities[0], identities[1])

    def test_parent_chain_binds_nearest_claude_using_its_own_environment(self):
        shell = self.process(pid="200", ppid="100", tty="", command="/bin/sh")
        claude = self.process()
        env = {"TMUX": "/tmp/socket,10,2", "TMUX_PANE": "%19"}
        target = {"socket": "/tmp/socket", "pane": "%19"}
        with patch.object(notify.os, "getppid", return_value=200), \
             patch.object(notify, "process_identity", side_effect=[shell, claude, claude]), \
             patch.object(notify, "process_args", side_effect=[(["sh"], {}), (["claude"], env)]), \
             patch.object(notify, "capture_target", return_value=target.copy()) as capture, \
             patch.object(notify, "tmux", return_value="%18|/dev/ttys018\n%19|/dev/ttys019"):
            result = notify.capture_claude_target()
        capture.assert_called_once_with(env, None)
        self.assertEqual(result["claude_pid"], "100")
        self.assertEqual(result["pane"], "%19")
        self.assertEqual(result["claude_started"], claude["started"])

    def test_no_claude_ancestor_does_not_scan_other_terminals(self):
        with patch.object(notify.os, "getppid", return_value=200), \
             patch.object(notify, "process_identity", return_value=self.process(pid="200", command="sh")), \
             patch.object(notify, "process_args", return_value=(["sh"], {})), \
             patch.object(notify, "capture_target") as capture:
            with self.assertRaises(ValueError):
                notify.capture_claude_target()
            capture.assert_not_called()

    def test_pane_must_match_the_terminal_claude_actually_runs_in(self):
        with patch.object(notify, "process_identity", return_value=self.process()), \
             patch.object(notify, "process_args", return_value=(["claude"], {})), \
             patch.object(notify, "capture_target", return_value={"socket": "/tmp/socket", "pane": "%18"}), \
             patch.object(notify, "tmux", return_value="%18|/dev/ttys018\n%19|/dev/ttys019"):
            with self.assertRaises(ValueError):
                notify.capture_claude_target(pid=100)

    def test_headless_claude_does_not_route_to_an_outer_terminal(self):
        with patch.object(notify, "process_identity", return_value=self.process(tty="")), \
             patch.object(notify, "process_args", return_value=(["claude"], {})), \
             patch.object(notify, "capture_target", return_value={"iterm_id": "stale"}):
            with self.assertRaises(ValueError):
                notify.capture_claude_target(pid=100)

    def test_process_reuse_during_capture_is_rejected(self):
        old = self.process()
        with patch.object(notify, "process_identity", side_effect=[old, {**old, "started": "new"}]), \
             patch.object(notify, "process_args", return_value=(["claude"], {})), \
             patch.object(notify, "capture_target", return_value={"iterm_id": "terminal"}):
            with self.assertRaises(ValueError):
                notify.capture_claude_target(pid=100)

    def test_restarted_claude_is_rejected_before_switching_or_activating(self):
        target = {"claude_pid": "100", "claude_started": "old", "claude_tty": "/dev/ttys019"}
        with patch.object(notify, "capture_claude_target", return_value={**target, "claude_started": "new"}), \
             patch.object(notify, "resolve_target") as resolve, patch.object(notify, "run") as run:
            with self.assertRaises(ValueError):
                notify.focus(target)
            resolve.assert_not_called()
            run.assert_not_called()

    def test_native_and_npm_cli_recognition(self):
        self.assertTrue(notify.is_claude_process(self.process(), ["claude"]))
        self.assertTrue(notify.is_claude_process(self.process(command="node"),
                        ["/usr/bin/node", "/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"]))
        self.assertFalse(notify.is_claude_process(self.process(command="node"),
                         ["node", "/some/unrelated/cli.js", "claude"]))


class ClickVerificationTests(unittest.TestCase):
    def test_selection_is_read_back_from_the_destination_client(self):
        target = {"socket": "/tmp/socket", "pane": "%19"}
        session = {"id": "iterm", "tty": "/dev/ttys000"}
        with patch.object(notify, "resolve_target", return_value=session), \
             patch.object(notify, "tmux", side_effect=["", "/dev/other|%18\n/dev/ttys000|%19"]), \
             patch.object(notify, "focus_iterm", return_value={"window_id": 42}) as select, \
             patch.object(notify, "route_log") as log, patch("builtins.print"):
            notify.focus(target)
        select.assert_called_once_with("iterm")
        log.assert_called_once_with("focused", target, iterm_id="iterm", actual_pane="%19", window_id=42)

    def test_wrong_readback_is_reported_without_activating_iterm(self):
        target = {"socket": "/tmp/socket", "pane": "%19"}
        session = {"id": "iterm", "tty": "/dev/ttys000"}
        with patch.object(notify, "resolve_target", return_value=session), \
             patch.object(notify, "tmux", side_effect=["", "/dev/ttys000|%18"]), \
             patch.object(notify, "focus_iterm") as select, patch.object(notify, "route_log") as log:
            with self.assertRaises(ValueError):
                notify.focus(target)
        select.assert_not_called()
        log.assert_called_once_with("focus_mismatch", target, actual_panes=["%18"])


class WindowFocusTests(unittest.TestCase):
    def state(self, front="com.googlecode.iterm2", windows=None):
        return json.dumps({"frontmost_bundle": front, "iterm_windows": [42] if windows is None else windows})

    def test_window_is_selected_before_activation_and_verified_after_space_switch(self):
        with patch.object(notify, "run", side_effect=["42", "", "42", self.state(front="com.apple.finder", windows=[]), self.state(), "42|origin"]) as run, \
             patch.object(notify.time, "sleep"):
            result = notify.focus_iterm("origin")
        self.assertEqual(run.call_args_list[0].kwargs["input"], notify.ITERM_SELECT)
        self.assertEqual(run.call_args_list[1].args[0], ["/usr/bin/open", "-b", "com.googlecode.iterm2"])
        self.assertEqual(result, {"window_id": 42, "window_on_screen": True, "app_frontmost": True})

    def test_active_app_with_target_window_on_another_desktop_is_not_success(self):
        with patch.object(notify, "run", side_effect=["42", "", "42", self.state(windows=[43])]), \
             patch.object(notify.time, "monotonic", side_effect=[0, 4]), \
             patch.object(notify, "route_log") as log:
            with self.assertRaises(ValueError):
                notify.focus_iterm("origin")
        log.assert_called_once()
        self.assertEqual(log.call_args.args[0], "window_focus_failed")

    def test_wrong_current_iterm_session_is_rejected(self):
        with patch.object(notify, "run", side_effect=["42", "", "42", self.state(), "42|wrong"]):
            with self.assertRaises(ValueError):
                notify.focus_iterm("origin")

    def test_session_moving_between_windows_during_focus_is_rejected(self):
        with patch.object(notify, "run", side_effect=["42", "", "43"]):
            with self.assertRaises(ValueError):
                notify.focus_iterm("origin")


if __name__ == "__main__":
    unittest.main()
