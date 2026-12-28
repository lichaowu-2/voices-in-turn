# voices-in-turn 1.0.3

**Several Claude Code sessions reading replies aloud at once just talk over each other. voices-in-turn puts them in one queue, so you hear them one after another, each session in its own voice.**

Needs Claude Code and Python 3.9+ (standard library only, nothing to install), plus the system's speech tools (built in on Windows and macOS, espeak-ng on Linux) · [中文说明](README.zh-CN.md) · [Adapting](docs/ADAPTING.md) · [Manual checks](docs/MANUAL.md)

Claude Code sessions share a first-in, first-out speech queue. Each session keeps a voice, assigned in rotation among the installed voices for the prompt language. Voices for other languages are used only when there are none. Sessions sharing a voice within 12 hours announce their folder first. The reader doesn't use the microphone, change replies or initiate network requests.

We use this approach ourselves and put it on GitHub for anyone who finds it useful. Maintenance is occasional. We don't accept pull requests. This release and all three system adapters are new implementations. We haven't used this version long term.

## Install

Use Claude Code and Python 3.9 or newer. Only the standard library is required for Python. Start Claude Code from the local repository directory.

```sh
claude --plugin-dir .
```

Load the plugin in each session. From other directories replace `.` with the absolute plugin directory. If you only have `python3`, change all three `python -B` prefixes in `hooks/hooks.json` to `python3 -B` and use `python3` below. Check that change again after upgrades. On Windows you can use `pythonw.exe` on PATH for the hooks to avoid console windows. Use `python` in the terminal.

By default data lives under `~/.voices-in-turn`. To move it, set `SESSION_READER_HOME` to the same absolute directory for every session and terminal before starting them. The first prompt hook installs `vit.py` there. Hooks refresh the launcher when the plugin moves. Add a short name to your shell profile, adjusting the path if needed.

```sh
alias vit='python -B "$HOME/.voices-in-turn/vit.py"'
```

For PowerShell use

```powershell
function vit { python -B "$HOME/.voices-in-turn/vit.py" @args }
```

Before the first hook, run `python -B reader.py status` in this repository. Check voices and errors. Windows uses System.Speech and SoundPlayer, macOS uses say and afplay, Linux needs espeak-ng plus aplay, paplay or ffplay. All three target PCM WAV. Windows accepts WAV only. Other formats require afplay support on macOS or ffplay on Linux. See `status` for Chinese voice installation guidance.

## Terminal commands

| Command | Effect |
| --- | --- |
| `vit on` / `vit off` | Enable or stop immediately and clear the queue. Messages received while off stay skipped. If a queue file can't be removed, `vit off` says so and exits nonzero. The reader is off all the same and won't read that file later, unless `state.json` is deleted or damaged |
| `vit skip` | Skip the current item, including during synthesis |
| `vit replay` / `vit replay 12` | Repeat the latest text or a history number with its saved voice |
| `vit dnd 30m` / `vit dnd off` | Stop for a duration or end quiet time early. Use s, m, h, d or bare minutes, at most 365 days |
| `vit play "done.wav" --from build` | Queue a copy. You can delete the original on success. Copies expire after playback and can't be replayed |
| `vit say "Done" --from build` | Queue filtered text |
| `vit list` / `vit list --json` | Show current work, pending jobs and history with numbers and sources |
| `vit preview "reply.md"` | Print filtered UTF-8 text silently |
| `vit status` | Show switch, quiet deadline, worker, engine, voices, rate limits, configuration errors, settings that have no effect, recent log and whether it changed since last check |

During quiet time or while off, `say` and `play` explain why playback was refused and exit nonzero. Identical requests from one source are suppressed for ten minutes. Requests without `--from` share one source. Each source and each session gets 30 items per hour by default. Intermediate updates have a separate allowance of the same size. Success means queued. Check `status` for later playback failures. A reply that could not be spoken, or only in part, stays in the history, marked `failed`, and can be replayed.

## Configure speech

Copy [config.example.json](config.example.json) to `config.json` in the data directory or supply only the keys you want. The reader never edits this file. Changes apply on the next read. Invalid settings fall back to the last valid configuration or the defaults. `status` lists unknown rule names in `disabled` and, with system voices, `folders` voices that aren't installed. It can't check voice names for a custom command. Prompts default to Chinese. This example selects English, local quiet hours across midnight and a folder voice. Give the full working directory of the session and a voice listed by `status`. On Windows, slash direction and letter case don't matter.

```json
{
  "language": "en",
  "quiet_hours": ["22:30-07:00"],
  "catch_up": false,
  "folders": {"/Users/me/work": "Samantha"},
  "replace": {"SQL": "sequel"},
  "disabled": ["ids"]
}
```

Quiet time saves skipped session replies for replay and announces the count before the next playback. With `catch_up` set to `true`, replies resume in order, restarting an interrupted reply from the beginning. `dnd off` also ends the current daily interval. New external requests are refused during quiet time.

By default only the closing reply is read. Stop text takes priority, with brief transcript retries if absent or empty. Before a question the reader waits up to ten seconds for the full explanation, then falls back to the question. Subagents and injected notifications themselves are ignored. Without a record ID, identical text in one session is merged within ten seconds.

To hear intermediate updates, append this object to `hooks.PreToolUse` in your own Claude Code settings and edit the absolute path. Each tool use will start an extra process. Only text followed by the matching tool call qualifies. The first sentence is limited to 50 characters. The plugin still handles questions.

```json
{
  "matcher": ".*",
  "hooks": [{"type":"command","async":true,"command":"python -B \"/absolute/path/reader.py\" hook --middle"}]
}
```

Put individual rule names in `disabled` to turn them off.

| Rule | Default |
| --- | --- |
| `code`, `inline` | Skip fenced code and command-like or path-like inline code |
| `files`, `links`, `paths`, `tags` | Keep Chinese filename stems and link labels. Drop other filenames with common extensions, paths, empty brackets and recognized tags. A link or path ends where Chinese text begins. A relative path needs a file extension, or two separators plus a clear sign such as a backslash, `src` or `_`, so `and/or`, `TCP/IP` and `mp3/wav/flac` are read |
| `tables`, `lists` | Count table data rows. For lists over five items read three, up to three further questions and the remaining count. Blank lines and indented lines belong to the item above |
| `ids`, `markup` | Skip mixed alphanumeric IDs of ten or more characters with at least four digits. Strip heading, list, checkbox, quote, bold, italic and strikethrough markers and add pauses |
| `secrets` | Drop sentences containing a keyword such as `password`, `token` or `API key` before storage and warn once. After a colon, equals sign or "password is" the rest of the line goes too. If the line ends that way or shows nothing like a password, the next paragraph, list, table or code block goes as well, unless it is plainly ordinary prose with no such ending before it. A code block with a keyword is dropped whole. In doubt it drops too much. `keywords` adds your own words to the built-in ones, which can't be removed one by one |
| `replace`, `length` | Apply pronunciation substitutions. Cut near a sentence boundary by `max_chars` (5000 by default) and announce remaining length |

Empty results are silent.

## Change engines

On Linux with espeak-ng installed, try this custom adapter configuration. List only voices that can read your replies. A voice for another language may skip most of the text.

```json
{
  "command": ["espeak-ng", "--stdin", "-b", "1", "-v", "{voice}", "-w", "{out}"],
  "voices": ["en-us", "en-gb"]
}
```

On Windows this one uses the built-in voices at a faster rate. Replace the voice with one listed by `status`.

```json
{
  "command": ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "[Console]::InputEncoding=[Text.UTF8Encoding]::new($false); Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SelectVoice('{voice}'); $s.Rate=3; $s.SetOutputToWaveFile('{out}'); $s.Speak([Console]::In.ReadToEnd()); $s.Dispose()"],
  "voices": ["Microsoft Zira Desktop"]
}
```

Arguments go directly to the executable without a shell. Read UTF-8 from stdin and write PCM WAV to `{out}`. To use one default voice omit the voice option and `{voice}`. Segments are about 200 characters. The default `timeout` is 60 seconds. Failed, empty or excessively long output triggers a retry with the first system voice for the prompt language, or a Chinese voice if the text contains Chinese. With system voices there is no retry if that is the voice that just failed. A final failure logs and skips that segment. Audio far too short for its Chinese text is played and logged as probably incomplete. Only configure trusted local programs.

## Limits and stored data

- The password filter does its best and guarantees nothing. It works on keywords and guesses. Don't rely on it for security, and don't let the assistant write real passwords in its replies. When a reply mentions a password without giving it and the next paragraph looks like ordinary prose, that paragraph is read, so a password made only of ordinary words or Chinese characters inside it can be read and saved. It can still miss a key without a keyword nearby, a keyword split up by a Markdown link or an unusual tag, as in `pass[word](url)`, a password on a line above the keyword or in a different message, one that comes further down after other text, the later part of one that contains a line break, or a sentence end followed by plain words, and one that follows a line which already shows something like a password. Folder paths and session IDs aren't filtered. Disabling the rule allows raw text to be saved.
- **Recent replies are stored in plaintext.** Protect the entire data folder. It contains `queue/`, `switch.json` with the on/off switch and quiet time, `state.json` with voices, identities and recent history (`history` defaults to 50), cached settings, bounded logs, locks, the launcher and temporary audio. Identities are limited to 200 per session and dropped after 12 idle hours, voices after 30 idle days. If `state.json` is damaged, or the reader notices contents of the wrong form, it's kept as `state.bad` and history starts over, while the switch and quiet time stay. Not every wrong value is noticed. If `switch.json` is damaged, the reader stays off until `vit on`, and `status` says so. The same goes if it's missing while a `state.json` saved by 1.0.3 is still there. With one from an older version the reader can't tell and turns on. One playback lock coordinates all sessions sharing this directory. Separate accounts or directories don't coordinate.
- The worker exits after about 30 idle seconds. Killing it stops the sound and may lose the active item. New work starts it again and removes leftover temporary sound. A queue file that can't be read for the moment is kept and tried again. After about 30 seconds later ones go first, and nothing waits for that file again. A finished item whose file can't be removed isn't played again, not even after a restart. This can still happen if `state.json` can't be saved at the same time, or is deleted or damaged later. Path, model number and Markdown detection use heuristics. When in doubt text is read, for example `src/app`, `web/app/main` and the last Chinese folder of a path without a file name. With system voices, a segment containing Chinese always uses a Chinese voice, even with English prompts. Without one the Chinese is skipped and logged. Voice enumeration can't verify audible output.
- Claude Code hook and private transcript changes may require updates. This version is written for the formats of Claude Code 2.1.355. Live sessions and online documentation haven't been checked. UserPromptSubmit does nothing to playback. There is no stop-on-typing, because the reader can't yet reliably tell a person typing from an automatic notification.
- Silent tests of 1.0.3 ran on Windows with Python 3.11 to 3.14. Live audio and Claude Code integration are untested. macOS and Linux are untested. Run `python -B -m unittest discover -v` for the offline suite.

## Changes

1.0.3

- Passwords containing `!`, `?` or `。`, or standing on the lines after their label, are no longer half read aloud and saved. The filter now drops more text around a keyword.
- New built-in keywords `private_key`, `access_key` and `pwd`.
- `keywords` now adds to the built-in words instead of replacing them.
- Replies are no longer lost when another program has `state.json` open or it can't be saved for a while.
- The same goes for a queue file that can't be read for a moment. One bad queue entry no longer stops the rest, and an unreadable one holds them up only once.
- An item whose queue file can't be removed is no longer played again after a restart or after `vit off`. It still is if `state.json` is deleted or damaged while the file is there.
- `vit dnd` marks all queued session replies as skipped, even if another program has a queue file open. With `catch_up` on they are not marked and are read afterwards.
- Replies containing half an emoji are no longer lost and no longer stop the queue. A `?` takes its place.
- The reader no longer turns itself on when `switch.json` goes missing.
- `state.json` with valid JSON but wrong contents is now treated as damaged too.
- Keywords with ordinary HTML tags inside, such as `pass<b>word</b>`, are recognized.
- A log that can't be written or contains odd bytes no longer stops the reader or `status`.
- Replies that fail to play, even in part, are kept in the history and marked `failed`.
- A second `vit dnd off` no longer brings the daily quiet time back.
- Intermediate updates no longer use up the hourly allowance for replies.
- `vit dnd` refuses more than 365 days. A huge value used to switch the reader off.
- `status` reports unknown rule names and voices that aren't installed.
- Clearer notes on limits, neutral example paths and a `.gitignore`.

[MIT](LICENSE) · LICHAOWU
