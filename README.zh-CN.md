# voices-in-turn 1.0.3

**几个 Claude Code 会话同时朗读回复，声音会叠在一起。voices-in-turn 让它们排成一队，一个念完再念下一个，每个会话用自己的声音。**

需要 Claude Code 和 Python 3.9 或以上（只用标准库，不用装包），再加系统自带的语音（Windows、macOS 自带，Linux 装 espeak-ng）· [English](README.md) · [修改指南](docs/ADAPTING.zh-CN.md) · [手工检查](docs/MANUAL.zh-CN.md)

几个 Claude Code 会话共用一条朗读队列，按到达顺序播放。每个新会话轮流分一个声音，只在提示语语言的声音里轮，一个都没有才用别的语言的。声音不够时，12 小时内共用声音的会话先报文件夹名。程序不听麦克风、不改回复、不主动联网。

我们自己在用这种做法，放到 GitHub 上，有需要的可以看看。不常维护，不接改动提交。这一版从头重写，三个系统的引擎也是新写的，没经过我们长期使用。

## 安装和第一次使用

需要 Claude Code 和 Python 3.9 以上，只用标准库。把仓库放在本地，在仓库根目录启动一个会话。

```sh
claude --plugin-dir .
```

之后在别的目录开会话也要加载插件，把 `.` 换成插件目录的绝对路径。所有会话使用同一个数据目录。默认钩子调用 `python`。只有 `python3` 的系统，先把 `hooks/hooks.json` 三处命令开头的 `python -B` 改成 `python3 -B`，下文也用 `python3`。升级换目录后检查这个改动。Windows 可使用已加入 PATH 的 `pythonw.exe` 调用钩子以避免控制台窗口，终端命令仍用 `python`。

默认数据目录是 `~/.voices-in-turn`。如需更改，在启动所有会话和终端命令前把 `SESSION_READER_HOME` 设为同一绝对路径。第一次提交提示后，钩子会创建 `vit.py`，插件位置变了也会更新它。可在 shell 配置里取短名。

```sh
alias vit='python -B "$HOME/.voices-in-turn/vit.py"'
```

PowerShell 用下面这行。自定义目录时把路径换掉。

```powershell
function vit { python -B "$HOME/.voices-in-turn/vit.py" @args }
```

还没运行过钩子时，在仓库根目录用 `python -B reader.py status`。先检查声音和报错。Windows 用 System.Speech 和 SoundPlayer，macOS 用 say 和 afplay，Linux 需要 espeak-ng 及 aplay、paplay 或 ffplay。三者支持 PCM WAV。Windows 仅支持 WAV，其他格式在 macOS 取决于 afplay，在 Linux 需要 ffplay。没有中文声音时看 `status` 的安装提示。

## 终端命令

| 命令 | 作用 |
| --- | --- |
| `vit on` / `vit off` | 开启或立即停止并清空队列。关着时的消息不会补念。有队列文件删不掉时，`vit off` 会说明并以非零码退出，朗读照样关掉，那个文件以后也不念，除非 `state.json` 后来被删掉或坏了 |
| `vit skip` | 跳过当前一条，合成时也有效 |
| `vit replay` / `vit replay 12` | 重听最近一条文字或指定编号的文字，沿用原声音 |
| `vit dnd 30m` / `vit dnd off` | 立即免打扰或提前结束。支持 s、m、h、d，省略单位按分钟，最长 365 天 |
| `vit play "done.wav" --from build` | 复制声音文件排队，命令成功后可删原件。副本播放后删除，无法重听 |
| `vit say "完成了" --from build` | 过滤后排队朗读 |
| `vit list` / `vit list --json` | 查看当前处理项、等待项和历史的编号及来源 |
| `vit preview "reply.md"` | 查看 UTF-8 文件过滤结果，不播放 |
| `vit status` | 查看开关、免打扰结束时间、后台、引擎、声音、限流次数、配置错误、不起作用的设置、近期日志和上次检查后有无新日志 |

`say` 和 `play` 在关闭或免打扰时会说明原因并返回非零。相同来源十分钟内的相同请求只放一次。省略 `--from` 都算同一来源。每个来源、每个会话默认每小时各限 30 条，中途的话另算，也是这个数。命令成功表示已入队，实际播放错误看 `status`。没念成或只念了一部分的回复留在历史里，标着 `failed`，可以重听。

## 设置和朗读范围

可把 [config.example.json](config.example.json) 复制为数据目录下的 `config.json`，也可只写要改的键。程序不会改它。下一次读取即生效，格式错误时沿用上次有效配置，没有就用默认值。`disabled` 里不认识的规则名、`folders` 里没安装的声音（用系统声音时），`status` 会列出来。自定义命令的声音名没法检查。下面是一份局部配置，时段按本地时间，跨午夜也可以。文件夹写会话的完整工作目录，Windows 上斜杠方向和大小写不影响匹配。声音名从 `status` 复制。

```json
{
  "language": "zh",
  "quiet_hours": ["22:30-07:00"],
  "catch_up": false,
  "folders": {"C:/work/demo": "Microsoft Huihui Desktop"},
  "replace": {"SQL": "数据库查询语言"},
  "disabled": ["ids"]
}
```

免打扰默认略过会话回复，保留文字供重听，下次播放前报漏念条数。`catch_up` 设为 `true` 会按顺序补念，打断的会话回复从头开始。`dnd off` 也会解除当前每日时段。免打扰时新提交的外部请求直接拒绝。

默认只读结尾，优先用 Stop 的文字，缺失或为空时短暂重试记录。选择题前的解释整段读，最多等 10 秒，找不到就读问题。跳过子代理和注入通知本身。找不到记录唯一号时，同会话同文十秒内合并。要听中途的话，可在自己的 Claude Code 设置 `hooks.PreToolUse` 数组里追加下面的对象，把路径换成绝对路径。每次用工具都会多起进程。仅在记录里找到对应工具调用时读前文首句，最多 50 字。选择题仍由插件处理。

```json
{
  "matcher": ".*",
  "hooks": [{"type":"command","async":true,"command":"python -B \"/absolute/path/reader.py\" hook --middle"}]
}
```

下列规则名可放进 `disabled` 逐项关闭。`code` 忽略围栏代码，`inline` 忽略反引号里的命令和路径，`files` 去掉常见扩展名的文件名，中文文件名只留名字，`links` 留链接文字，`paths` 去路径和空括号，链接和路径碰到后面的中文就断开，相对路径要带扩展名，或有两个分隔符再加反斜杠、`src`、`_` 这类明显标志才算，`开/关`、`TCP/IP`、`mp3/wav/flac` 照念，`tags` 去已知标签，`tables` 报表格数据行数。`lists` 对超过五条的清单念前三条，再念最多三条带问号的，报余数，空行和缩进行算进上一条。`ids` 跳过包含至少四位数字、总长至少十位的字母数字混合串。`markup` 清标题、列表号、勾选框、引用、加粗、斜体和删除线标记并加停顿。`secrets` 去掉含「密码」「token」「API key」这类关键词的句子，提示一次。关键词后面有冒号、等号，或写成「密码是」，这一行余下的也去掉。这一行以这类写法结尾，或看不到像密码的内容，就把下一段、下一个列表、表格或代码块也去掉，前面没有这类结尾、又明显是普通句子的除外。代码块里有关键词就整块去掉。拿不准时宁可多删。`keywords` 写你自己要加的词，加在自带的词后面，自带的词不能单个去掉。`replace` 只改读音。`length` 在 `max_chars`（默认 5000）以内尽量按句截断，报剩余字数。过滤后空白就不读。

## 换引擎

例如 Linux 已安装 espeak-ng 时可直接用这份 `config.json` 测试自定义接口。只列能念你回复语言的声音，别的语言的声音可能把大半句跳过去。

```json
{
  "command": ["espeak-ng", "--stdin", "-b", "1", "-v", "{voice}", "-w", "{out}"],
  "voices": ["cmn", "cmn+f2"]
}
```

Windows 可以用这份，还是系统自带的声音，念得快一些。声音名换成 `status` 里列出的。

```json
{
  "command": ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "[Console]::InputEncoding=[Text.UTF8Encoding]::new($false); Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SelectVoice('{voice}'); $s.Rate=3; $s.SetOutputToWaveFile('{out}'); $s.Speak([Console]::In.ReadToEnd()); $s.Dispose()"],
  "voices": ["Microsoft Huihui Desktop"]
}
```

命令数组直接执行，不经 shell。标准输入为 UTF-8，必须写出 `{out}` 指定的 PCM WAV。`{voice}` 可选，不配置声音时请去掉声音参数，统一用默认声音。每段约 200 字，默认 `timeout` 为 60 秒。失败、空文件或时长异常会改用系统里提示语语言的第一个声音再试（文字含中文就用中文声音）。用系统声音时，刚失败的就是这个声音便不再试。最后还是失败就记日志并跳过这段。声音比里面的中文短太多时照放，并记一条可能漏念的日志。只配置你信任的本地程序。

## 限制、数据和协议

- 口令过滤是尽力过滤，不保证滤干净。它靠关键词和猜测，别当成安全措施，真密码别让 AI 打在回话里。提到「密码」却没给出来时，下一段若像普通句子会照念，夹在里面的纯汉字或普通单词的密码可能被念出来、存下来。仍可能漏的有，附近没有关键词的密钥，关键词被 Markdown 链接或少见的标签拆开的（如 `pass[word](url)`），写在关键词上面几行或另一条消息里的密码，隔了别的文字才出现的密码，中间有换行，或句末标点后面像普通文字的密码的后半截，以及上一行已经有像密码的内容、真密码却在下一行的。文件夹路径和会话编号不过滤。关闭该规则会保留原文。
- **最近回复会以明文保存在数据目录**。`queue/` 存待处理项，`switch.json` 存开关和免打扰时间，`state.json` 存声音、去重记录（每会话 200 条，闲置 12 小时后清掉）及历史（`history` 默认 50 条）。会话 30 天没动静，分到的声音也清掉。`state.json` 坏了，或查出内容格式不对，会改名 `state.bad` 留着，历史清空，开关和免打扰不受影响。不是每种写错的值都查得出来。`switch.json` 坏了就当关着，`status` 会说明，运行 `vit on` 恢复。它不见了而 1.0.3 存过的 `state.json` 还在，也一样。`state.json` 若是更早版本留下的就分不出来，会当开着。还有配置缓存、有限大小的日志、锁、启动器和临时音频。保护好整个目录。同一数据目录共用一把播放锁，不同用户或不同目录互不协调。
- 后台空闲约 30 秒退出。强杀会让声音一起停，可能丢当前一条，下次入队会重启，并清掉留下的临时声音。队列里一时读不了的文件会留着再试，约 30 秒后还读不了就先念后面的，以后也不再为它等。念完却删不掉文件的，重启后也不会再念，除非 `state.json` 同时也存不了，或者后来被删掉、坏了。路径、型号和 Markdown 识别依赖启发式规则，拿不准时会念出来，例如 `src/app`、`web/app/main`，以及没带文件名的路径里最后那个中文文件夹。用系统声音时，含中文的段落一律用中文声音，提示语设成英文也一样。没装中文声音时中文会漏念，并记日志。声音枚举成功不能保证设备实际能出声。
- 依赖 Claude Code 钩子和内部记录，升级可能要跟着改。本版按 Claude Code 2.1.355 的格式写，未核对在线文档或真实会话。没做「打字就停」，因为还不能可靠分清真人输入和自动通知。UserPromptSubmit 不执行停止操作。
- 1.0.3 的无声测试在 Windows 上用 Python 3.11 到 3.14 跑过。实际语音和 Claude Code 联调没试过。macOS、Linux 没试过。运行测试用 `python -B -m unittest discover -v`。

## 改动

1.0.3

- 带 `!`、`?`、`。` 的密码，或写在「密码：」下面几行的密码，不再念出半截或存进文件。关键词前后会比以前多删一些。
- 自带关键词加了 `private_key`、`access_key`、`pwd`。
- `keywords` 改为加在自带的词后面，不再整个替换。
- 别的程序正打开 `state.json`，或它一时存不了，不再丢回复。
- 队列文件一时读不了，也不再丢回复。一条坏的队列文件不再挡住后面的，读不了的也只让后面的等一次。
- 队列文件删不掉的，重启后或 `vit off` 之后不会再念出来。文件还在时 `state.json` 被删掉或坏了，仍会再念。
- 别的程序正打开队列文件时，`vit dnd` 也能把排着的会话回复都记成漏念。开了 `catch_up` 时不记漏念，结束后会补念。
- 回复里有半个表情符号，不再丢掉，也不再卡住队列。那个位置换成 `?`。
- `switch.json` 不见了，不再自己变回开启。
- `state.json` 是合法 JSON 但内容不对，现在也按坏了处理。
- 关键词中间夹着普通 HTML 标签，例如 `pass<b>word</b>`，也认得出来。
- 日志写不了或混进乱码时，朗读和 `status` 不再停掉。
- 没念成的回复也留在历史里，只念了一部分的也标 `failed`。
- 连用两次 `vit dnd off`，不会再回到每日免打扰。
- 中途的话不再用光回复的每小时次数。
- `vit dnd` 不接受超过 365 天。以前写得过大会让朗读一直关着。
- `status` 会指出不认识的规则名和没安装的声音。
- 限制写得更清楚，例子路径换成中性的，加了 `.gitignore`。

[MIT](LICENSE) · LICHAOWU
