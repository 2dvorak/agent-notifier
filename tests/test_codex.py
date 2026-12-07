import io
import json
import os
import runpy
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from isolate import ROOT
import hook
import notify


SESSION = "00000000-0000-4000-8000-000000000001"


class CodexTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.addCleanup(notify.configure_host, "claude")
        self.enter_env = patch.dict(os.environ, {"CODEX_HOME": home.name})
        self.enter_env.start()
        self.addCleanup(self.enter_env.stop)
        notify.configure_host("codex")

    def test_marketplace_loads_only_the_codex_stop_hook(self):
        market = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text())
        plugin_root = ROOT / market["plugins"][0]["source"]["path"]
        plugin = json.loads((plugin_root / ".codex-plugin/plugin.json").read_text())
        self.assertEqual(plugin["name"], market["plugins"][0]["name"])
        self.assertTrue((plugin_root / plugin["skills"] / "notifier-setup/SKILL.md").is_file())
        events = json.loads((plugin_root / plugin["hooks"]).read_text())["hooks"]
        self.assertEqual(set(events), {"Stop"})
        self.assertIn('"${PLUGIN_ROOT}/scripts/hook.py" --codex', events["Stop"][0]["hooks"][0]["command"])

    def test_only_explicit_resume_matches_the_session(self):
        self.assertEqual(notify.resumed_session(["codex", "-C", "/work", "resume", SESSION]), SESSION)
        for args in (["resume", "--last"], [SESSION], ["exec", "resume", SESSION],
                     ["-c", "resume", SESSION], ["resume", "prompt " + SESSION]):
            with self.subTest(args=args):
                self.assertIsNone(notify.resumed_session(["codex", *args]))

    def test_resume_accepts_flags_and_option_values_on_either_side(self):
        options = (
            ["--search"], ["--oss"], ["--cloud"], ["--strict-config"], ["--approve-for-me"],
            ["--worktree"], ["--dangerously-bypass-approvals-and-sandbox"],
            ["--dangerously-bypass-hook-trust"], ["-s", "read-only"], ["--sandbox=read-only"],
            ["-a", "never"], ["--ask-for-approval", "on-request"], ["-mexample"],
            ["--add-dir", SESSION], ["--env", "dev"], ["--local-provider", "ollama"],
            ["--image=picture.png"], ["-i", "one.png", "two.png", "--no-alt-screen"],
        )
        for option in options:
            for args in ([*option, "resume", SESSION], ["resume", *option, SESSION]):
                with self.subTest(args=args):
                    self.assertEqual(notify.resumed_session(["codex", *args]), SESSION)

    def test_options_and_prompts_cannot_supply_the_session_id(self):
        for args in (["resume", "--unknown=value", SESSION], ["--unknown", "resume", SESSION],
                     ["resume", "--add-dir", SESSION], ["--image", "one.png", "resume", SESSION],
                     ["resume", "-i", "one.png", SESSION], ["resume", SESSION, "--last"],
                     ["resume", "--last", SESSION], ["resume", "name", SESSION]):
            with self.subTest(args=args):
                self.assertIsNone(notify.resumed_session(["codex", *args]))
        self.assertEqual(notify.resumed_session(["codex", "resume", "--", SESSION, "--last"]), SESSION)

    def test_codex_only_install_keeps_the_click_handler_after_a_cache_update(self):
        with tempfile.TemporaryDirectory() as cache:
            root = Path(cache)
            manifest = root / ".codex-plugin/plugin.json"
            manifest.parent.mkdir()
            manifest.write_text("{}")
            script = root / "scripts/notify.py"
            script.parent.mkdir()
            shutil.copyfile(notify.__file__, script)
            runtime = runpy.run_path(str(script))
            runtime["configure_host"]("codex")
            stable = runtime["stable_runtime"]()
        self.assertEqual(stable, Path(os.environ["CODEX_HOME"]) / "notification-support/agent-notifier/notify.py")
        self.assertEqual(stable.read_bytes(), Path(notify.__file__).read_bytes())

    def test_click_revalidates_the_originating_process_and_rejects_ambiguity(self):
        rows = ("11 ttys001 Mon Jan  1 09:00:00 2024 /app/codex\n"
                "12 ttys002 Mon Jan  1 09:00:01 2024 /app/codex")
        args = {"11": (["codex", "resume", SESSION], {"ITERM_SESSION_ID": "w0:origin"}),
                "12": (["codex"], {"ITERM_SESSION_ID": "w1:other"})}
        with patch.object(notify, "run", return_value=rows) as ps, \
             patch.object(notify, "process_args", side_effect=args.__getitem__), \
             patch.object(notify, "focus_iterm") as select:
            target = notify.capture_codex_target({"session_id": SESSION})
            self.assertEqual((target["iterm_id"], target["codex_pid"], target["codex_tty"]),
                             ("origin", "11", "/dev/ttys001"))
            ps.return_value = rows.replace("09:00:00", "09:30:00")
            with self.assertRaisesRegex(ValueError, "changed"):
                notify.focus(target)
            args["12"] = (["codex", "resume", SESSION], args["12"][1])
            with self.assertRaisesRegex(ValueError, "unique"):
                notify.focus(target)
            select.assert_not_called()

    def test_fresh_session_gets_a_banner_without_a_click_action(self):
        event = {"hook_event_name": "Stop", "session_id": SESSION, "last_assistant_message": "Done"}
        with patch("sys.argv", ["hook.py", "--codex"]), patch.object(hook.sys, "platform", "darwin"), \
             patch.object(notify, "codex_terminals", return_value=[]), patch.object(hook, "notify") as send:
            with patch("sys.stdin", io.StringIO(json.dumps(event))):
                self.assertEqual(hook.main(), 0)
            send.assert_called_once_with("Done", event, {})
            args = notify.notification_args(event, "Done", {})
            self.assertNotIn("-execute", args)
            self.assertEqual(args[args.index("-group") + 1], "codex:" + SESSION + ":")
            self.assertTrue(notify.ROUTE_LOG.is_relative_to(Path(os.environ["CODEX_HOME"])))
            with patch("sys.stdin", io.StringIO(json.dumps(dict(event, hook_event_name="SubagentStop")))):
                self.assertEqual(hook.main(), 0)
            self.assertEqual(send.call_count, 1)
