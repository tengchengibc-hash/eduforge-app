"""单文件 HTML 安全编译器、PWA 离线资产生成器与双合一移动门户构建器。"""

from __future__ import annotations

import hashlib
import html
import json
from pathlib import Path
from typing import Any

from . import get_dist_dir, get_project_root, get_templates_dir, get_workspace_dir
from .generator import save_course_json
from .schema import get_sample_chinese_course, get_sample_course, validate_and_normalize_course


def safe_json_for_script(obj: Any) -> str:
    """将对象序列化为可安全内嵌于 <script> 标签的 JSON 字符串，阻断 XSS 闭合逃逸。"""
    raw = json.dumps(obj, ensure_ascii=False)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_course_html(course_data: dict[str, Any], template_path: Path) -> str:
    """将标准化课程数据包编译注入学生端单文件 HTML 母版。"""
    if not template_path.exists():
        raise FileNotFoundError(f"学生端模板文件不存在：{template_path}")

    normalized = validate_and_normalize_course(course_data)
    tpl = template_path.read_text(encoding="utf-8")
    escaped_title = html.escape(normalized["meta"]["title"], quote=True)
    safe_json = safe_json_for_script(normalized)
    return (
        tpl.replace("__EDUFORGE_TITLE__", escaped_title)
        .replace("__EDUFORGE_COURSE_JSON__", safe_json)
    )


def build_course_html(course_data: dict[str, Any], template_path: Path, output_path: Path) -> Path:
    """编译并将单文件复习网页落盘。"""
    rendered = render_course_html(course_data, template_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8")
    return output_path


def _draw_riso_icon(size: int, out_path: Path) -> None:
    """使用 PIL 绘制 Riso 孔版印刷风 EduForge 应用图标。"""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (246, 243, 235, 255))
    draw = ImageDraw.Draw(img)

    pad = max(6, size // 12)
    stroke = max(3, size // 36)
    offset = max(4, size // 28)

    # 偏移粉红/洋红套印底层方块
    draw.rounded_rectangle(
        [pad + offset, pad + offset, size - pad, size - pad],
        radius=size // 6,
        fill=(225, 29, 72, 255),
    )
    # 主钴蓝卡片与明黄中心圆
    draw.rounded_rectangle(
        [pad, pad, size - pad - offset, size - pad - offset],
        radius=size // 6,
        fill=(29, 78, 216, 255),
        outline=(30, 30, 36, 255),
        width=stroke,
    )
    cx, cy = (size - offset) // 2, (size - offset) // 2
    r = size // 4
    draw.ellipse(
        [cx - r, cy - r, cx + r, cy + r],
        fill=(255, 232, 0, 255),
        outline=(30, 30, 36, 255),
        width=stroke,
    )
    # 中心几何字母 E（三条横杠 + 左竖杠）
    bar_w = max(4, size // 16)
    ex0 = cx - r // 2
    ex1 = cx + r // 2
    ey0 = cy - r // 2
    ey1 = cy + r // 2
    draw.rectangle([ex0, ey0, ex0 + bar_w, ey1], fill=(30, 30, 36, 255))
    draw.rectangle([ex0, ey0, ex1, ey0 + bar_w], fill=(30, 30, 36, 255))
    draw.rectangle([ex0, cy - bar_w // 2, ex1 - bar_w // 2, cy + bar_w // 2], fill=(30, 30, 36, 255))
    draw.rectangle([ex0, ey1 - bar_w, ex1, ey1], fill=(30, 30, 36, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, format="PNG")


def generate_pwa_assets(dist_dir: Path, course_hrefs: list[str]) -> None:
    """生成 PWA 清单、离线 Service Worker 与标准应用图标。"""
    icons_dir = dist_dir / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)

    try:
        for sz in (192, 512):
            _draw_riso_icon(sz, icons_dir / f"icon-{sz}.png")
    except Exception:
        pass

    manifest = {
        "name": "EduForge 全科移动复习舱",
        "short_name": "EduForge",
        "description": "带私有教材记忆与原生语音听读的离线全科复习测试 App",
        "start_url": "./index.html",
        "scope": "./",
        "display": "standalone",
        "background_color": "#f6f3eb",
        "theme_color": "#1d4ed8",
        "icons": [
            {"src": "./icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "./icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }
    (dist_dir / "manifest.webmanifest").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    version_hash = hashlib.md5(",".join(sorted(course_hrefs)).encode("utf-8")).hexdigest()[:8]
    assets = ["./", "./index.html", "./player.html", "./manifest.webmanifest", "./icons/icon-192.png", "./icons/icon-512.png"]
    assets.extend(f"./{href}" for href in course_hrefs)

    sw_code = f"""const CACHE_NAME = 'eduforge-pwa-{version_hash}';
const PRECACHE_ASSETS = {json.dumps(assets, ensure_ascii=False)};

self.addEventListener('install', (event) => {{
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_ASSETS).catch(() => null))
  );
}});

self.addEventListener('activate', (event) => {{
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(
      keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))
    )).then(() => self.clients.claim())
  );
}});

self.addEventListener('fetch', (event) => {{
  if (event.request.method !== 'GET') return;
  event.respondWith(
    caches.match(event.request).then((cached) => {{
      const networkFetch = fetch(event.request).then((res) => {{
        if (res && res.status === 200 && res.type === 'basic') {{
          const copy = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
        }}
        return res;
      }}).catch(() => cached);
      return cached || networkFetch;
    }})
  );
}});
"""
    (dist_dir / "sw.js").write_text(sw_code, encoding="utf-8")


def _portal_html_template(courses_meta_json: str) -> str:
    """生成零外部依赖、支持 PWA 离线安装与手机端造课的双合一学习门户首页。"""
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
  <meta name="theme-color" content="#1d4ed8">
  <meta name="apple-mobile-web-app-capable" content="yes">
  <meta name="apple-mobile-web-app-status-bar-style" content="default">
  <meta name="apple-mobile-web-app-title" content="EduForge">
  <link rel="manifest" href="./manifest.webmanifest">
  <link rel="apple-touch-icon" href="./icons/icon-192.png">
  <title>EduForge · 全科移动复习与手机造课中心</title>
  <style>
    :root {{
      --bg: #f6f3eb;
      --surface: #ffffff;
      --surface-warm: #efe9da;
      --yellow: #ffe800;
      --ink: #1e1e24;
      --muted: #4b5563;
      --blue: #1d4ed8;
      --pink: #e11d48;
      --green: #059669;
      --green-soft: #d1fae5;
      --pink-soft: #ffe4e6;
      --border: 2px solid var(--ink);
      --shadow: 4px 4px 0 var(--ink);
      --shadow-sm: 2px 2px 0 var(--ink);
    }}
    *, *::before, *::after {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background-color: var(--bg);
      background-image: radial-gradient(rgba(30,30,36,0.08) 1px, transparent 1.2px);
      background-size: 8px 8px;
      color: var(--ink);
      font-family: "PingFang SC", "Microsoft YaHei", "Segoe UI", system-ui, sans-serif;
      line-height: 1.5;
    }}
    button, input, select, textarea {{ font-family: inherit; color: inherit; }}
    .wrap {{ max-width: 1120px; margin: 0 auto; padding: 18px 14px 56px; display: grid; gap: 16px; }}
    .hero {{
      border-bottom: 2px solid var(--ink);
      padding-bottom: 14px;
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
      flex-wrap: wrap;
      gap: 12px;
    }}
    .hero h1 {{ margin: 6px 0 4px; font-size: clamp(1.45rem, 1.2rem + 1.1vw, 2.1rem); font-weight: 900; color: var(--blue); text-shadow: 3px 2px 0 rgba(225,29,72,0.75); }}
    .stamp {{ display: inline-flex; padding: 3px 10px; border: 1.5px solid var(--ink); border-radius: 999px; font-size: 12px; font-weight: 700; background: var(--yellow); }}
    .stamp-green {{ background: var(--green-soft); color: var(--green); border-color: var(--green); }}
    .nav-tabs {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
    }}
    .nav-tab {{
      min-height: 44px;
      padding: 8px 16px;
      border: var(--border);
      border-radius: 6px;
      background: var(--surface);
      font-weight: 800;
      font-size: 14px;
      cursor: pointer;
    }}
    .nav-tab.active {{ background: var(--blue); color: #fff; box-shadow: var(--shadow-sm); }}
    .toolbar {{
      background: var(--surface);
      border: var(--border);
      border-radius: 8px;
      box-shadow: var(--shadow);
      padding: 14px;
      display: grid;
      gap: 12px;
    }}
    .row {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; }}
    .chips {{ display: flex; flex-wrap: wrap; gap: 6px; }}
    .chip {{
      min-height: 38px;
      padding: 6px 12px;
      border: var(--border);
      border-radius: 999px;
      background: var(--surface);
      font-size: 13px;
      font-weight: 700;
      cursor: pointer;
    }}
    .chip.active {{ background: var(--blue); color: #fff; }}
    .input, .select, .textarea {{
      min-height: 42px;
      padding: 8px 10px;
      border: var(--border);
      border-radius: 4px;
      background: var(--surface);
      font-size: 14px;
      width: 100%;
    }}
    .textarea {{ min-height: 120px; font-family: ui-monospace, Consolas, monospace; font-size: 13px; resize: vertical; }}
    .search {{ min-height: 42px; padding: 6px 12px; border: var(--border); border-radius: 4px; min-width: 220px; font-size: 14px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(300px, 100%), 1fr)); gap: 16px; }}
    .card {{
      background: var(--surface);
      border: var(--border);
      border-radius: 8px;
      box-shadow: 4px 4px 0 var(--blue);
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .card:nth-child(even) {{ box-shadow: 4px 4px 0 var(--pink); }}
    .card h2 {{ margin: 0; font-size: 1.12rem; color: var(--ink); }}
    .card-sub {{ margin: 0; font-size: 13.5px; color: var(--muted); }}
    .progress-box {{
      background: var(--surface-warm);
      border-radius: 4px;
      padding: 8px 10px;
      font-size: 13px;
      font-weight: 700;
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .actions {{ display: flex; gap: 8px; margin-top: auto; flex-wrap: wrap; }}
    .btn {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-height: 44px;
      padding: 8px 14px;
      border: var(--border);
      border-radius: 4px;
      font-weight: 700;
      font-size: 14px;
      text-decoration: none;
      color: var(--ink);
      background: var(--surface);
      cursor: pointer;
    }}
    .btn-primary {{ flex: 1; background: var(--yellow); }}
    .btn-blue {{ background: var(--blue); color: #fff; box-shadow: var(--shadow-sm); }}
    .btn-pink {{ background: var(--pink); color: #fff; box-shadow: var(--shadow-sm); }}
    .btn-copy {{ background: var(--surface-warm); }}
    .hidden {{ display: none !important; }}
    .forge-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(220px, 100%), 1fr)); gap: 10px; }}
    .status-box {{ padding: 10px 12px; border: var(--border); border-radius: 6px; background: var(--surface-warm); font-weight: 700; font-size: 13.5px; }}
    .status-box.ok {{ background: var(--green-soft); border-color: var(--green); color: #065f46; }}
    .status-box.err {{ background: var(--pink-soft); border-color: var(--pink); color: #9f1239; }}
    .toast {{
      position: fixed;
      bottom: 20px;
      right: 20px;
      background: var(--ink);
      color: #fff;
      padding: 10px 16px;
      border-radius: 6px;
      font-size: 13.5px;
      font-weight: 700;
      display: none;
      z-index: 99;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      <div>
        <span class="stamp">EduForge 双合一移动版</span>
        <h1>全科互动复习与手机造课舱</h1>
        <p style="margin:0;color:var(--muted);font-size:13.5px;">支持完全离线刷题、原生语音朗读、本地错题本及手机免 Key 导入新课</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        <button type="button" class="btn btn-blue hidden" id="btn-install-pwa">安装到手机桌面</button>
        <div style="font-size:13px;font-weight:700;color:var(--blue);" id="portal-summary"></div>
      </div>
    </header>

    <div class="nav-tabs" role="tablist">
      <button type="button" class="nav-tab active" id="tab-courses">全部复习课程</button>
      <button type="button" class="nav-tab" id="tab-mobile-forge">手机造课 / 导入新课</button>
    </div>

    <!-- 视图 1：课程列表 -->
    <div id="view-courses" style="display:grid;gap:16px;">
      <section class="toolbar">
        <div class="row">
          <div class="chips" id="stage-chips"></div>
          <input type="search" id="portal-search" class="search" placeholder="搜索课程标题、年级或教材来源…">
        </div>
        <div class="chips" id="subject-chips"></div>
      </section>
      <main class="grid" id="course-grid"></main>
    </div>

    <!-- 视图 2：手机免 Key 造课 / 导入工作台 -->
    <section id="view-mobile-forge" class="toolbar hidden">
      <div>
        <h2 style="margin:0;font-size:1.15rem;">手机端免 Key 造课中心（离线持久存于本机）</h2>
        <p style="margin:4px 0 0;font-size:13px;color:var(--muted);">无需电脑后端：复制提示词发给手机版 NotebookLM / 豆包 / ChatGPT，把生成的课程 JSON 粘回这里即可立即用全套 6 大模式刷题听读。</p>
      </div>

      <div class="status-box" id="m-status">就绪：粘贴课文/笔记生成提示词，或直接导入已有课程 JSON。</div>

      <div class="forge-grid">
        <div>
          <label style="font-size:12px;font-weight:700;" for="m-stage">学段</label>
          <select id="m-stage" class="select">
            <option value="小学">小学</option>
            <option value="初中" selected>初中</option>
            <option value="高中">高中</option>
            <option value="大学考证">大学考证</option>
          </select>
        </div>
        <div>
          <label style="font-size:12px;font-weight:700;" for="m-subject">学科</label>
          <select id="m-subject" class="select">
            <option value="english" selected>英语</option>
            <option value="chinese">语文</option>
            <option value="stem">数理化</option>
            <option value="humanities">政史地</option>
          </select>
        </div>
        <div>
          <label style="font-size:12px;font-weight:700;" for="m-grade">年级/专题</label>
          <input id="m-grade" class="input" value="八年级上">
        </div>
        <div>
          <label style="font-size:12px;font-weight:700;" for="m-title">课程标题</label>
          <input id="m-title" class="input" placeholder="如：九年级 Unit 1 重点特训">
        </div>
      </div>

      <div>
        <label style="font-size:12px;font-weight:700;" for="m-source">1. 粘贴课本拍照文字或笔记原文（可选，可直接去外部 AI 选源文件）</label>
        <textarea id="m-source" class="textarea" placeholder="将手机拍照识别的课本段落、生词表或古诗原文粘贴到这里…"></textarea>
      </div>

      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button type="button" class="btn btn-primary" id="btn-m-prompt">生成并复制标准造课提示词</button>
        <label class="btn" style="cursor:pointer;">
          <span>从手机文件导入 (.json)</span>
          <input type="file" id="m-file-json" accept=".json,application/json" style="display:none;">
        </label>
      </div>

      <div>
        <label style="font-size:12px;font-weight:700;" for="m-json">2. 将 AI 返回的课程 JSON 粘贴到下方并保存至手机本机</label>
        <textarea id="m-json" class="textarea" placeholder='粘贴 AI 返回的 JSON 数据（支持带 ```json 代码块），点击下方按钮即刻入库学习'></textarea>
      </div>

      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button type="button" class="btn btn-pink" id="btn-m-import">校验并保存到手机课表</button>
      </div>
    </section>
  </div>

  <div class="toast" id="toast"></div>

  <script id="eduforge-portal-data" type="application/json">{courses_meta_json}</script>
  <script>
    (function () {{
      "use strict";
      var raw = document.getElementById("eduforge-portal-data");
      var BUILTIN_COURSES = JSON.parse(raw ? raw.textContent : "[]");
      var CUSTOM_KEY = "eduforge_custom_courses";
      var SUBJECT_NAMES = {{ english: "英语", chinese: "语文", stem: "数理化", humanities: "政史地" }};
      var SUBJECT_LANGS = {{ english: ["en-US", "en-GB"], chinese: ["zh-CN", "zh-CN"], stem: ["zh-CN", "zh-CN"], humanities: ["zh-CN", "zh-CN"] }};
      var STAGES = ["全部", "小学", "初中", "高中", "大学考证"];
      var SUBJECTS = ["all", "english", "chinese", "stem", "humanities"];
      var filter = {{ stage: "全部", subject: "all", q: "" }};
      var deferredPrompt = null;

      function el(tag, cls, txt) {{
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (txt !== undefined && txt !== null) n.textContent = String(txt);
        return n;
      }}

      function showToast(msg) {{
        var t = document.getElementById("toast");
        t.textContent = msg;
        t.style.display = "block";
        setTimeout(function () {{ t.style.display = "none"; }}, 2600);
      }}

      function setMobileStatus(msg, ok) {{
        var box = document.getElementById("m-status");
        box.textContent = msg;
        box.className = "status-box" + (ok === true ? " ok" : ok === false ? " err" : "");
      }}

      function loadCustomMap() {{
        try {{
          var obj = JSON.parse(window.localStorage.getItem(CUSTOM_KEY) || "{{}}");
          return obj && typeof obj === "object" ? obj : {{}};
        }} catch (e) {{
          return {{}};
        }}
      }}

      function saveCustomMap(obj) {{
        window.localStorage.setItem(CUSTOM_KEY, JSON.stringify(obj));
      }}

      function getAllCourses() {{
        var customMap = loadCustomMap();
        var customList = Object.keys(customMap).map(function (cid) {{
          var c = customMap[cid];
          var m = c.meta || {{}};
          return {{
            courseId: cid,
            title: m.title || cid,
            subtitle: m.subtitle || "手机端本地导入课程",
            subject: m.subject || "english",
            stage: m.stage || "初中",
            grade: m.grade || "自建课程",
            sourceDoc: m.sourceDoc || "手机本地导入",
            itemCount: Array.isArray(c.items) ? c.items.length : 0,
            quizCount: Array.isArray(c.quizzes) ? c.quizzes.length : 0,
            href: "player.html?customId=" + encodeURIComponent(cid),
            isCustom: true
          }};
        }});
        return customList.concat(BUILTIN_COURSES);
      }}

      function readCourseProgress(courseId) {{
        try {{
          var rawProg = window.localStorage.getItem("eduforge_progress_" + courseId);
          return rawProg ? JSON.parse(rawProg) : null;
        }} catch (e) {{
          return null;
        }}
      }}

      function extractJsonFromText(rawText) {{
        var txt = String(rawText || "").trim();
        var fence = txt.match(/```(?:json)?\\s*([\\s\\S]*?)```/i);
        if (fence) txt = fence[1].trim();
        var s = txt.indexOf("{{");
        var e = txt.lastIndexOf("}}");
        if (s === -1 || e <= s) throw new Error("未找到有效的 JSON 对象边界 {{ ... }}");
        return JSON.parse(txt.slice(s, e + 1));
      }}

      function normalizeCustomCourse(parsed) {{
        if (!parsed || typeof parsed !== "object") throw new Error("课程 JSON 必须为对象");
        var meta = parsed.meta && typeof parsed.meta === "object" ? parsed.meta : {{}};
        var title = String(meta.title || document.getElementById("m-title").value || "").trim();
        if (!title) throw new Error("课程缺少 meta.title，请在上方填写课程标题或补全 JSON");
        var items = Array.isArray(parsed.items) ? parsed.items : [];
        var quizzes = Array.isArray(parsed.quizzes) ? parsed.quizzes : [];
        if (!items.length && !quizzes.length) throw new Error("课程至少需包含 1 条知识点 (items) 或 1 道测验 (quizzes)");
        var subj = String(meta.subject || document.getElementById("m-subject").value || "english").toLowerCase();
        var langs = SUBJECT_LANGS[subj] || ["zh-CN", "zh-CN"];
        var rawId = String(meta.courseId || "").replace(/[^a-zA-Z0-9_-]/g, "-").replace(/^-+|-+$/g, "");
        if (!rawId) rawId = "custom-" + Date.now().toString(36);
        parsed.schemaVersion = "1.0";
        parsed.meta = {{
          courseId: rawId,
          title: title,
          subtitle: String(meta.subtitle || "手机端免 Key 导入课程"),
          subject: subj,
          stage: String(meta.stage || document.getElementById("m-stage").value || "初中"),
          grade: String(meta.grade || document.getElementById("m-grade").value || "自建"),
          speechLang: String(meta.speechLang || langs[0]),
          altSpeechLang: String(meta.altSpeechLang || langs[1]),
          sourceDoc: String(meta.sourceDoc || "手机本地导入"),
          updatedAt: new Date().toISOString()
        }};
        parsed.units = Array.isArray(parsed.units) && parsed.units.length ? parsed.units : [{{ id: "u1", name: title, pageRange: "自建" }}];
        parsed.items = items.map(function (it, idx) {{
          return {{
            id: it.id || ("item-" + (idx + 1)),
            unitId: it.unitId || "u1",
            page: Number(it.page) || 1,
            term: String(it.term || it.word || ""),
            phonetic: String(it.phonetic || it.ipa || ""),
            syllables: String(it.syllables || it.term || ""),
            pos: String(it.pos || ""),
            meaning: String(it.meaning || it.definition || ""),
            anchor: String(it.anchor || it.stem || ""),
            example: String(it.example || ""),
            exampleCn: String(it.exampleCn || it.exampleZh || ""),
            speechText: String(it.speechText || it.term || ""),
            tags: Array.isArray(it.tags) ? it.tags : []
          }};
        }});
        parsed.labs = Array.isArray(parsed.labs) ? parsed.labs : [];
        parsed.quizzes = quizzes;
        parsed.matches = Array.isArray(parsed.matches) ? parsed.matches : [];
        return parsed;
      }}

      function renderChips() {{
        var sBox = document.getElementById("stage-chips");
        var subBox = document.getElementById("subject-chips");
        sBox.innerHTML = "";
        subBox.innerHTML = "";
        STAGES.forEach(function (st) {{
          var b = el("button", "chip" + (filter.stage === st ? " active" : ""), st);
          b.type = "button";
          b.addEventListener("click", function () {{ filter.stage = st; renderChips(); renderGrid(); }});
          sBox.appendChild(b);
        }});
        SUBJECTS.forEach(function (sb) {{
          var label = sb === "all" ? "全部学科" : (SUBJECT_NAMES[sb] || sb);
          var b = el("button", "chip" + (filter.subject === sb ? " active" : ""), label);
          b.type = "button";
          b.addEventListener("click", function () {{ filter.subject = sb; renderChips(); renderGrid(); }});
          subBox.appendChild(b);
        }});
      }}

      function renderGrid() {{
        var all = getAllCourses();
        var grid = document.getElementById("course-grid");
        grid.innerHTML = "";
        var q = filter.q.trim().toLowerCase();
        var filtered = all.filter(function (c) {{
          if (filter.stage !== "全部" && c.stage !== filter.stage) return false;
          if (filter.subject !== "all" && c.subject !== filter.subject) return false;
          if (q) {{
            var hay = [c.title, c.subtitle, c.grade, c.sourceDoc].join(" ").toLowerCase();
            if (hay.indexOf(q) === -1) return false;
          }}
          return true;
        }});

        document.getElementById("portal-summary").textContent = "共 " + all.length + " 门课 · 显示 " + filtered.length + " 门";

        if (!filtered.length) {{
          grid.appendChild(el("div", "card", "暂无符合筛选条件的课程，请切换学段或学科。"));
          return;
        }}

        filtered.forEach(function (c) {{
          var card = el("article", "card");
          var badgeRow = el("div", "");
          badgeRow.style.display = "flex";
          badgeRow.style.gap = "6px";
          badgeRow.style.flexWrap = "wrap";
          badgeRow.appendChild(el("span", "stamp", (c.stage || "") + " · " + (c.grade || "")));
          badgeRow.appendChild(el("span", "stamp", SUBJECT_NAMES[c.subject] || c.subject));
          if (c.isCustom) badgeRow.appendChild(el("span", "stamp stamp-green", "手机自建"));
          card.appendChild(badgeRow);

          card.appendChild(el("h2", "", c.title));
          card.appendChild(el("p", "card-sub", c.subtitle || c.sourceDoc || ""));

          var prog = readCourseProgress(c.courseId);
          var pBox = el("div", "progress-box");
          if (prog) {{
            var mLen = Array.isArray(prog.masteredIds) ? prog.masteredIds.length : 0;
            var errLen = (Array.isArray(prog.mistakeItemIds) ? prog.mistakeItemIds.length : 0) + (Array.isArray(prog.mistakeQuizIds) ? prog.mistakeQuizIds.length : 0);
            pBox.appendChild(el("span", "", "已掌握 " + mLen + "/" + c.itemCount));
            pBox.appendChild(el("span", "", "错题 " + errLen + " · 积分 " + (prog.score || 0)));
          }} else {{
            pBox.appendChild(el("span", "", "知识点 " + c.itemCount + " 条 · 测验 " + c.quizCount + " 题"));
            pBox.appendChild(el("span", "", "尚未开始"));
          }}
          card.appendChild(pBox);

          var acts = el("div", "actions");
          var go = el("a", "btn btn-primary", "进入复习与刷题 →");
          go.href = c.href;
          acts.appendChild(go);

          if (c.isCustom) {{
            var delBtn = el("button", "btn", "删");
            delBtn.type = "button";
            delBtn.addEventListener("click", function () {{
              var m = loadCustomMap();
              delete m[c.courseId];
              saveCustomMap(m);
              renderGrid();
              showToast("已删除手机自建课程：" + c.title);
            }});
            acts.appendChild(delBtn);
          }} else {{
            var copyBtn = el("button", "btn btn-copy", "分享");
            copyBtn.type = "button";
            copyBtn.addEventListener("click", function () {{
              var fullUrl = new URL(c.href, window.location.href).href;
              if (navigator.clipboard && navigator.clipboard.writeText) {{
                navigator.clipboard.writeText(fullUrl).then(function () {{
                  showToast("已复制课程直达链接！");
                }});
              }} else {{
                showToast("课程路径：" + c.href);
              }}
            }});
            acts.appendChild(copyBtn);
          }}

          card.appendChild(acts);
          grid.appendChild(card);
        }});
      }}

      function buildMobilePrompt() {{
        var stage = document.getElementById("m-stage").value;
        var subj = document.getElementById("m-subject").value;
        var grade = document.getElementById("m-grade").value.trim();
        var title = document.getElementById("m-title").value.trim() || (stage + grade + (SUBJECT_NAMES[subj] || "") + "复习课");
        var src = document.getElementById("m-source").value.trim() || "{{请根据我提供的课本/笔记提取}}";
        var langs = SUBJECT_LANGS[subj] || ["zh-CN", "zh-CN"];
        return [
          "请严格依据下方教材原文，为【" + stage + " · " + grade + " · " + (SUBJECT_NAMES[subj] || subj) + "】生成一份纯 JSON 互动复习课程包（禁止输出任何多余解释）：",
          "{{\\"schemaVersion\\":\\"1.0\\",\\"meta\\":{{\\"courseId\\":\\"custom-course\\",\\"title\\":\\"" + title + "\\",\\"subtitle\\":\\"核心知识点与交互测验\\",\\"subject\\":\\"" + subj + "\\",\\"stage\\":\\"" + stage + "\\",\\"grade\\":\\"" + grade + "\\",\\"speechLang\\":\\"" + langs[0] + "\\",\\"altSpeechLang\\":\\"" + langs[1] + "\\"}},\\"units\\":[{{\\"id\\":\\"u1\\",\\"name\\":\\"" + title + "\\"}}],\\"items\\":[{{\\"id\\":\\"item-001\\",\\"unitId\\":\\"u1\\",\\"page\\":1,\\"term\\":\\"词条/名句\\",\\"phonetic\\":\\"音标/拼音\\",\\"syllables\\":\\"音节/断句\\",\\"pos\\":\\"词性\\",\\"meaning\\":\\"中文释义\\",\\"anchor\\":\\"记忆锚点/公式\\",\\"example\\":\\"典型例句\\",\\"exampleCn\\":\\"例句翻译\\",\\"speechText\\":\\"朗读原文\\"}}],\\"labs\\":[{{\\"id\\":\\"lab-001\\",\\"title\\":\\"规律逻辑门\\",\\"controls\\":[{{\\"key\\":\\"c1\\",\\"label\\":\\"条件\\",\\"options\\":[\\"A\\",\\"B\\"]}}],\\"rules\\":[{{\\"when\\":{{\\"c1\\":\\"A\\"}},\\"formula\\":\\"规律\\",\\"explanation\\":\\"解析\\",\\"example\\":\\"例句\\",\\"pitfall\\":\\"易错提示\\"}}]}}],\\"quizzes\\":[{{\\"id\\":\\"quiz-001\\",\\"type\\":\\"choice\\",\\"prompt\\":\\"题干\\",\\"options\\":[\\"A\\",\\"B\\",\\"C\\",\\"D\\"],\\"answer\\":\\"A\\",\\"hint\\":\\"线索\\",\\"explanation\\":\\"解析\\"}},{{\\"id\\":\\"quiz-002\\",\\"type\\":\\"dictation\\",\\"prompt\\":\\"默写题干\\",\\"speechText\\":\\"朗读\\",\\"answer\\":\\"答案\\",\\"acceptableAnswers\\":[\\"答案\\"],\\"explanation\\":\\"解析\\"}}],\\"matches\\":[{{\\"id\\":\\"match-001\\",\\"title\\":\\"核心配对\\",\\"pairs\\":[{{\\"left\\":\\"左侧\\",\\"right\\":\\"右侧\\"}}]}}]}}",
          "=== 教材或笔记内容 ===",
          src
        ].join("\\n\\n");
      }}

      function importCustomJsonText(rawText) {{
        var parsed = extractJsonFromText(rawText);
        var norm = normalizeCustomCourse(parsed);
        var map = loadCustomMap();
        map[norm.meta.courseId] = norm;
        saveCustomMap(map);
        setMobileStatus("导入成功！《" + norm.meta.title + "》已保存至本机（知识点 " + norm.items.length + " 条 / 测验 " + norm.quizzes.length + " 题），正为您切换至课表…", true);
        renderGrid();
        setTimeout(function () {{
          document.getElementById("tab-courses").click();
        }}, 700);
      }}

      // Tab 切换
      var tabCourses = document.getElementById("tab-courses");
      var tabForge = document.getElementById("tab-mobile-forge");
      var viewCourses = document.getElementById("view-courses");
      var viewForge = document.getElementById("view-mobile-forge");
      tabCourses.addEventListener("click", function () {{
        tabCourses.classList.add("active"); tabForge.classList.remove("active");
        viewCourses.classList.remove("hidden"); viewForge.classList.add("hidden");
      }});
      tabForge.addEventListener("click", function () {{
        tabForge.classList.add("active"); tabCourses.classList.remove("active");
        viewForge.classList.remove("hidden"); viewCourses.classList.add("hidden");
      }});

      document.getElementById("btn-m-prompt").addEventListener("click", function () {{
        var p = buildMobilePrompt();
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          navigator.clipboard.writeText(p).then(function () {{
            setMobileStatus("标准造课提示词已复制到剪贴板！请切换去手机豆包 / NotebookLM 粘贴发送并取回 JSON。", true);
          }}).catch(function () {{
            document.getElementById("m-json").value = p;
            setMobileStatus("已将提示词填入下方文本框，请全选复制发送给 AI。", true);
          }});
        }} else {{
          document.getElementById("m-json").value = p;
          setMobileStatus("已将提示词填入下方文本框，请全选复制发送给 AI。", true);
        }}
      }});

      document.getElementById("btn-m-import").addEventListener("click", function () {{
        try {{
          importCustomJsonText(document.getElementById("m-json").value);
        }} catch (err) {{
          setMobileStatus("导入失败：" + err.message, false);
        }}
      }});

      document.getElementById("m-file-json").addEventListener("change", function (ev) {{
        var f = ev.target.files[0];
        if (!f) return;
        var reader = new FileReader();
        reader.onload = function () {{
          try {{
            importCustomJsonText(String(reader.result || ""));
          }} catch (err) {{
            setMobileStatus("文件解析失败：" + err.message, false);
          }}
        }};
        reader.readAsText(f, "utf-8");
        ev.target.value = "";
      }});

      document.getElementById("portal-search").addEventListener("input", function (ev) {{
        filter.q = ev.target.value;
        renderGrid();
      }});

      // PWA 注册与安装引导
      window.addEventListener("beforeinstallprompt", function (e) {{
        e.preventDefault();
        deferredPrompt = e;
        document.getElementById("btn-install-pwa").classList.remove("hidden");
      }});
      document.getElementById("btn-install-pwa").addEventListener("click", function () {{
        if (!deferredPrompt) return;
        deferredPrompt.prompt();
        deferredPrompt.userChoice.then(function () {{
          deferredPrompt = null;
          document.getElementById("btn-install-pwa").classList.add("hidden");
        }});
      }});
      if ("serviceWorker" in navigator && (window.location.protocol === "https:" || window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1")) {{
        navigator.serviceWorker.register("./sw.js").catch(function () {{}});
      }}

      renderChips();
      renderGrid();
    }})();
  </script>
</body>
</html>
"""


def build_portal_site(courses_dir: Path, template_path: Path, dist_dir: Path) -> dict[str, Any]:
    """扫描课程数据包，编译全部离线网页、手机动态播放器、PWA 资源与双合一门户。"""
    courses_dir.mkdir(parents=True, exist_ok=True)
    dist_courses_dir = dist_dir / "courses"
    dist_courses_dir.mkdir(parents=True, exist_ok=True)

    json_files = sorted(courses_dir.glob("*.json"))
    if not json_files:
        save_course_json(get_sample_course(), courses_dir)
        save_course_json(get_sample_chinese_course(), courses_dir)
        json_files = sorted(courses_dir.glob("*.json"))

    built_items: list[dict[str, Any]] = []
    valid_html_names: set[str] = set()
    course_hrefs: list[str] = []

    for jf in json_files:
        data = json.loads(jf.read_text(encoding="utf-8"))
        normalized = validate_and_normalize_course(data)
        cid = normalized["meta"]["courseId"]
        out_name = f"{cid}.html"
        valid_html_names.add(out_name)
        build_course_html(normalized, template_path, dist_courses_dir / out_name)

        href = f"courses/{out_name}"
        course_hrefs.append(href)
        meta = normalized["meta"]
        built_items.append({
            "courseId": cid,
            "title": meta["title"],
            "subtitle": meta["subtitle"],
            "subject": meta["subject"],
            "stage": meta["stage"],
            "grade": meta["grade"],
            "sourceDoc": meta["sourceDoc"],
            "updatedAt": meta["updatedAt"],
            "itemCount": len(normalized["items"]),
            "quizCount": len(normalized["quizzes"]),
            "href": href,
        })

    # 清理已删除课程在 dist/courses 中的陈旧文件
    for old_html in dist_courses_dir.glob("*.html"):
        if old_html.name not in valid_html_names:
            old_html.unlink()

    built_items.sort(key=lambda x: (x.get("stage", ""), x.get("subject", ""), x.get("courseId", "")))

    # 编译手机自建课程动态播放器 dist/player.html
    dynamic_placeholder = {
        "schemaVersion": "1.0",
        "meta": {
            "courseId": "__DYNAMIC__",
            "title": "EduForge 移动自建复习舱",
            "subtitle": "由手机端直接导入的个性化课程",
            "subject": "english",
            "stage": "初中",
            "grade": "自建课程",
            "speechLang": "en-US",
            "altSpeechLang": "en-GB",
            "sourceDoc": "手机端本地导入",
        },
        "items": [
            {
                "id": "item-001",
                "term": "请从门户首页点击自建课程打开",
                "meaning": "若提示未找到课程，请返回门户在【手机造课】重新导入 JSON",
                "page": 1,
            }
        ],
    }
    build_course_html(dynamic_placeholder, template_path, dist_dir / "player.html")

    # 生成门户首页、PWA 清单、图标与 Service Worker
    portal_html = _portal_html_template(safe_json_for_script(built_items))
    index_path = dist_dir / "index.html"
    index_path.write_text(portal_html, encoding="utf-8")
    (dist_dir / ".nojekyll").write_text("", encoding="utf-8")
    generate_pwa_assets(dist_dir, course_hrefs)

    return {
        "courseCount": len(built_items),
        "indexPath": str(index_path),
        "courses": built_items,
    }


def main() -> None:
    root = get_project_root()
    ws = get_workspace_dir(root)
    summary = build_portal_site(
        ws / "courses",
        get_templates_dir(root) / "student_app.html",
        get_dist_dir(root),
    )
    print(f"[EduForge Builder] 已编译 {summary['courseCount']} 门课程、player.html 及 PWA 离线资源至 {summary['indexPath']}")


if __name__ == "__main__":
    main()
