"""通用课程数据包 JSON Schema 校验、清洗规范化与内置示例模板。"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import re
from typing import Any

SUBJECT_DEFAULTS: dict[str, dict[str, str]] = {
    "english": {"speechLang": "en-US", "altSpeechLang": "en-GB", "label": "英语"},
    "chinese": {"speechLang": "zh-CN", "altSpeechLang": "zh-CN", "label": "语文"},
    "stem": {"speechLang": "zh-CN", "altSpeechLang": "zh-CN", "label": "数理化"},
    "humanities": {"speechLang": "zh-CN", "altSpeechLang": "zh-CN", "label": "政史地"},
}

VALID_STAGES: set[str] = {"小学", "初中", "高中", "大学考证"}

_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def extract_json_from_text(raw_text: str) -> dict[str, Any]:
    """从大模型原始输出文本中剥离包裹标记并解析为 JSON 字典。"""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("输入文本为空，无法解析课程 JSON。")

    text = raw_text.strip()
    fence_match = _FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()

    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("未在输入文本中找到合法的 JSON 对象边界（缺少 '{' 或 '}'）。")

    candidate = text[start : end + 1]
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        lines = candidate.splitlines()
        line_idx = max(0, min(exc.lineno - 1, len(lines) - 1)) if lines else 0
        snippet = lines[line_idx][:120] if lines else ""
        raise ValueError(
            f"JSON 语法解析失败（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}；上下文片段：{snippet}"
        ) from exc

    if not isinstance(parsed, dict):
        raise ValueError("解析结果顶层必须为 JSON 对象（dict），不能是数组或基础类型。")
    return parsed


def sanitize_course_id(raw_id: str, title: str) -> str:
    """清洗 courseId，防止路径穿越并确保文件名安全。"""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "-", str(raw_id or "")).strip("-_")
    if not cleaned:
        digest = hashlib.md5(title.encode("utf-8")).hexdigest()[:8]
        return f"course-{digest}"
    return cleaned[:64]


def _as_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    return str(val).strip()


def _as_str_list(val: Any) -> list[str]:
    if not isinstance(val, list):
        return []
    return [str(x).strip() for x in val if str(x).strip()]


def _normalize_items(raw_items: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_items, list):
        return []
    items: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_items, start=1):
        if not isinstance(entry, dict):
            continue
        term = _as_str(entry.get("term") or entry.get("word") or entry.get("name"))
        if not term:
            continue
        item_id = sanitize_course_id(_as_str(entry.get("id")), f"{term}-{idx}") if entry.get("id") else f"item-{idx:03d}"
        example = _as_str(entry.get("example"))
        speech_text = _as_str(entry.get("speechText")) or (f"{term}. {example}" if example else term)
        page_val = entry.get("page", 1)
        try:
            page_num = int(page_val) if page_val is not None else 1
        except (TypeError, ValueError):
            page_num = 1
        items.append({
            "id": item_id,
            "unitId": _as_str(entry.get("unitId"), "u1"),
            "page": max(1, page_num),
            "term": term,
            "phonetic": _as_str(entry.get("phonetic") or entry.get("ipa")),
            "syllables": _as_str(entry.get("syllables"), term),
            "pos": _as_str(entry.get("pos")),
            "meaning": _as_str(entry.get("meaning") or entry.get("definition")),
            "anchor": _as_str(entry.get("anchor") or entry.get("stem")),
            "example": example,
            "exampleCn": _as_str(entry.get("exampleCn") or entry.get("exampleZh")),
            "speechText": speech_text,
            "tags": _as_str_list(entry.get("tags")),
        })
    return items


def _normalize_units(raw_units: Any, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    seen: set[str] = set()
    if isinstance(raw_units, list):
        for idx, u in enumerate(raw_units, start=1):
            if not isinstance(u, dict):
                continue
            uid = _as_str(u.get("id"), f"u{idx}")
            if uid in seen:
                continue
            seen.add(uid)
            units.append({
                "id": uid,
                "name": _as_str(u.get("name"), f"单元 {idx}"),
                "pageRange": _as_str(u.get("pageRange")),
            })
    for it in items:
        uid = it["unitId"]
        if uid not in seen:
            seen.add(uid)
            units.append({"id": uid, "name": f"核心单元 ({uid})", "pageRange": ""})
    if not units:
        units.append({"id": "u1", "name": "核心学习单元", "pageRange": ""})
    return units


def _normalize_labs(raw_labs: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_labs, list):
        return []
    labs: list[dict[str, Any]] = []
    for idx, lab in enumerate(raw_labs, start=1):
        if not isinstance(lab, dict):
            continue
        title = _as_str(lab.get("title"))
        if not title:
            continue
        controls: list[dict[str, Any]] = []
        if isinstance(lab.get("controls"), list):
            for c_idx, ctrl in enumerate(lab["controls"], start=1):
                if not isinstance(ctrl, dict):
                    continue
                key = _as_str(ctrl.get("key"), f"cond{c_idx}")
                options = _as_str_list(ctrl.get("options"))
                if options:
                    controls.append({
                        "key": key,
                        "label": _as_str(ctrl.get("label"), key),
                        "options": options,
                    })
        rules: list[dict[str, Any]] = []
        if isinstance(lab.get("rules"), list):
            for r in lab["rules"]:
                if not isinstance(r, dict):
                    continue
                when_raw = r.get("when")
                when_map = {str(k): str(v) for k, v in when_raw.items()} if isinstance(when_raw, dict) else {}
                rules.append({
                    "when": when_map,
                    "formula": _as_str(r.get("formula")),
                    "explanation": _as_str(r.get("explanation")),
                    "example": _as_str(r.get("example")),
                    "pitfall": _as_str(r.get("pitfall")),
                })
        labs.append({
            "id": _as_str(lab.get("id"), f"lab-{idx:03d}"),
            "title": title,
            "desc": _as_str(lab.get("desc")),
            "controls": controls,
            "rules": rules,
        })
    return labs


def _normalize_quizzes(raw_quizzes: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_quizzes, list):
        return []
    quizzes: list[dict[str, Any]] = []
    for idx, q in enumerate(raw_quizzes, start=1):
        if not isinstance(q, dict):
            continue
        prompt = _as_str(q.get("prompt") or q.get("stem"))
        if not prompt:
            continue
        q_type = _as_str(q.get("type"), "choice").lower()
        if q_type not in {"choice", "dictation"}:
            q_type = "choice"
        answer = _as_str(q.get("answer"))
        if q_type == "choice":
            options = _as_str_list(q.get("options"))
            if not options:
                raise ValueError(f"第 {idx} 道选择题（{prompt[:24]}）缺少有效的 options 非空选项列表。")
            if not answer:
                answer = options[0]
            elif answer not in options:
                options.append(answer)
            quizzes.append({
                "id": _as_str(q.get("id"), f"quiz-{idx:03d}"),
                "type": "choice",
                "prompt": prompt,
                "options": options,
                "answer": answer,
                "hint": _as_str(q.get("hint")),
                "explanation": _as_str(q.get("explanation")),
                "itemId": _as_str(q.get("itemId")),
                "speechText": _as_str(q.get("speechText")) or prompt,
            })
        else:
            acceptable = _as_str_list(q.get("acceptableAnswers"))
            if answer and answer not in acceptable:
                acceptable.insert(0, answer)
            if not answer and acceptable:
                answer = acceptable[0]
            if not answer:
                raise ValueError(f"第 {idx} 道默写题（{prompt[:24]}）缺少 answer 标准答案。")
            quizzes.append({
                "id": _as_str(q.get("id"), f"quiz-{idx:03d}"),
                "type": "dictation",
                "prompt": prompt,
                "speechText": _as_str(q.get("speechText")) or answer,
                "answer": answer,
                "acceptableAnswers": acceptable,
                "hint": _as_str(q.get("hint")),
                "explanation": _as_str(q.get("explanation")),
                "itemId": _as_str(q.get("itemId")),
            })
    return quizzes


def _normalize_matches(raw_matches: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_matches, list):
        return []
    matches: list[dict[str, Any]] = []
    for idx, m in enumerate(raw_matches, start=1):
        if not isinstance(m, dict):
            continue
        pairs: list[dict[str, str]] = []
        if isinstance(m.get("pairs"), list):
            for p in m["pairs"]:
                if not isinstance(p, dict):
                    continue
                left = _as_str(p.get("left") or p.get("word"))
                right = _as_str(p.get("right") or p.get("formula"))
                if left and right:
                    pairs.append({"left": left, "right": right})
        if pairs:
            matches.append({
                "id": _as_str(m.get("id"), f"match-{idx:03d}"),
                "title": _as_str(m.get("title"), f"配对特训第 {idx} 组"),
                "pairs": pairs,
            })
    return matches


def validate_and_normalize_course(data: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化通用课程数据包，补全缺失默认值并阻断非法结构。"""
    if not isinstance(data, dict):
        raise ValueError("课程数据包必须为 JSON 对象。")

    raw_meta = data.get("meta")
    if not isinstance(raw_meta, dict):
        raise ValueError("课程数据包缺少 meta 元信息对象。")

    title = _as_str(raw_meta.get("title"))
    if not title:
        raise ValueError("meta.title 不能为空，请提供明确的课程标题。")

    items = _normalize_items(data.get("items"))
    quizzes = _normalize_quizzes(data.get("quizzes"))
    if not items and not quizzes:
        raise ValueError("课程数据包至少需要包含 1 条有效知识点 (items) 或 1 道测验题 (quizzes)。")

    subject = _as_str(raw_meta.get("subject"), "english").lower()
    if subject not in SUBJECT_DEFAULTS:
        subject = "english"
    subj_cfg = SUBJECT_DEFAULTS[subject]

    stage = _as_str(raw_meta.get("stage"), "初中")
    if stage not in VALID_STAGES:
        stage = "初中"

    course_id = sanitize_course_id(_as_str(raw_meta.get("courseId")), title)
    meta = {
        "courseId": course_id,
        "title": title,
        "subtitle": _as_str(raw_meta.get("subtitle"), f"{stage} · {subj_cfg['label']}互动复习工作台"),
        "subject": subject,
        "stage": stage,
        "grade": _as_str(raw_meta.get("grade"), "通用年级"),
        "speechLang": _as_str(raw_meta.get("speechLang"), subj_cfg["speechLang"]),
        "altSpeechLang": _as_str(raw_meta.get("altSpeechLang"), subj_cfg["altSpeechLang"]),
        "sourceDoc": _as_str(raw_meta.get("sourceDoc"), "私有教材切片"),
        "updatedAt": _as_str(raw_meta.get("updatedAt"), datetime.now().strftime("%Y-%m-%dT%H:%M:%S")),
    }

    return {
        "schemaVersion": "1.0",
        "meta": meta,
        "units": _normalize_units(data.get("units"), items),
        "items": items,
        "labs": _normalize_labs(data.get("labs")),
        "quizzes": quizzes,
        "matches": _normalize_matches(data.get("matches")),
    }


def get_sample_course() -> dict[str, Any]:
    """返回内置英语示范课程数据包（八年级上册 Unit 1 核心词汇与语法逻辑）。"""
    sample = {
        "schemaVersion": "1.0",
        "meta": {
            "courseId": "eng-g8-u1-vocab",
            "title": "八年级英语上册 Unit 1 核心词汇听读特训",
            "subtitle": "人教版 · 音节切分、复合不定代词逻辑门与双语听音闯关",
            "subject": "english",
            "stage": "初中",
            "grade": "八年级上",
            "speechLang": "en-US",
            "altSpeechLang": "en-GB",
            "sourceDoc": "内置示范教材切片 (Unit 1 P1-P8)",
        },
        "units": [
            {"id": "u1", "name": "Unit 1 Where did you go on vacation?", "pageRange": "P1-P8"}
        ],
        "items": [
            {
                "id": "item-001",
                "unitId": "u1",
                "page": 2,
                "term": "anyone",
                "phonetic": "/ˈeniwʌn/",
                "syllables": "AN·y·one",
                "pos": "pron.",
                "meaning": "任何人",
                "anchor": "any(任意集合) + one(个体) → 逻辑门：多用于疑问句或否定句",
                "example": "Did you go with anyone on your vacation?",
                "exampleCn": "假期你和什么人一起去了吗？",
                "tags": ["高频", "复合不定代词"],
            },
            {
                "id": "item-002",
                "unitId": "u1",
                "page": 2,
                "term": "anywhere",
                "phonetic": "/ˈeniweə(r)/",
                "syllables": "AN·y·where",
                "pos": "adv.",
                "meaning": "在任何地方；任何地方",
                "anchor": "any + where(空间坐标) → 形容词修饰时须后置（anywhere interesting）",
                "example": "Did you go anywhere interesting last month?",
                "exampleCn": "上个月你去什么有趣的地方了吗？",
                "tags": ["高频", "空间副词"],
            },
            {
                "id": "item-003",
                "unitId": "u1",
                "page": 2,
                "term": "wonderful",
                "phonetic": "/ˈwʌndəfl/",
                "syllables": "WON·der·ful",
                "pos": "adj.",
                "meaning": "精彩的；绝妙的",
                "anchor": "wonder(惊奇) + -ful(充满……的) → 正向情绪评价算子",
                "example": "We took quite a few photos there because the view was wonderful.",
                "exampleCn": "我们在那里拍了相当多的照片，因为风景太棒了。",
                "tags": ["高频", "构词法"],
            },
            {
                "id": "item-004",
                "unitId": "u1",
                "page": 3,
                "term": "quite a few",
                "phonetic": "/kwaɪt ə fjuː/",
                "syllables": "quite a FEW",
                "pos": "phr.",
                "meaning": "相当多；不少（修饰可数名词复数）",
                "anchor": "量词陷阱：few 本身偏少，但前面叠加 quite a 后语义反转为“相当多”",
                "example": "I saw quite a few old friends at the museum.",
                "exampleCn": "我在博物馆见到了相当多的老朋友。",
                "tags": ["考点", "短语"],
            },
            {
                "id": "item-005",
                "unitId": "u1",
                "page": 5,
                "term": "seem",
                "phonetic": "/siːm/",
                "syllables": "SEEM",
                "pos": "v.",
                "meaning": "好像；似乎；看来",
                "anchor": "系动词状态观测：seem + adj. / seem to do / It seems that...",
                "example": "No one seemed to be bored during the trip.",
                "exampleCn": "旅行期间似乎没有人感到无聊。",
                "tags": ["核心动词"],
            },
            {
                "id": "item-006",
                "unitId": "u1",
                "page": 5,
                "term": "bored",
                "phonetic": "/bɔːd/",
                "syllables": "BORED",
                "pos": "adj.",
                "meaning": "厌倦的；烦闷的（修饰人的感受）",
                "anchor": "-ed 指向接收体（人感到无聊），-ing（boring）指向发射源（事物令人无聊）",
                "example": "Students never feel bored when learning with clear examples.",
                "exampleCn": "用清晰的例子学习时，学生从不会觉得无聊。",
                "tags": ["易混辨析"],
            },
        ],
        "labs": [
            {
                "id": "lab-001",
                "title": "复合不定代词与后置定语逻辑门",
                "desc": "切换【句型条件】与【修饰语】，观察 some- / any- 选择及形容词后置规律",
                "controls": [
                    {"key": "sentenceType", "label": "句型条件", "options": ["一般肯定句", "一般疑问/否定句", "委婉请求/期待肯定"]},
                    {"key": "modifier", "label": "修饰成分", "options": ["带形容词修饰", "纯代词主宾语"]},
                ],
                "rules": [
                    {
                        "when": {"sentenceType": "一般肯定句", "modifier": "带形容词修饰"},
                        "formula": "someone / something + adj.（形容词强制后置）",
                        "explanation": "肯定句选用 some- 系列；形容词作定语必须放在复合不定代词后面。",
                        "example": "I bought something special for my father.",
                        "pitfall": "排雷：绝对不能写成 special something。",
                    },
                    {
                        "when": {"sentenceType": "一般疑问/否定句", "modifier": "带形容词修饰"},
                        "formula": "anyone / anything + adj.",
                        "explanation": "常规疑问句或否定句使用 any- 系列，形容词依然放在后面。",
                        "example": "Did you buy anything special in Beijing?",
                        "pitfall": "排雷：疑问句中若有形容词修饰，千万别把位置放到 anything 前面。",
                    },
                    {
                        "when": {"sentenceType": "委婉请求/期待肯定", "modifier": "带形容词修饰"},
                        "formula": "Would you like + something + adj.?",
                        "explanation": "当问句表示邀请、请求并希望得到对方肯定回答时，坚持使用 some- 系列！",
                        "example": "Would you like something warm to drink?",
                        "pitfall": "高频陷阱：看到问号就无脑选 anything 会掉坑。",
                    },
                    {
                        "when": {"sentenceType": "一般肯定句", "modifier": "纯代词主宾语"},
                        "formula": "复合不定代词作主语 ⇒ 谓语动词强制用三单",
                        "explanation": "everyone / someone / everything / nothing 作主语时一律视作单数概念。",
                        "example": "Everything tastes really good when you are hungry.",
                        "pitfall": "注意：Everything look good 是错的，必须加 s 为 looks。",
                    },
                ],
            }
        ],
        "quizzes": [
            {
                "id": "quiz-001",
                "type": "choice",
                "prompt": "Did you buy ____ for your mother on Mother's Day?",
                "options": ["special something", "something special", "special anything", "anything special"],
                "answer": "anything special",
                "hint": "一般疑问句 + 形容词后置规则",
                "explanation": "普通一般疑问句用 anything，且形容词 special 必须后置在不定代词之后。",
                "itemId": "item-001",
            },
            {
                "id": "quiz-002",
                "type": "choice",
                "prompt": "There are ____ interesting books in our school reading room, so we often read there.",
                "options": ["quite a few", "quite a little", "only a few", "very little"],
                "answer": "quite a few",
                "hint": "books 为可数名词复数，且语义表达“相当多”",
                "explanation": "quite a few 修饰可数名词复数，意为“相当多、不少”；quite a little 修饰不可数名词。",
                "itemId": "item-004",
            },
            {
                "id": "quiz-003",
                "type": "dictation",
                "prompt": "【听音拼写】精彩的；绝妙的（The scenery in Mount Huangshan was ____.）",
                "speechText": "wonderful",
                "answer": "wonderful",
                "acceptableAnswers": ["wonderful"],
                "hint": "w-o-n-d-e-r-f-u-l，共 9 个字母",
                "explanation": "wonder + -ful 构成形容词，注意后缀只有一个 l。",
                "itemId": "item-003",
            },
            {
                "id": "quiz-004",
                "type": "dictation",
                "prompt": "【语境默写】厌倦的；烦闷的（Nobody seemed ____ during the summer camp.）",
                "speechText": "bored",
                "answer": "bored",
                "acceptableAnswers": ["bored"],
                "hint": "修饰人 Nobody 的感受，以 -ed 结尾",
                "explanation": "修饰人感到无聊用 bored；修饰事物令人无聊用 boring。",
                "itemId": "item-006",
            },
        ],
        "matches": [
            {
                "id": "match-001",
                "title": "Unit 1 核心词义与信号配对",
                "pairs": [
                    {"left": "anyone", "right": "任何人（疑问/否定句常用）"},
                    {"left": "anywhere", "right": "在任何地方（空间副词）"},
                    {"left": "quite a few", "right": "相当多（+可数名词复数）"},
                    {"left": "bored", "right": "感到厌倦的（修饰人）"},
                    {"left": "seem", "right": "好像；似乎（接 adj. / to do）"},
                    {"left": "wonderful", "right": "精彩的；绝妙的（-ful 后缀）"},
                ],
            }
        ],
    }
    return validate_and_normalize_course(sample)


def get_sample_chinese_course() -> dict[str, Any]:
    """返回内置语文古诗文示范课程数据包，用于跨学科对比演示。"""
    sample = {
        "schemaVersion": "1.0",
        "meta": {
            "courseId": "chn-g8-poetry-demo",
            "title": "语文古诗文必背名句听读与默写特训",
            "subtitle": "语文示范 · 韵律断句、意象拆解与上下句默写",
            "subject": "chinese",
            "stage": "初中",
            "grade": "八年级上",
            "speechLang": "zh-CN",
            "altSpeechLang": "zh-CN",
            "sourceDoc": "内置语文示范切片 (第三单元古诗词)",
        },
        "units": [
            {"id": "u1", "name": "第三单元 山川美景名句精选", "pageRange": "P60-P65"}
        ],
        "items": [
            {
                "id": "item-001",
                "unitId": "u1",
                "page": 61,
                "term": "山川之美，古来共谈",
                "phonetic": "shān chuān zhī měi，gǔ lái gòng tán",
                "syllables": "山川之美 · 古来共谈",
                "pos": "总领句",
                "meaning": "山川景色的美丽，自古以来就是文人雅士共同谈赏的话题。",
                "anchor": "结构锚点：《答谢中书书》开篇点题，以“共谈”引出下文具体绘景。",
                "example": "山川之美，古来共谈。高峰入云，清流见底。",
                "exampleCn": "陶弘景《答谢中书书》开篇名句。",
                "tags": ["文言名句", "陶弘景"],
            },
            {
                "id": "item-002",
                "unitId": "u1",
                "page": 63,
                "term": "大漠孤烟直，长河落日圆",
                "phonetic": "dà mò gū yān zhí，cháng hé luò rì yuán",
                "syllables": "大漠/孤烟/直 · 长河/落日/圆",
                "pos": "五言写景",
                "meaning": "浩瀚沙漠中孤烟直上云霄，黄河边上落日浑圆低垂。",
                "anchor": "画面几何感：“直”构成竖直线，“圆”构成对称圆，极简构图定格边塞苍凉雄浑。",
                "example": "征蓬出汉塞，归雁入胡天。大漠孤烟直，长河落日圆。",
                "exampleCn": "王维《使至塞上》千古名联。",
                "tags": ["中考高频", "王维"],
            },
            {
                "id": "item-003",
                "unitId": "u1",
                "page": 64,
                "term": "几处早莺争暖树，谁家新燕啄春泥",
                "phonetic": "jǐ chù zǎo yīng zhēng nuǎn shù，shuí jiā xīn yàn zhuó chūn ní",
                "syllables": "几处/早莺/争暖树 · 谁家/新燕/啄春泥",
                "pos": "七言对偶",
                "meaning": "几只早出的黄莺争相飞往向阳的树枝，不知谁家新飞来的燕子正忙着衔泥筑巢。",
                "anchor": "易错字锚点：注意“早莺”（鸟字旁，非“鹰”），“啄”（口字旁，右部有一点）。",
                "example": "几处早莺争暖树，谁家新燕啄春泥。乱花渐欲迷人眼，浅草才能没马蹄。",
                "exampleCn": "白居易《钱塘湖春行》早春动态特写。",
                "tags": ["易错字", "白居易"],
            },
        ],
        "labs": [
            {
                "id": "lab-001",
                "title": "古诗词默写易错字排雷实验室",
                "desc": "切换【高频名句】，核查阅卷最常扣分的形近字与通假字",
                "controls": [
                    {"key": "poem", "label": "篇目", "options": ["《钱塘湖春行》", "《使至塞上》"]}
                ],
                "rules": [
                    {
                        "when": {"poem": "《钱塘湖春行》"},
                        "formula": "早【莺】争暖树 + 【啄】春泥 + 【没】马蹄",
                        "explanation": "“莺”是黄莺（草字头加秃宝盖加鸟），不是老鹰；“啄”右上必有一点；“没”读 mò，淹没。",
                        "example": "几处早莺争暖树，谁家新燕啄春泥。",
                        "pitfall": "扣分重灾区：把“暖树”误写为“绿树”，把“啄”漏写一点。",
                    },
                    {
                        "when": {"poem": "《使至塞上》"},
                        "formula": "征【蓬】出汉塞 + 【孤】烟直 + 落日【圆】",
                        "explanation": "“征蓬”为随风飘转的蓬草（草字头），喻指飘零孤寂之感；“长河”专指黄河。",
                        "example": "大漠孤烟直，长河落日圆。",
                        "pitfall": "扣分重灾区：把“征蓬”误写为“征篷”（竹字头）。",
                    },
                ],
            }
        ],
        "quizzes": [
            {
                "id": "quiz-001",
                "type": "dictation",
                "prompt": "【古诗接龙】大漠孤烟直，____________。（王维《使至塞上》）",
                "speechText": "大漠孤烟直，下一句是什么？",
                "answer": "长河落日圆",
                "acceptableAnswers": ["长河落日圆", "长河落日圆。"],
                "hint": "5 个字，形容黄河与落日",
                "explanation": "“长河落日圆”以极简几何意象写出塞外雄浑开阔之景。",
                "itemId": "item-002",
            },
            {
                "id": "quiz-002",
                "type": "choice",
                "prompt": "下面哪一句的书写完全正确无误？",
                "options": [
                    "几处早鹰争暖树，谁家新燕啄春泥",
                    "几处早莺争暖树，谁家新燕啄春泥",
                    "几处早莺争绿树，谁家新燕琢春泥",
                    "征篷出汉塞，归雁入胡天",
                ],
                "answer": "几处早莺争暖树，谁家新燕啄春泥",
                "hint": "辨别“莺/鹰”“暖/绿”“啄/琢”“蓬/篷”",
                "explanation": "早莺对应黄莺（鸟+艹），树为向阳的暖树，燕子用嘴啄春泥。",
                "itemId": "item-003",
            },
        ],
        "matches": [
            {
                "id": "match-001",
                "title": "名句与作者意象配对",
                "pairs": [
                    {"left": "山川之美，古来共谈", "right": "陶弘景《答谢中书书》"},
                    {"left": "大漠孤烟直，长河落日圆", "right": "王维《使至塞上》"},
                    {"left": "几处早莺争暖树", "right": "白居易《钱塘湖春行》"},
                ],
            }
        ],
    }
    return validate_and_normalize_course(sample)
