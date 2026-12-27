"""voices-in-turn 1.0.3"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import threading
import uuid

import engine
from filters import HAN, RULES, redact, speech
from phrases import PROMPTS
from storage import Store, atomic, position, quiet_until
from transcript import injected, resolve

SCRIPT = Path(__file__).resolve()
HOUR = 3600


def launch(db):
    if not db.running():
        flags = engine.HIDDEN | (subprocess.CREATE_NEW_PROCESS_GROUP if engine.WIN else 0)
        subprocess.Popen([sys.executable, "-B", str(SCRIPT), "worker"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=flags,
                         start_new_session=not engine.WIN, cwd=db.home)


def launcher(db):
    path = db.home / "vit.py"
    # Same process on purpose. On Windows os.execv splits arguments at spaces and loses the exit code.
    body = ("# -*- coding: utf-8 -*-\nimport runpy, sys\n"
            "sys.dont_write_bytecode = True\n"
            f"sys.path.insert(0, {str(SCRIPT.parent)!r})\n"
            f"runpy.run_path({str(SCRIPT)!r}, run_name='__main__')\n")
    if not path.exists() or path.read_bytes() != body.encode("utf-8"):
        atomic(path, body)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def limited(db, state, cfg, key, now, fingerprint=None):
    buckets = state.setdefault("limits", {})
    for name in list(buckets):
        buckets[name] = [row for row in buckets[name] if now-row[0] < 3600]
        if not buckets[name]:
            del buckets[name]
    rows = buckets.setdefault(key, [])
    if fingerprint and any(now-t < 600 and h == fingerprint for t, h in rows):
        return "duplicate within ten minutes"
    if len(rows) >= cfg["hourly"]:
        state["limited"] = state.get("limited", 0) + 1
        db.log("hourly limit reached")
        return "hourly limit reached"
    rows.append([now, fingerprint])
    return ""


def enqueue(db, s, cfg, job, copy=None, checksum=None):
    now = time.time()
    quiet = quiet_until(s, cfg, now)
    if s.get("off"):
        return "reader is off"
    if job["kind"] in ("play", "say", "replay") and quiet:
        return "do not disturb is active"
    if job["kind"] in ("play", "say"):
        checksum = checksum or digest(job["text"].encode("utf-8"))
        reason = limited(db, s, cfg, "source:"+job["session"], now, job["kind"]+checksum)
        if reason:
            return reason
    s["seq"] = job["id"] = max(s.get("seq", 0), db.newest())+1
    job.update(time=now, quiet=bool(quiet))
    if copy:
        copy.replace(db.audio(job))
    try:
        db.save(job)
    except OSError:
        db.discard(job)
        raise
    return ""


def hook(db, data, middle=False):
    queued = False
    try:
        with db.transaction() as (s, cfg):
            launcher(db)
            sid = data.get("session_id")
            event = data.get("hook_event_name")
            if not isinstance(sid, str) or not sid or "agent_id" in data or s.get("off") or event == "UserPromptSubmit":
                return
            job = dict(session=sid, folder=data.get("cwd", ""), transcript=data.get("transcript_path"))
            if event == "Stop" and not middle:
                job["kind"] = "stop"
                raw = data.get("last_assistant_message")
                if raw:
                    if injected(raw):
                        return
                    if not isinstance(raw, str):
                        raise ValueError("invalid assistant message")
                    job["text"] = redact(raw, cfg)
            elif event == "PreToolUse":
                ask = data.get("tool_name") == "AskUserQuestion"
                if ask == middle:
                    return
                job.update(kind="ask" if ask else "middle", tool=data.get("tool_use_id"))
                if ask:
                    questions = data.get("tool_input", {}).get("questions", [])
                    job["text"] = redact("\n".join(q["question"] for q in questions), cfg)
            else:
                return
            queued = not enqueue(db, s, cfg, job)
    except OSError:
        if not queued:
            raise
        db.log("cannot save state")
    launch(db)


def remember(s, cfg, record):
    history = s.setdefault("history", [])
    history.append(record)
    del history[:max(0, len(history)-cfg["history"])]


def accept(db, s, cfg, job, uid, raw):
    sid = job["session"]
    seen = s.setdefault("seen", {}).setdefault(sid, [])
    kind = job["kind"]
    identity = job.get("tool") if kind == "ask" else uid
    key = kind+":"+identity if identity else ""
    stamp = job["time"]
    fingerprint = digest((kind+raw).encode("utf-8"))
    for prior, h, t in seen:
        if key and key == prior:
            return False
        if (not key or not prior) and h == fingerprint and abs(stamp-t) <= 10:
            return False
    # Intermediate updates have their own allowance, so they can't use up the one for replies.
    if limited(db, s, cfg, ("middle:" if kind == "middle" else "session:")+sid, time.time()):
        return False
    seen.append([key, fingerprint, stamp])
    del seen[:-200]
    return True


def forget(s, now):
    """Drop duplicate records after 12 idle hours and voices after 30 days."""
    active = s.setdefault("active", {})
    seen, voices = s.setdefault("seen", {}), s.setdefault("voices", {})
    for sid in {*seen, *voices, *active}:
        idle = now - active.setdefault(sid, now-12*HOUR)
        if idle >= 12*HOUR:
            seen.pop(sid, None)
        if idle >= 720*HOUR:
            voices.pop(sid, None)
            del active[sid]


def same_folder(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def assign(s, cfg, job, available):
    sid = job["session"]
    now = time.time()
    active = s.setdefault("active", {})
    active[sid] = now
    mapping = s.setdefault("voices", {})
    others = [v for k, v in mapping.items() if k != sid and now-active.get(k, 0) < 12*HOUR]
    folder = job.get("folder")
    fixed = folder and next((v for k, v in cfg["folders"].items() if same_folder(k, folder)), "")
    if fixed:
        mapping[sid] = fixed
    elif sid not in mapping or mapping[sid] not in available:
        index = s.get("next_voice", 0) % max(1, len(available))
        # min() keeps the first of equals, so this is plain rotation unless a voice is taken.
        mapping[sid] = min(available[index:]+available[:index], key=others.count, default="")
        s["next_voice"] = index+1
    voice = mapping[sid]
    return voice, voice in others


def custom_voices(cfg):
    return cfg["voices"] if any("{voice}" in a for a in cfg["command"]) else []


class Worker:
    def __init__(self, db):
        self.db = db
        self.voices = None
        self.due = None  # What to save about the item just played
        self.taken = False  # Whether the current item has left the queue
        self.done = set()  # Numbers of finished items whose files could not be removed yet

    def sweep(self, s):
        """The numbers also go into the state, so that no later worker plays these items again."""
        s["done"] = sorted({*s.get("done", []), *self.done})
        self.db.sweep(s)
        self.done = set(s["done"])

    def take(self, path, number):
        self.taken = True
        self.done.add(number)
        try:
            with self.db.transaction() as (s, _):
                if self.db.remove(path):
                    self.done.discard(number)
                else:
                    self.sweep(s)
        except OSError:
            self.db.log("cannot save state")  # The next round tries again.

    def settle(self, s, cfg):
        if self.due:
            self.due(s, cfg)
        s.pop("current", None)

    def run(self, idle=30):
        db = self.db
        if not db.player.acquire(False):
            return
        end = time.monotonic()+idle
        failed = None
        try:
            try:
                with db.transaction() as (s, cfg):
                    db.cleanup()
                    if s.get("current"):
                        old = s.pop("current")
                        # Stopped before it left the queue, so it will be read now.
                        if db.finished(s, old["id"]) or not db.entry(old).exists():
                            db.discard(old)
                            db.log("previous playback interrupted")
            except OSError:
                db.log("cannot save state")
            while True:
                try:
                    with db.transaction() as (s, cfg):
                        self.settle(s, cfg)
                        self.sweep(s)
                        entry = None
                        if not s.get("off"):
                            unread = len(db.unread)
                            entry = next(db.jobs(s, True), None)
                            if len(db.unread) > unread:
                                # Wait for it as long as for new work. After that the others go first.
                                end = time.monotonic()+idle
                            elif not entry and time.monotonic() >= end:
                                entry = next(db.jobs(s), None)
                                # Saved, so that neither this worker nor a later one waits for the same file again.
                                s["late"] = sorted({*s["late"], *map(position, db.unread)})
                        if entry:
                            forget(s, time.time())
                            path, job = entry
                            s["current"] = job
                            s["seq"] = max(s.get("seq", 0), job["id"])
                        elif time.monotonic() >= end:
                            # Release inside the producer transaction to close the idle race.
                            db.player.release()
                            return
                    self.due = None
                except OSError:
                    # The item is still queued. Try again, or leave it to the next worker.
                    db.log("cannot save state")
                    if not db.player.file or time.monotonic() >= end:
                        return
                    time.sleep(0.15)
                    continue
                if not entry:
                    time.sleep(0.15)
                    continue
                self.taken = False
                try:
                    self.handle(path, job, cfg)
                except engine.Cancelled:
                    pass
                except Exception as exc:
                    if isinstance(exc, OSError) and not self.taken:
                        # Most likely the state could not be saved. The item is still queued, so try again,
                        # or leave it to the next worker.
                        if path != failed:
                            failed = path
                            end = time.monotonic()+idle
                            db.log("cannot save state")
                        elif time.monotonic() >= end:
                            return
                        time.sleep(0.15)
                        continue
                    db.log("queue item failed")
                if not self.taken:
                    self.take(path, job["id"])
                db.discard(job)
                try:
                    with db.transaction() as (s, cfg):
                        self.settle(s, cfg)
                    self.due = None
                except OSError:
                    db.log("cannot save state")  # The next round tries again.
                end = time.monotonic()+idle
        finally:
            db.player.release()

    def handle(self, path, job, cfg):
        db = self.db
        kind = job["kind"]
        session = kind in ("stop", "ask", "middle")
        p = PROMPTS[cfg["language"]]

        def cancelled():
            with db.transaction() as (s, current):
                return bool(s.get("off") or s.get("current", {}).get("skip"))

        def stop():
            with db.transaction() as (s, current):
                active = s.get("current", {})
                if quiet_until(s, current):
                    active["pause"] = True
                return bool(s.get("off") or active.get("skip") or active.get("pause"))

        if cancelled():
            return
        raw, uid = resolve(job, cfg, cancelled)
        if kind == "play":
            text = ""
        elif kind == "replay":
            text = redact(raw, cfg)
        else:
            text = speech(raw, cfg, sanitized=True)
            if not text:
                return
            if kind == "middle":
                text = re.split(r"(?<=[。！？!?])|(?<=\.)(?=\s|$)|\n", text, maxsplit=1)[0][:50]
        available = custom_voices(cfg)
        if kind != "play" and not cfg["command"]:
            if self.voices is None:
                self.voices = engine.system_voices(min(cfg["timeout"], 10), cancelled)
            available = engine.ordered(self.voices, cfg["language"])
        with db.transaction() as (s, cfg):
            active = s.get("current", {})
            if s.get("off") or active.get("skip"):
                return
            if session and not job.get("resume") and not accept(db, s, cfg, job, uid, raw):
                return
            voice = job.get("voice", "")
            prefix = ""
            if session:
                voice, shared = assign(s, cfg, job, available)
                if shared and job.get("folder"):
                    name = re.split(r"[\\/]", job["folder"].rstrip("/\\"))[-1]
                    prefix = redact(p["folder"].format(name=name), cfg)
            elif kind == "say":
                voice = next(iter(available), "")
            record = dict(id=job["id"], session=job["session"], text=text, voice=voice, kind=kind)
            quiet = quiet_until(s, cfg)
            if job["quiet"] or job["id"] <= s.get("hushed", 0) or quiet or active.get("pause"):
                if not cfg["catch_up"]:
                    if session:
                        record["missed"] = True
                        remember(s, cfg, record)
                        s["missed"] = s.get("missed", 0)+1
                    return
                active.pop("pause", None)
            missed = s.get("missed", 0)
        # Only now, so a state that can't be saved loses nothing.
        self.take(path, job["id"])
        played = False
        try:
            while quiet:
                if cancelled():
                    return
                time.sleep(0.15)
                with db.transaction() as (s, cfg):
                    quiet = quiet_until(s, cfg)
                    if not quiet:
                        s.get("current", {}).pop("pause", None)
            if missed and self.speak(p["missed"].format(n=missed), voice, cfg, stop):
                with db.transaction() as (s, _):
                    s["missed"] = 0
            if stop():
                return
            if kind == "play":
                engine.play(db.audio(job), stop, cfg["timeout"])
                played = True
            else:
                played = self.speak(prefix+text, voice, cfg, stop)
        finally:
            # May run again if the state can't be saved.
            def due(s, cfg):
                active = s.get("current", {})
                if played:
                    if text and self.broken:
                        record["failed"] = True
                    remember(s, cfg, record)
                elif active.get("pause") and not active.get("skip") and session:
                    if cfg["catch_up"]:
                        job.update(resume=True, quiet=True)
                        db.save(job)
                        self.done.discard(job["id"])
                        s["done"] = [n for n in s.get("done", []) if n != job["id"]]
                    else:
                        record["missed"] = True
                        remember(s, cfg, record)
                        s["missed"] = s.get("missed", 0)+1
                elif text and kind != "replay" and not (active.get("pause") or active.get("skip") or s.get("off")):
                    record["failed"] = True
                    remember(s, cfg, record)
            self.due = due

    def spare(self, text, cfg, stop):
        """The voice to retry with. Chinese text always needs a Chinese one."""
        if self.voices is None:
            self.voices = engine.system_voices(min(cfg["timeout"], 10), stop)
        language = "zh" if re.search(HAN, text) else cfg["language"]
        return next(iter(engine.ordered(self.voices, language)), "")

    def fit(self, text, voice, cfg):
        """An English voice skips Chinese without an error, so use a Chinese one for that part."""
        lang = dict(self.voices or []).get(voice)
        if cfg["command"] or lang is None or not re.search(HAN, text):
            return voice
        able = engine.chinese(self.voices)
        if voice in able:
            return voice
        if not able:
            self.db.log("no Chinese voice installed, Chinese text may be skipped")
            return voice
        return engine.ordered(self.voices, "zh")[0]

    def speak(self, text, voice, cfg, stop):
        """Keep one segment ahead. Only the worker thread may start playback."""
        db = self.db
        parts = iter(engine.chunks(text))
        paths = [db.home / ("vit-"+uuid.uuid4().hex+".tmp.wav") for _ in range(2)]
        abort = threading.Event()
        played = False
        self.broken = False  # Whether any segment failed

        def prepare(chunk, path):
            if stop():
                raise engine.Cancelled()

            def halt():
                return abort.is_set() or stop()
            return engine.synthesize(chunk, self.fit(chunk, voice, cfg), path, cfg, halt, db.log,
                                     lambda text: self.spare(text, cfg, halt))
        try:
            with ThreadPoolExecutor(1) as pool:
                current, spare = paths
                future = pool.submit(prepare, next(parts), current)
                try:
                    while future:
                        ok = future.result()
                        chunk = next(parts, None)
                        future = pool.submit(prepare, chunk, spare) if chunk else None
                        if ok:
                            try:
                                engine.play(current, stop, cfg["timeout"])
                                played = True
                            except (OSError, ValueError):
                                db.log("playback failed")
                                ok = False
                        self.broken = self.broken or not ok
                        current, spare = spare, current
                finally:
                    abort.set()
        finally:
            for path in paths:
                path.unlink(missing_ok=True)
        return played


def seconds(value):
    m = re.fullmatch(r"([1-9]\d{0,8})([smhd]?)", value)
    total = int(m[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400, "": 60}[m[2]] if m else 0
    if not 0 < total <= 365*86400:
        raise ValueError("use 30s, 15m, 2h, 1d or off, at most 365d")
    return total


def control(db, cmd, arg=None):
    with db.transaction() as (s, cfg):
        active = s.get("current", {})
        if cmd in ("on", "off"):
            s["off"] = cmd == "off"
            s.pop("damaged", None)
            if s["off"]:
                active["skip"] = True
                # Everything up to here is over, even if a file can't be removed. New items get higher numbers.
                s["dropped"] = s["seq"] = max(s.get("seq", 0), db.newest())
                left = db.clear()
                if left:
                    return f"The reader is off, but {left} file(s) in the queue could not be removed. They won't be read."
        elif cmd == "skip":
            active["skip"] = True
        elif arg == "off":
            s["until"] = 0
            s["override"] = max(s.get("override", 0), quiet_until(s, cfg))
        else:
            s["until"] = time.time()+seconds(arg)
            active["pause"] = True
            # Everything queued up to here counts as quiet. No file has to be read or written for that.
            s["hushed"] = s["seq"] = max(s.get("seq", 0), db.newest())


def doubts(cfg, voices):
    """Settings that are valid but have no effect."""
    found = ["disabled: no rule named "+name for name in cfg["disabled"] if name not in RULES]
    if not cfg["command"]:
        names = {name.casefold() for name, _ in voices}
        wanted = list(dict.fromkeys(cfg["folders"].values()))
        if voices:
            found += ["folders: voice not installed: "+name for name in wanted if name.casefold() not in names]
        if cfg["voices"]:
            found.append("voices: only used together with command")
    elif not custom_voices(cfg) and (cfg["voices"] or cfg["folders"]):
        found.append("voices, folders: command has no {voice}, so no voice can be chosen")
    return found


def report(db, status):
    with db.transaction() as (s, cfg):
        running = db.running()
        if not status:
            def shown(job):
                if job["kind"] in ("play", "replay") or "text" not in job:
                    return job
                return dict(job, text=speech(job["text"], cfg, sanitized=True))
            current = s.get("current") if running else None
            # An item stays in the queue until the worker has recorded it.
            return dict(current=shown(current) if current else None,
                        waiting=[shown(job) for _, job in db.jobs(s) if not current or job["id"] != current["id"]],
                        history=s.get("history", []))
        end = quiet_until(s, cfg)
        result = dict(enabled=not s.get("off"), worker=running,
                      dnd_until=datetime.fromtimestamp(end).isoformat() if end else None,
                      missed=s.get("missed", 0), rate_limited=s.get("limited", 0),
                      config_error=db.error or None, engine="custom" if cfg["command"] else engine.SYSTEM)
        errors = db.logfile.read_text("utf-8", "replace").splitlines() if db.logfile.exists() else []
        result["recent_log"] = errors[-5:]
        if s.get("damaged"):
            result["switch_error"] = "switch.json was damaged or lost, so the reader is off. Run vit on to resume."
        mark = db.logfile.stat().st_mtime_ns if errors else 0
        result["new_log"] = mark != s.get("last_log", 0)
        s["last_log"] = mark
    voices = engine.system_voices(min(10, cfg["timeout"]))
    result["system_voices"] = voices
    result["config_warnings"] = doubts(cfg, voices)
    if cfg["command"]:
        result["custom_voices"] = custom_voices(cfg) or "one default voice"
    if not voices:
        result["warning"] = "No system voices detected. System synthesis may be unavailable."
    if not any(lang.lower().startswith(("zh", "cmn", "yue")) for _, lang in voices):
        result["Chinese"] = ("Windows Settings > Time & language > Speech > Manage voices > Add voices > Chinese"
                             if engine.WIN else "System Settings > Accessibility > Spoken Content > System Voice > Chinese"
                             if engine.MAC else "Install espeak-ng and espeak-ng-data with Mandarin (cmn).")
    try:
        engine.player(Path("check.wav"))
    except ValueError as e:
        result["player_error"] = str(e)
    return result


def submit(db, cmd, arg, source):
    tmp = None
    checksum = None
    try:
        with db.transaction() as (s, cfg):
            if s.get("off"):
                return "reader is off"
            if quiet_until(s, cfg):
                return "do not disturb is active"
        job = dict(kind=cmd, session=source)
        if cmd == "play":
            path = Path(arg).resolve()
            engine.player(path)
            job["suffix"] = path.suffix.lower()
            tmp = db.home / ("vit-"+uuid.uuid4().hex+".tmp")
            shutil.copyfile(path, tmp)
            sha = hashlib.sha256()
            with tmp.open("rb") as audio:
                for block in iter(lambda: audio.read(65536), b""):
                    sha.update(block)
            checksum = sha.hexdigest()
            if job["suffix"] == ".wav":
                engine.duration(tmp)
        with db.transaction() as (s, cfg):
            if cmd == "say":
                job["text"] = redact(arg, cfg)
            if cmd == "replay":
                recent = next((r for r in reversed(s.get("history", []))
                               if (arg is None or r["id"] == arg) and r["text"]), None)
                if not recent:
                    return "no matching text history"
                job.update(session=recent["session"], text=recent["text"], voice=recent["voice"])
            reason = enqueue(db, s, cfg, job, tmp, checksum)
        if not reason:
            launch(db)
        return reason
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def main():
    for stream in (sys.stdout, sys.stderr):
        if stream:
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="vit")
    parser.add_argument("--version", action="version", version="1.0.3")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("on", "off", "skip", "status", "worker"):
        sub.add_parser(name)
    sub.add_parser("hook").add_argument("--middle", action="store_true")
    sub.add_parser("list").add_argument("--json", action="store_true")
    sub.add_parser("replay").add_argument("arg", type=int, nargs="?")
    for name in ("say", "play", "preview", "dnd"):
        child = sub.add_parser(name)
        child.add_argument("arg")
        if name in ("say", "play"):
            child.add_argument("--from", dest="source", default="default")
    args = parser.parse_args()
    cmd = args.cmd
    db = None
    try:
        db = Store(os.environ.get("SESSION_READER_HOME") or "~/.voices-in-turn")
        if cmd == "hook":
            hook(db, json.loads(sys.stdin.buffer.read().decode("utf-8-sig")), args.middle)
        elif cmd == "worker":
            try:
                engine.guard()
            except (OSError, AttributeError):
                db.log("cannot tie playback to the worker")
            Worker(db).run()
        elif cmd in ("on", "off", "skip", "dnd"):
            problem = control(db, cmd, getattr(args, "arg", None))
            if problem:
                print(problem, file=sys.stderr)
                return 1
        elif cmd in ("status", "list"):
            values = report(db, cmd == "status")
            if cmd == "list" and not args.json:
                for label, rows in values.items():
                    print(label)
                    for row in ([rows] if isinstance(rows, dict) else rows or []):
                        print(row["id"], row["session"], row["kind"] + ("(failed)" if row.get("failed") else ""),
                              row.get("text", ""))
            else:
                print(json.dumps(values, ensure_ascii=False, indent=2))
        elif cmd == "preview":
            with db.transaction() as (_, cfg):
                print(speech(Path(args.arg).read_text("utf-8-sig"), cfg))
        else:
            reason = submit(db, cmd, args.arg, getattr(args, "source", "default"))
            if reason:
                print("Not played: "+reason, file=sys.stderr)
                return 1
    except Exception as exc:
        if cmd in ("hook", "worker"):
            try:
                db.log(cmd+" failed: "+type(exc).__name__)
            except Exception:
                pass
            return 0
        print("Not played: "+str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

