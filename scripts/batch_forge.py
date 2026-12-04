"""EduForge 八年级全科教材批量入库、单元切片造课与门户打包脚本（支持断点续跑）。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import time
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from eduforge import get_dist_dir, get_templates_dir, get_workspace_dir
from eduforge.builder import build_portal_site
from eduforge.generator import generate_course_via_gemini
from eduforge.parser import ingest_local_file, list_documents

BOOKS: list[dict[str, str]] = [
    {
        "key": "chinese",
        "path": r"C:\Users\zhouh\Desktop\大儿子成绩\语文\语文_八年级上册_人教版.pdf",
    },
    {
        "key": "politics",
        "path": r"C:\Users\zhouh\Desktop\大儿子成绩\道法\道德与法治_八年级上册_人教版.pdf",
    },
    {
        "key": "english",
        "path": r"C:\Users\zhouh\Desktop\大儿子成绩\英语\英语八年级上册（人教版）.pdf",
    },
    {
        "key": "history",
        "path": r"C:\Users\zhouh\Desktop\大儿子成绩\历史\中国历史八年级上册（人教版）.pdf",
    },
]

_NOISE_PATTERNS = (
    "人民教育出版社",
    "人民為育",
    "人民育",
    "人民為府",
    "仅供个人学习使用，未经授权不得另做他用",
    "未经授权不得另做他用",
)


def _clean_page_text(raw: str) -> str:
    lines: list[str] = []
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if any(noise in s for noise in _NOISE_PATTERNS) and len(s) < 35:
            continue
        lines.append(s)
    return "\n".join(lines)


def _compact_pages_text(pages: list[dict[str, Any]], start_idx: int, end_idx: int, max_chars: int = 16500) -> str:
    """提取指定页码区间文本并在超长时按每页均衡抽样压缩至安全上下文长度。"""
    picked = [
        (p["index"], _clean_page_text(p.get("text", "")))
        for p in pages
        if start_idx <= p["index"] <= end_idx
    ]
    picked = [(i, t) for i, t in picked if t]
    if not picked:
        return ""

    full = "\n\n".join(f"[P{i}]\n{t}" for i, t in picked)
    if len(full) <= max_chars:
        return full

    # 若超长，优先保留“读读写写”、古诗文/课后重点与每页核心摘要，均分字符预算
    per_page_budget = max(450, (max_chars - 200) // len(picked))
    parts: list[str] = []
    for idx, txt in picked:
        if "读读写写" in txt or "古诗词" in txt or "Vocabulary" in txt:
            snippet = txt[: min(len(txt), per_page_budget * 2)]
        else:
            snippet = txt[:per_page_budget]
        parts.append(f"[P{idx}]\n{snippet}")
    return "\n\n".join(parts)[:max_chars]


def _load_manifest_pages(library_dir: Path, doc_id: str) -> list[dict[str, Any]]:
    manifest = json.loads((library_dir / doc_id / "manifest.json").read_text(encoding="utf-8"))
    return manifest.get("pages", [])


def _detect_english_unit_ranges(pages: list[dict[str, Any]]) -> list[tuple[int, int, int, str]]:
    """从 OCR 后的英语教材页面自动探测 Unit 1~8 起止页及末尾词表页。"""
    unit_starts: dict[int, int] = {}
    vocab_pages: dict[int, list[int]] = {i: [] for i in range(1, 9)}
    in_vocab_section = False
    cur_vocab_unit = 0

    for p in pages:
        idx = p["index"]
        txt = p.get("text", "")
        if idx >= 118 and ("Vocabulary in Each Unit" in txt or "Unit 1" in txt and "/" in txt):
            in_vocab_section = True
        if in_vocab_section and idx >= 118 and idx <= 135:
            for u in range(1, 9):
                if re.search(rf"\bUnit\s*{u}\b", txt, re.IGNORECASE):
                    cur_vocab_unit = u
            if cur_vocab_unit in vocab_pages:
                vocab_pages[cur_vocab_unit].append(idx)
        if 10 <= idx <= 105:
            m = re.search(r"\bUNIT\s*([1-8])\b", txt)
            if m and ("BIG" in txt or "Question" in txt or "In this unit" in txt or "Section A" in txt):
                u_num = int(m.group(1))
                unit_starts.setdefault(u_num, idx)

    # 若部分单元起始页未显式命中，按 8 单元在 P10-P100 均分兜底
    sorted_units = sorted(unit_starts.items())
    if len(sorted_units) < 8:
        fallback_starts = {i: 10 + (i - 1) * 11 for i in range(1, 9)}
        for u, pg in sorted_units:
            fallback_starts[u] = pg
        unit_starts = fallback_starts

    ranges: list[tuple[int, int, int, str]] = []
    for u in range(1, 9):
        s_pg = unit_starts[u]
        e_pg = (unit_starts[u + 1] - 1) if u < 8 and unit_starts[u + 1] > s_pg else min(105, s_pg + 10)
        extra_v = ",".join(str(x) for x in vocab_pages.get(u, []))
        ranges.append((u, s_pg, e_pg, extra_v))
    return ranges


def build_unit_specs(doc_map: dict[str, dict[str, Any]], library_dir: Path) -> list[dict[str, Any]]:
    """基于 4 本全册教材生成 25 个精准单元的造课任务清单。"""
    specs: list[dict[str, Any]] = []

    # 1. 语文（6 个单元，物理页偏移 +7）
    if "chinese" in doc_map:
        c_doc = doc_map["chinese"]
        c_pages = _load_manifest_pages(library_dir, c_doc["docId"])
        chinese_units = [
            (1, "第一单元·活动探究新闻阅读", 8, 29, "重点覆盖新闻六要素、消息/特写文体特征与本单元生字词读音释义"),
            (2, "第二单元·人物传记与光辉品格", 30, 67, "重点覆盖《藤野先生》《回忆我的母亲》《美丽的颜色》生字词与人物刻画"),
            (3, "第三单元·山水文言与唐诗五首", 68, 89, "重点覆盖《三峡》《答谢中书书》《记承天寺夜游》《与朱元思书》《唐诗五首》默写与文言实词"),
            (4, "第四单元·散文情思与生命礼赞", 90, 113, "重点覆盖《背影》《白杨礼赞》《散文二篇》《昆明的雨》重点字词与意象理解"),
            (5, "第五单元·说明文与中国建筑桥梁", 114, 149, "重点覆盖《中国石拱桥》《苏州园林》《梦回繁华》说明方法、语言准确性与生字词"),
            (6, "第六单元·孟子愚公与诗词五首", 150, 174, "重点覆盖《孟子》三章、《愚公移山》《周亚夫军细柳》《诗词五首》必背名句接龙默写与通假字"),
        ]
        for u_idx, name, sp, ep, extra in chinese_units:
            text = _compact_pages_text(c_pages, sp, ep)
            specs.append({
                "courseId": f"chn-g8-u{u_idx}",
                "title": f"八年级语文上册 {name}",
                "subject": "chinese",
                "stage": "初中",
                "grade": "八年级上 · 语文",
                "sourceDoc": f"{c_doc['filename']} (PDF P{sp}-P{ep})",
                "extra": extra,
                "sourceText": text,
            })

    # 2. 道德与法治（4 个单元，物理页偏移 +7）
    if "politics" in doc_map:
        p_doc = doc_map["politics"]
        p_pages = _load_manifest_pages(library_dir, p_doc["docId"])
        pol_units = [
            (1, "第一单元·走进社会生活", 8, 31, "重点覆盖社会化、亲社会行为、网络改变世界与营造清朗网络空间核心观点"),
            (2, "第二单元·维护社会秩序", 32, 63, "重点覆盖社会规则、文明有礼、诚实守信、友善待人与树立法治观念依法办事"),
            (3, "第三单元·勇担社会责任", 64, 91, "重点覆盖珍视自由、践行平等、维护公平正义与积极承担社会责任"),
            (4, "第四单元·维护国家利益", 92, 122, "重点覆盖国家利益至上、捍卫国家利益、国防军队与总体国家安全观"),
        ]
        for u_idx, name, sp, ep, extra in pol_units:
            text = _compact_pages_text(p_pages, sp, ep)
            specs.append({
                "courseId": f"pol-g8-u{u_idx}",
                "title": f"八年级道法上册 {name}",
                "subject": "humanities",
                "stage": "初中",
                "grade": "八年级上 · 道法",
                "sourceDoc": f"{p_doc['filename']} (PDF P{sp}-P{ep})",
                "extra": extra,
                "sourceText": text,
            })

    # 3. 中国历史（7 个单元，物理页偏移 +6）
    if "history" in doc_map:
        h_doc = doc_map["history"]
        h_pages = _load_manifest_pages(library_dir, h_doc["docId"])
        his_units = [
            (1, "第一单元·中国开始沦为半殖民地半封建社会", 7, 27, "重点覆盖鸦片战争《南京条约》、第二次鸦片战争、太平天国运动时间线与条约内容"),
            (2, "第二单元·早期现代化初步探索与民族危机", 28, 51, "重点覆盖洋务运动、甲午中日战争《马关条约》、戊戌变法、八国联军侵华《辛丑条约》"),
            (3, "第三单元·资产阶级民主革命与中华民国建立", 52, 69, "重点覆盖中国同盟会、辛亥革命、中华民国成立与北洋军阀割据"),
            (4, "第四单元·新民主主义革命的兴起", 70, 83, "重点覆盖五四运动、中国共产党诞生历史意义与早期工人运动"),
            (5, "第五单元·国共合作到农村革命根据地建立", 84, 101, "重点覆盖北伐战争、南昌起义、井冈山道路、红军长征与遵义会议"),
            (6, "第六单元·中华民族的抗日战争", 102, 125, "重点覆盖九一八事变、西安事变、七七事变、正面与敌后战场、抗战胜利意义"),
            (7, "第七单元·人民解放战争", 126, 150, "重点覆盖重庆谈判、三大战役、渡江战役与近代史大事年表重要节点"),
        ]
        for u_idx, name, sp, ep, extra in his_units:
            text = _compact_pages_text(h_pages, sp, ep)
            specs.append({
                "courseId": f"his-g8-u{u_idx}",
                "title": f"八年级历史上册 {name}",
                "subject": "humanities",
                "stage": "初中",
                "grade": "八年级上 · 历史",
                "sourceDoc": f"{h_doc['filename']} (PDF P{sp}-P{ep})",
                "extra": extra,
                "sourceText": text,
            })

    # 4. 英语（8 个单元，自动结合单元正文页与词表页）
    if "english" in doc_map:
        e_doc = doc_map["english"]
        e_pages = _load_manifest_pages(library_dir, e_doc["docId"])
        e_ranges = _detect_english_unit_ranges(e_pages)
        for u_idx, sp, ep, vocab_str in e_ranges:
            body_txt = _compact_pages_text(e_pages, sp, ep, max_chars=11500)
            vocab_idx_list = [int(x) for x in vocab_str.split(",") if x]
            vocab_txt = ""
            if vocab_idx_list:
                vocab_txt = "\n\n=== 教材末尾本单元词表 ===\n" + "\n\n".join(
                    f"[P{p['index']}]\n{_clean_page_text(p.get('text', ''))}"
                    for p in e_pages
                    if p["index"] in vocab_idx_list
                )
            combined = (body_txt + vocab_txt)[:16500]
            specs.append({
                "courseId": f"eng-g8-u{u_idx}",
                "title": f"八年级英语上册 Unit {u_idx} 核心词汇与语法特训",
                "subject": "english",
                "stage": "初中",
                "grade": "八年级上 · 英语",
                "sourceDoc": f"{e_doc['filename']} (PDF P{sp}-P{ep})",
                "extra": "重点覆盖本单元黑体词汇音标与音节切分、词根/理科思维锚点、Section A/B 语法逻辑门及完形拼写默写",
                "sourceText": combined,
            })

    return specs


def ingest_all_books(library_dir: Path) -> dict[str, dict[str, Any]]:
    """幂等入库全部 4 本八年级上册教材。"""
    existing = {d["filename"]: d for d in list_documents(library_dir)}
    doc_map: dict[str, dict[str, Any]] = {}

    for book in BOOKS:
        p = Path(book["path"])
        if not p.exists():
            print(f"[跳过] 未找到教材文件：{p}")
            continue
        if p.name in existing and existing[p.name].get("pageCount", 0) > 0:
            print(f"[已入库跳过] {p.name} ({existing[p.name]['pageCount']} 页)")
            doc_map[book["key"]] = existing[p.name]
            continue
        t0 = time.time()
        print(f"[开始解析入库] {p.name} ...", flush=True)
        summary = ingest_local_file(p, library_dir)
        print(f"[完成入库] {summary['filename']} -> {summary['pageCount']} 页 / {summary['chunkCount']} 切片 ({time.time() - t0:.1f}s)", flush=True)
        doc_map[book["key"]] = summary
    return doc_map


def main() -> None:
    parser = argparse.ArgumentParser(description="EduForge 全册教材入库与 25 单元批量造课工具")
    parser.add_argument("--ingest-only", action="store_true", help="仅执行教材入库与 OCR 切片，不调用大模型造课")
    parser.add_argument("--forge-only", action="store_true", help="仅基于已入库教材执行造课（跳过入库检查）")
    parser.add_argument("--limit", type=int, default=0, help="限制本次最多造课数量（0 为全部）")
    args = parser.parse_args()

    ws = get_workspace_dir(ROOT_DIR)
    library_dir = ws / "library"
    courses_dir = ws / "courses"
    templates_dir = get_templates_dir(ROOT_DIR)
    dist_dir = get_dist_dir(ROOT_DIR)

    if args.forge_only:
        existing = {d["filename"]: d for d in list_documents(library_dir)}
        doc_map = {
            book["key"]: existing[Path(book["path"]).name]
            for book in BOOKS
            if Path(book["path"]).name in existing
        }
    else:
        doc_map = ingest_all_books(library_dir)

    if args.ingest_only:
        print(f"[完成] 教材入库阶段结束，共就绪 {len(doc_map)} 本教材。")
        return

    specs = build_unit_specs(doc_map, library_dir)
    print(f"\n[准备造课] 共规划 {len(specs)} 门单元课程。", flush=True)

    done_count = 0
    for idx, sp in enumerate(specs, start=1):
        out_json = courses_dir / f"{sp['courseId']}.json"
        if out_json.exists():
            print(f"({idx}/{len(specs)}) [已存在跳过] {sp['courseId']} - {sp['title']}", flush=True)
            continue
        if not sp["sourceText"].strip():
            print(f"({idx}/{len(specs)}) [跳过空切片] {sp['courseId']}", flush=True)
            continue
        if args.limit and done_count >= args.limit:
            break

        print(f"({idx}/{len(specs)}) [正在造课] {sp['title']} ({len(sp['sourceText'])} 字)...", flush=True)
        try:
            res = generate_course_via_gemini(
                source_text=sp["sourceText"],
                courses_dir=courses_dir,
                subject=sp["subject"],
                stage=sp["stage"],
                grade=sp["grade"],
                title=sp["title"],
                extra_instruction=sp["extra"],
                source_doc=sp["sourceDoc"],
                project_root=ROOT_DIR,
                course_id=sp["courseId"],
            )
            done_count += 1
            print(f"   -> 成功 [{res['model']}]：知识点 {len(res['course']['items'])} 条 / 测验 {len(res['course']['quizzes'])} 题", flush=True)
            time.sleep(0.8)
        except Exception as exc:
            print(f"   -> 失败：{exc}", flush=True)

    portal = build_portal_site(courses_dir, templates_dir / "student_app.html", dist_dir)
    print(f"\n[门户打包完成] 共编译 {portal['courseCount']} 门课程至 {portal['indexPath']}", flush=True)


if __name__ == "__main__":
    main()
