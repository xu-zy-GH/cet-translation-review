"""从 ECDICT 生成 assets/dict.db。

为什么需要：仓库里带的是筛选后的精简词典（约 2.2 万词 / 5.6 MB）。
ECDICT 原始文件有 77 万词 / 60 MB，全量入库太重，也不适合当练习工具的内置资源。

用法：

    # 1. 下载原始词库（约 60 MB）
    curl -L -o ecdict.csv https://raw.githubusercontent.com/skywind3000/ECDICT/master/ecdict.csv

    # 2. 生成
    python scripts/build_dict.py ecdict.csv

数据来源：ECDICT — https://github.com/skywind3000/ECDICT （MIT License）
"""

from __future__ import annotations

import csv
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "dict.db"

# 带这些标签的词一定收
EXAM_TAGS = ("cet4", "cet6", "gk", "ky", "toefl", "ielts", "zk")

SCHEMA = """
CREATE TABLE IF NOT EXISTS dict (
    word        TEXT PRIMARY KEY,
    phonetic    TEXT,
    definition  TEXT,
    translation TEXT,
    pos         TEXT,
    collins     INTEGER,
    oxford      INTEGER,
    tag         TEXT,
    bnc         INTEGER,
    frq         INTEGER,
    exchange    TEXT
);

-- 词形 → 原形。拼写检查要知道 has 是 have、went 是 go，
-- 这些不规则变形没法靠加 s/ed/ing 推出来。
CREATE TABLE IF NOT EXISTS forms (
    form TEXT PRIMARY KEY,
    base TEXT NOT NULL
);
"""


def parse_forms(exchange: str) -> list[str]:
    """exchange 形如 'p:went/d:gone/i:going/3:goes'，取出变形词。"""
    out = []
    for part in (exchange or "").split("/"):
        if ":" not in part:
            continue
        _, form = part.split(":", 1)
        form = form.strip().lower()
        if form and form.isascii() and form.isalpha():
            out.append(form)
    return out


def keep(row: dict) -> bool:
    """收录规则：考试标签命中，或柯林斯有星级，或词频排进前 16000。"""
    tag = (row.get("tag") or "").strip().lower()
    if any(t in tag for t in EXAM_TAGS):
        return True
    try:
        collins = int(row.get("collins") or 0)
        bnc = int(row.get("bnc") or 0)
        frq = int(row.get("frq") or 0)
    except ValueError:
        return False
    return collins >= 1 or (0 < frq <= 16000) or (0 < bnc <= 16000)


def main(src: str) -> None:
    path = Path(src)
    if not path.exists():
        sys.exit(f"找不到词库文件：{path}")

    csv.field_size_limit(10_000_000)
    OUT.parent.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(str(OUT))
    cur = con.cursor()
    cur.execute("PRAGMA journal_mode=OFF")
    cur.execute("PRAGMA synchronous=OFF")
    cur.executescript(
        "DROP TABLE IF EXISTS dict; DROP TABLE IF EXISTS forms;"
    )
    cur.executescript(SCHEMA)

    batch = []
    form_batch = []
    total = 0
    picked = 0

    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            total += 1
            word = (row.get("word") or "").strip()
            if not word or not keep(row):
                continue
            base = word.lower()
            exchange = (row.get("exchange") or "").strip()
            batch.append((
                base,
                (row.get("phonetic") or "").strip(),
                (row.get("definition") or "").strip(),
                (row.get("translation") or "").strip(),
                (row.get("pos") or "").strip(),
                int(row.get("collins") or 0),
                int(row.get("oxford") or 0),
                (row.get("tag") or "").strip(),
                int(row.get("bnc") or 0),
                int(row.get("frq") or 0),
                exchange,
            ))
            for form in parse_forms(exchange):
                if form != base:
                    form_batch.append((form, base))
            picked += 1
            if len(batch) >= 3000:
                cur.executemany(
                    "INSERT OR IGNORE INTO dict VALUES (?,?,?,?,?,?,?,?,?,?,?)", batch
                )
                batch = []
            if len(form_batch) >= 3000:
                cur.executemany("INSERT OR IGNORE INTO forms VALUES (?,?)", form_batch)
                form_batch = []
            if total % 100000 == 0:
                print(f"  已扫描 {total} 行…", flush=True)

    if batch:
        cur.executemany(
            "INSERT OR IGNORE INTO dict VALUES (?,?,?,?,?,?,?,?,?,?,?)", batch
        )
    if form_batch:
        cur.executemany("INSERT OR IGNORE INTO forms VALUES (?,?)", form_batch)

    con.commit()
    cur.execute("CREATE INDEX IF NOT EXISTS idx_word ON dict(word)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_form ON forms(form)")
    con.commit()
    count = cur.execute("SELECT COUNT(*) FROM dict").fetchone()[0]
    nforms = cur.execute("SELECT COUNT(*) FROM forms").fetchone()[0]
    con.commit()
    cur.execute("VACUUM")
    con.close()

    size = OUT.stat().st_size / 1024 / 1024
    print(f"\n扫描 {total} 行 → 收录 {count} 词、{nforms} 条词形")
    print(f"输出 {OUT}  ({size:.1f} MB)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "ecdict.csv")
