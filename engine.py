"""Local synthesis and synchronous, interruptible playback."""
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import wave

from filters import HAN

WIN = sys.platform == "win32"
MAC = sys.platform == "darwin"
SYSTEM = "System.Speech" if WIN else "say" if MAC else "espeak-ng"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0) if WIN else 0
PS = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
INIT = ("$ErrorActionPreference='Stop';"
        "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
        "[Console]::InputEncoding=[Text.UTF8Encoding]::new($false);"
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;")


# macOS joke voices share the en_US tag but are hard to understand.
NOVELTY = {"Albert", "Bad News", "Bahh", "Bells", "Boing", "Bubbles", "Cellos", "Good News",
           "Jester", "Organ", "Superstar", "Trinoids", "Whisper", "Wobble", "Zarvox"}
# Reads "+pid" and "-pid" lines. The pipe closes when the worker dies, however it dies.
WATCH = """import os, signal, sys
live = set()
for line in sys.stdin:
    (live.add if line[0] == '+' else live.discard)(int(line[1:]))
for pid in live:
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass
"""
guardian = None


class Cancelled(Exception):
    pass


class Limits(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION, flattened."""
    _fields_ = [("times", ctypes.c_int64*2), ("flags", ctypes.c_uint32), ("sets", ctypes.c_size_t*2),
                ("processes", ctypes.c_uint32), ("affinity", ctypes.c_size_t),
                ("classes", ctypes.c_uint32*2), ("io", ctypes.c_uint64*6), ("memory", ctypes.c_size_t*4)]


def guard():
    """Tie all later children to this process, so killing the worker also stops its sound."""
    global guardian
    if not WIN:
        guardian = subprocess.Popen([sys.executable, "-B", "-c", WATCH], stdin=subprocess.PIPE,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = ctypes.c_void_p
    job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (job and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel.AssignProcessToJobObject(job, ctypes.c_void_p(kernel.GetCurrentProcess()))):
        raise OSError("job object unavailable")
    guardian = job  # Never closed by hand. Windows closes it when this process ends.


def tell(sign, pid):
    if guardian and not WIN:
        try:
            guardian.stdin.write(f"{sign}{pid}\n".encode())
            guardian.stdin.flush()
        except OSError:
            pass


def run(args, data, timeout, stop, **extra):
    if stop():
        raise Cancelled()
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=dict(os.environ, **extra),
                            creationflags=HIDDEN, start_new_session=not WIN)
    tell("+", proc.pid)
    end = time.monotonic() + timeout
    try:
        while True:
            try:
                output, _ = proc.communicate(data.encode("utf-8") if data is not None else None,
                                             timeout=0.07)
                if proc.returncode:
                    raise OSError("command failed")
                return output.decode("utf-8", "replace")
            except subprocess.TimeoutExpired:
                data = None
                if stop():
                    raise Cancelled()
                if time.monotonic() >= end:
                    raise TimeoutError()
    finally:
        if proc.poll() is None:
            if WIN:
                try:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                   creationflags=HIDDEN, timeout=2, capture_output=True)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.kill()
            proc.wait()
        tell("-", proc.pid)


def system_voices(timeout=10, stop=lambda: False):
    try:
        if WIN:
            raw = run(PS + [INIT + "$s.GetInstalledVoices() | Where-Object Enabled | "
                      "ForEach-Object {ConvertTo-Json -Compress -InputObject "
                      "@($_.VoiceInfo.Name,$_.VoiceInfo.Culture.Name)}"], "", timeout, stop)
            return [tuple(json.loads(line)) for line in raw.splitlines() if line.strip()]
        if MAC:
            raw = run(["say", "-v", "?"], "", timeout, stop)
            return re.findall(r"(?m)^(.+?)\s+([a-z]{2,3}_[A-Z]{2})\s+", raw)
        raw = run(["espeak-ng", "--voices"], "", timeout, stop)
        return [(cols[1], cols[1]) for line in raw.splitlines()
                if len(cols := line.split()) >= 4 and cols[0].isdigit()]
    except (OSError, ValueError):
        return []


def ordered(voices, language):
    """Only voices that can read the language. Others are used when there are none."""
    def pick(match):
        return [name for name, lang in voices if name not in NOVELTY and match(lang.lower())]

    def cantonese(lang):
        return lang.startswith("yue") or lang.endswith("hk")
    if language == "zh":
        # espeak-ng also lists "latn" voices that only read romanized text.
        found = (pick(lambda x: x.startswith(("zh", "cmn")) and not cantonese(x) and "latn" not in x)
                 or pick(lambda x: cantonese(x) and "latn" not in x))
    else:
        found = pick(lambda x: x.startswith("en"))
    return list(dict.fromkeys(found or [name for name, _ in voices]))


def chinese(voices):
    return [name for name, lang in voices if lang.lower().startswith(("zh", "cmn", "yue"))]


def system_synth(text, voice, out, timeout, stop):
    if WIN:
        run(PS + [INIT + "if($env:VIT_NAME){$s.SelectVoice($env:VIT_NAME)};"
                  "$s.SetOutputToWaveFile($env:VIT_OUT);"
                  "try{$s.Speak([Console]::In.ReadToEnd())}finally{$s.Dispose()}"],
            text, timeout, stop, VIT_NAME=voice, VIT_OUT=str(out))
    elif MAC:
        run(["say", "-o", str(out), "--file-format=WAVE", "--data-format=LEI16@22050"]
            + (["-v", voice] if voice else []) + ["-f", "-"], text, timeout, stop)
    else:
        run(["espeak-ng", "--stdin", "-b", "1", "-w", str(out)]
            + (["-v", voice] if voice else []), text, timeout, stop)


def duration(path):
    with wave.open(str(path), "rb") as wav:
        frames = wav.getnframes()
        if not frames:
            raise ValueError()
        wav.setpos(frames-1)
        if len(wav.readframes(1)) != wav.getnchannels() * wav.getsampwidth():
            raise ValueError()
        return frames / wav.getframerate()


def synthesize(text, voice, out, cfg, stop, log, spare=None):
    """Try the assigned voice, then the system voice that spare(text) suggests."""
    cmd = cfg["command"]
    for retry in (False, True):
        custom = bool(cmd) and not retry
        try:
            if retry:
                default = spare(text) if spare else ""
                if not cmd and default in ("", voice):
                    break
                voice = default
            out.unlink(missing_ok=True)
            if custom:
                args = [a.replace("{out}", str(out)).replace("{voice}", voice) for a in cmd]
                run(args, text, cfg["timeout"], stop)
            else:
                system_synth(text, voice, out, cfg["timeout"], stop)
            seconds = duration(out)
            if seconds >= 5 * max(1, len(text)/4):
                raise ValueError()
            if len(re.findall(HAN, text)) > max(10, 15*seconds):
                log("speech is too short for the text, some Chinese was probably skipped")
            return True
        except Cancelled:
            raise
        except Exception:
            log("custom synthesis failed" if custom else "system synthesis failed")
    return False


def player(path):
    if WIN:
        if path.suffix.lower() != ".wav":
            raise ValueError("Windows playback supports WAV only")
        return PS + ["$ErrorActionPreference='Stop';"
                     "(New-Object System.Media.SoundPlayer($env:VIT_OUT)).PlaySync()"]
    if MAC:
        return ["afplay", str(path)]
    for name, args in [("aplay", ["-q"]), ("paplay", []),
                       ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "error"])]:
        if shutil.which(name) and (name == "ffplay" or path.suffix.lower() == ".wav"):
            return [name, *args, str(path)]
    raise ValueError("No suitable player. Install aplay or paplay for WAV, ffplay for other formats.")


def play(path, stop, timeout):
    if path.suffix.lower() == ".wav":
        timeout = max(timeout, duration(path) + 5)
    run(player(path), "", timeout, stop, VIT_OUT=str(path))


def chunks(text):
    while len(text) > 200:
        ends = list(re.finditer(r"[。！？!?\n]|\.(?=\s|$)", text[:200]))
        cut = ends[-1].end() if ends else 200
        yield text[:cut]
        text = text[cut:].lstrip()
    if text:
        yield text
