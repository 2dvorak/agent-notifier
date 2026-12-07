---
name: notifier-setup
description: Set up or test Agent Notifier's native Codex completion banners and iTerm2 click-to-focus on macOS.
---

Locate `../../scripts/setup.py` relative to this skill. Run `python3 <setup.py> diagnose --host codex` to inspect this Codex profile. For a setup request, run `python3 <setup.py> install --host codex`, then `python3 <setup.py> test --host codex` in the intended terminal. The user approves notifications for Agent Notifier for Codex in macOS and reviews the plugin Stop hook in Codex `/hooks`.

A labeled test exercises native delivery. A subsequent Codex prompt exercises the hook. For an automatic click target, start the TUI in iTerm2 or a local attached tmux pane with `codex resume <session-uuid>`. Fresh conversations can show banners. Never guess a destination when terminal identity is ambiguous.
