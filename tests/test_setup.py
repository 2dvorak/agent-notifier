import argparse
import io
import json
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch

from isolate import ROOT
import setup  # noqa: E402


def fake_app(base, name, icon_file="AppIcon", with_icon=True):
    app = Path(base) / name
    (app / "Contents/Resources").mkdir(parents=True)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIconFile": icon_file} if icon_file else {}))
    if with_icon:
        (app / "Contents/Resources/AppIcon.icns").write_bytes(b"icns")
    return app


class IconTests(unittest.TestCase):
    def test_auto_prefers_claude_then_falls_through_broken_and_missing_apps(self):
        with tempfile.TemporaryDirectory() as path:
            claude = fake_app(path, "Claude.app")
            broken = fake_app(path, "Broken.app", with_icon=False)
            terminal = fake_app(path, "Terminal.app")
            apps = {"claude": (str(claude),), "iterm": (str(Path(path) / "Missing.app"),), "terminal": (str(terminal),)}
            with patch.object(setup, "ICON_APPS", apps):
                self.assertEqual(setup.choose_icon("auto"), claude / "Contents/Resources/AppIcon.icns")
            with patch.object(setup, "ICON_APPS", {**apps, "claude": (str(broken),)}):
                self.assertEqual(setup.choose_icon("auto"), terminal / "Contents/Resources/AppIcon.icns")
            with patch.object(setup, "ICON_APPS", {"claude": (), "iterm": (), "terminal": ()}):
                self.assertIsNone(setup.choose_icon("auto"))

    def test_explicit_choices_fail_clearly_instead_of_substituting(self):
        self.assertIsNone(setup.choose_icon("none"))
        with patch.object(setup, "ICON_APPS", {"claude": (), "iterm": (), "terminal": ()}):
            with self.assertRaises(ValueError):
                setup.choose_icon("claude")
        with self.assertRaises(ValueError):
            setup.choose_icon("/nonexistent/icon.png")


class InstallTests(unittest.TestCase):
    def test_install_reuses_an_existing_app_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as path:
            app = Path(path) / "Claude Notifications.app"
            app.mkdir()
            state = Path(path) / "state dir"
            args = argparse.Namespace(app=app, icon="auto")
            with patch.object(setup.native, "STATE_DIR", state), patch.object(setup, "run"), \
                 patch.object(setup, "build_app") as build, \
                 patch.object(setup, "validate_app", return_value=(app / "notifier", {"CFBundleIdentifier": "test.id"})), \
                 patch("sys.stdout", new_callable=io.StringIO):
                setup.install(args)
                first = (state / "settings.json").read_bytes()
                setup.install(args)
            build.assert_not_called()
            self.assertEqual((state / "settings.json").read_bytes(), first)
            self.assertEqual(json.loads(first), {"schema_version": 1, "notifier": str(app / "notifier"), "bundle_id": "test.id"})
            self.assertEqual([p.name for p in state.iterdir()], ["settings.json"])

    def test_build_refuses_to_overwrite_and_needs_command_line_tools(self):
        with tempfile.TemporaryDirectory() as path:
            existing = Path(path) / "Existing.app"
            existing.mkdir()
            with self.assertRaises(ValueError):
                setup.build_app(existing, None)
            missing_tools = argparse.Namespace(returncode=2)
            with patch.object(setup.subprocess, "run", return_value=missing_tools), patch.object(setup, "run") as run:
                with self.assertRaisesRegex(ValueError, "xcode-select --install"):
                    setup.build_app(Path(path) / "New.app", None)
                run.assert_not_called()

    def test_foreign_app_at_the_destination_is_left_alone(self):
        with tempfile.TemporaryDirectory() as path:
            app = Path(path) / "Other.app"
            (app / "Contents/MacOS").mkdir(parents=True)
            binary = app / "Contents/MacOS/terminal-notifier"
            binary.write_text("#!/bin/sh\n")
            binary.chmod(0o755)
            (app / "Contents/Info.plist").write_bytes(plistlib.dumps(
                {"CFBundleName": "Something Else", "CFBundleShortVersionString": "3.1.0"}))
            with patch.object(setup, "run") as run:
                with self.assertRaises(ValueError):
                    setup.validate_app(app)
                run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
