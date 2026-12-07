#!/usr/bin/env python3
"""Build, check and test the native notifier app used by the Claude Code hooks.

Without this app the hooks still notify, through a plain AppleScript banner.
The app adds an icon and a click action that returns to the originating
iTerm2 session and tmux pane. Nothing here edits Claude Code settings.
"""

import argparse
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notify as native  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor/terminal-notifier"
VERSION = "3.1.0"  # vendored terminal-notifier
APP_NAME = "Claude Notifications"
BUNDLE_ID = "local.claude.notifications"
ITERM_BUNDLE = "com.googlecode.iterm2"
REGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
ICON_APPS = {
    "claude": ("/Applications/Claude.app", "~/Applications/Claude.app"),
    "iterm": ("/Applications/iTerm.app", "~/Applications/iTerm.app"),
    "terminal": ("/System/Applications/Utilities/Terminal.app",),
}


def run(args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, **kwargs)


def installed_app(kind):
    for candidate in ICON_APPS[kind]:
        app = Path(candidate).expanduser()
        if app.is_dir():
            return app
    return None


def app_icon(app):
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    name = info.get("CFBundleIconFile", "")
    if not name:
        raise ValueError(f"No ICNS icon is declared by {app}.")
    icon = app / "Contents/Resources" / name
    if icon.suffix != ".icns":
        icon = icon.with_suffix(".icns")
    if not icon.is_file():
        raise ValueError(f"Icon not found: {icon}")
    return icon


def choose_icon(choice):
    """Return a local .icns path, or None for the generic macOS app icon.

    Icons are copied from apps already installed on this Mac; none ship here.
    """
    if choice == "none":
        return None
    if choice == "auto":
        for kind in ICON_APPS:
            app = installed_app(kind)
            try:
                if app:
                    return app_icon(app)
            except (OSError, ValueError):
                continue
        return None
    if choice in ICON_APPS:
        app = installed_app(choice)
        if not app:
            raise ValueError(f"The {choice} app is not installed. Use --icon auto or a .icns path.")
        return app_icon(app)
    icon = Path(choice).expanduser().resolve()
    if icon.suffix.lower() != ".icns" or not icon.is_file():
        raise ValueError("--icon must be auto, claude, iterm, terminal, none, or an existing .icns file.")
    return icon


def build_app(destination, icon):
    if destination.exists():
        raise ValueError(f"Refusing to overwrite an existing app: {destination}")
    # Without the tools, xcrun would open a system install dialog instead of failing.
    if subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True).returncode != 0:
        raise ValueError("Building the notifier needs Apple's Command Line Tools. "
                         "Run `xcode-select --install`, then run setup again.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".agent-notifier-build-", dir=destination.parent) as temporary:
        app = Path(temporary) / destination.name
        macos = app / "Contents/MacOS"
        resources = app / "Contents/Resources"
        macos.mkdir(parents=True)
        resources.mkdir()
        run(["/usr/bin/xcrun", "clang", "-fobjc-arc", "-std=gnu11", "-Os",
             "-arch", "arm64", "-arch", "x86_64", "-mmacosx-version-min=10.14",
             "-framework", "Cocoa", "-framework", "UserNotifications",
             "-o", macos / "terminal-notifier", VENDOR / "main.m", VENDOR / "AppDelegate.m"])
        info = {
            "CFBundleDevelopmentRegion": "en",
            "CFBundleExecutable": "terminal-notifier",
            "CFBundleIdentifier": BUNDLE_ID,
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": "1",
            "LSMinimumSystemVersion": "10.14",
            "LSUIElement": True,
            "NSPrincipalClass": "NSApplication",
            "NSAppleEventsUsageDescription": "Select the iTerm tab and tmux pane of the Claude Code session when you click its notification.",
        }
        if icon:
            info["CFBundleIconFile"] = "icon"
            # Contents only: a system app's file flags cannot be copied.
            shutil.copyfile(icon, resources / "icon.icns")
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
        (app / "Contents/PkgInfo").write_bytes(b"APPL????")
        shutil.copyfile(VENDOR / "LICENSE.md", resources / "terminal-notifier-LICENSE.md")
        shutil.copyfile(VENDOR / "SOURCE.txt", resources / "SOURCE.txt")
        run(["/usr/bin/codesign", "--force", "--sign", "-", app])
        run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app])
        app.rename(destination)
    return destination


def validate_app(app):
    binary = app / "Contents/MacOS/terminal-notifier"
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError(f"Missing notifier executable in {app}.")
    if info.get("CFBundleName") != APP_NAME or not str(info.get("CFBundleShortVersionString", "")).startswith("3."):
        raise ValueError(f"{app} is not a compatible {APP_NAME} app; leaving it unchanged.")
    run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], capture_output=True)
    return binary, info


def write_if_changed(path, content, mode=0o600):
    if path.exists() and path.read_bytes() == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def iterm_installed():
    return installed_app("iterm") is not None


def install(args):
    if args.app.exists():
        print("Reusing", args.app)
    else:
        icon = choose_icon(args.icon)
        build_app(args.app, icon)
        print("Built", args.app, "with", f"the icon from {icon}" if icon else "the generic app icon")
    binary, info = validate_app(args.app)
    settings = {"schema_version": 1, "notifier": str(binary), "bundle_id": info["CFBundleIdentifier"]}
    write_if_changed(native.STATE_DIR / "settings.json", (json.dumps(settings, indent=2) + "\n").encode())
    run([REGISTER, "-f", args.app], capture_output=True)
    print("Settings:", native.STATE_DIR / "settings.json")
    if not iterm_installed():
        print("iTerm2 is not installed: notifications will appear, but clicking them will not focus a terminal.")
    print(f"Next: run `test`, and allow notifications for {APP_NAME} when macOS asks.")
    return 0


def diagnose(args):
    print("Platform:", sys.platform)
    print("Python:", sys.version.split()[0], sys.executable)
    print("State directory:", native.STATE_DIR)
    print("tmux:", native.find_binary("tmux") or "not installed (iTerm-only focus is available)")
    print("iTerm2:", "installed" if iterm_installed() else "not installed (click-to-focus is unavailable)")
    print("Notifier:", native.NOTIFIER)
    if not native.NOTIFIER.is_file():
        print("Native notifier: not installed. Hooks use plain AppleScript banners. Run install.")
        return 1
    validate_app(native.NOTIFIER.parents[2])
    sys.stdout.flush()  # keep these lines above the notifier's own report
    return subprocess.run([str(native.NOTIFIER), "-diagnose"]).returncode


def inspect_or_test(args):
    target = native.capture_claude_target(pid=args.claude_pid) if args.claude_pid else native.capture_target()
    if args.command == "inspect":
        print(json.dumps({"target": target, "resolved_iterm": native.resolve_target(target)}, indent=2))
        return 0
    if not native.NOTIFIER.is_file():
        raise ValueError("The native notifier is not installed. Run install first.")
    event = {"hook_event_name": "Stop", "session_id": "setup-test", "cwd": os.getcwd()}
    command = native.notification_args(event, "Click to return to this terminal and its exact tmux pane.", target)
    command[command.index("-title") + 1] = native.literal(native.AGENT + " · Notification test")
    # Test native delivery directly, without the AppleScript fallback hiding a failure.
    result = subprocess.run(command)
    if result.returncode == 0:
        print("Test sent. Check the icon, then click it; allow iTerm control if macOS asks.")
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install", "diagnose", "inspect", "test", "build"))
    parser.add_argument("--app", type=Path, default=native.DEFAULT_APP,
                        help="Notifier app location (default: %(default)s)")
    parser.add_argument("--icon", default="auto",
                        help="For new builds: auto (Claude, iTerm, then Terminal), claude, iterm, terminal, none, or a .icns path")
    parser.add_argument("--claude-pid", type=int,
                        help="For inspect/test: use this running Claude terminal process instead of the invoking shell")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise ValueError("These notifications require macOS.")
    args.app = args.app.expanduser().resolve()
    if args.command == "build":
        print(build_app(args.app, choose_icon(args.icon)))
        return 0
    if args.command == "install":
        return install(args)
    if args.command == "diagnose":
        return diagnose(args)
    return inspect_or_test(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("agent-notifier: " + str(exc), file=sys.stderr)
        raise SystemExit(1)
