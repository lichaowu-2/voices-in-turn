"""Small, serialized state transactions and atomic FIFO files."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import time
import uuid

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from filters import valid

DEFAULT = json.loads(Path(__file__).with_name("config.example.json").read_text("utf-8"))
TEMP = re.compile(r"vit-[0-9a-f]{32}\.tmp(?:\.wav)?$")
SWITCH = ("off", "until", "override")
CLOCK = r"(?:[01]\d|2[0-3]):[0-5]\d"


def validate(values):
    if not isinstance(values, dict):
        raise ValueError("expected an object")
    for k, v in values.items():
        if k not in DEFAULT or type(v) is not type(DEFAULT[k]):
            if not (k == "timeout" and type(v) is float):
                raise ValueError("unknown key or invalid type: " + k)
        if isinstance(v, list) and not all(isinstance(x, str) and x for x in v):
            raise ValueError("expected nonempty strings: " + k)
        if isinstance(v, dict) and not all(a and isinstance(b, str) for a, b in v.items()):
            raise ValueError("expected string mapping: " + k)
        if type(v) in (float, int) and not (0 < v < 1e9 or (k == "history" and v == 0)):
            raise ValueError("invalid number: " + k)
    cfg = {**DEFAULT, **values}
    if cfg["language"] not in ("zh", "en"):
        raise ValueError("language must be zh or en")
    for interval in cfg["quiet_hours"]:
        if not re.fullmatch(CLOCK + "-" + CLOCK, interval) or interval[:5] == interval[6:]:
            raise ValueError("quiet_hours expects HH:MM-HH:MM with different times")
    if cfg["command"] and not any("{out}" in a for a in cfg["command"]):
        raise ValueError("command requires {out}")
    return cfg


def quiet_until(state, cfg, now=None):
    now = time.time() if now is None else now
    end = max(now, state.get("until", 0))
    local = datetime.fromtimestamp(now)
    for interval in cfg["quiet_hours"]:
        start, finish = interval.split("-")
        if start > finish and local.strftime("%H:%M") < start:
            day = local - timedelta(days=1)
        else:
            day = local
        a, b = [day.replace(hour=int(t[:2]), minute=int(t[3:]), second=0, microsecond=0)
                for t in (start, finish)]
        if start > finish:
            b += timedelta(days=1)
        if a <= local < b and state.get("override", 0) < b.timestamp():
            end = max(end, b.timestamp())
    return end if end > now else 0


class Lock:
    def __init__(self, path):
        self.path = path
        self.file = None

    def acquire(self, wait=True):
        # running() takes the lock for an instant. Outlast that before giving up.
        end = time.monotonic() + 0.05
        f = self.path.open("a+b")
        while True:
            try:
                if os.name == "nt":
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.file = f
                return True
            except OSError:
                if not wait and time.monotonic() >= end:
                    f.close()
                    return False
                time.sleep(0.015)

    def release(self):
        if self.file:
            self.file.close()
            self.file = None


def patient(action):
    """Windows refuses to rename or delete for as long as another program has the file open, so keep trying a while."""
    end = time.monotonic() + (2 if os.name == "nt" else 0)
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.05)


def swap(source, path):
    patient(lambda: source.replace(path))


def atomic(path, data):
    tmp = path.parent / ("vit-" + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("wb") as f:
            f.write(data.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        swap(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def encode(obj):
    return valid(json.dumps(obj, ensure_ascii=False))


def number(v):
    return type(v) in (int, float) and 0 <= v < 1e12


def count(v):
    return type(v) is int and v >= 0


def check(job):
    """Raise ValueError unless it has the shape of a queue entry."""
    if not isinstance(job, dict) or job.get("kind") not in ("stop", "middle", "ask", "play", "say", "replay"):
        raise ValueError()
    if not count(job.get("id")) or not isinstance(job.get("session"), str) or type(job.get("quiet")) is not bool:
        raise ValueError()
    if not number(job.get("time")) or not all(isinstance(job.get(k, ""), str) for k in ("text", "voice")):
        raise ValueError()
    suffix = job.get("suffix", ".wav")
    if job["kind"] == "play" and not (isinstance(suffix, str) and re.fullmatch(r"\.[a-zA-Z0-9]{1,12}", suffix)):
        raise ValueError("invalid audio extension")


def check_state(s):
    """Raise ValueError if valid JSON doesn't have the shape that the reader writes. Keys may be missing."""
    def text(v):
        return isinstance(v, str)

    def rows(v, *tests):
        return isinstance(v, list) and all(
            isinstance(row, list) and len(row) == len(tests) and all(t(x) for t, x in zip(tests, row)) for row in v)

    def record(r):
        return isinstance(r, dict) and count(r.get("id")) and all(
            isinstance(r.get(k), str) for k in ("session", "text", "voice", "kind"))
    tables = dict(voices=text, active=number, seen=lambda v: rows(v, text, text, number),
                  limits=lambda v: rows(v, number, lambda x: x is None or text(x)))
    if not isinstance(s, dict) or not all(
            count(s.get(k, 0)) for k in ("seq", "next_voice", "missed", "limited", "dropped", "hushed")):
        raise ValueError()
    if not all(isinstance(s.get(k, []), list) and all(map(count, s.get(k, []))) for k in ("done", "late")):
        raise ValueError()
    for key, test in tables.items():
        if not isinstance(s.get(key, {}), dict) or not all(map(test, s.get(key, {}).values())):
            raise ValueError()
    history = s.get("history", [])
    if not isinstance(history, list) or not all(map(record, history)):
        raise ValueError()
    if "current" in s:
        check(s["current"])


def position(path):
    """The number of a queue file. Entries start at 1, so 0 is any other name."""
    return int(path.stem) if re.fullmatch("[0-9]{20}", path.stem) else 0


class Store:
    def __init__(self, home):
        self.home = Path(home).expanduser().resolve()
        self.queue = self.home / "queue"
        self.queue.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.player = Lock(self.home / "player.lock")
        self.state = self.home / "state.json"
        self.switch = self.home / "switch.json"
        self.logfile = self.home / "reader.log"
        self.unread = set()  # Queue files that could not be read

    def cleanup(self):
        """Only for the holder of the player lock. No one else writes .tmp.wav files, so any left are stale."""
        for folder in (self.home, self.queue):
            for path in folder.glob("vit-*.tmp*"):
                try:
                    if TEMP.fullmatch(path.name) and path.is_file() and (
                            path.suffix == ".wav" or time.time()-path.stat().st_mtime > 86400):
                        path.unlink(missing_ok=True)
                except OSError:
                    self.log("cannot remove a temporary file")

    def log(self, message):
        """Never raises. Reading aloud matters more than the log."""
        lock = Lock(self.home / "log.lock")
        try:
            lock.acquire()
            try:
                if self.logfile.exists() and self.logfile.stat().st_size >= 65536:
                    self.logfile.replace(self.home / "reader.log.1")
            except OSError:
                pass  # Another program has it open. Rotate next time.
            with self.logfile.open("a", encoding="utf-8") as f:
                print(time.strftime("%Y-%m-%d %H:%M:%S"), message, file=f)
        except OSError:
            pass
        finally:
            lock.release()

    def config(self):
        cache = self.home / "last-good.json"
        self.error = ""
        try:
            cfg = validate(json.loads((self.home / "config.json").read_text("utf-8-sig")))
        except FileNotFoundError:
            cfg = DEFAULT
        except (OSError, ValueError) as e:
            self.error = str(e)
            if cache.exists():
                try:
                    return validate(json.loads(cache.read_text("utf-8")))
                except (OSError, ValueError):
                    pass
            return DEFAULT
        raw = encode(cfg)
        if not cache.exists() or cache.read_bytes() != raw.encode("utf-8"):
            atomic(cache, raw)
        return cfg

    def load_switch(self, state, damaged):
        """The switch and quiet time live apart from state.json. In doubt the reader stays silent."""
        saved = None
        try:
            data = self.switch.read_bytes()
        except FileNotFoundError:
            # First run, or the first run after 1.0.1 which kept these in state.json. Otherwise the file was lost.
            data = b"" if damaged or state.get("switch_saved") else encode({k: state[k] for k in SWITCH if k in state}).encode("utf-8")
            saved = ""
        try:
            values = json.loads(data.decode("utf-8"))
            if not isinstance(values, dict) or type(values.get("off", False)) is not bool or not all(
                    type(values.get(k, 0)) in (int, float) and 0 <= values.get(k, 0) < 1e11 for k in SWITCH[1:]
                    ) or not count(values.get("hushed", 0)):
                raise ValueError()
            return data.decode("utf-8") if saved is None else saved, values
        except ValueError:
            if data:
                (self.home / "switch.bad").write_bytes(data)
            values = {"off": True, "damaged": True}
            raw = encode(values)
            atomic(self.switch, raw)
            self.log("switch.json was damaged or lost, the reader is off until you run on")
            return raw, values

    def load(self):
        self.damaged = False
        if not self.state.exists():
            return "{}", {}
        data = self.state.read_bytes()
        try:
            raw = data.decode("utf-8")
            s = json.loads(raw)
            check_state(s)
            return raw, s
        except ValueError:
            self.damaged = True
            swap(self.state, self.home / "state.bad")
            self.log("state.json was damaged, kept as state.bad and started over")
            # Continue numbering after whatever is still queued.
            last = self.newest()
            return "{}", {"seq": last} if last else {}

    @contextmanager
    def transaction(self):
        lock = Lock(self.home / "state.lock")
        lock.acquire()
        try:
            raw, s = self.load()
            saved, switch = self.load_switch(s, self.damaged)
            for key in SWITCH + ("damaged",):
                s.pop(key, None)
            s.update({k: v for k, v in switch.items() if k in SWITCH + ("damaged",)})
            s["switch_saved"] = True
            # Saved in both files, since quiet time can begin while state.json can't be saved. Older switch files lack it.
            hushed = max(s.get("hushed", 0), switch.get("hushed", 0))
            if hushed:
                s["hushed"] = hushed
                s["seq"] = max(s.get("seq", 0), hushed)
            cfg = self.config()
            yield s, cfg
            switch = {k: s.pop(k) for k in SWITCH + ("damaged",) if k in s}
            if s.get("hushed"):
                switch["hushed"] = s["hushed"]
            switch = encode(switch)
            if switch != saved:
                atomic(self.switch, switch)
            if encode(s) != raw:
                atomic(self.state, encode(s))
        finally:
            lock.release()

    def running(self):
        probe = Lock(self.player.path)
        if not probe.acquire(False):
            return True
        probe.release()
        return False

    def finished(self, s, number):
        """Whether an entry was played or cleared, even if its file could not be removed."""
        return 0 < number <= s.get("dropped", 0) or number in s.get("done", [])

    def sweep(self, s):
        """Try again to remove finished entries, and forget the numbers of those that are gone."""
        for path in self.queue.glob("*.json"):
            if self.finished(s, position(path)):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        here = set(map(position, self.queue.glob("*.json")))
        for key in ("done", "late"):
            s[key] = [n for n in s.get(key, []) if n in here]

    def jobs(self, s, ordered=False):
        """Entries that can't be read now stay in the queue. With ordered, nothing after such an entry is returned,
        unless it's in "late", which means that the others have waited for it long enough."""
        for path in sorted(self.queue.glob("*.json")):
            if self.finished(s, position(path)):
                continue
            try:
                job = json.loads(path.read_text("utf-8"))
                self.unread.discard(path)
                check(job)
                if path != self.entry(job):
                    raise ValueError()
            except OSError:
                if path not in self.unread:
                    self.unread.add(path)
                    self.log("cannot read a queue entry yet")
                if ordered and position(path) not in s.get("late", []):
                    return
                continue
            except ValueError:
                self.log("invalid queue entry")
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            yield path, job

    def remove(self, path):
        """Whether the file is gone."""
        try:
            patient(lambda: path.unlink(missing_ok=True))
            return True
        except OSError:
            self.log("cannot remove a file")
            return False

    def clear(self):
        """Empty the queue without reading it, so entries that can't be read go too. Returns how many files are left."""
        left = 0
        for path in self.queue.glob("*.json"):
            copies = self.home.glob(f"play-{position(path)}.*")
            left += sum(not self.remove(p) for p in [path, *copies])
        return left

    def newest(self):
        """The highest number in the queue. state.json may lag behind when it could not be saved."""
        return max(map(position, self.queue.glob("*.json")), default=0)

    def entry(self, job):
        return self.queue / f"{job['id']:020}.json"

    def save(self, job):
        atomic(self.entry(job), encode(job))

    def audio(self, job):
        return self.home / f"play-{job['id']}{job.get('suffix', '.wav')}"

    def discard(self, job):
        if job.get("kind") == "play":
            self.remove(self.audio(job))
