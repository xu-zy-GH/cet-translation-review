"""仓库自检：CI 和本地都能跑，不启动服务。

    python scripts/selftest.py

检查项：
- 内置词典存在且可查询
- 拼写检查能抓出明显错词、且不误伤专有名词
- 预置搭配库可用
- app.py 可正常导入（路由注册完整）
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import lexicon  # noqa: E402


def check_dict() -> None:
    assert lexicon.available(), "assets/dict.db 缺失或为空"
    info = lexicon.stats()
    print("词典:", info)
    assert info["words"] > 10000, f"词条数异常: {info['words']}"

    hit = lexicon.lookup_en("festival")
    assert hit and hit["entries"], "基础查询失败"
    print(f"  festival → {hit['entries'][0]['meaning'][:40]}")


def check_spell() -> None:
    text = "They recieve support from the enviroment. Beijing is big."
    issues = lexicon.check_spelling(text)
    words = [i["word"] for i in issues]
    print("拼写检查:", words)

    assert "recieve" in words, "没有抓到 recieve"
    assert "enviroment" in words, "没有抓到 enviroment"
    assert "Beijing" not in words, "专有名词被误报"
    assert "big" not in words, "正常词被误报"


def check_phrases() -> None:
    info = lexicon.phrase_stats()
    print("搭配库:", info)
    assert info["phrase_words"] > 400, f"搭配库词数异常: {info['phrase_words']}"
    ph = lexicon.phrases_for("heritage")
    assert ph and ph.get("c"), "搭配查询失败"


def check_app() -> None:
    import app as appmod

    rules = list(appmod.app.url_map.iter_rules())
    print("路由数:", len(rules))
    paths = {r.rule for r in rules}
    for need in ("/api/review", "/api/lookup", "/api/spell", "/api/summary"):
        assert need in paths, f"缺少路由 {need}"


def main() -> int:
    try:
        check_dict()
        check_spell()
        check_phrases()
        check_app()
    except AssertionError as exc:
        print(f"✗ 自检失败: {exc}")
        return 1
    print("\n✓ 自检全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
