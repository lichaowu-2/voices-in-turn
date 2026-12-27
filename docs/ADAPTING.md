# Adapting voices-in-turn

[中文版](ADAPTING.zh-CN.md) · [Usage](../README.md)

## Where to edit

- `.claude-plugin/plugin.json` identifies the plugin. `hooks/hooks.json` subscribes to Stop, AskUserQuestion and UserPromptSubmit. `reader.py` installs the launcher, queues events, dispatches terminal commands and owns the worker.
- `transcript.py` isolates JSONL parsing and retries. Recheck hook fields, main-turn boundaries, UUIDs and tool IDs against the installed Claude Code version before changing them. Prefer hook text if parsing fails.
- `storage.py` owns lock files, atomic state and queue writes, daily quiet periods, the separate switch file, validation and last-good settings. `config.example.json` supplies defaults. Add validation for new keys.
- `filters.py` runs pure speech rules in order. Add a named transformation to `speech` and test both languages in `tests/test_reader.py`. `private` finds the text to drop around a keyword. Redaction must also run before storing hook or transcript text. A redaction failure drops the item.
- `phrases.py` holds spoken prompts. Keep identical format fields in both languages. Add line breaks or punctuation for pauses.
- `engine.py` handles discovery, synthesis, WAV checks, child cancellation and playback. Try the README command interface before adding an adapter. Keep UTF-8 stdin, timeouts, interrupt checks and system fallback. `ordered` picks the voices that can read a language. `guard` makes child processes stop with the worker, through a job object on Windows and a small watcher process elsewhere.
- For folder overrides, map the hook `cwd` to a voice name under `folders`. On Windows use forward slashes or escape backslashes in JSON. `assign` controls rotation and shared voices.

## Invariants

Hooks never wait for transcripts or audio. Only the worker holding the shared output lock may play. Release it after the final queue check under the state lock. Ignore subagents. Turning the reader back on must leave off-period traffic discarded.

Run `python -B -m unittest discover -v` and follow the [manual checks](MANUAL.md) separately.

There is no stop-on-typing. To add it, first find a reliable way to tell a person typing from an automatic notification.
