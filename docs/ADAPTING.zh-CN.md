# 修改 voices-in-turn

[English](ADAPTING.md) · [使用说明](../README.zh-CN.md)

## 常改的地方

- `.claude-plugin/plugin.json` 标识插件。`hooks/hooks.json` 订阅 Stop、选择题和 UserPromptSubmit。`reader.py` 安装启动器、收钩子、处理终端命令并运行后台队列。
- `transcript.py` 集中解析 JSONL 和重试。升级 Claude Code 时先核对钩子字段、主会话边界、行 UUID 和工具调用号。解析失败优先退回钩子文字。
- `storage.py` 管锁、原子写入、每日免打扰、单独存的开关文件、配置校验和上次有效配置。`config.example.json` 是默认值。加键时同步加校验。
- `filters.py` 的纯函数 `speech` 按顺序执行具名规则。加规则时在 `tests/test_reader.py` 写中英文用例。关键词前后删到哪里由 `private` 决定。钩子和记录文字落盘前都要先做口令过滤，该规则出错就丢弃整条。
- `phrases.py` 集中放提示语，两种语言的格式参数要一致。标点和换行可控制停顿。
- `engine.py` 管声音枚举、合成、WAV 检查、取消子进程和播放。先试说明里的自定义命令接口。改适配器时保留 UTF-8 标准输入、超时、打断检查和系统回退。`ordered` 挑能念某种语言的声音。`guard` 让子进程跟着后台一起停，Windows 用作业对象，别的系统用一个小看守进程。
- 按文件夹选声音时，把钩子的完整 `cwd` 和声音名写成 `folders` 里的一对键值。Windows 可以写正斜杠，写反斜杠要在 JSON 里转义。轮换与重名判断在 `assign`。

## 不能动的几条

钩子不能等记录和声音，不能挡会话。全机共用一把出声锁，只有拿到锁的后台能播放。退出时在状态锁内最后检查队列再释放出声锁。子代理不念。关了再开不能补念关着期间的内容。

运行 `python -B -m unittest discover -v`，另按[手工检查单](MANUAL.zh-CN.md)检查。

没做「打字就停」。想自己加，先找到能可靠分清真人输入和自动通知的办法。
