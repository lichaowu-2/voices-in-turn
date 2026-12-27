"""Pure speech filters. Redact before any durable write."""
from bisect import bisect_left, bisect_right
from itertools import accumulate
import re
import unicodedata

from phrases import PROMPTS

KEYWORDS = ["口令", "密码", "密钥", "令牌", "秘钥", "token", "password",
            "passphrase", "passwd", "secret", "api key", "api_key", "api-key", "apikey",
            "private key", "access key", "private_key", "access_key", "pwd"]
# Every name that "disabled" accepts.
RULES = ("secrets", "code", "tags", "links", "tables", "lists", "inline", "markup", "paths", "files", "ids",
         "replace", "length")
HAN = r"[\u3400-\u9fff]"
ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)、])\s+")
# Only common extensions count, so "e.g." and "claude.ai" are words. Case is all lower or all upper.
EXT = ("txt md markdown rst log csv tsv json jsonl json5 yaml yml toml ini cfg conf env lock xml html htm css scss "
       "sass less js mjs cjs jsx ts tsx vue svelte py pyi pyc pyw ipynb java jar class kt kts scala swift cc cpp cxx "
       "hpp cs go rs rb php pl lua sql sh bash zsh fish ps1 psm1 bat cmd exe dll so dylib lib bin dat db sqlite "
       "sqlite3 pdf doc docx xls xlsx ppt pptx odt rtf epub png jpg jpeg gif svg webp bmp ico tif tiff psd heic mp3 "
       "wav flac ogg m4a aac mp4 mov mkv avi webm srt vtt ass zip tar gz tgz bz2 xz 7z rar iso img dmg pkg deb rpm "
       "apk msi ttf otf woff woff2 blend fbx obj glb gltf usd proto graphql tf diff patch bak tmp map wasm gradle "
       "properties plist sln csproj vcxproj").split()
EXT = "|".join([*EXT, *map(str.upper, EXT), r"(?<=[\w-][\w-]\.)[ch]"])
FILE = re.compile(r"(?<![\w./\\-])([\w-]+(?:\.[\w-]+)*)\.(?:" + EXT + r")(?![a-zA-Z0-9_/\\])")
PRODUCT = re.compile(r"(?:node|next|nuxt|vue|three|express|nest|d3|p5|chart|discord)\.js", re.I)
# Chinese text and punctuation end a link, and end a path unless they are clearly part of a folder or file name.
CJK = r"\u2014\u2018-\u201f\u2026\u3000-\u30ff\u3400-\u9fff\uff00-\uffef"
ASCII = r"""[^ \t\r\n,;!?()\[\]<>"'\\/%s]""" % CJK
NAME = HAN + r"""[^ \t\r\n,;!?，。；！？、：:()（）\[\]<>"'\\/]*"""
# Folders may be Chinese. "ABC项目\" is a folder, but "bin里的开/" is prose, so a mixed name needs a backslash.
FOLDER = r"(?:(?:%s+|%s)[\\/]+|%s+%s\\+)" % (ASCII, NAME, ASCII, NAME)
TAIL = r"(?:%s+(?:%s?\.(?:%s)(?![a-zA-Z0-9_])%s*|%s+)?|%s?\.(?:%s)(?![a-zA-Z0-9_])%s*|%s+)" % (
    FOLDER, NAME, EXT, ASCII, ASCII, NAME, EXT, ASCII, ASCII)
LINK = re.compile(r"<?(?:(?:https?|ftp|file)://|www\.)(?:(?:[^\s<>()`\"%s]|\([^\s<>()%s]*\))*"
                  r"(?:[^\s<>()`\".,;:!?'%s]|\([^\s<>()%s]*\)))?>?" % (CJK, CJK, CJK, CJK), re.I)
# A slash right after a word, as in 开/关, does not start an absolute path unless a system folder follows.
PATH = re.compile(r"(?:(?<![a-zA-Z])[A-Za-z]:[\\/]|(?<![a-zA-Z0-9_.:/~-])~/|(?<![a-zA-Z0-9_.])\.{1,2}[\\/]|\\\\)"
                  + TAIL + r"?|(?:(?<![\w.:/~)）\]】”」》%+#$*-])/(?!" + HAN + r")"
                  r"|(?<=" + HAN + r")/(?:Users|Volumes|Applications|Library|"
                  r"home|root|etc|var|tmp|usr|opt|mnt|media|srv|bin|dev|private)/)" + TAIL)
PART = r"a-zA-Z0-9_.@+*\-"
SEP = r"(?:/|\\(?=[^\W_]))+"
RELATIVE = [re.compile(r"(?<![%s/\\])[%s]+(?:%s[%s]+)+" % (chars, chars, SEP, chars))
            for chars in (PART, r"\w" + PART)]
# Folder names that settle it. Words such as app, test and build also show up in prose.
FOLDERS = set("src lib libs docs tests bin node_modules utils helpers components dist assets scripts packages pkg "
              "internal static templates hooks vendor specs migrations fixtures modules plugins include etc usr var "
              "opt tmp __pycache__".split())
DOMAIN = re.compile(r"[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|dev|ai|cn|co|app|edu|gov)", re.I)
CMD = re.compile(r"^(?:[$>]|[\w.-]+\s+--?\w|(?:git|cd|ls|dir|cat|echo|curl|pip3?|python3?|node|npm|npx|sudo|bash|sh|rm|mkdir|docker|cargo|go|make|brew)\s)", re.I)


def enabled(cfg, key):
    return key not in cfg.get("disabled", [])


# Markdown marks and invisible characters may sit inside a keyword.
FILL = r"[*\x60~\\\u00ad\u200b-\u200d\u2060\ufeff]*"
# In a line with a keyword, ! and ? only end a sentence before a space, because passwords contain them.
# 。 does not end one right before a Latin letter, digit or symbol, for the same reason.
STOP = re.compile(r"。(?![!-~])|[！？!?.](?=\s|$)")
QUOTED = re.compile(r"\x60[^\x60\n]+\x60|\"[^\"\n]*\"|“[^“”\n]*”|「[^「」\n]*」|(?<!\w)'[^'\n]*'(?!\w)")
# Tags, HTML entities and images carry no password.
TAG = re.compile(r"</?[a-zA-Z][^<>\n]*>|&#?\w+;|!\[[^\[\]\n]*\]\([^()\n]*\)")
# The tags that speech removes.
HTML = re.compile(r"""</?(?:p|br|div|span|strong|em|details|summary|code|b|i|h[1-6])(?:\s+[\w-]+=(?:"[^"]*"|'[^']*'))*\s*/?>""", re.I)
SPLIT = re.compile(HTML.pattern + r"|</?[a-zA-Z][^<>\n]*>", re.I)
FENCE = re.compile(r"[\s>]*(?:(?:[-*+]|\d+[.)])\s+)?(\x60{3,}(?=[^\x60]*$)|~{3,})")
BULLET = re.compile(r"[\s>]*(?:[-*+•·‣◦]\s|\(?\d+[.)、）])")
WORD = re.compile(r"[A-Z]?[a-z]*(?:['-][a-z]+)*|[A-Z]{1,5}|\d{1,3}")
MARKS = r"[\s*_\x60~\"'“”「」()（）\[\]<>|\\。.…]*"
ASSIGN = re.compile(r"[:：=＝]|^" + MARKS + r"(?:是|为|叫|[改换设][成为]|设置[成为]|(?:is|are|was|to)\b)", re.I)
LABEL = re.compile(r"(?:[:：=＝→]|->|=>|如下|见下|以下|下面|下方|下边|是|为|"
                   r"\b(?:is|are|was|below|following|follows|as))" + MARKS + "$", re.I)


def valid(text):
    """Half an emoji, as cut-off text may contain, can't be written as UTF-8. Put ? there."""
    return text.encode("utf-8", "replace").decode("utf-8")


def fold(text):
    """Fold case and full-width letters, one character for one, so positions still match."""
    table = {}
    for c in set(text):
        folded = unicodedata.normalize("NFKC", c).casefold()
        table[ord(c)] = folded if len(folded) == 1 else c
    return text.translate(table)


def finder(keys):
    return re.compile("|".join(r"[\s*_\x60~\\-]+".join(FILL.join(map(re.escape, part)) for part in fold(key).split())
                               for key in keys if key.strip()))


def keywords(text, keys):
    """Spans of all keywords, also of those with tags inside, as in pass<b>word</b>."""
    pattern = finder(keys)
    text = fold(text)
    found = {m.span() for m in pattern.finditer(text)}
    kept = []  # Position in the text of every character outside a tag
    at = 0
    for m in SPLIT.finditer(text):
        kept.extend(range(at, m.start()))
        at = m.end()
    if at:
        kept.extend(range(at, len(text)))
        for m in pattern.finditer("".join(text[i] for i in kept)):
            found.add((kept[m.start()], kept[m.end()-1]+1))
    return sorted(found)


def odd(text):
    """Whether something in it could be a password, that is anything but words and small numbers."""
    text = LINK.sub(" ", TAG.sub(" ", text))
    return any(not WORD.fullmatch(run.strip("\"'\x60()[]{}<>,.;:!?*_~|#=-")) for run in re.findall("[!-~]+", text))


def prose(text):
    """Whether it is surely ordinary writing, a complete sentence of plain words."""
    return bool(text.rstrip(" \t\r\n*_\x60~\"'”」)）")[-1:] in tuple("。！？!?.") and not BULLET.match(text) and not odd(text)
                and (len(re.findall(HAN, text)) > 4 or len(re.findall("[a-zA-Z]+", text)) > 3))


def private(text, keys):
    """Spans to drop. A secret may follow its keyword in the same sentence, line, or the next block."""
    found = keywords(text, keys)
    if not found:
        return []
    lines = text.splitlines(True)
    starts = [0, *accumulate(map(len, lines))]
    fences = {}  # line -> first and last line of its fenced block
    first = mark = None
    for i, line in enumerate(lines):
        m = FENCE.match(line)
        if first is None:
            if m:
                first, mark = i, m[1]
        elif m and m[1].startswith(mark) and not re.search(r"\w", line):
            fences.update(dict.fromkeys(range(first, i+1), (first, i)))
            first = None
    if first is not None:
        fences.update(dict.fromkeys(range(first, len(lines)), (first, len(lines)-1)))

    known = {}

    def cuts(i):
        if i in known:
            return known[i]
        quoted = [m.span() for m in QUOTED.finditer(lines[i])]
        ends = []
        for m in STOP.finditer(lines[i]):
            k = bisect_right(quoted, (m.start(), len(text))) - 1
            if k < 0 or m.start() >= quoted[k][1]:
                ends.append(starts[i]+m.end())
        known[i] = [*ends, starts[i+1]]
        return known[i]

    def block(i):
        """The line after the paragraph, whole list, quote, indented block or fenced block that starts at line i."""
        listed = False
        while i < len(lines):
            if i in fences:
                i = fences[i][1]+1
                if not listed:
                    break
            elif re.search(r"[^\s>]", lines[i]):
                listed = listed or bool(BULLET.match(lines[i]))
                i += 1
            else:
                j = i
                while j < len(lines) and not re.search(r"[^\s>]", lines[j]):
                    j += 1
                if j == len(lines) or not (re.match(r"[ \t]", lines[j]) or ">" in lines[i] and ">" in lines[j]
                                              or listed and BULLET.match(lines[j])):
                    break
                i = j
        return i

    spans = []
    done = calm = n = 0
    while n < len(found):
        begin, end = found[n]
        n += 1
        i, last = bisect_right(starts, begin)-1, bisect_left(starts, end)-1
        if begin < done and starts[i+1] < done:
            continue
        if i in fences or last in fences:
            done = starts[fences.get(last, fences.get(i))[1]+1]
            spans.append((starts[fences.get(i, (i,))[0]], done))
            continue
        ends = cuts(i)
        k = bisect_right(ends, begin)
        start = ends[k-1] if k else starts[i]
        # The secret may also come first, as in "ab! c1 is the password".
        while k and start > done and re.search(r"是|为|\b(?:is|as)\b", text[start:begin]):
            k -= 1
            earlier = ends[k-1] if k else starts[i]
            if prose(text[earlier:start]):
                break
            start = earlier
        if last != i:
            ends = cuts(last)
        line = starts[last+1]
        k = bisect_left(ends, end)
        stop = ends[k]
        if "|" in lines[last]:
            start, stop = starts[i], line
        elif ASSIGN.search(text[end:stop]):
            stop = line
        value = None
        while True:
            # Later keywords in what is dropped count too. Only the last one can still lack its secret.
            if n < len(found) and found[n][0] < stop:
                while n < len(found) and found[n][0] < stop:
                    end = max(end, found[n][1])
                    n += 1
                value = None
            if value is None:
                value = odd(text[end:stop])
            if stop >= line:
                break
            k = bisect_right(ends, stop)
            following = text[stop:ends[k]]
            if odd(following):
                value = True
            elif prose(following) or value and not (text[stop-1] in ".!?" and re.match(r"\s*[a-z]", following)):
                break
            stop = ends[k]
        spans.append((start, stop))
        done = max(done, stop)
        label = LABEL.search(TAG.sub("", text[end:line].rstrip()[-200:]))
        rule = "".join(lines[last+1:last+2])
        table = "|" in lines[last] and "-" in rule and not re.search(r"[^\s>|:-]", rule)
        if value and not label and not table:
            continue
        sure = label or table
        i = last+1
        while i < len(lines):
            head = i
            while i < len(lines) and i not in fences and not re.search(r"[^\s>]", lines[i]):
                i += 1
            if not sure and starts[i] < calm:
                break
            fenced = i in fences
            j = block(i)
            chunk = text[starts[i]:starts[j]]
            if not sure and prose(chunk):
                calm = starts[j]
                break
            spans.append((starts[head], starts[j]))
            done = starts[j]
            i = j
            bare = TAG.sub("", chunk)
            sure = LABEL.search(bare.rstrip()[-200:])
            if not sure and re.search(r"\w", bare) and (fenced or not label or odd(chunk)):
                break
    return spans


def redact(text, cfg, before=""):
    """Drop secrets. "before" is earlier text that may announce one."""
    text = valid(text)
    if not enabled(cfg, "secrets"):
        return text
    whole = before + "\n\n" + text if before else text
    at = len(whole) - len(text)
    clean = []
    for start, stop in sorted(private(whole, KEYWORDS + cfg.get("keywords", []))):
        if stop <= at:
            continue
        if not clean:
            clean.append(whole[at:max(at, start)] + PROMPTS[cfg.get("language", "zh")]["secret"])
        elif start > at:
            clean.append(whole[at:start])
        clean.append("\n")
        at = stop
    return "".join(clean) + whole[at:] if clean else text


def relative(m):
    """Drop what is surely a relative path. When in doubt keep it, as in 3/4, 是/否 and mp3/wav/flac."""
    after = m.string[m.end():m.end()+2]
    word = m[0].rstrip(".")
    parts = re.split(r"[\\/]+", word)
    if all(re.fullmatch(r"\.[a-zA-Z0-9]+", part) for part in parts):
        return m[0]  # A list of extensions, .mp3/.wav
    if m.re is RELATIVE[0]:
        if re.match(r"[\\/]\w", after):
            return m[0]  # Goes on in Chinese. The second pattern sees all of it.
        known = "\\" in word or after[:1] in ("/", "\\") or DOMAIN.fullmatch(parts[0])
        known = known or any(part in FOLDERS or "_" in part for part in parts)
        folders = len(parts) > 2 and known or any(re.match(r"\.[a-zA-Z]", part) for part in parts)
    else:
        # Prose joins words with "/" too, as in 上/中/下, so length alone proves nothing here.
        # A Chinese last part may run on into the sentence, so keep it all.
        folders = len(parts) > 2 and "\\" in word and not re.search(HAN, parts[-1])
    name = re.fullmatch(r"(?:[%s]*|.*%s)\.(?:%s)" % (PART, HAN, EXT), parts[-1])
    if name and len(parts[0]) > 6 and re.search(HAN, parts[0]):
        # The sentence runs into the path without a space. Lose the extension, not the sentence.
        return m[0][:len(word)-len(re.search(r"\.\w+$", word)[0])] + m[0][len(word):]
    if folders or name and not PRODUCT.fullmatch(parts[-1]):
        return m[0][len(word):]
    return m[0]


def filename(m):
    if PRODUCT.fullmatch(m[0]):
        return m[0]
    return m[1] if re.search(HAN, m[1]) else ""


def code(text):
    # A quoted fence also ends where the quote ends.
    text = re.sub(r"(?m)^(?:[ \t]*>)+[ \t]*(\x60{3,}|~{3,})[^\n]*(?:\n[ \t]*>[^\n]*)*?"
                  r"(?:\n(?:[ \t]*>)+[ \t]*\1[ \t]*\r?$|(?=\n(?![ \t]*>))|\Z)", "", text)
    return re.sub(r"(?ms)^[ \t]*(\x60{3,}|~{3,}).*?(?:^[ \t]*\1[ \t]*\r?$|\Z)", "", text)


def emphasis(text):
    """Unwrap **a**, __a__, ~~a~~, *a* and _a_. Leaves 2*3*4, *.py and snake_case alone."""
    for mark, edge in ((r"\*\*\*", "*"), (r"\*\*", "*"), ("__", "a-zA-Z0-9_"), ("~~", "~"),
                       (r"\*", "a-zA-Z0-9*"), ("_", "a-zA-Z0-9_")):
        text = re.sub(r"(?<![%s])%s(?=[^\s/.*_~])([^\n]{0,500}?[^\s/*_~])%s(?![%s])" % (edge, mark, mark, edge),
                      r"\1", text)
    return text


def groups(text, match, convert):
    lines = text.splitlines()
    result = []
    i = 0
    while i < len(lines):
        j = i
        while j < len(lines) and match(lines[j]):
            j += 1
        if j == i:
            result.append(lines[i])
            i += 1
        else:
            result.extend(convert(lines[i:j]))
            i = j
    return "\n".join(result)


def tables(text, p):
    def convert(rows):
        for i, row in enumerate(rows[1:], 1):
            if re.fullmatch(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*", row):
                indent = re.match(r"\s*", rows[i-1])[0]
                return rows[:i-1] + [indent + p["table"].format(n=len(rows)-i-1)]
        return rows
    return groups(text, lambda s: "|" in s, convert)


def lists(text, p):
    """Blank lines and indented lines under an item belong to that item."""
    result = []
    items = []

    def flush():
        keep = items
        if len(items) > 5:
            keep = items[:3] + [r for r in items[3:] if re.search("[?？]", "".join(r))][:3]
        result.extend(line for item in keep for line in item)
        if len(items) > len(keep):
            result.append(p["more"].format(n=len(items)-len(keep)))
        items.clear()
    for line in text.splitlines():
        if ITEM.match(line):
            items.append([line])
        elif items and (not line.strip() or line[0] in " \t"):
            items[-1].append(line)
        else:
            flush()
            result.append(line)
    flush()
    return "\n".join(result)


def inline(m):
    word = m[1].strip()
    return "" if paths(word) != word or CMD.match(word) else word


def paths(text):
    # Quoted paths may contain spaces.
    text = re.sub(r"""(["'])(?:[A-Za-z]:[\\/]|~?/|\\\\)[^"'\n]+\1""", "", text)
    text = PATH.sub("", text)
    for pattern in RELATIVE:
        text = pattern.sub(relative, text)
    return text


def identifier(m):
    value = m[0]
    if value.isdigit() or sum(c.isdigit() for c in value) < 4:
        return value
    if re.fullmatch(r"(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])T\d{4}(?:\d\d)?Z?", value):
        return value
    if re.fullmatch(r"(?:RTX|GTX|RX|Core|Ryzen|GeForce)\d{3,5}[A-Z]*", value, re.I):
        return value
    return ""


def tidy(text, p, cfg):
    lines = []
    for line in text.splitlines():
        if enabled(cfg, "paths"):
            line = re.sub(r"[(（\[]\s*[)）\]]", "", line)
            line = re.sub(r"[ \t]+([，。！？,;!?]|\.(?!\w))", r"\1", line)
            line = re.sub(r"[ \t]{2,}", " ", line)
            line = re.sub(r"^[，,；;：:、\s]+|[，,；;：:、]+(?=[。.!?！？]|$)", "", line)
        line = line.strip()
        if not re.search(r"\w", line):
            continue
        if enabled(cfg, "markup") and line[-1] not in ".!?。！？:：，,；;":
            line += "。" if p is PROMPTS["zh"] else "."
        lines.append(line)
    return "\n".join(lines)


def truncate(text, p, limit):
    if len(text) <= limit:
        return text
    ends = list(re.finditer(r"[。！？!?]|\.(?=\s|$)", text[:limit]))
    cut = ends[-1].end() if ends else limit
    return text[:cut] + " " + p["tail"].format(n=len(text)-cut)


def speech(text, cfg=None, *, sanitized=False):
    cfg = cfg or {}
    try:
        if not sanitized:
            text = redact(text, cfg)
    except Exception:
        return ""
    p = PROMPTS[cfg.get("language", "zh")]
    warning = enabled(cfg, "secrets") and p["secret"] in text
    rules = [
        ("code", code),
        ("tags", lambda s: HTML.sub("", s)),
        ("links", lambda s: LINK.sub("", re.sub(r"!?\[([^]]*)\]\([^)]+\)", r"\1", s))),
        ("tables", lambda s: tables(s, p)),
        ("lists", lambda s: lists(s, p)),
        ("inline", lambda s: re.sub(r"\x60([^\x60\n]+)\x60", inline, s)),
        ("markup", emphasis),
        ("paths", paths),
        ("files", lambda s: FILE.sub(filename, s)),
        ("ids", lambda s: re.sub(r"(?<![a-zA-Z0-9])[a-zA-Z0-9]{10,}(?![a-zA-Z0-9])", identifier, s)),
        ("markup", lambda s: re.sub(r"\*\*|__", "", re.sub(r"(?m)^[ \t]*(?:>[ \t]*)*(?:#{1,6}[ \t]*)?(?:[-*+][ \t]+|\d+[.)、](?!\d)[ \t]*)?(?:\[[ xX]\][ \t]+)?", "", s))),
        ("replace", lambda s: replace_words(s, cfg)),
    ]
    for name, rule in rules:
        if enabled(cfg, name):
            try:
                text = rule(text)
            except Exception:
                continue
    text = tidy(text, p, cfg)
    if enabled(cfg, "length"):
        try:
            text = truncate(text, p, cfg.get("max_chars", 5000))
        except Exception:
            pass
    if warning and p["secret"] not in text:
        return (p["secret"] + "\n" + text).strip()
    return text


def replace_words(text, cfg):
    for old, new in cfg.get("replace", {}).items():
        text = text.replace(old, new)
    return text
