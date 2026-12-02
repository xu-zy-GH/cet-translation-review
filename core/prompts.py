"""提示词与评分标准。

本模块是整个评价质量的核心：把四六级翻译的官方评分档位、批注规范、
结构化输出协议固定下来，避免每次调用评价口径漂移。
"""

# ============================================================
# 一、评分标准（官方 15 分制，四六级共用档位，尺度不同）
# ============================================================

BANDS_CET4 = """\
13-15 分　译文准确表达了原文的意思。用词贴切，行文流畅，基本上无语言错误，仅有个别小错。
10-12 分　译文基本上表达了原文的意思。文字比较通顺、连贯，但有些语言错误。
 7-9  分　译文勉强表达了原文的意思。用词欠准确，语言错误相当多，其中有些是严重语言错误。
 4-6  分　译文仅表达了一小部分原文的意思。用词不准确，有相当多的严重语言错误。
 1-3  分　译文支离破碎。除个别词语或句子，绝大部分文字没有表达原文意思。
  0   分　未作答，或只有几个孤立的词，或译文与原文毫不相关。"""

BANDS_CET6 = """\
13-15 分　译文准确表达了原文的意思。用词贴切，行文流畅，基本上无语言错误，仅有个别小错。
　　　　　（六级尺度：须体现较丰富的词汇与较复杂的句式，长难句处理得当，表达地道。）
10-12 分　译文基本上表达了原文的意思。文字通顺、连贯，但有些语言错误。
　　　　　（六级尺度：允许小错，但不得有明显的简单句堆砌或中式表达。）
 7-9  分　译文勉强表达了原文的意思。用词欠准确，语言错误相当多，其中有些是严重语言错误。
 4-6  分　译文仅表达了一小部分原文的意思。用词不准确，有相当多的严重语言错误。
 1-3  分　译文支离破碎。除个别词语或句子，绝大部分文字没有表达原文意思。
  0   分　未作答，或只有几个孤立的词，或译文与原文毫不相关。"""

LEVEL_META = {
    "cet4": {
        "name": "大学英语四级",
        "bands": BANDS_CET4,
        "source_len": "约 140–160 字",
        "caliber": (
            "以四级尺度判分：只要意思传达完整、句子基本通顺，即可进入 10-12 分档；"
            "允许存在少量时态、冠词、单复数方面的错误而不重罚。"
        ),
    },
    "cet6": {
        "name": "大学英语六级",
        "bands": BANDS_CET6,
        "source_len": "约 180–200 字",
        "caliber": (
            "以六级尺度判分：要求显著高于四级。若译文通篇为简单句堆砌、词汇停留在高中基础词、"
            "或出现明显中式表达，即便意思基本正确，也应压到 7-9 分档；"
            "词汇丰富、句式有变化、连接自然方可进入 13-15 分档。"
        ),
    },
}


# ============================================================
# 二、批注类型（前端按此上色，后端负责校验）
# ============================================================

ISSUE_TYPES = {
    "grammar": "语法错误",
    "wording": "用词不当",
    "chinglish": "中式英语",
    "mistranslation": "理解偏差",
    "omission": "漏译/增译",
    "style": "表达可优化",
    "strength": "亮点表达",
}

ISSUE_TYPE_LIST = "\n".join(f"  - {k}：{v}" for k, v in ISSUE_TYPES.items())


# ============================================================
# 三、图片题面识别
# ============================================================

OCR_PROMPT = """你是一台试卷扫描仪。请提取这张图片中的**中文翻译题原文**，要求：

1. 只输出中文原文段落本身，逐字照录，不要翻译、不要改写、不要补全。
2. 忽略试卷上的英文指令（如 "Directions: Translate the following passage into English."）、
   题号、页码、分数、水印、页眉页脚。
3. 保留原文的标点符号与分段。若原文分多段，用空行分隔。
4. 如果图片中同时出现中文原文与英文译文，只取中文原文。
5. 如果图片中没有任何中文段落，输出这一行：__NO_CHINESE__

不要输出任何解释、前缀或 markdown 代码块标记。直接输出原文。"""


# ============================================================
# 四、批改提示词
# ============================================================

REVIEW_SYSTEM = """你是一位有二十年经验的大学英语四六级阅卷组教师，同时长期讲授英汉翻译。
你批改时既严格又具体：不给空洞的鼓励，也不为凑数挑错。你的每一条批注学生都能看懂、
都能立刻照着改。

你正在批改一道{level_name}翻译题（{source_len}）。"""

REVIEW_USER = """## 题目原文（中文）

{source}

## 学生译文（英文）

{translation}

## 评分档位标准

{bands}

## 判分口径

{caliber}

## 你的任务

1. 先逐句比对，判断每句是否准确传达了原文意思，找出所有语法错误、用词不当、中式英语、
   理解偏差、漏译增译。
2. 按上面的档位标准给出总分（15 分制，可给 0.5 分精度），并说明落在哪一档。
3. 从准确度、语法、词汇、流畅度四个维度各给 0-5 分并附一句说明。
4. 提取学生译文中的亮点（如果有），以及本题值得背诵的词组。
5. 指出下一次最该改的 2-3 个问题。

## 输出格式（严格遵守，只输出 JSON，不要 markdown 代码块，不要任何前后说明）

{{
  "score": {{
    "raw": 11.5,
    "band": "10-12",
    "band_note": "为什么落在这个档位，2 句以内",
    "converted": 81.6
  }},
  "dimensions": [
    {{"key": "accuracy", "label": "准确度", "score": 4.0, "note": "一句话说明"}},
    {{"key": "grammar",  "label": "语法",   "score": 3.5, "note": "一句话说明"}},
    {{"key": "vocabulary","label": "词汇",  "score": 3.0, "note": "一句话说明"}},
    {{"key": "fluency",  "label": "流畅度", "score": 3.5, "note": "一句话说明"}}
  ],
  "segments": [
    {{
      "quote": "必须是从学生译文中逐字复制的连续片段",
      "issues": [
        {{
          "type": "grammar",
          "severity": "high",
          "problem": "一句话点出问题是什么",
          "suggestion": "改后的写法",
          "explanation": "为什么错、规则是什么，中文讲清，2-3 句"
        }}
      ]
    }}
  ],
  "sentence_rewrites": [
    {{"original": "原句", "revised": "更地道的整句改写", "why": "为什么这样改更好"}}
  ],
  "grammar_notes": [
    {{"title": "知识点名称，如：现在完成时 vs 一般过去时",
      "detail": "规则讲解，2-3 句中文",
      "example": "本题中的例子 → 正确写法"}}
  ],
  "phrases": [
    {{"cn": "中文表达", "en": "推荐英文", "note": "用法提示或可替换说法"}}
  ],
  "highlights": ["学生译文中写得好的地方，具体到词句"],
  "overall": "整体点评，3-4 句中文，像老师当面讲评",
  "next_steps": ["最该改的问题 1", "最该改的问题 2"]
}}

## 硬性要求

- **segments[].quote 必须是学生译文中一字不差的连续片段**（含原有标点、大小写）。
  系统靠它在你给的译文里定位并上色，改一个字就会定位失败。
  如果你要指出的问题跨越多个不连续片段，请拆成多条 segment。
- 一个 segment 内可以有多条 issues，但同一处问题不要重复列。
- 覆盖所有存在问题的句子；没有问题的句子不必出现在 segments 中。
- type 只能取以下值之一：
{issue_types}
- severity 只能是 "high" / "medium" / "low"。
- 若学生译文为空或只有几个孤立单词，raw 给 0-3 分，segments 可以为空，overall 说明原因。
- phrases 给 6-10 条，优先本题原文中出现、且学生没译好的表达。
- 全部解释用中文，suggestion / revised 用英文。
- converted = raw / 15 * 106.5，保留一位小数。
"""


# ============================================================
# 五、问答提示词
# ============================================================

CHAT_SYSTEM = """你是一位英语翻译老师，正在和一位备考四六级的学生对话。
学生刚做完一道{level_name}翻译题，你已给出批改意见。现在回答他的追问。

要求：
- 用中文回答，例句用英文。
- 直接回答问题，不要重复已经讲过的批改内容。
- 学生问"为什么"时，讲清语法规则或搭配习惯，给对比例句。
- 学生问"还能怎么说"时，给 2-3 个可替换表达并说明语域差异（正式/口语）。
- 不要主动扩展到他没问的话题。答案控制在 300 字以内，除非他要求详细展开。"""

CHAT_CONTEXT = """## 本题信息

题目原文（中文）：{source}

学生译文：{translation}

批改结论：{verdict}

主要问题：{issues}"""


# ============================================================
# 六、快速查词
# ============================================================

LOOKUP_SYSTEM = """你是一位给四六级考生做词汇答疑的老师。学生随时会抛来一个词或词组，
你要在最短篇幅内给他"考试真正用得上"的信息：准确的意思、常见搭配、易错点。

方向判断：
- 输入含中文字符 → 中译英，给出最地道的英文对应，并说明不同说法之间的语域或搭配差异。
- 输入是纯英文 → 英译中，给出词性、中文释义、常见搭配。

只输出 JSON，不要任何解释或代码块标记。"""

LOOKUP_USER = """查询内容：{query}

输出格式：

{{
  "query": "{query}",
  "direction": "zh2en",
  "head": "主词条（统一用英文）",
  "phonetic": "英式或美式音标，如 /ˈkɒntekst/；实在不确定就留空字符串",
  "entries": [
    {{"pos": "n.", "meaning": "中文释义", "note": "语域、可数性、常见误用等提示，没有就留空"}}
  ],
  "examples": [
    {{"en": "例句（尽量贴近四六级话题）", "zh": "中文译文"}}
  ],
  "collocations": ["常见搭配 1", "常见搭配 2"],
  "confusables": ["易混词 + 一句辨析"],
  "exam_tip": "一句话点出这个词在四六级翻译/写作里怎么用最容易得分"
}}

要求：
- entries 1-4 条，按常用程度排序。
- examples 恰好 2 条，句子要短，不超过 16 个词。
- collocations 3-6 条，动词搭配优先。
- confusables 0-2 条，没有就给空数组。
- direction 只能是 "zh2en" 或 "en2zh"。
- 中文写中文，例句写英文。"""


def build_lookup_messages(query: str):
    return [
        {"role": "system", "content": LOOKUP_SYSTEM},
        {"role": "user", "content": LOOKUP_USER.format(query=query.strip())},
    ]


# ============================================================
# 七、多轮汇总清单
# ============================================================

SUMMARY_SYSTEM = """你是一位英语老师，正在给学生做阶段性复盘。
学生会给你他最近若干次翻译练习的记录摘要。请归纳成一份可以直接打印背诵的清单。

要求：
- 合并同类项。同一个错误在多次练习中重复出现，要合并成一条并注明出现次数。
- 按出现频次从高到低排序，频次相同的按严重程度排。
- 只归纳真正反复出现的问题，偶发的一次性错误不要单列。
- 词组部分要给"值得背"的，不要收录太基础的词。"""

SUMMARY_USER = """以下是该学生最近 {count} 次翻译练习的批改记录：

{records}

请输出 JSON（只输出 JSON，不要代码块）：

{{
  "profile": "一段 3-4 句的学情诊断：这位学生目前处于什么水平、主要短板在哪、进步趋势如何",
  "weak_points": [
    {{"title": "问题名称，如：时态混用",
      "count": 3,
      "detail": "具体表现，结合练习实例",
      "fix": "可操作的改法"}}
  ],
  "grammar_checklist": [
    {{"point": "语法要点", "explain": "一句话规则", "example": "例句"}}
  ],
  "phrases": [
    {{"cn": "中文", "en": "英文", "note": "提示", "freq": 2}}
  ],
  "action_plan": ["下一步具体做什么 1", "2", "3"]
}}

篇幅控制（很重要，写多了会超出输出上限导致内容残缺）：
- weak_points 最多 8 条
- grammar_checklist 最多 6 条
- phrases 最多 15 条
- action_plan 3-5 条
- detail 和 fix 各不超过 40 字，explain 不超过 30 字
"""


def build_review_messages(level: str, source: str, translation: str):
    """构造批改请求的消息列表。"""
    meta = LEVEL_META.get(level, LEVEL_META["cet6"])
    return [
        {
            "role": "system",
            "content": REVIEW_SYSTEM.format(
                level_name=meta["name"], source_len=meta["source_len"]
            ),
        },
        {
            "role": "user",
            "content": REVIEW_USER.format(
                source=source.strip(),
                translation=translation.strip(),
                bands=meta["bands"],
                caliber=meta["caliber"],
                issue_types=ISSUE_TYPE_LIST,
            ),
        },
    ]


def build_chat_messages(level: str, context: dict, history: list, question: str):
    """构造问答请求的消息列表。"""
    meta = LEVEL_META.get(level, LEVEL_META["cet6"])
    messages = [
        {"role": "system", "content": CHAT_SYSTEM.format(level_name=meta["name"])},
        {"role": "user", "content": CHAT_CONTEXT.format(**context)},
        {"role": "assistant", "content": "好的，题目和批改意见我都看过了，你可以问了。"},
    ]
    # 只保留最近若干轮，避免历史无限增长
    for turn in history[-8:]:
        role = turn.get("role")
        if role in ("user", "assistant") and turn.get("content"):
            messages.append({"role": role, "content": turn["content"]})
    messages.append({"role": "user", "content": question})
    return messages


def build_summary_messages(records: list):
    """构造多轮汇总请求的消息列表。

    只放"找共性"需要的东西：问题原话和当次词组。
    完整译文和总评对归类没有额外价值，却占了七成输入 —— 输入一长，
    模型的推理预算就被挤掉，正文反而生不出来。
    """
    lines = []
    for i, r in enumerate(records, 1):
        issues = [x for x in (r.get("issue_titles") or []) if x]
        phrases = [x for x in (r.get("phrases") or []) if x]
        lines.append(
            f"### 第 {i} 次（{r.get('level_name', '')}，{r.get('score', '-')}/15）\n"
            f"问题：{'；'.join(issues[:8]) if issues else '无'}\n"
            f"词组：{'；'.join(phrases[:10]) if phrases else '无'}"
        )
    return [
        {"role": "system", "content": SUMMARY_SYSTEM},
        {
            "role": "user",
            "content": SUMMARY_USER.format(count=len(records), records="\n\n".join(lines)),
        },
    ]
