"""本地离线词典（ECDICT 精简版）。

为什么要这个：查一个词走 API 要等 10 秒左右，而其中 85% 的时间是在等服务端
吐第一个字。单词释义这类信息本来就在词典里，没必要每次都去问模型。

数据来源：https://github.com/skywind3000/ECDICT （MIT）
本库只保留四六级相关及高频词（约 2.2 万条），由 scripts/build_dict.py 生成。

词典不存在时 available() 返回 False，调用方应自动降级到在线查询。
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "assets" / "dict.db"
PHRASE_PATH = Path(__file__).resolve().parent.parent / "assets" / "collocations.json"

# 考试标签 → 中文
TAG_LABEL = {
    "zk": "中考",
    "gk": "高考",
    "cet4": "四级",
    "cet6": "六级",
    "ky": "考研",
    "toefl": "托福",
    "ielts": "雅思",
    "gre": "GRE",
}

# exchange 字段里的词形代号
FORM_LABEL = {
    "p": "过去式",
    "d": "过去分词",
    "i": "现在分词",
    "3": "第三人称单数",
    "s": "复数",
    "r": "比较级",
    "t": "最高级",
    "0": "原形",
    "1": "原形变化",
}

_tls = threading.local()


def _conn() -> sqlite3.Connection:
    con = getattr(_tls, "con", None)
    if con is None:
        con = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only=ON")
        _tls.con = con
    return con


def available() -> bool:
    try:
        return DB_PATH.exists() and DB_PATH.stat().st_size > 0
    except OSError:
        return False


def stats() -> dict:
    if not available():
        return {"available": False, "words": 0, "size_mb": 0}
    try:
        n = _conn().execute("SELECT COUNT(*) FROM dict").fetchone()[0]
    except sqlite3.Error:
        n = 0
    return {
        "available": True,
        "words": n,
        "size_mb": round(DB_PATH.stat().st_size / 1024 / 1024, 1),
    }


# ------------------------------------------------------------
# 词形还原
# ------------------------------------------------------------

def _candidates(word: str) -> list[str]:
    """按常见构词规则猜原形。词典查不到时依次尝试。"""
    out: list[str] = []
    w = word

    if w.endswith("ies") and len(w) > 4:
        out.append(w[:-3] + "y")
    if w.endswith("ves") and len(w) > 4:
        out += [w[:-3] + "f", w[:-3] + "fe"]
    if w.endswith("es") and len(w) > 3:
        out.append(w[:-2])
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        out.append(w[:-1])
    if w.endswith("ied") and len(w) > 4:
        out.append(w[:-3] + "y")
    if w.endswith("ed") and len(w) > 3:
        out.append(w[:-2])
        out.append(w[:-1])          # 双写辅音：planned → plan
    if w.endswith("ing") and len(w) > 4:
        out.append(w[:-3])
        out.append(w[:-3] + "e")    # making → make
        out.append(w[:-4])          # running → run
    if w.endswith("er") and len(w) > 4:
        out.append(w[:-2])
        out.append(w[:-1])
    if w.endswith("est") and len(w) > 5:
        out.append(w[:-3])
        out.append(w[:-2])
    if w.endswith("ly") and len(w) > 4:
        out.append(w[:-2])

    seen = set()
    uniq = []
    for c in out:
        if c and c != word and c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


def _find(word: str):
    try:
        return _conn().execute(
            "SELECT * FROM dict WHERE word = ?", (word,)
        ).fetchone()
    except sqlite3.Error:
        return None


# ------------------------------------------------------------
# 释义解析
# ------------------------------------------------------------

_POS_RE = re.compile(r"^([a-z]{1,5}\.)\s*(.+)$", re.I)


def _parse_translation(raw: str) -> list[dict]:
    """ECDICT 的释义用字面量 \\n 分隔，不是真换行。"""
    if not raw:
        return []
    text = raw.replace("\\n", "\n")
    entries: list[dict] = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        # 跳过专业领域标注和网络释义，对四六级没用
        if line.startswith("[网络]") or line.startswith("[经]") or line.startswith("[医]"):
            continue
        m = _POS_RE.match(line)
        if m:
            entries.append({"pos": m.group(1).lower(), "meaning": m.group(2).strip(), "note": ""})
        else:
            entries.append({"pos": "", "meaning": line, "note": ""})
    return entries[:6]


def _parse_forms(raw: str) -> list[dict]:
    """exchange: 'd:embodied/3:embodies/p:embodied/i:embodying'"""
    if not raw:
        return []
    out = []
    for part in raw.split("/"):
        if ":" not in part:
            continue
        code, form = part.split(":", 1)
        label = FORM_LABEL.get(code.strip())
        if label and form.strip():
            out.append({"label": label, "form": form.strip()})
    return out[:6]


def _tag_labels(raw: str) -> list[str]:
    if not raw:
        return []
    labels = []
    for token in raw.split():
        label = TAG_LABEL.get(token.lower())
        if label and label not in labels:
            labels.append(label)
    return labels


# ------------------------------------------------------------
# 预置搭配库
# ------------------------------------------------------------
# 词典本身没有搭配，这部分是按四六级翻译话题人工编写的（452 个常用词），
# 随仓库分发，不必调模型。命不中的词再走"按需生成 + 缓存"。

_phrase_cache: dict | None = None


def load_phrases() -> dict:
    global _phrase_cache
    if _phrase_cache is None:
        try:
            data = json.loads(PHRASE_PATH.read_text(encoding="utf-8"))
            words = data.get("words") if isinstance(data, dict) else None
            _phrase_cache = words if isinstance(words, dict) else {}
        except (OSError, ValueError):
            _phrase_cache = {}
    return _phrase_cache


def phrases_for(*keys: str) -> dict | None:
    table = load_phrases()
    for k in keys:
        if not k:
            continue
        hit = table.get(k.strip().lower())
        if hit:
            return hit
    return None


def phrase_stats() -> dict:
    table = load_phrases()
    total = sum(len(v.get("c") or []) for v in table.values())
    return {"phrase_words": len(table), "phrase_items": total}


def _parse_definition(raw: str) -> list[str]:
    """英文释义，取自 WordNet，最多两条。

    开头的词性标记有 'n. ' 这种带点的，也有 's '（satellite adjective）不带点的，
    只能按白名单剥掉这一两个字符 —— 早先用 lstrip 字母集会连整句一起吃掉。
    """
    if not raw:
        return []
    text = raw.replace("\\n", "\n")
    out = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^(?:n|v|a|s|r)\.?\s+", "", line, count=1)
        if line:
            out.append(line)
        if len(out) >= 2:
            break
    return out


# ------------------------------------------------------------
# 查询
# ------------------------------------------------------------

def lookup_en(word: str) -> dict | None:
    """英文 → 中文。命中返回结构化结果，否则 None。"""
    if not available():
        return None

    key = word.strip().lower()
    if not key or not key.isascii():
        return None

    row = _find(key)
    matched = key
    if row is None:
        for cand in _candidates(key):
            row = _find(cand)
            if row is not None:
                matched = cand
                break
    if row is None:
        return None

    entries = _parse_translation(row["translation"] or "")
    if not entries:
        return None

    phonetic = (row["phonetic"] or "").strip()
    if phonetic and not phonetic.startswith("/"):
        phonetic = f"/{phonetic}/"

    # 预置搭配库里有就直接带上，这句查词就完整了
    ph = phrases_for(matched, key)
    collocations = [c for c in (ph.get("c") or []) if c] if ph else []
    examples = []
    if ph:
        ex = ph.get("e") or []
        if len(ex) >= 2:
            examples = [{"en": ex[0], "zh": ex[1]}]

    return {
        "query": word.strip(),
        "direction": "en2zh",
        "head": row["word"],
        "phonetic": phonetic,
        "definition": _parse_definition(row["definition"] or ""),
        "entries": entries,
        "examples": examples,
        "collocations": collocations,
        "confusables": [],
        "exam_tip": "",
        "tags": _tag_labels(row["tag"] or ""),
        "collins": int(row["collins"] or 0),
        "forms": _parse_forms(row["exchange"] or ""),
        "matched": matched if matched != key else "",
        "source": "local",
    }


def lookup_zh(text: str, limit: int = 5) -> list[dict]:
    """中文 → 英文候选。用释义做模糊匹配，返回按词频排序的候选。"""
    if not available():
        return []
    q = text.strip()
    if len(q) < 1:
        return []

    # 太长的中文句子不适合反查，交给模型
    if len(q) > 8:
        return []

    try:
        rows = _conn().execute(
            "SELECT word, phonetic, translation, collins, frq FROM dict "
            "WHERE translation LIKE ? "
            "ORDER BY (CASE WHEN collins > 0 THEN 0 ELSE 1 END), frq "
            "LIMIT ?",
            (f"%{q}%", limit + 3),
        ).fetchall()
    except sqlite3.Error:
        return []

    out = []
    seen = set()
    for row in rows:
        w = row["word"]
        if w in seen:
            continue
        seen.add(w)
        entries = _parse_translation(row["translation"] or "")
        if not entries:
            continue
        phonetic = (row["phonetic"] or "").strip()
        if phonetic and not phonetic.startswith("/"):
            phonetic = f"/{phonetic}/"
        out.append({
            "head": w,
            "phonetic": phonetic,
            "entries": entries[:2],
            "collins": int(row["collins"] or 0),
        })
        if len(out) >= limit:
            break
    return out


def suggest(word: str, limit: int = 6) -> list[str]:
    """拼错时给前缀补全建议。"""
    if not available():
        return []
    q = word.strip().lower()
    if len(q) < 2:
        return []
    try:
        rows = _conn().execute(
            "SELECT word FROM dict WHERE word LIKE ? ORDER BY frq LIMIT ?",
            (f"{q}%", limit),
        ).fetchall()
    except sqlite3.Error:
        return []
    return [r["word"] for r in rows]


# ------------------------------------------------------------
# 例句 / 搭配缓存
# ------------------------------------------------------------
# ECDICT 只有释义，没有例句和搭配。这些只能让模型生成，但生成一次就够了：
# 存下来，下次查同一个词直接秒回。用得越久，本地的"详细释义"越全。

ENRICH_DB = Path(__file__).resolve().parent.parent / "data" / "enrich.db"
_enrich_tls = threading.local()


def _enrich_conn() -> sqlite3.Connection:
    con = getattr(_enrich_tls, "con", None)
    if con is None:
        ENRICH_DB.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(ENRICH_DB), timeout=5.0)
        con.execute(
            "CREATE TABLE IF NOT EXISTS enrich ("
            "  word TEXT PRIMARY KEY,"
            "  payload TEXT NOT NULL,"
            "  created_at TEXT NOT NULL"
            ")"
        )
        con.commit()
        _enrich_tls.con = con
    return con


def get_enriched(word: str) -> dict | None:
    """取之前模型生成过的完整词条（含例句、搭配、考点）。"""
    key = word.strip().lower()
    if not key:
        return None
    try:
        row = _enrich_conn().execute(
            "SELECT payload FROM enrich WHERE word = ?", (key,)
        ).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    try:
        import json

        data = json.loads(row[0])
        return data if isinstance(data, dict) else None
    except (ValueError, TypeError):
        return None


def save_enriched(word: str, payload: dict) -> None:
    """把模型结果落盘，供下次直接命中。"""
    key = word.strip().lower()
    if not key or not isinstance(payload, dict):
        return
    try:
        import json
        from datetime import datetime

        con = _enrich_conn()
        con.execute(
            "INSERT INTO enrich (word, payload, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(word) DO UPDATE SET payload=excluded.payload, created_at=excluded.created_at",
            (key, json.dumps(payload, ensure_ascii=False), datetime.now().isoformat(timespec="seconds")),
        )
        con.commit()
    except sqlite3.Error:
        pass


def enrich_stats() -> dict:
    try:
        n = _enrich_conn().execute("SELECT COUNT(*) FROM enrich").fetchone()[0]
    except sqlite3.Error:
        n = 0
    return {"cached": n}


# ------------------------------------------------------------
# 拼写检查
# ------------------------------------------------------------
# 判断一个词"会不会拼错"要保守：宁可漏报，也不要满屏红波浪线。
# 规则：
#   1. 先查词条，再查词形变化表（has→have、went→go 这类不规则变形）
#   2. 再试常见派生后缀（-ly / -tion / -ness 等）能否还原到已知词
#   3. 全大写（WHO、GDP）和句中首字母大写（Beijing）一律放过
#   4. 只有 3 字母以上才检查

WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")

# ECDICT 的 exchange 只记了一个过去式（be 只有 was，没有 were/are），
# 这类基础功能词直接放行，不参与拼写判断。
ALWAYS_OK = {
    "am", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "having",
    "do", "does", "did", "done", "doing",
    "will", "would", "shall", "should", "can", "could", "may", "might", "must",
    "the", "and", "but", "not", "you", "her", "his", "its", "our", "their",
    "this", "that", "these", "those", "there", "what", "which", "when", "where",
    # ECDICT 把 cannot 拆成 can + not 收，词条里没有连写形式，会误报
    "cannot",
}

SUFFIXES = (
    "s", "es", "ed", "ing", "ly", "er", "est", "ness", "ment", "tion", "sion",
    "al", "ial", "ive", "ative", "able", "ible", "ful", "less", "ous", "ious",
    "ity", "ies", "ied", "ying", "ance", "ence", "ant", "ent", "ism", "ist",
)


def _exists(word: str) -> bool:
    try:
        con = _conn()
        if con.execute("SELECT 1 FROM dict WHERE word=?", (word,)).fetchone():
            return True
        return bool(con.execute("SELECT 1 FROM forms WHERE form=?", (word,)).fetchone())
    except sqlite3.Error:
        return False


def _base_of(word: str) -> str | None:
    """词形变化表里的原形，没有则 None。"""
    try:
        row = _conn().execute("SELECT base FROM forms WHERE form=?", (word,)).fetchone()
        return row["base"] if row else None
    except sqlite3.Error:
        return None


def _strip_suffix(word: str) -> list[str]:
    out = []
    for suf in SUFFIXES:
        if not word.endswith(suf) or len(word) - len(suf) < 3:
            continue
        stem = word[: -len(suf)]
        out.append(stem)
        out.append(stem + "e")          # making → make
        if len(stem) > 2 and stem[-1] == stem[-2]:
            out.append(stem[:-1])       # running → run
        if stem.endswith("i"):
            out.append(stem[:-1] + "y")  # happily → happy
    return out


def is_known(word: str) -> bool:
    w = word.lower().strip("'-")
    if not w:
        return True
    if w in ALWAYS_OK:
        return True
    if _exists(w):
        return True
    base = _base_of(w)
    if base and _exists(base):
        return True
    return any(_exists(c) for c in _strip_suffix(w))


def _edit_distance(a: str, b: str, cap: int = 3) -> int:
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        best = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            cur.append(val)
            best = min(best, val)
        if best > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def suggest_spelling(word: str, limit: int = 3) -> list[str]:
    """给拼错的词找候选：先按前缀捞高频词，再算编辑距离。"""
    w = word.lower()
    if len(w) < 3:
        return []

    # recieves 这种"错词还带了变形"的，先把可能的词尾去掉再比
    variants = {w}
    for suf in ("s", "es", "ed", "ing", "ly", "er", "est"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            variants.add(w[: -len(suf)])

    try:
        con = _conn()
        cands = []
        for prefix_len in (4, 3, 2):
            if len(w) <= prefix_len:
                continue
            # 必须给 ORDER BY：不排序时拿到的是插入顺序，高频词根本挤不进前几十个
            rows = con.execute(
                "SELECT word FROM dict WHERE word LIKE ? "
                "ORDER BY collins DESC, (frq = 0), frq LIMIT 60",
                (w[:prefix_len] + "%",),
            ).fetchall()
            cands.extend(r["word"] for r in rows)
            if len(cands) >= 40:
                break
    except sqlite3.Error:
        return []

    scored = []
    for c in set(cands):
        if len(c) < 3:
            continue
        best = min(_edit_distance(v, c) for v in variants)
        if best <= 2:
            scored.append((best, c))
    scored.sort(key=lambda x: (x[0], abs(len(x[1]) - len(w)), x[1]))
    return [c for _, c in scored[:limit]]


def check_spelling(text: str) -> list[dict]:
    """返回拼写存疑的词及其位置。"""
    if not text:
        return []

    issues = []
    seen = {}

    for m in WORD_RE.finditer(text):
        raw = m.group()
        word = raw.strip("'-")
        if not word or len(word) < 3:
            continue

        # 全大写：多半是缩写（WHO / GDP / UNESCO）
        if word.isupper() and len(word) <= 6:
            continue

        lower = word.lower()

        # 句中首字母大写：当专有名词放过；句首的仍要检查，
        # 但只有能给出修改建议时才报（Confucius 这类查不到近似词的就放过）
        if word[0].isupper() and not word.isupper():
            before = text[: m.start()].rstrip()
            at_sentence_start = (not before) or before[-1] in ".!?;:\"\n"
            if not at_sentence_start:
                continue
            if not suggest_spelling(lower):
                continue

        if is_known(lower):
            continue

        if lower in seen:
            seen[lower]["count"] += 1
            continue

        item = {
            "word": raw,
            "lower": lower,
            "start": m.start(),
            "end": m.end(),
            "suggestions": suggest_spelling(lower),
            "count": 1,
        }
        seen[lower] = item
        issues.append(item)

    return issues
