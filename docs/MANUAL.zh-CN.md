# 耳机手工检查单 · 1.0.3

[English](MANUAL.md)

戴好耳机，调低音量，准备两个已安装的声音、两个加载本插件的真实 Claude Code 会话。以下操作会出声，目前还没有人照着做过。

- [ ] 查 `vit status`，运行 `vit on` 和 `vit dnd off`。让两个会话几乎同时各写一篇内容不同的长文。确认声音分得开、先来先念、不叠音，对照 `vit list` 核对顺序。
- [ ] 一条在念、一条在等时运行 `vit skip`。确认只停第一条，第二条接着念。合成时再试一次。
- [ ] 运行 `vit replay` 和 `vit replay 编号`，核对文字和原声音。
- [ ] 朗读时运行 `vit dnd 1m`，确认立即安静。让会话再回复一次，试 `vit say "测试"` 和 `vit play sample.wav`（准备本地 WAV），核对拒绝原因、非零返回值和 `vit status` 截止时间。
- [ ] 到期后再要一条回复，核对漏念条数并按编号重听。再试 `vit dnd off` 提前结束，开启 `catch_up` 检查按顺序补念。
- [ ] 运行 `vit off`，让会话回复，再运行 `vit on`，确认没有补念。若出错记下系统、Python、Claude Code 版本和声音名。
