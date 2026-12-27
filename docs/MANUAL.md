# Headphone checks · 1.0.3

[中文版](MANUAL.zh-CN.md)

Use headphones at low volume, two installed voices and two real Claude Code sessions with this plugin loaded. These checks produce sound. Nobody has run them yet.

- [ ] Check `vit status`. Run `vit on` and `vit dnd off`. Ask both sessions for distinct long prose replies at about the same time. Verify different voices, FIFO order and no overlap. Compare `vit list` with what you heard.
- [ ] While one reply plays and another waits, run `vit skip`. Only the first should stop. Repeat during synthesis.
- [ ] Run `vit replay` and `vit replay NUMBER`. Check the text and original voice.
- [ ] Run `vit dnd 1m` during speech. Verify immediate silence. Request another reply and try `vit say "test"` and `vit play sample.wav` with a local WAV. Check refusal, nonzero exit and the deadline in `vit status`.
- [ ] After expiry request another reply. Check the skipped count and replay the missed reply by number. Repeat with `vit dnd off` and with `catch_up` enabled to check ordered catch-up.
- [ ] Run `vit off`, request a reply, then run `vit on`. Verify no backlog. Record OS, Python, Claude Code and voice names with any failures.
