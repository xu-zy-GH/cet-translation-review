"""译作 · 四六级翻译与作文批改台 —— 本地后端。

安全约定：
- 服务只绑定 127.0.0.1，并校验 Host，避免被局域网或 DNS rebinding 访问。
- API 密钥只存在于 core.llm 的进程内存与 .env 文件，任何响应体都不含密钥原文。
- /api/health 只回传掩码，供界面显示"已配置"状态。
"""

from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import time
import webbrowser
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory
import requests

from core import lexicon, llm, prompts, store

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"

app = Flask(__name__, static_folder=str(WEB_DIR), static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 图片上限 16MB

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}


# ------------------------------------------------------------
# 基础防护
# ------------------------------------------------------------

@app.before_request
def _guard_host():
    host = (request.host or "").split(":")[0]
    if host not in ALLOWED_HOSTS:
        return jsonify({"error": "仅允许本机访问"}), 403
    return None


@app.after_request
def _no_cache_api(resp):
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def _fail(message: str, code: int = 400):
    return jsonify({"error": message}), code


# ------------------------------------------------------------
# 静态页面
# ------------------------------------------------------------

@app.get("/")
def index():
    return send_from_directory(WEB_DIR, "index.html")


# ------------------------------------------------------------
# 健康检查 / 设置
# ------------------------------------------------------------

@app.get("/api/health")
def health():
    return jsonify(
        {
            "ok": True,
            "key_configured": llm.key_configured(),
            "key_masked": llm.masked_key(),
            "models": {
                "vision": llm.MODEL_VISION,
                "review": llm.MODEL_REVIEW,
                "chat": llm.MODEL_CHAT,
            },
            "issue_types": prompts.ISSUE_TYPES,
            "dict": {**lexicon.stats(), **lexicon.enrich_stats(), **lexicon.phrase_stats()},
            "levels": {
                k: {"name": v["name"], "source_len": v["source_len"]}
                for k, v in prompts.LEVEL_META.items()
            },
        }
    )


@app.post("/api/key")
def set_key():
    """接收新密钥写回 .env。请求体里的密钥不会被记录到任何日志。"""
    data = request.get_json(silent=True) or {}
    key = (data.get("key") or "").strip()
    if not key:
        return _fail("密钥不能为空")
    try:
        llm.save_key(key)
    except ValueError as exc:
        return _fail(str(exc))
    except OSError:
        return _fail("写入 .env 失败，请检查文件是否被占用", 500)
    return jsonify({"ok": True, "key_masked": llm.masked_key()})


@app.get("/api/settings")
def get_settings():
    return jsonify(store.load_settings())


@app.post("/api/settings")
def post_settings():
    data = request.get_json(silent=True) or {}
    return jsonify(store.save_settings(data))


# ------------------------------------------------------------
# 图片识别题面
# ------------------------------------------------------------

_RE_PAGE_NO = re.compile(r"^[\s\-—–~·]*\d{1,3}[\s\-—–~·]*$")
_RE_PAGE_CN = re.compile(r"^第\s*\d+\s*页(\s*[，,]?\s*共\s*\d+\s*页)?$")
_RE_SCORE_ONLY = re.compile(r"^[（(]?\s*\d+\s*分\s*[）)]?$")
_RE_DIRECTIONS = re.compile(r"^\s*Directions\s*[:：]\s*", re.I)


def _clean_ocr(text: str, mode: str) -> str:
    """兜底清洗：模型偶尔仍会带回页码、分值、指令标签。

    宁可少删也不多删 —— 只处理整行都是噪声的情况，正文一个字都不动。
    """
    text = text.replace("```", "")
    kept = []
    for raw in text.splitlines():
        line = raw.rstrip()
        s = line.strip()
        if not s:
            kept.append("")
            continue
        if _RE_PAGE_NO.match(s) or _RE_PAGE_CN.match(s) or _RE_SCORE_ONLY.match(s):
            continue

        if mode == "essay":
            # 作文题要保留题面，只把 "Directions:" 这个标签去掉
            m = _RE_DIRECTIONS.match(line)
            if m:
                rest = line[m.end():].strip()
                if not rest:
                    continue
                line = rest
        else:
            # 翻译题整行英文指令都是噪声
            if _RE_DIRECTIONS.match(line):
                continue
        kept.append(line)

    joined = "\n".join(kept)
    return re.sub(r"\n{3,}", "\n\n", joined).strip()


@app.post("/api/ocr")
def ocr():
    data = request.get_json(silent=True) or {}
    image = (data.get("image") or "").strip()
    mode = "essay" if data.get("mode") == "essay" else "translate"
    if not image.startswith("data:image/"):
        return _fail("请上传图片文件")
    if len(image) > 14 * 1024 * 1024:
        return _fail("图片过大，请压缩到 10MB 以内")

    try:
        text = llm.ocr_image(image, mode)
    except llm.LLMError as exc:
        return _fail(str(exc), 502)

    text = _clean_ocr(text, mode)
    if "__NO_CHINESE__" in text or not text.strip():
        msg = ("这张图片里没有找到作文题目，换一张或手动输入"
               if mode == "essay" else "这张图片里没有找到中文题目，换一张或手动输入题目")
        return _fail(msg)
    return jsonify({"text": text})


# ------------------------------------------------------------
# 批改（SSE：阶段心跳 + 最终结果）
# ------------------------------------------------------------

def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# ------------------------------------------------------------
# 流式 JSON 增量提取
# ------------------------------------------------------------

def _scan_object(buf: str, start: int):
    """从 start（指向 '{'）起扫描，返回配对 '}' 的下标；未闭合返回 None。

    需要逐字符处理字符串与转义，否则译文里的引号会把括号计数带歪。
    """
    depth = 0
    in_str = False
    esc = False
    for j in range(start, len(buf)):
        ch = buf[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return j
    return None


def _completed_segments(buf: str) -> list[dict]:
    """从还没写完的 JSON 里，取出 segments 数组中已完整闭合的对象。"""
    m = re.search(r'"segments"\s*:\s*\[', buf)
    if not m:
        return []
    out = []
    i = m.end()
    n = len(buf)
    while i < n:
        while i < n and buf[i] in " \r\n\t,":
            i += 1
        if i >= n or buf[i] == "]":
            break
        if buf[i] != "{":
            i += 1
            continue
        end = _scan_object(buf, i)
        if end is None:
            break
        try:
            obj = json.loads(buf[i:end + 1])
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            pass
        i = end + 1
    return out


def _completed_score(buf: str) -> dict | None:
    m = re.search(r'"score"\s*:\s*\{', buf)
    if not m:
        return None
    start = m.end() - 1
    end = _scan_object(buf, start)
    if end is None:
        return None
    try:
        obj = json.loads(buf[start:end + 1])
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _clean_one_segment(seg, translation: str) -> dict | None:
    quote = (seg.get("quote") or "").strip()
    issues = [i for i in (seg.get("issues") or []) if isinstance(i, dict)]
    if not issues:
        return None
    return {
        "quote": quote,
        "located": bool(quote) and quote in translation,
        "issues": [
            {
                "type": i.get("type") if i.get("type") in prompts.ISSUE_TYPES else "style",
                "severity": i.get("severity") if i.get("severity") in ("high", "medium", "low") else "medium",
                "problem": i.get("problem") or "",
                "suggestion": i.get("suggestion") or "",
                "explanation": i.get("explanation") or "",
            }
            for i in issues
        ],
    }


@app.post("/api/review")
def review():
    data = request.get_json(silent=True) or {}
    level = data.get("level") if data.get("level") in prompts.LEVEL_META else "cet6"
    mode = "essay" if data.get("mode") == "essay" else "translate"
    source = (data.get("source") or "").strip()
    translation = (data.get("translation") or "").strip()

    if mode == "essay":
        if len(source) < 8:
            return _fail("请先填写作文题目（可直接粘贴英文题目和中文提纲）")
        if len(translation) < 40:
            return _fail("作文太短，至少写出一段完整的内容再来批改")
        if len(translation) > 6000:
            return _fail("作文过长，超出本题合理范围")
        messages = prompts.build_essay_messages(level, source, translation)
    else:
        if len(source) < 10:
            return _fail("题目原文太短，请先导入或粘贴完整的题干")
        if len(translation) < 10:
            return _fail("译文太短，至少写一两句话再来批改")
        if len(translation) > 8000:
            return _fail("译文过长，超出本题合理范围")
        messages = prompts.build_review_messages(level, source, translation)

    events: queue.Queue = queue.Queue()

    def worker():
        """流式接收，边收边把已闭合的批注丢进队列，让界面能提前显示。"""
        buf = ""
        sent_score = False
        sent_segs = 0
        try:
            for piece in llm.stream_text(
                messages,
                model=llm.MODEL_REVIEW,
                json_mode=True,
                effort=llm.REVIEW_EFFORT,
                max_tokens=12000,
            ):
                buf += piece

                if not sent_score:
                    sc = _completed_score(buf)
                    if sc:
                        events.put(("score", sc))
                        sent_score = True

                segs = _completed_segments(buf)
                if len(segs) > sent_segs:
                    fresh = []
                    for raw_seg in segs[sent_segs:]:
                        cleaned = _clean_one_segment(raw_seg, translation)
                        if cleaned:
                            fresh.append(cleaned)
                    sent_segs = len(segs)
                    if fresh:
                        events.put(("segs", fresh))

            full = llm.extract_json(buf)
            events.put(("ok", full))
        except llm.LLMError as exc:
            events.put(("err", str(exc)))
        except Exception as exc:
            events.put(("err", f"批改过程出错：{type(exc).__name__}"))

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()

    def gen():
        # 阶段文案按题型说人话：作文没人叫它"译文"
        if mode == "essay":
            stages = [
                (0, "正在通读作文…"),
                (6, "正在核对是否切题…"),
                (16, "正在逐句检查表达…"),
                (28, "正在对照评分档位…"),
                (40, "正在整理修改建议…"),
            ]
        else:
            stages = [
                (0, "正在通读译文…"),
                (6, "正在逐句比对原文…"),
                (16, "正在判定扣分点…"),
                (28, "正在对照评分档位…"),
                (40, "正在整理修改建议…"),
            ]
        idx = 0
        tick = 0
        while True:
            try:
                kind, payload = events.get(timeout=1.0)
            except queue.Empty:
                tick += 1
                if idx < len(stages) and tick >= stages[idx][0]:
                    yield _sse({"stage": stages[idx][1]})
                    idx += 1
                else:
                    yield _sse({"tick": tick})
                if tick > 600:
                    yield _sse({"error": "批改超时，请重试"})
                    return
                continue

            if kind == "err":
                yield _sse({"error": payload})
                return
            if kind == "score":
                yield _sse({"score": payload})
                continue
            if kind == "segs":
                yield _sse({"segs": payload})
                continue

            session = _persist_review(level, source, translation, payload, mode)
            yield _sse({"result": session})
            return

    return Response(
        gen(),
        mimetype="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


def _persist_review(level: str, source: str, translation: str, review: dict, mode: str = "translate") -> dict:
    """把一次批改落盘，并做一层结构清洗，防止模型少字段让前端崩。"""
    score = review.get("score") or {}
    session = {
        "id": store.new_id(),
        "created_at": store.now_iso(),
        "level": level,
        "mode": mode,
        "level_name": prompts.LEVEL_META[level]["name"],
        "source": source,
        "translation": translation,
        "review": {
            "score": {
                "raw": _num(score.get("raw")),
                "band": score.get("band") or "",
                "band_note": score.get("band_note") or "",
                "converted": _num(score.get("converted")),
            },
            "dimensions": review.get("dimensions") or [],
            "segments": _clean_segments(review.get("segments"), translation),
            "revised_full": review.get("revised_full") or "",
            "revised_note": review.get("revised_note") or "",
            "sentence_rewrites": review.get("sentence_rewrites") or [],
            "grammar_notes": review.get("grammar_notes") or [],
            "phrases": review.get("phrases") or [],
            "highlights": review.get("highlights") or [],
            "overall": review.get("overall") or "",
            "next_steps": review.get("next_steps") or [],
        },
        "chat": [],
    }
    store.add_session(session)
    return session


def _num(value):
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return 0.0


def _clean_segments(segments, translation: str) -> list:
    """校验 quote 是否真能在译文里定位到；定位不到的降级处理但不丢内容。"""
    if not isinstance(segments, list):
        return []
    out = []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        quote = (seg.get("quote") or "").strip()
        issues = [i for i in (seg.get("issues") or []) if isinstance(i, dict)]
        if not issues:
            continue
        located = bool(quote) and quote in translation
        out.append(
            {
                "quote": quote,
                "located": located,
                "issues": [
                    {
                        "type": i.get("type") if i.get("type") in prompts.ISSUE_TYPES else "style",
                        "severity": i.get("severity") if i.get("severity") in ("high", "medium", "low") else "medium",
                        "problem": i.get("problem") or "",
                        "suggestion": i.get("suggestion") or "",
                        "explanation": i.get("explanation") or "",
                    }
                    for i in issues
                ],
            }
        )
    return out


# ------------------------------------------------------------
# 问答
# ------------------------------------------------------------

@app.post("/api/chat")
def chat():
    data = request.get_json(silent=True) or {}
    session_id = data.get("session_id") or ""
    question = (data.get("question") or "").strip()
    if not question:
        return _fail("问题不能为空")

    session = store.get_session(session_id)
    if not session:
        return _fail("找不到这一轮记录，请先完成批改", 404)

    rv = session.get("review") or {}
    issue_titles = []
    for seg in rv.get("segments") or []:
        for issue in seg.get("issues") or []:
            title = issue.get("problem") or ""
            if title and title not in issue_titles:
                issue_titles.append(title)

    context = {
        "source": session.get("source", ""),
        "translation": session.get("translation", ""),
        "verdict": f"{rv.get('score', {}).get('raw', '-')}/15 分，{rv.get('score', {}).get('band', '')} 档。{rv.get('overall', '')}",
        "issues": "；".join(issue_titles[:12]) or "无",
    }
    messages = prompts.build_chat_messages(
        session.get("level", "cet6"), context, session.get("chat") or [], question
    )

    def gen():
        collected = []
        try:
            for piece in llm.stream_text(
                messages, model=llm.MODEL_CHAT, max_tokens=2000
            ):
                collected.append(piece)
                yield _sse({"delta": piece})
        except llm.LLMError as exc:
            yield _sse({"error": str(exc)})
            return
        except Exception as exc:
            yield _sse({"error": f"回答中断：{type(exc).__name__}"})
            return

        answer = "".join(collected).strip()
        # 落盘对话历史
        session = store.get_session(session_id)
        if session is not None:
            history = session.get("chat") or []
            history.append({"role": "user", "content": question, "ts": store.now_iso()})
            history.append({"role": "assistant", "content": answer, "ts": store.now_iso()})
            store.update_session(session_id, {"chat": history[-40:]})
        yield _sse({"done": True})

    return Response(
        gen(),
        mimetype="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ------------------------------------------------------------
# 历史记录
# ------------------------------------------------------------

@app.get("/api/sessions")
def list_sessions():
    sessions = store.load_sessions()
    brief = []
    for s in reversed(sessions):
        rv = s.get("review") or {}
        brief.append(
            {
                "id": s.get("id"),
                "created_at": s.get("created_at"),
                "level": s.get("level"),
                "level_name": s.get("level_name"),
                "score": (rv.get("score") or {}).get("raw"),
                "band": (rv.get("score") or {}).get("band"),
                "source_preview": (s.get("source") or "")[:40],
            }
        )
    return jsonify({"sessions": brief, "count": len(brief)})


@app.get("/api/sessions/<session_id>")
def get_one(session_id: str):
    session = store.get_session(session_id)
    if not session:
        return _fail("记录不存在", 404)
    return jsonify(session)


@app.delete("/api/sessions/<session_id>")
def drop_one(session_id: str):
    ok = store.delete_session(session_id)
    return jsonify({"ok": ok})


# ------------------------------------------------------------
# 快速查词
# ------------------------------------------------------------

def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _fix_direction(result: dict, query: str) -> dict:
    """方向由输入决定，不能信模型自报的 direction。"""
    if isinstance(result, dict):
        result["direction"] = "zh2en" if _has_cjk(query) else "en2zh"
    return result


@app.post("/api/spell")
def spell():
    """拼写检查。纯本地词库比对，不调模型。"""
    data = request.get_json(silent=True) or {}
    text = data.get("text") or ""
    if not text.strip():
        return jsonify({"issues": []})
    if len(text) > 20000:
        text = text[:20000]

    issues = lexicon.check_spelling(text)
    return jsonify({
        "issues": [
            {
                "word": i["word"],
                "start": i["start"],
                "end": i["end"],
                "suggestions": i["suggestions"],
            }
            for i in issues
        ]
    })


@app.post("/api/lookup")
def lookup():
    """查词。先走本地词典（毫秒级），未命中或用户要求详解时才调模型。

    本地能覆盖的只是释义、音标、词性、考试标签这类"词典级"信息；
    例句、搭配、考点仍然要模型给，所以本地结果会带 can_enrich 标记，
    前端据此显示「补充例句和搭配」的入口。
    """
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    force_ai = bool(data.get("force_ai"))

    if not query:
        return _fail("请输入要查的词")
    if len(query) > 60:
        return _fail("一次只查一个词或词组，别超过 60 个字符")

    # ---- 1. 已经生成过的完整词条：直接给，含例句和搭配 ----
    if not force_ai:
        cached = lexicon.get_enriched(query)
        if cached:
            cached = _fix_direction(cached, query)
            cached["source"] = "cache"
            cached["can_enrich"] = False
            return jsonify(cached)

    # ---- 2. 本地词典：只有释义，缺例句和搭配 ----
    if not force_ai and lexicon.available():
        has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in query)

        if not has_cjk:
            hit = lexicon.lookup_en(query)
            if hit:
                # 预置搭配库命中就不必再调模型了
                hit["can_enrich"] = not bool(hit.get("collocations"))
                return jsonify(hit)
        else:
            cands = lexicon.lookup_zh(query)
            if cands:
                return jsonify(
                    {
                        "query": query,
                        "direction": "zh2en",
                        "head": query,
                        "phonetic": cands[0].get("phonetic", ""),
                        "candidates": cands,
                        "entries": [],
                        "examples": [],
                        "collocations": [],
                        "confusables": [],
                        "exam_tip": "",
                        "source": "local",
                        "can_enrich": True,
                    }
                )

    # ---- 3. 在线模型 ----
    try:
        raw = llm.collect_text(
            prompts.build_lookup_messages(query),
            model=llm.MODEL_CHAT,
            json_mode=True,
            max_tokens=1600,
        )
        result = llm.extract_json(raw)
    except llm.LLMError as exc:
        # 模型不可用但本地有结果时，至少把词典内容给出去
        if lexicon.available() and not force_ai:
            has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in query)
            fallback = None if has_cjk else lexicon.lookup_en(query)
            if fallback:
                fallback["can_enrich"] = False
                fallback["note"] = "在线详解暂时不可用，以下是词典释义"
                return jsonify(fallback)
        return _fail(str(exc), 502)

    result["source"] = "ai"
    result["can_enrich"] = False
    _fix_direction(result, query)

    # 存下来，下次查同一个词就是毫秒级
    if result.get("entries") or result.get("examples"):
        lexicon.save_enriched(query, result)

    return jsonify(result)


# ------------------------------------------------------------
# 多轮汇总清单
# ------------------------------------------------------------

@app.post("/api/summary")
def summary():
    data = request.get_json(silent=True) or {}
    ids = data.get("ids") or []
    mode = "essay" if data.get("mode") == "essay" else "translate"
    sessions = store.load_sessions()
    # 翻译和作文的问题类型没有可比性，各自归纳各自的
    sessions = [s for s in sessions if (s.get("mode") or "translate") == mode]
    if ids:
        wanted = set(ids)
        sessions = [s for s in sessions if s.get("id") in wanted]
    if len(sessions) < 1:
        kind = "作文" if mode == "essay" else "翻译"
        return _fail(f"还没有可汇总的{kind}记录")

    records = []
    # 12 轮足够看出重复出现的问题。取太多会让输入膨胀，
    # 模型的推理预算被挤掉，正文反而写不出来。
    for s in sessions[-12:]:
        rv = s.get("review") or {}
        titles = []
        for seg in rv.get("segments") or []:
            for issue in seg.get("issues") or []:
                p = issue.get("problem")
                if p:
                    titles.append(p)
        phrases = []
        for ph in rv.get("phrases") or []:
            if isinstance(ph, dict) and ph.get("en"):
                phrases.append(f"{ph.get('cn', '')}={ph.get('en')}")
        records.append(
            {
                "level_name": s.get("level_name", ""),
                "score": (rv.get("score") or {}).get("raw"),
                "issue_titles": titles,
                "phrases": phrases,
            }
        )

    try:
        raw = llm.collect_text(
            prompts.build_summary_messages(records),
            model=llm.MODEL_REVIEW,
            json_mode=True,
            # 汇总不需要深度推理，low 能省近一半时间，正文还更完整
            effort="low",
            # 这个模型先花大把 token 在内部推理上，给 8000 会被推理吃光、
            # 正文一个字不剩（finish_reason=length, content 为空）
            max_tokens=24000,
        )
        result = llm.extract_json(raw)
    except llm.LLMError as exc:
        return _fail(str(exc), 502)

    result["_meta"] = {"count": len(records), "generated_at": store.now_iso()}
    return jsonify(result)


# ------------------------------------------------------------
# 启动
# ------------------------------------------------------------

def _port_busy(port: int) -> bool:
    """端口是否已被监听。

    注意：不能用 SO_REUSEADDR 试探 —— 在 Windows 上它允许绑定已被占用的端口，
    检测会永远返回"空闲"，结果第二个实例也去抢同一个端口。
    """
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.35)
            return sock.connect_ex(("127.0.0.1", port)) == 0
    except OSError:
        return False


def _pick_port(preferred: int) -> int:
    import socket

    for candidate in range(preferred, preferred + 25):
        if _port_busy(candidate):
            continue
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", candidate))
            return candidate
        except OSError:
            continue
    return 0


def _already_running(port: int) -> bool:
    """端口上跑的是不是本程序。是的话没必要再起一个实例。

    trust_env=False 是必须的：本机若配了系统代理，requests 会把 127.0.0.1
    的请求也丢给代理，导致明明有服务却探测不到。
    """
    session = requests.Session()
    session.trust_env = False
    try:
        resp = session.get(f"http://127.0.0.1:{port}/api/health", timeout=1.2)
        if resp.status_code != 200:
            return False
        return bool(resp.json().get("ok"))
    except Exception:
        return False
    finally:
        session.close()


def _harden_stdio() -> None:
    """Windows 控制台默认代码页是 936，直接 print 中文/框线字符会抛
    UnicodeEncodeError 把进程整个带崩。启动前强制把标准输出改成 UTF-8。"""
    if os.name != "nt":
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _print_banner(url: str, note: str = "") -> None:
    key_line = (
        "已配置  " + llm.masked_key()
        if llm.key_configured()
        else "未配置（打开页面后在设置里填）"
    )
    print(
        "\n"
        "  ============================================\n"
        "   译作 · 四六级翻译与作文批改台\n"
        "  ============================================\n"
        f"   地址    {url}\n"
        f"   密钥    {key_line}\n"
        f"   关闭    回到这个窗口按 Ctrl+C\n"
        "  ============================================\n",
        flush=True,
    )
    if note:
        print("  " + note + "\n", flush=True)


def main() -> None:
    _harden_stdio()

    # 已经在跑就直接把页面打开，不再起第二个实例
    if _already_running(llm.PORT):
        url = f"http://127.0.0.1:{llm.PORT}"
        print(f"\n  服务已经在运行：{url}\n  已为你打开页面，这个窗口可以关掉。\n", flush=True)
        webbrowser.open(url)
        time.sleep(1.6)
        sys.exit(3)  # 3 = 复用了已有服务，供启动脚本区分文案

    port = _pick_port(llm.PORT)
    url = f"http://127.0.0.1:{port}"
    note = "" if port == llm.PORT else f"端口 {llm.PORT} 被占用，已改用 {port}"
    _print_banner(url, note)
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
