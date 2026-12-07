---
name: setup
description: Set up, test, or troubleshoot the notifier desktop notifications for Claude Code (native app icon, click-to-focus for iTerm2 and tmux). Use when the user asks to set up these notifications, or reports a missing notification, a missing icon, or a click that lands in the wrong place.
---

# notifier setup and troubleshooting

The plugin's `Stop` and `Notification` hooks already send plain banners. Setup
builds a small native notifier app, which adds an icon and a click action that
returns to the originating iTerm2 tab and tmux pane.

The helper is `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/setup.py" <command>`. Run
it from the user's terminal session, because `inspect` and `test` read that
terminal's environment.

## Set up

1. Run `diagnose`. It is read-only and sends nothing. It reports Python, tmux,
   iTerm2, the state directory and the notifier app.
2. Run `install`. It compiles the vendored terminal-notifier source into
   `~/Applications/Claude Notifications.app` and signs it ad hoc. An existing
   compatible app is reused unchanged, so its macOS permission is kept.
   - A new build needs Apple's Command Line Tools. If the helper says they are
     missing, ask the user to run `xcode-select --install`. Do not run it for
     them: it opens a system dialog.
   - The icon is copied from an app installed on this Mac: Claude, then
     iTerm2, then Terminal. Pass `--icon claude|iterm|terminal|none` or
     `--icon /path/icon.icns` if the user asks for a specific one. An icon
     choice only applies to a new build.
3. Run `test`. It sends one labeled test notification. On a new install, macOS
   asks to allow notifications for **Claude Notifications**, and on the first
   click it asks to let that app control iTerm. Ask the user to allow both.
4. Ask the user to click the test notification and confirm that the icon is
   right and that the click returned to this terminal. A successful send does
   not prove the click works.

## Troubleshoot

- No notification at all: run `diagnose`. If macOS denies the app, the user
  enables it under System Settings > Notifications > Claude Notifications.
  Check Focus / Do Not Disturb. Never reset the macOS permission databases.
- Plain banner with a Script Editor icon: the native app is missing or failed
  to deliver. Run `diagnose`, then `install`. When the user has turned off
  notifications for the app in System Settings, the hooks send nothing at all;
  that is the supported way to silence them.
- Click does nothing or lands in the wrong place: run `inspect` from the
  affected terminal. It resolves the pane to an iTerm2 session without changing
  focus. For another terminal, find its Claude process ID and pass
  `--claude-pid <PID>` to `inspect` or `test`.
- The routing log is
  `~/Library/Application Support/agent-notifier/routing.jsonl`. It holds
  identifiers and outcomes, never message text. A click that worked ends in a
  `focused` entry with `window_on_screen` and `app_frontmost` true.
  `capture_failed`, `focus_mismatch` and `window_focus_failed` name the step
  that failed.

## Limits to state plainly

- Click-to-focus supports iTerm2, alone or with local tmux attached to it.
  In other terminals the notification still appears, but a click does not
  focus anything. SSH-only clients, detached tmux sessions and iTerm's tmux
  control mode (`tmux -CC`) are not supported either.
- A click is refused when the Claude process, tmux server or pane has
  restarted since the notification. The next notification works. Do not weaken
  that check to make an old notification click through.
- The hook suppresses a completion notification when another Stop hook keeps
  Claude working. It reads the transcript's `stop_hook_summary` entry, which is
  not a documented interface. If completions stop arriving or arrive early
  after a Claude Code update, set `AGENT_NOTIFIER_LOG=/tmp/notify.log`
  before starting Claude and read that log.
- Do not start a billable Claude session only to test notifications. `test`
  and `inspect` cover delivery and routing.
