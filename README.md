# agent-notifier

Get a macOS notification when Codex CLI or Claude Code finishes an answer.
In iTerm2, clicking the banner can return you to the tab or tmux pane where
you started the session. Claude Code also notifies when it needs your attention.

The plugin is named `notifier`. It is independent of Anthropic and OpenAI.

## What it does

- **Waits for Claude Code’s final answer.** Other plugins' Stop hooks can keep
  Claude working after it tries to stop. This plugin waits for Claude Code's
  stop summary and stays silent when the turn continues.
- **Returns to the right place.** A click switches tmux to the originating
  pane, selects its iTerm2 tab and window, and brings that window to the
  current desktop. It then checks that this happened.
- **Never guesses.** If the Claude process, the tmux server or the pane has
  restarted since the notification, the click is refused instead of landing in
  some other terminal.
- **Also covers Claude Code attention requests**, such as permission prompts. Idle and
  login notices, which repeat the answer notification, are dropped.
- **Stays on your Mac.** There is no network access, daemon, telemetry or
  downloaded binary. It uses standard-library Python
  and a vendored copy of [terminal-notifier](https://github.com/julienXX/terminal-notifier),
  compiled on your machine.

## Requirements

- macOS with Codex CLI or Claude Code.
- `python3` 3.9 or later on your `PATH`. The one that ships with Apple's
  Command Line Tools works. Without Python the hooks do nothing.
- For the icon and click-to-focus: Apple's Command Line Tools
  (`xcode-select --install`), to compile the notifier app once.
- For click-to-focus: iTerm2, alone or with local tmux.

In other terminals you still get notifications. Clicking them does not focus
a terminal.

## Install

### Codex CLI

Run these commands in a terminal:

```sh
codex plugin marketplace add 2dvorak/agent-notifier
codex plugin add notifier@agent-notifier
```

Start a new Codex session. Open `/hooks` and trust the plugin’s `Stop` hook.
Send a prompt to receive a completion banner. For the native icon and
click-to-focus, ask Codex to run `$notifier-setup`. Allow notifications for
**Agent Notifier for Codex** and approve iTerm2 control when prompted on the
first click.

For a clickable answer banner, open iTerm2 or a local tmux pane and launch
`codex resume <session-id>` with the conversation’s explicit UUID. A new
conversation or a resume through the picker still gets a banner. The hook
can attach a click action only when it finds exactly one terminal launched
with that UUID. Switching conversations inside a running TUI does not update
its launch arguments.

### Claude Code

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

## Set up the Claude Code icon and click-to-focus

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

Codex loads its own `Stop` hook from `hooks/codex.json`. It sends a preview
of the last assistant message. For an explicitly resumed session, it matches
the event’s session ID to a local Codex process and checks its terminal. On
click, it checks the process and destination again before switching panes.

For Claude Code, `hooks/hooks.json` registers one command for the `Stop` and `Notification`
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
| `~/Library/Application Support/agent-notifier/` | Claude Code click handler, settings and routing log |
| `~/Applications/Agent Notifier for Codex.app` | Codex notifier app, built by setup |
| `$CODEX_HOME/notification-support/agent-notifier/` | Codex click handler, settings and routing log (`CODEX_HOME` defaults to `~/.codex`) |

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

The notification shows up to 240 characters of the answer, subject to
your macOS preview and lock-screen settings. The routing log
(`routing.jsonl`, capped at 256 KB) holds terminal identifiers and outcomes.
It never holds prompt or answer text.

## Troubleshooting

In Codex, run `$notifier-setup`. From a clone, use
`python3 scripts/setup.py diagnose --host codex`. To check the destination
for a running conversation, use
`python3 scripts/setup.py inspect --host codex --session-id <session-id>`.
The setup test targets the invoking terminal by default.

In Claude Code, run `/notifier:setup` or `python3 scripts/setup.py diagnose`.

- **No notification:** check System Settings > Notifications for the notifier app
  and check Focus / Do Not Disturb.
- **Script Editor icon:** the notifier app is not built, or it failed to
  deliver. Run `install`, then `diagnose`.
- **Silencing:** turn off notifications for the notifier app in System
  Settings. The plugin then sends nothing, not even plain banners. Before the
  app is built there is no such switch: disable the plugin instead.
- **Click does nothing:** run `inspect` from that terminal and read the last
  lines of `routing.jsonl`. `focused` means success. Other entries name the
  step that failed.
- **Timing of Stop notifications:** start Claude with
  `AGENT_NOTIFIER_LOG=/tmp/notify.log` and read that file.

## Update and uninstall

For Codex, run `codex plugin marketplace upgrade agent-notifier` and
`codex plugin add notifier@agent-notifier` to install the updated plugin.
To uninstall, run `codex plugin remove notifier@agent-notifier`. The app and
state directory listed above can be removed separately.

For Claude Code:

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
