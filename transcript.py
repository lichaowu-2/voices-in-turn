"""The only module that depends on the private JSONL format."""
import json
import re
import time
from datetime import datetime
from pathlib import Path

from filters import redact


def injected(text):
    return re.match(r"^\s*<(?:task-notification|peer-message|scheduled-task|teammate-message|cron-task)\b", text)


def later_turn(row, job):
    """A delayed worker may already see the next turn in the same file."""
    stamp = row.get("timestamp")
    if not isinstance(stamp, str) or job["kind"] != "stop":
        return False
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() > job["time"]
    except (ValueError, OverflowError, OSError):
        return False


def scan(job, cfg):
    """Return the latest turn and whether the requested tool was observed."""
    # "before" is the text ahead of the latest one. It may end in "password:".
    path = job.get("transcript")
    if not path:
        return "", "", False
    text = uid = before = last = ""
    tool = job.get("tool")
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
                if row.get("isSidechain") or row.get("agent_id") or row.get("agentId"):
                    continue
                if later_turn(row, job):
                    break
                if row.get("type") == "user":
                    text = uid = ""
                    continue
                if row.get("type") != "assistant":
                    continue
                parts = []
                for block in row["message"]["content"]:
                    if block.get("type") == "text":
                        part = block["text"].strip()
                        if part and not injected(part):
                            parts.append(part)
                    if block.get("type") == "tool_use":
                        if parts:
                            text, uid = "\n".join(parts), row.get("uuid", "")
                            before, last = last, text
                            parts.clear()
                        if tool and block.get("id") == tool:
                            return redact(text, cfg, before), uid, True
                        text = uid = ""
                if parts:
                    text, uid = "\n".join(parts), row.get("uuid", "")
                    before, last = last, text
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return redact(text, cfg, before), uid, False


def resolve(job, cfg, cancelled):
    kind = job["kind"]
    fallback = job.get("text", "")
    if kind not in ("stop", "ask", "middle"):
        return fallback, ""
    deadline = time.monotonic() + (10 if kind == "ask" else 0.8)
    while job.get("transcript") and not cancelled():
        try:
            text, uid, found = scan(job, cfg)
        except (OSError, UnicodeError):
            text, uid, found = "", "", False
        if kind == "stop":
            if text and fallback and text.strip() == fallback.strip():
                return fallback, uid
            if "text" not in job and time.monotonic() >= deadline:
                return text, uid
        elif found and text:
            return text, uid
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if kind == "stop" and "text" not in job:
                return text, uid
            break
        time.sleep(min(0.12, remaining))
    return fallback, ""
