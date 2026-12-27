import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave

import engine
import filters
import reader
import storage
from storage import Store, quiet_until
from datetime import datetime


def wav(path):
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 8000, 0, "NONE", ""))
        out.writeframes(bytes(1600))


class Filters(unittest.TestCase):
    def test_bilingual(self):
        for language, word, prompt, more, tail in (
                ("en", "hello", "2 rows", "2 more", "characters remain"),
                ("zh", "你好", "共 2 行", "还有 2 条", "后面还有约")):
            def read(text, **options):
                return filters.speech(text, dict(language=language, **options))
            ticks = chr(96)
            fence = ticks*3
            self.assertEqual(read(fence+"py\nprint(1)\n"+fence), "")
            self.assertIn(word, read(fence+"py\r\nprint(1)\r\n"+fence+"\r\n"+word))
            self.assertIn("screen" if language=="en" else "屏幕",
                          read(fence+"\ntoken hidden\n"+fence))
            self.assertIn(word, read(ticks+word+ticks))
            self.assertEqual(read(ticks+"git status"+ticks), "")
            self.assertEqual(read("notes.py"), "")
            self.assertIn("说明", read("说明.txt"))
            self.assertNotIn("https", read("["+word+"](https://example.org)"))
            for path in ("C:\\tmp\\file.txt", "/Users/x/data", "/home/me/test", "~/bin/tool"):
                self.assertEqual(read(word+" ("+path+")"), read(word))
            self.assertIn(prompt, read("| a | b |\n|---|---|\n|a|b|\n|c|d|"))
            result = read("\n".join("- "+x for x in [word, "two", "three", "omit", "why?", "what?", "when?", "who?"]))
            self.assertIn(more, result)
            self.assertIn("when?", result)
            self.assertNotIn("who", result)
            self.assertNotIn("omit", result)
            self.assertEqual(read("ab1234defg"), "")
            self.assertIn("2026-12-24", read("2026-12-24 RTX4090"))
            self.assertIn("RTX4090", read("RTX4090"))
            self.assertIn("GeForce4090", read("GeForce4090"))
            self.assertIn("\n", read("# **"+word+"**\n1. next"))
            self.assertNotIn("**", read("# **"+word+"**"))
            self.assertIn("a<b", read("a<b <strong>"+word+"</strong>"))
            self.assertIn("a<b and c>d", read("a<b and c>d"))
            self.assertIn("2026/12/24", read("2026/12/24"))
            self.assertNotIn("foo.txt", read("See foo.txt."))
            self.assertIn(tail, read(word+"。abcdefghijk", max_chars=7))
            self.assertNotIn("abc", read(word+"。abcdefghijk", max_chars=7))
            self.assertIn("ok", read(word, replace={word:"ok"}))
            self.assertIn("notes.py", read("notes.py", disabled=["files"]))
            private = read("API key abc。密码 xyz。"+word)
            self.assertNotIn("abc", private)
            self.assertNotIn("xyz", private)
            self.assertEqual(private.count("screen" if language == "en" else "屏幕"), 1)

    def test_slashes(self):
        for text in ("支持/不支持都行，开/关在右上角。", "测试通过 3/4，A/B 对比和 TCP/IP 照旧。",
                     "Use and/or here.", "是/否/取消。", "Windows/macOS/Linux。", "第1/2/3步。"):
            self.assertEqual(filters.speech(text), text)
        for text, expected in (("改了src/app/main.py这个文件", "改了这个文件。"),
                               ("见 tests/unit/helpers 好", "见 好。"), ("见 src/组件/按钮.tsx 好", "见 好。"),
                               ("见 资料/说明.txt 好", "见 好。"), ("见 app\\main.py 好", "见 好。"),
                               ("放在/home/me/test 里", "放在 里。"), ("**是**/**否**", "是/否。"),
                               ("请把最后的结论写进文档/说明.txt。", "请把最后的结论写进文档/说明。")):
            self.assertEqual(filters.speech(text), expected)

    def test_text_right_after_links_and_paths(self):
        for text, expected in (
                ("打开http://localhost:3000就能看到新页面，登录框在右上角。", "打开就能看到新页面，登录框在右上角。"),
                ("https://a.com/x；后面要念。", "后面要念。"), ("https://a.com/x,然后继续", "然后继续。"),
                ("见https://a.com/x(说明)然后", "见(说明)然后。"), ("见 https://a.com/b_(c) 好", "见 好。"),
                ("<https://a.com/x> 好", "好。"), ("见 https://a.com/x. Next", "见. Next。"),
                ("把 /etc/hosts改了，重启。", "把 改了，重启。"), ("文件在C:/work/demo.txt里面，改好。", "文件在里面，改好。"),
                ("看/tmp/a.log和/tmp/b.log的区别", "看和的区别。"), ("把C:\\a和D:\\b合并", "把和合并。"),
                ("/usr/bin里的开/关", "里的开/关。"),
                # Real Chinese paths still go. An unclear last part is read.
                ("在D:\\ABC项目\\文档\\说明.docx，看", "在，看。"), ("在 D:/项目/稿子/终稿.docx里", "在 里。"),
                ("放在D:\\项目\\稿子里，好", "放在稿子里，好。"), ("支持 /不支持", "支持 /不支持。")):
            self.assertEqual(filters.speech(text), expected)
        start = time.monotonic()
        for text in ("C:/" + "项目a/"*3000, "https://a.b/" + "(a"*3000, "/a" + "项.a"*3000, "a/"*3000):
            filters.speech(text)
        self.assertLess(time.monotonic()-start, 5)

    def test_words_joined_by_slashes(self):
        for text in ("windows/macos/linux。", "yes/no/cancel。", "支持 mp3/wav/flac 格式。", "read/write/execute。",
                     "GPT-5/Claude/Gemini 对比。", "v1.0/v1.1/v2.0。", "支持 .mp3/.wav 格式。"):
            self.assertEqual(filters.speech(text), text)
        for text in ("见 src/app/Button 好", "见 github.com/foo/bar 好", "见 a/b_c/d 好", "见 foo/bar/baz/ 好",
                     "见 app\\ui\\main 好", "见 .github/workflows 好"):
            self.assertIn(filters.speech(text), ("见 好。", "见 / 好。"))

    def test_words_that_look_like_files(self):
        text = "例如 e.g. this, the U.S. and claude.ai and Node.js."
        self.assertEqual(filters.speech(text), text)
        self.assertEqual(filters.speech("a main.c b notes.MD c x.tar.gz d"), "a b c d。")

    def test_loose_lists(self):
        for gap in ("\n\n", "\n  detail\n", "\n\n  detail\n\n"):
            text = gap.join(f"{i}. item{i}" for i in range(1, 8)) + "\n\nend"
            result = filters.speech(text, {"language": "en"})
            self.assertIn("item3", result)
            self.assertNotIn("item4", result)
            self.assertIn("4 more", result)
            self.assertIn("end", result)
        question = "\n".join(f"- item{i}\n  {'why?' if i == 6 else 'detail'}" for i in range(1, 8))
        self.assertIn("item6.\nwhy?", filters.speech(question, {"language": "en"}))
        self.assertNotIn("more", filters.speech("\n\n".join(["- a"]*5), {"language": "en"}))

    def test_quoted_code(self):
        fence = chr(96)*3
        self.assertEqual(filters.speech(f"> 引用\n> {fence}py\n> print(1)\n> {fence}\n> 后文"), "引用。\n后文。")
        self.assertEqual(filters.speech(f"> {fence}\n> print(1)\n\n后文"), "后文。")

    def test_marks_and_timestamps(self):
        self.assertEqual(filters.speech("- [x] 做完\n- [ ] ~~没做~~ *重点* _字_"), "做完。\n没做 重点 字。")
        for text in ("2*3*4 snake_case_name。", "时间 20261224T1530。"):
            self.assertEqual(filters.speech(text), text)

    SECRETS = ("Abc!123xyz", "Abc?123xyz", "S3cr!t-99", "ab。c1d2", "Zq9 wx7! kk8. mm5", "x9？y8。z7", "x9！y8",
               "a1\"b2'c3!d4", "S3cr`t-99q", "ab! cd99", "ab. cd99", "hunter2")
    SHAPES = (
        "密码：{}", "密码: {}。好了。", "**密码**：{}", "**密码：** {}", "密码是 {}", "密码是“{}”。", "密码 {}", "{} 是密码",
        "新的口令为{}，记住。", "密码 =\n{}", "The password is {} ok", "password={}", "Password: `{}`", "`{}` is the password",
        "API key -> {}", "API\u00a0key: {}", "API\nkey: {}", "api\\_key: {}", "**Pass**word: {}", "ＰＡＳＳＷＯＲＤ：{}",
        "private_key={}", "access_key={}", "pwd: {}",
        "密码：\n{}", "密码：\n\n{}", "密码：\r\n\r\n{}\r\n", "密码：\u2028{}", "密码：\r{}", "Password:\n\n{}",
        "**密码**：\n{}", "**密码**\n\n{}", "## 密码\n\n{}", "密码：<br>\n{}", "密码是：\n\n---\n\n{}",
        "密码如下：\n- {}", "密码如下\n\n1. {}\n\n2. {}", "密码：\n\n- 用户\n\n  {}", "- 密码：\n  - {}",
        "密码：\n```\n{}\n```", "密码：\n\n```txt\n\n{}\n\n{}\n```\n", "密码：\n说明\n```\n{}\n```",
        "~~~\npassword:\n\n  {}\n~~~", "密码：\n\n    {}\n\n    {}", "> 密码：\n>\n> {}", "密码：\n\n> {}\n>\n> {}", "密码：\n\n&nbsp;\n\n{}",
        "| 用户 | 密码 |\n|---|---|\n| root | {} |", "| 密码 | {} |",
        "密码在下面。\n{}", "Here is the password.\n\n{}", "密码：\n\n（注意大小写）\n\n{}", "账号密码：\n\nadmin\n\n{}",
        "The password for db01 is:\n{}", "-----BEGIN PRIVATE KEY-----\n{}\n-----END PRIVATE KEY-----")

    def leaks(self, secret, text):
        return [part for part in re.findall(r"[A-Za-z0-9]*\d[A-Za-z0-9]*", secret) if part in text]

    def test_whole_secret_goes(self):
        for shape in self.SHAPES:
            for secret in self.SECRETS:
                text = "前面这句照念。\n\n" + shape.replace("{}", secret)
                with self.subTest(text=text):
                    result = filters.redact(text, {})
                    self.assertFalse(self.leaks(secret, result))
                    self.assertFalse(self.leaks(secret, filters.speech(text)))
                    self.assertTrue(result.startswith("前面这句照念。\n\n有一句不念的"))

    def test_no_sentence_end_before_a_latin_letter(self):
        for text in ("密码 abc123。xyz", "密码已更新。abc123。xyz", "密码！abc123。xyz", "The password! abc123。xyz"):
            with self.subTest(text=text):
                self.assertNotIn("xyz", filters.redact(text, {}))

    def test_text_around_a_secret_stays(self):
        for text, expected in (
                ("密码：Abc!123xyz\n好了。", "好了。"), ("密码：\n\nhunter2\n\n好了。", "好了。"),
                ("密码：\n```\nhunter2\n```\n好了。", "好了。"), ("用了 token 200k。接着做。", "接着做。"),
                ("我改了密码。接下来重启服务就行。\n\n下面说说排版的事情。", "接下来重启服务就行。\n下面说说排版的事情。")):
            self.assertEqual(filters.speech(text), "有一句不念的，请看屏幕。\n"+expected)

    def test_text_without_keywords_is_untouched(self):
        for text in ("好了！接着做?行。\n\n如下：\n- a1!b2\n\n```\nx=1\n```\n", "账号：\nabc123", "Wow!x9 is:\r\n\r\nA1", "a\u2028b"):
            self.assertEqual(filters.redact(text, {}), text)
        self.assertEqual(filters.speech("真好!对吧?是的。\n名字是：\nabc!12"), "真好!对吧?是的。\n名字是。\nabc!12。")

    def test_own_keywords_are_added(self):
        cfg = {"keywords": ["工号"]}
        self.assertNotIn("hunter2", filters.speech("密码是 hunter2", cfg))
        self.assertNotIn("A778", filters.speech("工号 A778", cfg))
        self.assertIn("A778", filters.speech("工号 A778"))

    def test_redaction_is_fast(self):
        start = time.monotonic()
        for text in ("密码：\n", "token。", "token ", "|密码|", "密码。\n今天天气很好呀。\n", "密码 a! ", "密码\n\n- a\n\n"):
            filters.redact(text*(20000//len(text)), {})
        for text in ("。", "-", " ", "<a", "：", "\n"):
            filters.redact("密码|\n"+text*20000+"x", {})
        self.assertLess(time.monotonic()-start, 5)

    def test_tags_inside_a_keyword(self):
        for text in ("pass<strong>word</strong>: X7fake", "<b>pass</b>word is X7fake", "密<em>码</em>：\nX7fake",
                     'to<span class="a">ken</span> = X7fake', 'pass<span\nclass="a">word</span>: X7fake',
                     "api<i> key</i>: X7fake", "pass<u>word</u>: X7fake", 'pass<b id="token">word</b>: X7fake',
                     "ok. PASS</b><b>WORD: X7fake\n\ntoken: X7fake"):
            for language in ("en", "zh"):
                self.assertNotIn("X7fake", filters.redact(text, {"language": language}), text)
                self.assertNotIn("X7fake", filters.speech(text, {"language": language}), text)
        for text in ("a <b>plain</b> reply: X7", "pass <b>the</b> word on: X7", "<b>a < b</b>"):
            self.assertEqual(filters.redact(text, {}), text)

    def test_failures(self):
        with patch.object(filters, "tables", side_effect=ValueError):
            self.assertIn("keep", filters.speech("keep notes.py"))
            self.assertNotIn("notes", filters.speech("keep notes.py"))
        with patch.object(filters, "redact", side_effect=ValueError):
            self.assertEqual(filters.speech("private"), "")


class Reader(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.db = Store(self.home)
        self.config = self.home / "config.json"
        self.path = self.home / "turn.jsonl"
        self.events = []
        self.pending = {}
        self.calls = []
        for obj, key, value in [
                (reader, "launch", lambda db: None),
                (engine, "system_voices", lambda *a: [("a","zh"), ("b","zh"), ("c","zh")]),
                (engine, "synthesize", self.synth), (engine, "play", self.play),
                (engine, "player", lambda path: ["fake"])]:
            change = patch.object(obj, key, value)
            change.start()
            self.addCleanup(change.stop)

    def synth(self, text, voice, out, cfg, stop, log, spare=None):
        self.pending[out] = (text, voice)
        self.calls.append(text)
        return True

    def play(self, path, stop, timeout):
        start = time.monotonic()
        data = self.pending.get(path) or (path.read_bytes(), "")
        time.sleep(.005)
        self.events.append((*data, start, time.monotonic()))

    def drain(self):
        reader.Worker(self.db).run(0)

    def send(self, text="hello", sid="s", **extra):
        data = dict(hook_event_name="Stop", session_id=sid, cwd="project/"+sid, **extra)
        if text is not None:
            data["last_assistant_message"] = text
        reader.hook(self.db, data)

    def row(self, uid, text, tool=None, side=False, timestamp=None):
        blocks = [dict(type="text", text=text)]
        if tool:
            blocks.append(dict(type="tool_use", id=tool))
        with self.path.open("a", encoding="utf-8") as f:
            print(json.dumps(dict(type="assistant", uuid=uid, isSidechain=side, timestamp=timestamp,
                                  message=dict(content=blocks))), file=f)

    def check_private(self):
        for file in self.home.rglob("*"):
            if file.is_file() and file != self.path:
                self.assertNotIn(b"DO_NOT_STORE", file.read_bytes())

    def test_privacy_and_fallback(self):
        self.send("密码 DO_NOT_STORE。你好。API key DO_NOT_STORE.")
        self.check_private()
        self.row("1", "token DO_NOT_STORE。\ndone。")
        self.send(None, transcript_path=str(self.path))
        self.drain()
        self.check_private()
        self.assertEqual(len(self.events), 2)
        self.assertIn("done", self.events[1][0])

    def test_no_secret_in_any_file(self):
        secret = "Zq9!wx7。kk8"

        def clean():
            for file in self.home.rglob("*"):
                if file.is_file() and file != self.path and file.suffix != ".lock":
                    for part in ("Zq9", "wx7", "kk8"):
                        self.assertNotIn(part.encode(), file.read_bytes(), file.name)

        def tool(kind, uid, **extra):
            return dict(hook_event_name="PreToolUse", session_id="s", tool_name=kind, tool_use_id=uid, **extra)
        texts = [shape.replace("{}", secret)
                 for shape in ("密码：{}", "密码：\n{}", "Password:\n\n```\n{}\n```", "API key {} ok")]
        for i, text in enumerate(texts):
            self.send(text, "stop"+str(i))
            clean()
            reader.submit(self.db, "say", text, "app"+str(i))
            clean()
            reader.hook(self.db, tool("AskUserQuestion", "q"+str(i), tool_input={"questions": [{"question": text}]}))
            clean()
            self.row("r"+str(i), text, "t"+str(i))
            reader.hook(self.db, tool("Read", "t"+str(i), transcript_path=str(self.path)), True)
        # The label and the password can be separate messages.
        self.row("label", "密码：", "t8")
        self.row("value", secret, "t9")
        reader.hook(self.db, tool("Read", "t9", transcript_path=str(self.path)), True)
        reader.report(self.db, False)

        def check(text, voice, out, cfg, stop, log, spare=None):
            log("system synthesis failed")
            clean()
            return self.synth(text, voice, out, cfg, stop, log)
        with patch.object(engine, "synthesize", check):
            self.drain()
        clean()
        self.assertGreater(len(self.calls), 12)
        reader.submit(self.db, "replay", None, "")
        self.drain()
        clean()
        for part in ("Zq9", "wx7", "kk8"):
            self.assertNotIn(part, "".join(self.calls))

    def test_state_that_cannot_be_saved_loses_nothing(self):
        real = storage.atomic

        def full(path, data):
            if path.name == "state.json":
                raise OSError(28, "No space left on device")
            real(path, data)
        self.send("one")
        with patch.object(storage, "atomic", full):
            self.send("two")
            self.send("three")
            self.drain()
        self.assertFalse(self.calls)
        self.drain()
        self.assertEqual(self.calls, ["one。", "two。", "three。"])
        self.assertEqual([r["id"] for r in reader.report(self.db, False)["history"]], [1, 2, 3])

    def test_entry_that_cannot_be_read_stays(self):
        for text in ("one", "two"):
            self.send(text)
        first = min(self.db.queue.glob("*.json"))
        real = Path.read_text

        def busy(path, *args, **kwargs):
            if path == first and self.busy:
                self.busy -= 1
                raise PermissionError()
            return real(path, *args, **kwargs)
        with patch.object(Path, "read_text", busy):
            self.busy = 99
            self.assertEqual([j["id"] for j in reader.report(self.db, False)["waiting"]], [2])
            self.assertTrue(first.exists())
            # The worker waits for it and keeps the order.
            self.db = Store(self.home)
            self.busy = 2
            reader.Worker(self.db).run(.5)
            self.assertEqual(self.calls, ["one。", "two。"])
            # An entry that stays unreadable doesn't hold up the others for good. Off clears it all the same.
            self.send("three")
            self.send("four")
            first = max(self.db.queue.glob("*.json")).with_name(f"{3:020}.json")
            self.busy = 99
            reader.Worker(self.db).run(.3)
            self.assertEqual(self.calls[2:], ["four。"])
            self.assertTrue(first.exists())
            reader.control(self.db, "off")
            self.assertFalse(first.exists())

    def test_entry_that_cannot_be_removed(self):
        reader.submit(self.db, "say", "one", "app")
        reader.submit(self.db, "say", "two", "app")
        real, count = Path.unlink, []

        def held(path, *args, **kwargs):
            if path.parent == self.db.queue and path.suffix == ".json" and len(count) < 2:
                count.append(1)
                raise OSError()
            return real(path, *args, **kwargs)
        with patch.object(Path, "unlink", held):
            self.drain()
        self.assertEqual(self.calls, ["one。", "two。"])
        self.assertFalse(list(self.db.queue.glob("*.json")))

    def deny(self, what, *paths):
        """These files fail as if another program had them open."""
        real = getattr(Path, what)

        def fail(path, *args, **kwargs):
            if path in paths or what == "replace" and Path(args[0]) in paths:
                raise OSError()
            return real(path, *args, **kwargs)
        return patch.object(Path, what, fail)

    def queued(self):
        return sorted(self.db.queue.glob("*.json"))

    def test_waits_only_once_for_an_unreadable_entry(self):
        for text in ("one", "two", "three", "four", "five"):
            self.send(text)
        first, second = self.queued()[:2]
        with self.deny("read_text", first, second):
            reader.Worker(self.db).run(2)
            self.assertEqual(self.calls, ["three。", "four。", "five。"])
            self.assertLess(self.events[2][2]-self.events[0][2], 2)
            # Neither does the next worker wait for it.
            self.send("six")
            start = time.monotonic()
            reader.Worker(Store(self.home)).run(2)
            self.assertLess(self.events[3][2]-start, 2)
        self.drain()
        self.assertEqual(self.calls[3:], ["six。", "one。", "two。"])
        self.assertEqual(json.loads(self.db.state.read_text("utf-8"))["late"], [])

    def test_no_repeat_after_a_restart(self):
        reader.submit(self.db, "say", "one", "app")
        self.send("two")
        path = self.queued()[0]
        with self.deny("unlink", path):
            self.drain()
            self.assertTrue(path.exists())
            self.assertFalse(reader.report(self.db, False)["waiting"])
            reader.Worker(Store(self.home)).run(0)
        reader.Worker(Store(self.home)).run(0)
        self.assertEqual(self.calls, ["one。", "two。"])
        self.assertEqual([r["id"] for r in reader.report(self.db, False)["history"]], [1, 2])
        self.assertFalse(path.exists())

    def test_catch_up_after_a_file_could_not_be_removed(self):
        self.config.write_text('{"catch_up":true}', "utf-8")
        self.send("one")

        def interrupt(path, stop, timeout):
            reader.control(self.db, "dnd", "1h")
            self.assertTrue(stop())
            raise engine.Cancelled()
        with self.deny("unlink", *self.queued()), patch.object(engine, "play", interrupt):
            worker = reader.Worker(self.db)
            real = worker.settle

            def settle(s, cfg):
                real(s, cfg)
                if worker.due:
                    s["off"] = True  # Ends this worker instead of waiting for an hour.
            worker.settle = settle
            worker.run(0)
        with self.db.transaction() as (s, _):
            s["off"] = False
        self.assertFalse(self.events)
        reader.control(self.db, "dnd", "off")
        self.drain()
        self.assertEqual([e[0] for e in self.events], ["one。"])

    def test_dnd_marks_entries_without_opening_them(self):
        self.send("one")
        self.send("two")
        with self.deny("read_text", self.queued()[0]), self.deny("replace", *self.queued()):
            reader.control(self.db, "dnd", "1m")
        reader.control(self.db, "dnd", "off")
        self.send("three")
        self.drain()
        self.assertEqual([r.get("missed", False) for r in reader.report(self.db, False)["history"]], [True, True, False])
        self.assertIn("2 条", self.calls[0])
        self.assertEqual(self.calls[1:], ["three。"])

    def test_dnd_while_the_state_cannot_be_saved(self):
        real = storage.atomic

        def busy(path, data):
            if path == self.db.state:
                raise PermissionError()
            real(path, data)
        self.send("one")
        self.send("two")
        with patch.object(storage, "atomic", busy), self.assertRaises(PermissionError):
            reader.control(self.db, "dnd", "1m")
        reader.control(self.db, "dnd", "off")
        self.send("three")
        self.drain()
        self.assertIn("2 条", self.calls[0])
        self.assertEqual(self.calls[1:], ["three。"])
        # Without the state, new entries still get higher numbers than the skipped ones.
        self.db.state.unlink()
        self.send("four")
        self.drain()
        self.assertEqual(self.calls[2:], ["four。"])

    def test_dnd_mark_from_an_older_switch_file(self):
        self.send("one")
        reader.control(self.db, "dnd", "1m")
        reader.control(self.db, "dnd", "off")
        # Before, the mark was only in state.json.
        old = json.loads(self.db.switch.read_text("utf-8"))
        old.pop("hushed", None)
        self.db.switch.write_text(json.dumps(old), "utf-8")
        self.assertEqual(json.loads(self.db.state.read_text("utf-8"))["hushed"], 1)
        self.send("two")
        self.assertTrue(reader.report(self.db, True)["enabled"])
        self.drain()
        self.assertIn("1 条", self.calls[0])
        self.assertEqual(self.calls[1:], ["two。"])

    def test_off_with_an_entry_that_cannot_be_removed(self):
        real = storage.atomic

        def full(path, data):
            if path.name == "state.json":
                raise OSError()
            real(path, data)
        self.send("old")
        with patch.object(storage, "atomic", full):
            self.send("older than the state knows")
        self.assertEqual(json.loads(self.db.state.read_text("utf-8"))["seq"], 1)
        with self.deny("unlink", self.queued()[0]):
            with patch.dict(os.environ, SESSION_READER_HOME=str(self.home)), patch.object(sys, "argv", ["vit", "off"]), \
                    patch.object(sys, "stdout", None), patch.object(sys, "stderr", io.TextIOWrapper(io.BytesIO())) as err:
                self.assertEqual(reader.main(), 1)
                err.flush()
                self.assertIn(b"could not be removed", err.buffer.getvalue())
            self.assertFalse(reader.report(self.db, True)["enabled"])
            reader.control(self.db, "on")
            self.assertFalse(reader.report(self.db, False)["waiting"])
            self.send("new")
            self.drain()
        self.assertEqual(self.calls, ["new。"])
        self.drain()
        self.assertFalse(self.queued())
        self.assertIsNone(reader.control(self.db, "off"))

    def test_half_an_emoji(self):
        half = "\ud83d"
        self.row("1", "from the file "+half)
        self.send(None, transcript_path=str(self.path))
        self.send("direct "+half)
        reader.submit(self.db, "say", "say "+half, "app"+half)
        self.send("after")
        self.drain()
        self.assertEqual(self.calls, ["from the file?", "direct?", "say?", "after。"])
        good = json.loads(self.db.state.read_text("utf-8"))
        good["history"][0]["text"] = half
        self.db.state.write_text(json.dumps(good), "utf-8")
        self.send("more")
        self.drain()
        self.assertEqual(self.calls[-1], "more。")
        self.assertEqual(len(reader.report(self.db, False)["history"]), 5)

    def test_bad_entries_are_passed_over(self):
        good = dict(kind="play", session="s", time=1, quiet=False)
        bad = [dict(suffix=None), dict(suffix=5), dict(suffix="/../x"), dict(kind=[]), dict(time=1e300),
               dict(kind="replay", voice=3)]
        for i, change in enumerate(bad, 1):
            self.db.save(dict(good, id=i, **change) if "kind" not in change else {**good, "id": i, **change})
        self.send("fine")
        self.drain()
        self.assertEqual(self.calls, ["fine。"])
        self.assertFalse(list(self.db.queue.glob("*.json")))

    def test_state_that_cannot_be_saved_for_a_while(self):
        real, self.faults = storage.atomic, 0

        def full(path, data):
            if path.name == "state.json" and "session:s" in data and self.faults:
                self.faults -= 1
                raise PermissionError()
            real(path, data)
        with patch.object(storage, "atomic", full):
            self.send("one")
            self.send("two")
            self.faults = 2
            self.drain()
            self.assertFalse(self.calls)
            self.assertEqual(len(reader.report(self.db, False)["waiting"]), 2)
            self.drain()
            self.assertEqual(self.calls, ["one。", "two。"])
            # The same worker also carries on.
            self.send("three")
            self.faults = 4
            reader.Worker(self.db).run(2)
        self.assertEqual(self.calls, ["one。", "two。", "three。"])
        self.assertEqual([r["id"] for r in reader.report(self.db, False)["history"]], [1, 2, 3])

    def test_history_is_saved_later(self):
        real, self.faults = storage.atomic, 3

        def full(path, data):
            if path.name == "state.json" and '"history"' in data and self.faults:
                self.faults -= 1
                raise PermissionError()
            real(path, data)
        self.send("one")
        with patch.object(storage, "atomic", full):
            reader.Worker(self.db).run(1)
        self.assertEqual(self.calls, ["one。"])
        self.assertEqual([r["text"] for r in reader.report(self.db, False)["history"]], ["one。"])

    def test_copy_is_removed_if_it_cannot_be_queued(self):
        audio = self.home/"done.wav"
        wav(audio)
        with patch.object(self.db, "save", side_effect=OSError), self.assertRaises(OSError):
            reader.submit(self.db, "play", str(audio), "app")
        self.assertFalse(list(self.home.glob("play-*")))

    def test_waiting_leaves_out_the_current_item(self):
        self.send("one")
        self.send("two")
        real, seen = reader.accept, []

        def look(*args):
            # Another command can't look while the lock is held, so read what it would see.
            seen.append((args[1]["current"]["id"], len(list(self.db.queue.glob("*.json")))))
            return real(*args)

        def voices(*args):
            view = reader.report(self.db, False)
            seen.append((view["current"]["id"], [j["id"] for j in view["waiting"]]))
            return [("a", "zh")]
        with patch.object(reader, "accept", look), patch.object(engine, "system_voices", voices):
            self.drain()
        self.assertEqual(seen, [(1, [2]), (1, 2), (2, 1)])

    def test_state_fails_after_an_item_is_taken(self):
        real, count = reader.accept, []

        def once(*args):
            count.append(1)
            if len(count) == 1:
                raise PermissionError()
            return real(*args)
        self.send("one")
        with patch.object(reader, "accept", once):
            self.drain()
        self.assertEqual(self.calls, ["one。"])

    @unittest.skipUnless(engine.WIN, "only Windows refuses to rename over an open file")
    def test_state_open_in_another_program(self):
        self.send("one")
        with self.db.state.open("rb"):
            self.send("two")
            self.drain()
        self.send("three")
        self.drain()
        self.assertEqual(self.calls, ["one。", "two。", "three。"])
        # A short hold is waited out.
        held = self.db.state.open("rb")
        timer = threading.Timer(.3, held.close)
        timer.start()
        self.send("four")
        timer.join()
        self.assertEqual(json.loads(self.db.state.read_text("utf-8"))["seq"], 4)

    def test_log_that_cannot_be_written(self):
        self.db.logfile.mkdir()
        self.db.log("nothing happens")
        self.db.logfile.rmdir()
        self.db.logfile.write_text("x"*70000, "utf-8")

        def held(path, target):
            raise PermissionError()
        with patch.object(Path, "replace", held):
            self.db.log("still logged")
        self.assertIn("still logged", self.db.logfile.read_text("utf-8"))

    def test_failed_replies_stay_in_history(self):
        def broken(*args):
            raise OSError("no device")
        with patch.object(engine, "synthesize", lambda *a: False):
            self.send("first")
            self.drain()
        with patch.object(engine, "play", broken):
            self.send("second")
            self.drain()
            reader.submit(self.db, "replay", 2, "")
            self.drain()
        rows = reader.report(self.db, False)["history"]
        self.assertEqual([(r["text"], r.get("failed")) for r in rows], [("first。", True), ("second。", True)])
        self.assertFalse(reader.submit(self.db, "replay", 1, ""))
        self.drain()
        self.assertEqual([e[0] for e in self.events], ["first。"])

    def test_partly_failed_reply_is_marked(self):
        for i, results in enumerate(([True, False], [False, True], [True, True])):
            self.send("a"*200+"end"+str(i))
            with patch.object(engine, "synthesize", side_effect=results), patch.object(engine, "play"):
                self.drain()
        self.assertEqual([r.get("failed") for r in reader.report(self.db, False)["history"]], [True, True, None])

    def test_middle_has_its_own_limit(self):
        self.config.write_text('{"hourly":2}', "utf-8")
        for i in "123":
            self.row("u"+i, "step "+i, "t"+i)
            reader.hook(self.db, dict(hook_event_name="PreToolUse", session_id="s", tool_name="Read",
                                      tool_use_id="t"+i, transcript_path=str(self.path)), True)
        self.send("final")
        self.drain()
        self.assertEqual(self.calls, ["step 1。", "step 2。", "final。"])

    def test_dnd_has_a_maximum(self):
        for value in ("366d", "2000000d", "9"*5000, "0", "x"):
            with self.assertRaisesRegex(ValueError, "at most 365d"):
                reader.control(self.db, "dnd", value)
        self.assertTrue(reader.report(self.db, True)["enabled"])
        self.assertFalse(reader.report(self.db, True)["dnd_until"])
        reader.control(self.db, "dnd", "365d")
        self.assertTrue(reader.report(self.db, True)["dnd_until"])

    def test_status_points_out_useless_settings(self):
        def warnings(**cfg):
            self.config.write_text(json.dumps(cfg), "utf-8")
            return " ".join(reader.report(self.db, True)["config_warnings"])
        self.assertEqual(warnings(disabled=list(filters.RULES), folders={"p": "a"}), "")
        text = warnings(disabled=["idz"], folders={"p": "nobody"}, voices=["x"])
        for part in ("idz", "nobody", "voices: only"):
            self.assertIn(part, text)
        self.assertIn("{voice}", warnings(command=["x", "{out}"], voices=["x"]))
        self.assertEqual(warnings(command=["x", "{voice}", "{out}"], voices=["x"]), "")
        seen = set()
        with patch.object(filters, "enabled", lambda cfg, key: bool(seen.add(key)) or True):
            filters.speech("a")
        self.assertEqual(seen, set(filters.RULES))

    def test_concurrent(self):
        def task(sid):
            self.send("first", sid)
            self.drain()
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(task, "abc"))
        self.drain()
        self.assertEqual(len(self.events), 3)
        self.assertEqual(len(set(e[1] for e in self.events)), 3)
        self.assertTrue(all(a[3] <= b[2] for a,b in zip(self.events,self.events[1:])))
        def mapping():
            return {r["session"]: r["voice"] for r in reader.report(self.db, False)["history"]}
        original = mapping()
        self.db = Store(self.home)
        for sid in "cba":
            self.send("again", sid)
        self.drain()
        self.assertEqual(len(self.events), 6)
        self.assertEqual(mapping(), original)

    def test_identity(self):
        self.send(agent_id="sub")
        self.row("old", "old reply")
        self.row("a", "same")
        self.row("sub", "private", side=True)
        for _ in range(2):
            self.send("same", transcript_path=str(self.path))
        self.drain()
        self.row("b", "same")
        self.send("same", transcript_path=str(self.path))
        self.drain()
        self.assertEqual([e[0] for e in self.events], ["same。"]*2)

    def test_late_question(self):
        data = dict(session_id="s", hook_event_name="PreToolUse", tool_name="AskUserQuestion",
                    tool_use_id="q", tool_input={"questions":[{"question":"Fallback?"}]})
        reader.hook(self.db, dict(data, transcript_path=str(self.path)))
        late = threading.Timer(.13, self.row, ("line", "A. B.", "q"))
        late.start()
        self.drain()
        late.join()
        reader.hook(self.db, dict(data, tool_use_id="another"))
        self.drain()
        self.assertEqual(self.calls, ["A. B.", "Fallback?"])

    def test_queued_identical_turns(self):
        for uid in ("first","second"):
            self.row(uid, "same", timestamp=datetime.now().astimezone().isoformat())
            self.send("same", transcript_path=str(self.path))
            self.send("same", transcript_path=str(self.path))
            time.sleep(.025)
        self.drain()
        self.assertEqual(self.calls, ["same。", "same。"])

    def test_junk_and_limits(self):
        junk = self.db.queue/"bad.json"
        junk.write_text("{", "utf-8")
        old = self.home/("vit-"+"a"*32+".tmp")
        unrelated = self.home/"keep.tmp"
        for path in [old, unrelated]:
            path.touch()
            os.utime(path, (1,1))
        self.config.write_text('{"hourly":1}', "utf-8")
        self.send("one")
        self.send("two")
        self.drain()
        self.assertFalse(old.exists())
        self.assertTrue(unrelated.exists())
        self.assertFalse(junk.exists())
        self.assertEqual(self.calls, ["one。"])
        self.assertTrue(reader.report(self.db,True)["new_log"])
        self.assertFalse(reader.report(self.db,True)["new_log"])

    def test_failed_chunk(self):
        self.send("a"*180+"。"+"second。"+"b"*180+"。")
        def fail_first(*args):
            if args[0].startswith("a"):
                return False
            return self.synth(*args)
        with patch.object(engine,"synthesize",fail_first):
            self.drain()
        self.assertTrue(self.events[0][0].startswith("b"))

    def test_dnd_interrupt(self):
        self.send("first")
        self.send("second")
        def interrupt(path, stop, timeout):
            reader.control(self.db,"dnd","2m")
            self.assertTrue(stop())
            raise engine.Cancelled()
        with patch.object(engine,"play",interrupt):
            self.drain()
        self.assertEqual(reader.report(self.db,True)["missed"], 2)
        self.assertFalse(self.events)

    def test_custom_and_folder(self):
        self.config.write_text(json.dumps({"command":["fake","{voice}","{out}"],
                               "voices":["custom"],"folders":{"project/s":"fixed"}}), "utf-8")
        for sid in ("s","a","b"):
            self.send("reply", sid)
        self.drain()
        self.assertEqual([e[1] for e in self.events], ["fixed","custom","custom"])
        self.assertTrue(self.events[-1][0].startswith("b。"))

    def test_folder_spelling(self):
        cfg = {"folders": {os.path.join("work", "demo", ""): "fixed"}}
        job = {"session": "s", "folder": os.path.join("work", ".", "demo")}
        self.assertEqual(reader.assign({}, cfg, job, ["a"])[0], "fixed")
        if engine.WIN:
            cfg = {"folders": {"C:/work/demo": "fixed"}}
            job["folder"] = "c:\\Work\\demo"
            self.assertEqual(reader.assign({}, cfg, job, ["a"])[0], "fixed")

    def test_only_matching_language(self):
        voices = [("Zira", "en-US"), ("Huihui", "zh-CN"), ("David", "en-US")]
        with patch.object(engine, "system_voices", lambda *a: voices):
            for sid in "abc":
                self.send("你好"+sid, sid)
            self.drain()
        self.assertEqual([e[1] for e in self.events], ["Huihui"]*3)
        # Shared voices announce the folder.
        self.assertEqual([e[0] for e in self.events], ["你好a。", "b。你好b。", "c。你好c。"])

    def test_old_sessions_are_forgotten(self):
        for sid in "abc":
            self.send("hi", sid)
        self.drain()
        def age(hours):
            with self.db.transaction() as (s, _):
                for sid in "abc":
                    s["active"][sid] = time.time()-hours*3600
        age(13)
        self.send("new", "d")
        self.drain()
        self.assertEqual(self.calls[-1], "new。")
        with self.db.transaction() as (s, _):
            self.assertEqual(set(s["seen"]), {"d"})
            self.assertEqual(set(s["voices"]), set("abcd"))
        age(24*31)
        self.send("newer", "d")
        self.drain()
        with self.db.transaction() as (s, _):
            self.assertEqual(set(s["voices"]), {"d"})

    def test_state_from_older_version(self):
        with self.db.transaction() as (s, _):
            s["voices"] = {"x": "a", "s": "a"}
        self.send("hi")
        self.drain()
        self.assertEqual(self.events[0][:2], ("hi。", "a"))

    def test_damaged_state(self):
        self.send("one")
        self.send("two")
        for damage in (bytes(20), b"[]", b"\xff"):
            self.db.state.write_bytes(damage)
            self.assertTrue(reader.report(self.db, True)["enabled"])
            self.assertEqual((self.home/"state.bad").read_bytes(), damage)
        self.assertIn("state.bad", reader.report(self.db, True)["recent_log"][-1])
        (self.home/"last-good.json").write_bytes(b"\xff")
        self.config.write_text("{}", "utf-8")
        self.send("three")
        self.drain()
        self.assertEqual(self.calls, ["one。", "two。", "three。"])

    def test_state_with_wrong_contents(self):
        self.send("one")
        self.drain()
        good = json.loads(self.db.state.read_text("utf-8"))
        self.assertIn("history", good)
        row = good["history"][0]
        for key, value in (("history", None), ("history", [None]), ("history", [dict(row, text=None)]),
                           ("history", [dict(row, id="1")]), ("seen", []), ("seen", {"s": [[1]]}), ("voices", {"s": 1}),
                           ("active", {"s": None}), ("limits", {"s": [None]}), ("seq", "1"), ("next_voice", None),
                           ("dropped", None), ("hushed", -1), ("done", ["1"]), ("late", {}),
                           ("current", {}), ("current", dict(id=1, kind="play", session="s", time=1, quiet=False,
                                                             suffix=None))):
            damage = json.dumps(dict(good, **{key: value})).encode("utf-8")
            self.db.state.write_bytes(damage)
            text = f"{key} {value}"
            self.send("again")
            self.assertEqual((self.home/"state.bad").read_bytes(), damage, text)
            count = len(self.calls)
            self.drain()
            self.assertEqual(self.calls[count:], ["again。"], text)
            self.assertEqual(len(reader.report(self.db, False)["history"]), 1)

    def test_state_of_earlier_versions_is_kept(self):
        # As written by 1.0.0 to 1.0.3.
        old = {"off": False, "seq": 3, "active": {"s": 1.5}, "seen": {"s": [["", "ab", 1.5], ["stop:u", "cd", 2]]},
               "voices": {"s": "a"}, "limits": {"session:s": [[1.5, None]], "source:app": [[1.5, "sayab"]]},
               "next_voice": 1, "missed": 0, "limited": 2, "last_log": 1798249865648644400,
               "current": {"session": "s", "folder": "", "transcript": None, "kind": "stop", "text": "x", "id": 3,
                           "time": 1.5, "quiet": False, "again": True},
               "history": [{"id": 1, "session": "s", "text": "x", "voice": "a", "kind": "stop", "missed": True}]}
        self.db.switch.unlink(missing_ok=True)
        self.db.state.write_text(json.dumps(old), "utf-8")
        self.assertEqual(reader.report(self.db, False)["history"], old["history"])
        self.assertTrue(reader.report(self.db, True)["enabled"])
        self.assertFalse((self.home/"state.bad").exists())

    def test_lost_switch_means_off(self):
        self.send("queued")
        for command in ("off", "on"):
            reader.control(self.db, command)
            self.db.switch.unlink()
            self.send("silent")
            status = reader.report(self.db, True)
            self.assertFalse(status["enabled"])
            self.assertIn("vit on", status["switch_error"])
        reader.control(self.db, "on")
        self.assertTrue(reader.report(self.db, True)["enabled"])
        self.send("back")
        self.drain()
        self.assertEqual(self.calls, ["back。"])

    def test_switch_survives_damaged_state(self):
        reader.control(self.db, "off")
        for damage in (bytes(20), b"[]", b'{"until": null, "off": false}'):
            self.db.state.write_bytes(damage)
            self.assertFalse(reader.report(self.db, True)["enabled"])
            self.send("silent")
        reader.control(self.db, "on")
        reader.control(self.db, "dnd", "1h")
        self.db.state.write_bytes(bytes(20))
        self.assertTrue(reader.report(self.db, True)["dnd_until"])
        self.drain()
        self.assertFalse(self.events)

    def test_damaged_switch_means_off(self):
        self.send("queued")
        for damage in (bytes(20), b"", b"[]", b'{"until": null}', b'{"off": 0}', b'{"until": NaN}', b"\xff",
                       b'{"hushed": "1"}'):
            reader.control(self.db, "on")
            self.assertNotIn("switch_error", reader.report(self.db, True))
            self.db.switch.write_bytes(damage)
            status = reader.report(self.db, True)
            self.assertFalse(status["enabled"])
            self.assertIn("vit on", status["switch_error"])
        self.send("silent")
        reader.control(self.db, "on")
        self.send("back")
        self.drain()
        self.assertEqual(self.calls, ["queued。", "back。"])

    def test_switch_moves_out_of_old_state(self):
        for state, enabled in ((b'{"off": true}', False), (b'{"off": false}', True), (b"{}", True), (bytes(9), False),
                               (b'{"until": null}', False)):
            self.db.switch.unlink(missing_ok=True)
            self.db.state.write_bytes(state)
            self.assertEqual(reader.report(self.db, True)["enabled"], enabled)
            self.assertTrue(self.db.switch.exists())
            self.assertNotIn(b'"off"', self.db.state.read_bytes())

    def test_stale_sound_is_removed(self):
        stale = self.home/("vit-"+"a"*32+".tmp.wav")
        fresh = self.home/("vit-"+"b"*32+".tmp")
        for path in (stale, fresh):
            path.write_bytes(b"x")
        self.drain()
        self.assertFalse(stale.exists())
        self.assertTrue(fresh.exists())

    def test_probe_does_not_turn_worker_away(self):
        self.send()
        self.assertTrue(self.db.player.acquire(False))
        timer = threading.Timer(.02, self.db.player.release)
        timer.start()
        reader.Worker(Store(self.home)).run(0)
        timer.join()
        self.assertEqual(self.calls, ["hello。"])

    def test_list_shows_filtered_text(self):
        self.send("见 /Users/x/data 好")
        self.assertEqual(reader.report(self.db, False)["waiting"][0]["text"], "见 好。")

    def test_tools(self):
        text = "First. Second."
        self.row("a", text, "1")
        data = dict(hook_event_name="PreToolUse", tool_name="AskUserQuestion",
                    tool_use_id="1", session_id="s", transcript_path=str(self.path))
        reader.hook(self.db, data)
        reader.hook(self.db, data)
        self.row("b", text, "2")
        data.update(tool_name="Read", tool_use_id="2")
        reader.hook(self.db, data)
        self.drain()
        self.assertEqual(self.calls, [text])
        reader.hook(self.db, data, True)
        self.send(text)
        self.drain()
        self.assertEqual(self.calls, [text, "First.", text])

    def test_skip(self):
        for stage in ("play", "synthesize"):
            self.events.clear()
            self.send(stage+" first")
            self.send(stage+" second")
            old = getattr(engine, stage)
            def interrupt(*args):
                if not self.events:
                    reader.control(self.db, "skip")
                    self.events.append(("interrupted",))
                    self.assertTrue(args[1 if stage == "play" else 4]())
                    raise engine.Cancelled()
                return old(*args)
            with patch.object(engine, stage, interrupt):
                self.drain()
            self.assertEqual([e[0] for e in self.events], ["interrupted", stage+" second。"])

    def test_off_and_quiet(self):
        self.send("queued")
        reader.control(self.db, "off")
        self.send("off")
        reader.control(self.db, "on")
        reader.control(self.db, "dnd", "1h")
        self.assertTrue(reader.report(self.db, True)["dnd_until"])
        self.send("quiet")
        audio = self.home/"sample.wav"
        wav(audio)
        for cmd,arg in [("play",str(audio)), ("say","test")]:
            self.assertIn("disturb", reader.submit(self.db, cmd, arg, "test"))
        self.drain()
        self.assertFalse(self.events)
        reader.control(self.db, "dnd", "off")
        self.send("new")
        self.drain()
        self.assertIn("1 条", self.calls[0])
        self.assertEqual(self.calls[1], "new。")
        reader.submit(self.db, "replay", 2, "")
        self.drain()
        self.assertIn("quiet", self.calls[-1])

    def test_catch_up_and_daily(self):
        now = datetime(2026,1,1,23,30)
        end = quiet_until({}, {"quiet_hours":["23:00-06:00"]}, now.timestamp())
        self.assertEqual(datetime.fromtimestamp(end), datetime(2026,1,2,6))
        self.config.write_text('{"catch_up":true}', "utf-8")
        reader.control(self.db,"dnd","1m")
        self.send("wait")
        reader.control(self.db,"dnd","off")
        self.drain()
        self.assertEqual(self.calls, ["wait。"])

    def test_dnd_off_twice(self):
        self.config.write_text('{"quiet_hours":["00:00-23:59","23:59-00:01"]}', "utf-8")
        for _ in range(2):
            reader.control(self.db, "dnd", "off")
            self.assertFalse(reader.report(self.db, True)["dnd_until"])

    def test_empty_reply_is_looked_up(self):
        self.row("a", "final")
        self.send("", transcript_path=str(self.path))
        self.send("")
        self.send("<task-notification>x")
        self.drain()
        self.assertEqual(self.calls, ["final。"])

    def test_log_with_strange_bytes(self):
        self.db.logfile.write_bytes(b"\xff\n")
        self.assertTrue(reader.report(self.db, True)["recent_log"])

    def test_bad_config(self):
        self.config.write_text('{"language":"en"}', "utf-8")
        self.send()
        self.config.write_text("{", "utf-8")
        self.drain()
        self.assertEqual(self.calls, ["hello."])
        self.assertIn("line 1", reader.report(self.db, True)["config_error"])
        self.assertEqual(self.config.read_text("utf-8"), "{")

    def test_limits_copy_history(self):
        self.config.write_text('{"history":1,"hourly":2}', "utf-8")
        audio = self.home/"sample.wav"
        wav(audio)
        expected = audio.read_bytes()
        def submit(cmd, arg):
            return reader.submit(self.db, cmd, arg, "app")
        self.assertFalse(submit("play", str(audio)))
        self.assertIn("duplicate", submit("play", str(audio)))
        audio.unlink()
        self.assertFalse(submit("say", "hello"))
        self.assertIn("duplicate", submit("say", "hello"))
        self.assertIn("limit", submit("say", "next"))
        self.drain()
        self.assertEqual(self.events[0][0], expected)
        self.assertFalse(list(self.home.glob("play-*")))
        self.assertEqual(reader.report(self.db, True)["rate_limited"], 1)
        self.assertEqual(len(reader.report(self.db, False)["history"]), 1)

    def test_idle_race(self):
        release = self.db.player.release
        threads = []
        def enter():
            if not threads:
                thread = threading.Thread(target=lambda: (self.send(), self.drain()))
                threads.append(thread)
                thread.start()
            release()
        with patch.object(self.db.player, "release", enter):
            self.drain()
        threads[0].join(5)
        self.assertEqual(self.calls, ["hello。"])

    def test_death(self):
        self.send("lost")
        code = """import sys, time, reader, engine
engine.system_voices = lambda *a: []
def stall(*a):
    print('ready',flush=True)
    time.sleep(20)
    return False
engine.synthesize = stall
engine.play = lambda *a: None
reader.Worker(reader.Store(sys.argv[1])).run(0)
"""
        with subprocess.Popen([sys.executable,"-B","-c",code,str(self.home)],
                              stdout=subprocess.PIPE) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), b"ready")
                self.assertTrue(self.db.running())
            finally:
                child.kill()
        self.send("survived")
        self.drain()
        self.assertEqual(self.calls, ["survived。"])

    def test_killed_worker_stops_sound(self):
        beat = self.home/"beat.txt"
        code = """import sys, wave
import engine, reader
def synth(text, voice, out, *a):
    with wave.open(str(out), "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", ""))
        f.writeframes(bytes(1600))
    return True
tick = "import sys,time\\nwhile 1: open(sys.argv[1],'a').write('x'); time.sleep(.02)"
engine.system_voices = lambda *a: []
engine.synthesize = synth
beat = sys.argv[1]
engine.player = lambda path: [sys.executable, "-B", "-c", tick, beat]
sys.argv[1] = "worker"
reader.main()
"""
        self.send()
        env = dict(os.environ, SESSION_READER_HOME=str(self.home))
        with subprocess.Popen([sys.executable, "-B", "-c", code, str(beat)], env=env) as child:
            try:
                end = time.monotonic()+15
                while not (beat.exists() and beat.stat().st_size > 3) and time.monotonic() < end:
                    time.sleep(.02)
            finally:
                child.kill()
        self.assertTrue(beat.exists())
        time.sleep(.5)
        size = beat.stat().st_size
        time.sleep(.3)
        self.assertEqual(beat.stat().st_size, size)

    def test_launcher(self):
        # A real child process, from a plugin folder with spaces and Chinese in its name.
        plugin = self.home/"my 插件 dir"
        plugin.mkdir()
        for source in [*reader.SCRIPT.parent.glob("*.py"), reader.SCRIPT.with_name("config.example.json")]:
            shutil.copy(source, plugin)
        home = self.home/"data dir"
        env = dict(os.environ, SESSION_READER_HOME=str(home))
        def cli(script, *args, data=b""):
            return subprocess.run([sys.executable, str(script), *args], input=data, capture_output=True, env=env)
        cli("-B", plugin/"reader.py", "hook", data=b'{"hook_event_name":"UserPromptSubmit","session_id":"s"}')
        vit = home/"vit.py"
        text = home/"two words.txt"
        text.write_text("hello big world", "utf-8")
        shown = cli(vit, "preview", str(text))
        self.assertEqual((shown.returncode, shown.stdout.split()), (0, [b"hello", b"big", "world。".encode()]))
        self.assertEqual(cli(vit, "off").returncode, 0)
        refused = cli(vit, "say", "hello big world")
        self.assertEqual(refused.returncode, 1)
        self.assertIn(b"reader is off", refused.stderr)
        self.assertNotEqual(cli(vit, "nonsense").returncode, 0)
        self.assertFalse(list(plugin.glob("__pycache__")))

    def test_hook_cli(self):
        env = dict(os.environ, SESSION_READER_HOME=str(self.home), PYTHONIOENCODING="gbk")
        def cli(*args, data=b""):
            return subprocess.run([sys.executable,"-B",str(reader.SCRIPT),*args],
                                  input=data, capture_output=True, env=env, check=True).stdout
        self.assertEqual(cli("hook",data=b"{"), b"")
        file = self.home/"text.txt"
        file.write_text("中文内容", "utf-8")
        self.assertIn("中文内容", cli("preview",str(file)).decode("utf-8"))


class Engine(unittest.TestCase):
    def test_voice_choice(self):
        mac = [("Zarvox", "en_US"), ("Samantha", "en_US"), ("Tingting", "zh_CN"), ("Sinji", "zh_HK")]
        linux = [("af", "af"), ("cmn", "cmn"), ("cmn-latn-pinyin", "cmn-latn-pinyin"), ("yue", "yue"), ("en-gb", "en-gb")]
        self.assertEqual(engine.ordered(mac, "zh"), ["Tingting"])
        self.assertEqual(engine.ordered(mac, "en"), ["Samantha"])
        self.assertEqual(engine.ordered(linux, "zh"), ["cmn"])
        self.assertEqual(engine.ordered(linux, "en"), ["en-gb"])
        self.assertEqual(engine.ordered(mac[-1:]+mac[:1], "zh"), ["Sinji"])
        self.assertEqual(engine.ordered(linux[:1], "zh"), ["af"])

    def test_retry_with_default_voice(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            out = Path(tmp)/"fake.wav"
            tried = []
            def system(text, voice, *a):
                tried.append(voice)
                if voice != "good":
                    raise OSError()
                wav(out)
            def attempt(voice, spare):
                tried.clear()
                return engine.synthesize("text", voice, out, {"command": [], "timeout": 1},
                                         lambda: False, lambda m: None, lambda text: spare)
            with patch.object(engine, "system_synth", system):
                self.assertTrue(attempt("bad", "good"))
                self.assertEqual(tried, ["bad", "good"])
                self.assertFalse(attempt("bad", "bad"))
                self.assertEqual(tried, ["bad"])

    def test_mixed_text_gets_a_chinese_voice(self):
        logs = []
        worker = reader.Worker(type("Db", (), {"log": staticmethod(logs.append)}))
        cfg = {"command": [], "language": "en"}
        worker.voices = [("Zira", "en-US"), ("Huihui", "zh-CN")]
        self.assertEqual(worker.fit("一句中文 commit", "Zira", cfg), "Huihui")
        self.assertEqual(worker.fit("English only", "Zira", cfg), "Zira")
        self.assertEqual(worker.fit("中文", "typo", cfg), "typo")
        self.assertEqual(worker.fit("中文", "Zira", {"command": ["x"]}), "Zira")
        self.assertFalse(logs)
        worker.voices = worker.voices[:1]
        self.assertEqual(worker.fit("中文", "Zira", cfg), "Zira")
        self.assertIn("no Chinese voice", logs[0])

    def test_skipped_chinese_is_logged(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            out = Path(tmp)/"fake.wav"
            for text, count in (("这一句中文很长但是声音只有零点一秒", 1), ("短句", 0), ("a long English sentence", 0)):
                logs = []
                with patch.object(engine, "system_synth", lambda *a: wav(out)):
                    engine.synthesize(text, "v", out, {"command": [], "timeout": 1}, lambda: False, logs.append)
                self.assertEqual(len(logs), count)

    def test_spare_voice_follows_the_text(self):
        worker = reader.Worker(None)
        worker.voices = [("Zira", "en-US"), ("Huihui", "zh-CN")]
        self.assertEqual(worker.spare("你好", {"language": "en"}, None), "Huihui")
        self.assertEqual(worker.spare("hello", {"language": "en"}, None), "Zira")

    def test_fallback(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            out = Path(tmp)/"fake.wav"
            logs = []
            for code in ("raise SystemExit(1)", "import time;time.sleep(2)",
                         "import sys;open(sys.argv[1],'wb').close()"):
                cfg = {"command":[sys.executable,"-B","-c",code,"{out}"],"timeout":.3}
                with patch.object(engine, "system_synth", lambda *a: wav(out)):
                    self.assertTrue(engine.synthesize("text", "", out, cfg, lambda:False, logs.append))
            self.assertEqual(len(logs), 3)
            with patch.object(engine, "system_synth", side_effect=OSError):
                self.assertFalse(engine.synthesize("text", "", out, cfg, lambda:False, logs.append))
