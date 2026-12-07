# agent-notifier

A Claude Code plugin that shows a macOS notification when Claude finishes an
answer or needs your attention. Click the notification to return to the exact
iTerm2 tab and tmux pane that the session runs in.

The plugin is named `notifier`. It is not affiliated with Anthropic.

## What it does

- **Notifies once, for the final answer.** Other plugins' Stop hooks can keep
  Claude working after it tries to stop. This plugin waits for Claude Code's
  stop summary and stays silent when the turn continues.
- **Returns to the right place.** A click switches tmux to the originating
  pane, selects its iTerm2 tab and window, and brings that window to the
  current desktop. It then checks that this happened.
- **Never guesses.** If the Claude process, the tmux server or the pane has
  restarted since the notification, the click is refused instead of landing in
  some other terminal.
- **Also covers attention requests**, such as permission prompts. Idle and
  login notices, which repeat the answer notification, are dropped.
- **Stays on your Mac.** There is no network access, daemon, telemetry or
  downloaded binary. The code is about 800 lines of standard-library Python
  and a vendored copy of [terminal-notifier](https://github.com/julienXX/terminal-notifier),
  compiled on your machine.

## Requirements

- macOS and Claude Code.
- `python3` 3.9 or later on your `PATH`. The one that ships with Apple's
  Command Line Tools works. Without Python the hooks do nothing.
- For the icon and click-to-focus: Apple's Command Line Tools
  (`xcode-select --install`), to compile the notifier app once.
- For click-to-focus: iTerm2, alone or with local tmux.

In other terminals you still get notifications. Clicking them does not focus
a terminal.

## Install

In Claude Code:

```
/plugin marketplace add 2dvorak/agent-notifier
/plugin install notifier@agent-notifier
/reload-plugins
```

Or from a shell:

```sh
claude plugin marketplace add 2dvorak/agent-notifier
claude plugin install notifier@agent-notifier
```

Notifications start immediately as plain banners with a Script Editor icon.

## Set up the icon and click-to-focus

In Claude Code, run:

```
/notifier:setup
```

Claude then builds the notifier app, sends a test notification and helps with
the macOS prompts. To do it by hand, clone this repository and run:

```sh
python3 scripts/setup.py install    # build ~/Applications/Claude Notifications.app
python3 scripts/setup.py test       # send a test notification
python3 scripts/setup.py diagnose   # read-only check of app and permission
python3 scripts/setup.py inspect    # show where a click from this terminal would go
```

macOS asks twice, once each:

1. Allow notifications for **Claude Notifications**.
2. On the first click, allow **Claude Notifications** to control iTerm.

The app icon is copied from an app already installed on your Mac: Claude, then
iTerm2, then Terminal. Choose one with
`install --icon claude|iterm|terminal|none` or `--icon /path/to/icon.icns`. No
icon ships in this repository.

## How it works

`hooks/hooks.json` registers one command for the `Stop` and `Notification`
events. It does nothing on other operating systems.

On `Stop`, `scripts/hook.py` records which terminal the Claude process runs
in. It then starts a short detached helper, so Claude is not delayed. The
helper waits up to three seconds for the `stop_hook_summary` entry in the
session transcript. If that entry says another hook continued the turn, there
is no notification. If no entry appears, the notification is sent anyway.

The notification carries a command that runs `scripts/notify.py --focus` when
you click it. A copy of that file is kept outside the plugin directory, so
notifications delivered before a plugin update can still be clicked.

Files outside the plugin:

| Path | Content |
| --- | --- |
| `~/Applications/Claude Notifications.app` | The notifier app, built by setup |
| `~/Library/Application Support/agent-notifier/` | Click handler copy, settings, routing log |

## Limits

- Click-to-focus needs iTerm2. SSH-only clients, detached tmux sessions and
  iTerm's tmux control mode (`tmux -CC`) are not supported.
- Headless runs (`claude -p`) notify without a click action.
- The stop summary is an undocumented detail of the transcript. If a Claude
  Code update changes it, notifications still arrive, but they may also fire
  when another hook continues the turn.
- A second plugin or a `settings.json` hook that also notifies on `Stop` gives
  you two notifications. Remove one.

## Privacy

The notification shows up to 240 characters of Claude's answer, subject to
your macOS preview and lock-screen settings. The routing log
(`routing.jsonl`, capped at 256 KB) holds terminal identifiers and outcomes.
It never holds prompt or answer text.

## Troubleshooting

Run `/notifier:setup` and describe the problem, or run
`python3 scripts/setup.py diagnose`.

- **No notification:** check System Settings > Notifications > Claude
  Notifications, and Focus / Do Not Disturb.
- **Script Editor icon:** the notifier app is not built, or it failed to
  deliver. Run `install`, then `diagnose`.
- **Silencing:** turn off notifications for Claude Notifications in System
  Settings. The plugin then sends nothing, not even plain banners. Before the
  app is built there is no such switch: disable the plugin instead.
- **Click does nothing:** run `inspect` from that terminal and read the last
  lines of `routing.jsonl`. `focused` means success. Other entries name the
  step that failed.
- **Timing of Stop notifications:** start Claude with
  `AGENT_NOTIFIER_LOG=/tmp/notify.log` and read that file.

## Update and uninstall

```sh
claude plugin marketplace update agent-notifier
claude plugin update notifier@agent-notifier
claude plugin uninstall notifier@agent-notifier
```

Uninstalling the plugin leaves the app and the state directory, so that
delivered notifications stay clickable. Remove them with:

```sh
rm -rf ~/Applications/"Claude Notifications.app" \
       ~/Library/"Application Support"/agent-notifier
```

## Development

```sh
python3 -m unittest discover -s tests   # no notifications are sent
claude plugin validate .
claude --plugin-dir .                   # try the plugin for one session
```

Tests use a temporary state directory. Set `AGENT_NOTIFIER_HOME` to do
the same for manual runs. Users receive an update only when `version` in
`.claude-plugin/plugin.json` changes.

## Credits and license

MIT, see [LICENSE](LICENSE).

`vendor/terminal-notifier` is terminal-notifier 3.1.0, unmodified, by Eloy
Durán and Julien Blanchard, under the MIT license. Its license and source
revision are in that directory and are copied into the built app.
