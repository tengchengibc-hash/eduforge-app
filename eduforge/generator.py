"""双通道零代码造课引擎：支持通道 A（直连 Gemini 降级链）与通道 B（免 Key 提示词与 JSON 导入）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any
import urllib.request

try:
    from dotenv import dotenv_values
except ImportError:  # 允许 builder 等纯静态打包模块在未安装 python-dotenv 的环境下导入
    def dotenv_values(path: Path | str) -> dict[str, str]:
        vals: dict[str, str] = {}
        p = Path(path)
        if not p.exists():
            return vals
        for raw in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
        return vals

from .schema import (
    SUBJECT_DEFAULTS,
    extract_json_from_text,
    validate_and_normalize_course,
)

MODEL_CHAIN: list[str] = [
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-3.7-flash",
    "gemini-3.5-flash-lite",
]
_FALLBACK_MARKERS = ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED")
_SAFE_COURSE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

_SUBJECT_GUIDANCE: dict[str, str] = {
    "english": (
        "- 学科规范（英语）：每条知识点(items)须尽量覆盖教材切片中的核心黑体词/重点短语；"
        "phonetic 填国际音标（如 /ˈeniwʌn/），syllables 填音节重读切分（如 AN·y·one），"
        "anchor 填词根逻辑门/易混辨析/语法固定搭配公式；"
        "quizzes 须同时包含选择(choice)与听写拼写(dictation)两种题型。"
    ),
    "chinese": (
        "- 学科规范（语文）：items 覆盖切片中的核心古诗文名句、文言实词或重点字词；"
        "phonetic 填标准拼音，syllables 填韵律断句（如 大漠/孤烟/直 · 长河/落日/圆），"
        "anchor 填易错笔画/通假字/古今异义/意象解析；"
        "quizzes 须包含古诗接龙/字词默写(dictation)与辨析单选(choice)。"
    ),
    "stem": (
        "- 学科规范（数理化生）：items 覆盖核心定理、公式、实验现象或反应式；"
        "phonetic 填适用条件或单位量纲，syllables 填公式关键拆解，"
        "anchor 填物理直觉/记忆口诀/易错边界；"
        "labs 务必设计 1~2 组变量控制条件逻辑门供学生交互推理。"
    ),
    "humanities": (
        "- 学科规范（政史地）：items 覆盖核心史实、年代人物、地理规律或政治考点；"
        "phonetic 填时间/地点/关键词标签，syllables 填因果链条拆解，"
        "anchor 填记忆口诀或易混概念对比；"
        "quizzes 含材料理解单选(choice)与核心术语默写(dictation)。"
    ),
}


def build_forge_prompt(
    source_text: str,
    subject: str = "english",
    stage: str = "初中",
    grade: str = "八年级上",
    title: str = "",
    extra_instruction: str = "",
    source_doc: str = "私有教材切片",
) -> str:
    """构建严格对齐通用课程 Schema 的制课提示词。"""
    subj = subject if subject in SUBJECT_DEFAULTS else "english"
    subj_cfg = SUBJECT_DEFAULTS[subj]
    course_title = title.strip() or f"{stage}{grade}{subj_cfg['label']}教材精讲复习课"
    guidance = _SUBJECT_GUIDANCE.get(subj, _SUBJECT_GUIDANCE["english"])
    extra_block = f"\n- 家长/教师补充定制要求：{extra_instruction.strip()}" if extra_instruction.strip() else ""

    return f"""你是一位顶尖教育课程架构师。请严格依据下方【私有教材原文切片】，为【{stage} · {grade} · {subj_cfg['label']}】学生编写一份可直接用于互动复习测验的结构化课程数据包。

【严格约束】
1. 忠实于教材：严禁编造脱离原文切片的无关偏题或虚假知识点，items 与 quizzes 必须紧密围绕原文核心内容展开。
2. 纯 JSON 输出：只输出一个合法 JSON 对象，不要输出任何开场白、解释说明或多余文本。
{guidance}{extra_block}
3. 数量建议：尽量提炼 6~24 条高频核心知识点(items)、1~2 组交互规则逻辑门(labs)、6~12 道测验题(quizzes，含 choice 与 dictation)、1~2 组连线配对(matches，每组 4~6 对)。

【必须遵守的 JSON Schema 结构】
{{
  "schemaVersion": "1.0",
  "meta": {{
    "courseId": "建议英文短横线ID如 eng-g8-u7",
    "title": "{course_title}",
    "subtitle": "一句话概括本课重难点与复习方法",
    "subject": "{subj}",
    "stage": "{stage}",
    "grade": "{grade}",
    "speechLang": "{subj_cfg['speechLang']}",
    "altSpeechLang": "{subj_cfg['altSpeechLang']}",
    "sourceDoc": "{source_doc}"
  }},
  "units": [
    {{ "id": "u1", "name": "单元名称", "pageRange": "页码范围" }}
  ],
  "items": [
    {{
      "id": "item-001",
      "unitId": "u1",
      "page": 1,
      "term": "核心词条/诗句/知识点",
      "phonetic": "音标/拼音/适用条件",
      "syllables": "音节重读切分或断句",
      "pos": "词性或类型",
      "meaning": "精准中文释义/考点结论",
      "anchor": "记忆锚点/词根公式/易错字排雷",
      "example": "教材原句或典型例句",
      "exampleCn": "例句中文翻译或赏析",
      "speechText": "朗读文本（通常为词条加例句）",
      "tags": ["高频", "核心"]
    }}
  ],
  "labs": [
    {{
      "id": "lab-001",
      "title": "交互规则/逻辑门实验室标题",
      "desc": "操作引导说明",
      "controls": [
        {{ "key": "cond1", "label": "控制条件名称", "options": ["选项A", "选项B"] }}
      ],
      "rules": [
        {{
          "when": {{ "cond1": "选项A" }},
          "formula": "对应公式或规则总结",
          "explanation": "原理解析",
          "example": "配套典型例句",
          "pitfall": "易错坑点提示"
        }}
      ]
    }}
  ],
  "quizzes": [
    {{
      "id": "quiz-001",
      "type": "choice",
      "prompt": "单选题目题干（填空可用 ____ 表示）",
      "options": ["选项A", "选项B", "选项C", "选项D"],
      "answer": "选项B",
      "hint": "解题线索提示",
      "explanation": "详细解析",
      "itemId": "item-001"
    }},
    {{
      "id": "quiz-002",
      "type": "dictation",
      "prompt": "默写或听写题目提示",
      "speechText": "朗读内容",
      "answer": "标准答案",
      "acceptableAnswers": ["标准答案"],
      "hint": "拼写或字数线索",
      "explanation": "易错点解析",
      "itemId": "item-001"
    }}
  ],
  "matches": [
    {{
      "id": "match-001",
      "title": "核心概念配对组",
      "pairs": [
        {{ "left": "左侧词块", "right": "右侧释义或规律" }}
      ]
    }}
  ]
}}

=== 私有教材原文切片 ===
{source_text}
"""


def export_channel_b_bundle(
    source_text: str,
    subject: str = "english",
    stage: str = "初中",
    grade: str = "八年级上",
    title: str = "",
    extra_instruction: str = "",
    source_doc: str = "私有教材切片",
) -> dict[str, Any]:
    """通道 B：生成可一键复制至 NotebookLM / 豆包 / ChatGPT 网页版的标准提示词包。"""
    prompt_only = build_forge_prompt(
        source_text="{请在此粘贴教材切片}",
        subject=subject,
        stage=stage,
        grade=grade,
        title=title,
        extra_instruction=extra_instruction,
        source_doc=source_doc,
    )
    combined = build_forge_prompt(
        source_text=source_text,
        subject=subject,
        stage=stage,
        grade=grade,
        title=title,
        extra_instruction=extra_instruction,
        source_doc=source_doc,
    )
    return {
        "prompt": prompt_only,
        "combinedText": combined,
        "charCount": len(combined),
    }


def _candidate_env_paths(project_root: Path | None = None) -> list[Path]:
    paths: list[Path] = []
    if project_root is not None:
        paths.append(project_root / ".env")
    paths.append(Path(r"D:\ai-memory\.env"))
    return paths


def has_configured_env_key(project_root: Path | None = None) -> bool:
    """安全检查是否存在可用的本地环境变量或 .env 密钥（不返回密钥原文）。"""
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return True
    for env_path in _candidate_env_paths(project_root):
        if env_path.exists():
            vals = dotenv_values(env_path)
            if str(vals.get("GEMINI_API_KEY") or "").strip():
                return True
    return False


def _resolve_gemini_api_key(explicit_key: str | None, project_root: Path | None = None) -> str:
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key
    for env_path in _candidate_env_paths(project_root):
        if env_path.exists():
            vals = dotenv_values(env_path)
            found = str(vals.get("GEMINI_API_KEY") or "").strip()
            if found:
                return found
    return ""


def _ensure_system_proxy_env() -> None:
    """若进程未设置代理环境变量，自动继承操作系统标准代理设置以防直连超时。"""
    if os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY"):
        return
    proxies = urllib.request.getproxies()
    https_p = proxies.get("https") or proxies.get("http")
    http_p = proxies.get("http") or proxies.get("https")
    if http_p:
        os.environ.setdefault("HTTP_PROXY", http_p)
    if https_p:
        os.environ.setdefault("HTTPS_PROXY", https_p)


def _build_model_chain() -> list[str]:
    preferred = os.environ.get("GEMINI_MODEL", "").strip()
    raw = ([preferred] if preferred else []) + MODEL_CHAIN
    return list(dict.fromkeys(raw))


def _sanitize_error_msg(err: Exception, api_key: str) -> str:
    msg = str(err)
    if api_key and api_key in msg:
        msg = msg.replace(api_key, "***")
    return msg[:220]


def save_course_json(course_data: dict[str, Any], courses_dir: Path) -> Path:
    """校验并保存标准化课程数据包至本地课程仓库。"""
    normalized = validate_and_normalize_course(course_data)
    courses_dir.mkdir(parents=True, exist_ok=True)
    out_path = courses_dir / f"{normalized['meta']['courseId']}.json"
    out_path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def list_courses(courses_dir: Path) -> list[dict[str, Any]]:
    """列出本地已生成的标准课程摘要列表。"""
    if not courses_dir.exists():
        return []
    result: list[dict[str, Any]] = []
    for json_file in courses_dir.glob("*.json"):
        try:
            data = json.loads(json_file.read_text(encoding="utf-8"))
            meta = data.get("meta", {})
            result.append({
                "courseId": meta.get("courseId", json_file.stem),
                "title": meta.get("title", json_file.stem),
                "subtitle": meta.get("subtitle", ""),
                "subject": meta.get("subject", "english"),
                "stage": meta.get("stage", "初中"),
                "grade": meta.get("grade", ""),
                "sourceDoc": meta.get("sourceDoc", ""),
                "updatedAt": meta.get("updatedAt", ""),
                "itemCount": len(data.get("items", [])),
                "labCount": len(data.get("labs", [])),
                "quizCount": len(data.get("quizzes", [])),
                "matchCount": len(data.get("matches", [])),
            })
        except Exception:
            continue
    result.sort(key=lambda c: c.get("updatedAt", ""), reverse=True)
    return result


def load_course(courses_dir: Path, course_id: str) -> dict[str, Any]:
    """按 courseId 安全读取指定课程数据包。"""
    clean_id = str(course_id or "").strip()
    if not _SAFE_COURSE_ID_RE.match(clean_id):
        raise ValueError("非法的课程 ID。")
    target = courses_dir / f"{clean_id}.json"
    if not target.exists():
        raise FileNotFoundError(f"课程不存在：{clean_id}")
    return json.loads(target.read_text(encoding="utf-8"))


def delete_course(courses_dir: Path, course_id: str) -> bool:
    """删除指定课程数据包。"""
    clean_id = str(course_id or "").strip()
    if not _SAFE_COURSE_ID_RE.match(clean_id):
        raise ValueError("非法的课程 ID。")
    target = courses_dir / f"{clean_id}.json"
    if target.exists():
        target.unlink()
        return True
    return False


def generate_course_via_gemini(
    source_text: str,
    courses_dir: Path,
    subject: str = "english",
    stage: str = "初中",
    grade: str = "八年级上",
    title: str = "",
    extra_instruction: str = "",
    source_doc: str = "私有教材切片",
    api_key: str | None = None,
    project_root: Path | None = None,
    course_id: str | None = None,
) -> dict[str, Any]:
    """通道 A：直连 Gemini 多模型降级链自动造课，校验落盘并返回标准化课程与所用模型。"""
    effective_key = _resolve_gemini_api_key(api_key, project_root)
    if not effective_key:
        raise ValueError(
            "未检测到 GEMINI_API_KEY。可在界面临时填入密钥，或直接切换至【通道 B：免 Key 提示词协同造课】使用 NotebookLM 免费生成！"
        )

    _ensure_system_proxy_env()
    prompt = build_forge_prompt(
        source_text=source_text,
        subject=subject,
        stage=stage,
        grade=grade,
        title=title,
        extra_instruction=extra_instruction,
        source_doc=source_doc,
    )

    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=effective_key,
        http_options=types.HttpOptions(timeout=75000),
    )
    models = _build_model_chain()
    failures: list[str] = []

    for idx, model_name in enumerate(models):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.25,
                ),
            )
            raw_out = getattr(response, "text", None) or ""
            parsed = extract_json_from_text(raw_out)
            parsed.setdefault("meta", {})
            if course_id and course_id.strip():
                parsed["meta"]["courseId"] = course_id.strip()
            if title.strip():
                parsed["meta"]["title"] = title.strip()
            parsed["meta"]["subject"] = subject
            parsed["meta"]["stage"] = stage
            parsed["meta"]["grade"] = grade
            parsed["meta"]["sourceDoc"] = source_doc
            normalized = validate_and_normalize_course(parsed)
            save_course_json(normalized, courses_dir)
            return {"course": normalized, "model": model_name}
        except Exception as exc:
            err_text = _sanitize_error_msg(exc, effective_key)
            failures.append(f"{model_name}: {err_text}")
            has_next = idx < len(models) - 1
            upper = err_text.upper()
            if has_next and any(marker in upper for marker in _FALLBACK_MARKERS):
                continue
            if not has_next:
                break
            # 若是 JSON 解析或偶发调用错误，也继续尝试下一备选模型以提高韧性
            continue

    summary = "；".join(failures[-2:])
    raise RuntimeError(
        f"直连模型调用均未成功（{summary}）。建议切换至【通道 B：复制提示词到 NotebookLM/网页 AI 免费生成】并粘回 JSON 导入！"
    )


def import_course_from_json_text(
    json_text: str,
    courses_dir: Path,
    override_subject: str | None = None,
    override_stage: str | None = None,
    override_grade: str | None = None,
    override_title: str | None = None,
) -> dict[str, Any]:
    """通道 B：校验修复外部粘贴的课程 JSON 文本并落盘。"""
    parsed = extract_json_from_text(json_text)
    meta = parsed.get("meta")
    if not isinstance(meta, dict):
        meta = {}
        parsed["meta"] = meta
    if override_title and override_title.strip() and not str(meta.get("title") or "").strip():
        meta["title"] = override_title.strip()
    if override_subject and not str(meta.get("subject") or "").strip():
        meta["subject"] = override_subject
    if override_stage and not str(meta.get("stage") or "").strip():
        meta["stage"] = override_stage
    if override_grade and not str(meta.get("grade") or "").strip():
        meta["grade"] = override_grade

    normalized = validate_and_normalize_course(parsed)
    save_course_json(normalized, courses_dir)
    return normalized
