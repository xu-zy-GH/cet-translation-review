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

OCR_COMMON_RULES = """
【必须剔除】
- 题型标题，如 "Part I Writing"、"Section A"、"Translation"、"Writing"
- 题号与分值，如 "Part I (30 minutes)"、"第 56 题"、"(15 分)"
- 页眉页脚、页码、考号、姓名栏、条形码描述、水印文字
- 试卷上的答题卡提示、装订线文字、"请在各题目的答题区域内作答"之类的说明
- 图片里出现的铅笔划线、圈注、手写批注"""

OCR_KEEP_RULES = """
【必须保留】
- 题干正文本身，逐字照录，一个标点都不改
- 原文的分段（用空行分隔段落）
- 题干中自带的序号（如 "1. 2. 3." 是题目内容的一部分时，保留）

【重要】
- 一页里如果有多道题，只取与本页作答指令对应的那一题，不要混入别的题目。
- 只输出整理后的题干，不要任何解释、前缀、markdown 代码块标记。"""

# 翻译题：英文指令整行是噪声
OCR_RULES_TRANSLATE = OCR_COMMON_RULES + """
- 英文作答指令整行删除，如 "Directions: Translate the following passage into English."

【必须保留】中文原文段落，逐字照录，不翻译、不改写、不补全、不润色。""" + OCR_KEEP_RULES

# 作文题：字数要求是题目的一部分，不能当噪声删掉
OCR_RULES_ESSAY = OCR_COMMON_RULES + """
【特别注意】
题目里自带的写作要求（如 "You should write at least 150 words but no more than 200 words"）
是题目本身的一部分，**必须保留**，不要当成作答指令删掉。只需去掉 "Directions:" 这个标签。""" + OCR_KEEP_RULES

OCR_PROMPT_TRANSLATE = """你是一台试卷扫描仪，负责提取**四六级翻译题的中文原文**。

输出要求：
- 只输出中文段落本身，不要翻译、不要改写、不要补全、不要润色。
- 如果图片中同时出现中文原文与英文译文，只取中文原文。
- 如果图片里没有任何中文段落，只输出这一行：__NO_CHINESE__
""" + OCR_RULES_TRANSLATE

OCR_PROMPT_ESSAY = """你是一台试卷扫描仪，负责提取**四六级作文题的题目与提纲**。

输出要求：
- 先输出题目英文原句：去掉行首的 "Directions:" 标签，但其后的全部内容（包括字数要求）原样保留。
- 紧接着输出提纲部分，逐条照录（中文提纲保留中文，英文提纲保留英文），每条单独一行，保留原有编号。
- 题目与提纲之间空一行。
- 如果图片里只有中文提纲没有英文题目，就只输出提纲。
- 如果图片里既没有英文题目也没有中文提纲，只输出这一行：__NO_CHINESE__

正确示例（注意字数要求被保留）：
Write an essay on the importance of reading. You should write at least 150 words but no more than 200 words.

1. 阅读的重要性
2. 如何培养阅读习惯
""" + OCR_RULES_ESSAY

# 兼容旧引用
OCR_PROMPT = OCR_PROMPT_TRANSLATE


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
  "revised_full": "完整修正版译文：保留学生对原文的既有理解和句子顺序，只修正语法、用词、中式表达与不通顺处，使全篇达到该级别的合格水平。段落之间用 \\n 分隔。",
  "revised_note": "一两句话说明这篇主要改了哪几类问题、为什么",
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
- **revised_full 是"修正"不是"重写"**：学生原本写对的地方保持原样，只动有问题的部分；
  不要替换成一篇风格迥异的范文，也不要借机加原文没有的信息。
- 全部解释用中文，suggestion / revised 用英文。
- converted = raw / 15 * 106.5，保留一位小数。
"""


# ============================================================
# 五、作文批改（四六级写作，15 分制）
# ============================================================

ESSAY_BANDS_CET4 = """\
13-15 分　切题。表达思想清楚，文字通顺、连贯，基本无语言错误，仅有个别小错。
10-12 分　切题。表达思想清楚，文字连贯，但有少量语言错误。
 7-9  分　基本切题。有些地方表达思想不够清楚，文字勉强连贯，语言错误相当多。
 4-6  分　基本切题。表达思想不清楚，连贯性差，有较多的严重语言错误。
 1-3  分　条理不清，思路紊乱，语言支离破碎或大部分句子均有错误，且多数为严重错误。
  0   分　未作答，或只有几个孤立的词，或作文与题目毫不相关。"""

ESSAY_BANDS_CET6 = """\
13-15 分　切题。表达思想清楚，文字通顺、连贯，基本无语言错误，仅有个别小错。
　　　　　（六级尺度：须有明确观点、有层次的论证、句式与词汇有变化，不能通篇套模板。）
10-12 分　切题。表达思想清楚，文字连贯，但有少量语言错误。
　　　　　（六级尺度：允许小错，但不得出现整段简单句堆砌或用词明显偏易。）
 7-9  分　基本切题。有些地方表达思想不够清楚，文字勉强连贯，语言错误相当多。
 4-6  分　基本切题。表达思想不清楚，连贯性差，有较多的严重语言错误。
 1-3  分　条理不清，思路紊乱，语言支离破碎或大部分句子均有错误，且多数为严重错误。
  0   分　未作答，或只有几个孤立的词，或作文与题目毫不相关。"""

ESSAY_META = {
    "cet4": {
        "name": "大学英语四级",
        "bands": ESSAY_BANDS_CET4,
        "word_range": "120–180 词",
        "caliber": (
            "以四级尺度判分：观点基本清楚、三段结构完整、句子能读懂，即可进入 10-12 分档；"
            "允许时态、冠词、单复数方面的零星错误。字数不足 100 词直接压到 7-9 分以下。"
        ),
    },
    "cet6": {
        "name": "大学英语六级",
        "bands": ESSAY_BANDS_CET6,
        "word_range": "150–200 词",
        "caliber": (
            "以六级尺度判分：要求高于四级。通篇模板句、观点空泛、论证只有罗列没有展开，"
            "即便语法没错也应压到 7-9 分档；有清晰论点、有例证或对比、句式有长短变化，"
            "方可进入 13-15 分档。字数不足 120 词直接压到 7-9 分以下。"
        ),
    },
}


ESSAY_SYSTEM = """你是一位有二十年经验的大学英语四六级写作阅卷教师。
你批改作文时既严格又具体：不给空洞的鼓励，也不为凑数挑错。你的每一条批注学生都能看懂、
都能立刻照着改。你尤其擅长指出"看起来没错但拿不到分"的问题——比如观点空泛、
论证只有罗列、通篇模板句、连接词生硬。

你正在批改一篇{level_name}作文（要求 {word_range}）。"""


ESSAY_USER = """## 作文题目

{topic}

## 学生作文

{essay}

## 评分档位标准

{bands}

## 判分口径

{caliber}

## 你的任务

1. 先判断是否切题：学生有没有正面回应题目要求，有没有漏掉提纲中的要点。
2. 再看结构：是否分段合理，每段是否有主题句，段与段之间是否有有效的过渡。
3. 逐句检查语言：语法错误、用词不当、中式英语、句式单一、拼写错误。
4. 统计实际字数，与要求字数比对，写在 band_note 里。
5. 按档位标准给总分（15 分制，可给 0.5 分精度）。
6. 从内容、结构、语言、词汇四个维度各给 0-5 分并附一句说明。
7. 挑出最值得改写的 2-3 句，给出升级版。
8. 指出下一次写作最该改的 2-3 个问题。

## 输出格式（严格遵守，只输出 JSON，不要 markdown 代码块，不要任何前后说明）

{{
  "score": {{
    "raw": 11.0,
    "band": "10-12",
    "band_note": "为什么落在这个档位，并说明字数是否达标，2-3 句以内",
    "converted": 78.1
  }},
  "dimensions": [
    {{"key": "content",      "label": "内容",   "score": 4.0, "note": "是否切题、要点是否齐全、观点是否明确"}},
    {{"key": "organization", "label": "结构",   "score": 3.5, "note": "分段、主题句、过渡与连贯"}},
    {{"key": "language",     "label": "语言",   "score": 3.5, "note": "语法准确度与句式变化"}},
    {{"key": "vocabulary",   "label": "词汇",   "score": 3.0, "note": "用词是否精准、是否有亮点表达"}}
  ],
  "segments": [
    {{
      "quote": "必须是从学生作文中逐字复制的连续片段",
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
  "revised_full": "完整修正版作文：保留学生的观点、论点和段落结构，只修正语法、用词、中式表达与不连贯处，补足论证的空洞，使全篇达到该级别的合格水平。段落之间用 \\n 分隔。",
  "revised_note": "一两句话说明这篇主要改了哪几类问题、为什么",
  "sentence_rewrites": [
    {{"original": "原句", "revised": "升级后的整句", "why": "为什么这样写能提分"}}
  ],
  "grammar_notes": [
    {{"title": "知识点名称", "detail": "规则讲解，2-3 句中文", "example": "本题中的例子 → 正确写法"}}
  ],
  "phrases": [
    {{"cn": "中文表达", "en": "推荐英文", "note": "用法提示或可替换说法"}}
  ],
  "highlights": ["写得好的地方，具体到词句"],
  "overall": "整体点评，3-4 句中文，像老师当面讲评，要点明这篇最大的问题",
  "next_steps": ["最该改的问题 1", "最该改的问题 2"]
}}

## 硬性要求

- **segments[].quote 必须是学生作文中一字不差的连续片段**（含原有标点、大小写）。
  系统靠它定位并上色，改一个字就会定位失败。
- 覆盖所有存在问题的句子；没有问题的句子不必出现在 segments 中。
- type 只能取以下值（本任务是作文，"mistranslation" 指偏离题意，"omission" 指要点遗漏）：
{issue_types}
- severity 只能是 "high" / "medium" / "low"。
- 字数严重不足或明显跑题时，raw 给 1-6 分，并在 overall 里直接说明原因。
- 若作文只有开头几句、无法成篇，raw 给 0-3 分，segments 可以为空。
- phrases 给 6-10 条，优先本话题常用、且学生没用好或可以用上的表达。
- 全部解释用中文，suggestion / revised 用英文。
- 不要因为"用词简单"就大量标红，只在确实影响表达或明显低于该级别时才标。
- **revised_full 是"修正"不是"代写"**：保留学生自己的观点和段落骨架，只修正语言与不连贯处；
  不要写成一篇与原文观点不同的范文，也不要整段替换成模板。
- converted = raw / 15 * 106.5，保留一位小数。
"""


def build_essay_messages(level: str, topic: str, essay: str):
    """构造作文批改请求的消息列表。"""
    meta = ESSAY_META.get(level, ESSAY_META["cet6"])
    return [
        {
            "role": "system",
            "content": ESSAY_SYSTEM.format(
                level_name=meta["name"],
                word_range=meta["word_range"],
            ),
        },
        {
            "role": "user",
            "content": ESSAY_USER.format(
                topic=topic,
                essay=essay,
                bands=meta["bands"],
                caliber=meta["caliber"],
                issue_types=ISSUE_TYPE_LIST,
            ),
        },
    ]


# ============================================================
# 六、问答提示词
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
学生会给你他最近若干次练习的记录摘要（可能是翻译，也可能是作文）。请归纳成一份可以直接打印背诵的清单。

要求：
- 合并同类项。同一个错误在多次练习中重复出现，要合并成一条并注明出现次数。
- 按出现频次从高到低排序，频次相同的按严重程度排。
- 只归纳真正反复出现的问题，偶发的一次性错误不要单列。
- 词组部分要给"值得背"的，不要收录太基础的词。"""

SUMMARY_USER = """以下是该学生最近 {count} 次翻译练习的批改记录：

{records}

请输出 JSON（只输出 JSON，不要代码块）。若记录来自作文，weak_points 要指向写作层面的问题（结构、论证、模板句），不要套用翻译的口径：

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
