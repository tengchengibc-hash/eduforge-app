"""EduForge 零代码教育软件工厂标准库 unittest 全链路测试套件。"""

from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request

from eduforge.builder import build_course_html, build_portal_site, safe_json_for_script
from eduforge.generator import export_channel_b_bundle, import_course_from_json_text
from eduforge.parser import get_chunk_text, ingest_file, sanitize_filename
from eduforge.schema import (
    extract_json_from_text,
    get_sample_chinese_course,
    get_sample_course,
    validate_and_normalize_course,
)
from eduforge.server import create_server


class TestEduForge(unittest.TestCase):
    """覆盖解析器、规范校验、双通道制课、XSS 防护编译与 HTTP 服务端点。"""

    def setUp(self) -> None:
        self.project_root = Path(__file__).resolve().parent.parent
        self.templates_dir = self.project_root / "templates"
        self.student_tpl = self.templates_dir / "student_app.html"
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="eduforge_test_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_parser_txt_md_and_chunking(self) -> None:
        self.assertEqual(sanitize_filename("../../etc/passwd"), "passwd")
        self.assertEqual(sanitize_filename("八年级上:Unit7?.pdf"), "八年级上_Unit7_.pdf")

        lib_dir = self.tmp_dir / "library"
        md_text = (
            "# Unit 7 When Tomorrow Comes\n"
            "futurist 未来学家\n"
            "robotics 机器人技术\n"
            "# Section B P66-P68\n"
            "disappear 消失；不见\n"
            "emotional intelligence 情绪智力\n"
        ).encode("utf-8")

        doc = ingest_file(md_text, "../Unit7_Notes.md", lib_dir)
        self.assertEqual(doc["filename"], "Unit7_Notes.md")
        self.assertGreaterEqual(doc["pageCount"], 2)
        self.assertGreaterEqual(doc["chunkCount"], 1)

        extracted, meta = get_chunk_text(lib_dir, doc["docId"], page_start=2, page_end=2)
        self.assertIn("emotional intelligence", extracted)
        self.assertNotIn("futurist", extracted)
        self.assertIn("P2-P2", meta["sourceDesc"])

    def test_parser_pdf_and_docx(self) -> None:
        import docx
        import fitz

        lib_dir = self.tmp_dir / "library"

        # 1. 构造真实内存 PDF
        pdf_doc = fitz.open()
        p1 = pdf_doc.new_page()
        p1.insert_text((72, 72), "Unit 7 Page 1: robot, researcher")
        p2 = pdf_doc.new_page()
        p2.insert_text((72, 72), "Unit 7 Page 2: disappear, depend on")
        pdf_bytes = pdf_doc.tobytes()
        pdf_doc.close()

        pdf_summary = ingest_file(pdf_bytes, "textbook.pdf", lib_dir)
        self.assertEqual(pdf_summary["pageCount"], 2)
        p2_text, _ = get_chunk_text(lib_dir, pdf_summary["docId"], page_start=2, page_end=2)
        self.assertIn("depend on", p2_text)

        # 2. 构造真实内存 DOCX
        word_doc = docx.Document()
        word_doc.add_heading("第一课 古诗精选", level=1)
        word_doc.add_paragraph("大漠孤烟直，长河落日圆。")
        bio = io.BytesIO()
        word_doc.save(bio)
        docx_summary = ingest_file(bio.getvalue(), "chinese.docx", lib_dir)
        self.assertGreaterEqual(docx_summary["pageCount"], 1)
        docx_text, _ = get_chunk_text(lib_dir, docx_summary["docId"])
        self.assertIn("大漠孤烟直", docx_text)

    def test_parser_scanned_pdf_ocr_fallback(self) -> None:
        import fitz
        from PIL import Image, ImageDraw, ImageFont

        img = Image.new("RGB", (600, 200), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 38)
        except Exception:
            font = ImageFont.load_default()
        draw.text((40, 70), "Unit 7 resolution study", fill=(0, 0, 0), font=font)

        img_buf = io.BytesIO()
        img.save(img_buf, format="PNG")

        pdf_doc = fitz.open()
        page = pdf_doc.new_page(width=600, height=200)
        page.insert_image(fitz.Rect(0, 0, 600, 200), stream=img_buf.getvalue())
        self.assertEqual((page.get_text("text") or "").strip(), "")
        pdf_bytes = pdf_doc.tobytes()
        pdf_doc.close()

        lib_dir = self.tmp_dir / "library_ocr"
        summary = ingest_file(pdf_bytes, "scanned_sample.pdf", lib_dir)
        self.assertEqual(summary["pageCount"], 1)
        txt, _ = get_chunk_text(lib_dir, summary["docId"])
        self.assertIn("resolution", txt.lower())

    def test_schema_extract_and_normalize(self) -> None:
        raw_llm = """当然，这是为您生成的课程 JSON：
```json
{
  "meta": {
    "courseId": "../../bad*id",
    "title": "测试课程",
    "subject": "chinese"
  },
  "items": [
    {
      "term": "落霞与孤鹜齐飞",
      "meaning": "秋水共长天一色"
    }
  ],
  "quizzes": [
    {
      "type": "dictation",
      "prompt": "落霞与孤鹜齐飞，____。",
      "answer": "秋水共长天一色"
    }
  ]
}
```
祝您学习愉快！"""
        parsed = extract_json_from_text(raw_llm)
        norm = validate_and_normalize_course(parsed)
        self.assertNotIn("..", norm["meta"]["courseId"])
        self.assertNotIn("/", norm["meta"]["courseId"])
        self.assertEqual(norm["meta"]["speechLang"], "zh-CN")
        self.assertEqual(norm["items"][0]["id"], "item-001")
        self.assertEqual(norm["units"][0]["id"], "u1")
        self.assertEqual(norm["quizzes"][0]["acceptableAnswers"], ["秋水共长天一色"])

        with self.assertRaises(ValueError):
            validate_and_normalize_course({"meta": {"title": "空课程"}, "items": [], "quizzes": []})

        with self.assertRaises(ValueError):
            validate_and_normalize_course({
                "meta": {"title": "缺选项"},
                "quizzes": [{"type": "choice", "prompt": "Test?", "options": [], "answer": "A"}],
            })

        chn = get_sample_chinese_course()
        self.assertEqual(chn["meta"]["subject"], "chinese")

    def test_builder_xss_neutralization(self) -> None:
        course = get_sample_course()
        course["meta"]["title"] = '恶意</script><script>alert(1)</script>'
        course["items"][0]["meaning"] = '<img src=x onerror=alert(1)>'

        out_html = self.tmp_dir / "xss_check.html"
        build_course_html(course, self.student_tpl, out_html)
        content = out_html.read_text(encoding="utf-8")

        self.assertNotIn("</script><script>alert(1)</script>", content)
        self.assertNotIn("<img src=x onerror=alert(1)>", content)
        self.assertIn("\\u003c/script\\u003e", content)
        self.assertIn("&lt;/script&gt;", content)
        escaped_json = safe_json_for_script({"x": "<tag>&"})
        self.assertNotIn("<", escaped_json)
        self.assertNotIn("&", escaped_json)

    def test_portal_build_and_sample(self) -> None:
        courses_dir = self.tmp_dir / "courses"
        dist_dir = self.tmp_dir / "dist"
        res = build_portal_site(courses_dir, self.student_tpl, dist_dir)

        self.assertGreaterEqual(res["courseCount"], 2)
        portal_index = dist_dir / "index.html"
        eng_html = dist_dir / "courses" / "eng-g8-u1-vocab.html"
        chn_html = dist_dir / "courses" / "chn-g8-poetry-demo.html"

        self.assertTrue(portal_index.exists())
        self.assertTrue(eng_html.exists())
        self.assertTrue(chn_html.exists())
        self.assertTrue((dist_dir / ".nojekyll").exists())

        eng_text = eng_html.read_text(encoding="utf-8")
        self.assertIn("window.localStorage", eng_text)
        self.assertIn("window.notebookAppApi", eng_text)
        self.assertIn("speechSynthesis", eng_text)
        self.assertIn("AndroidTTS", eng_text)

    def test_pwa_and_android_shell_assets(self) -> None:
        courses_dir = self.tmp_dir / "courses_pwa"
        dist_dir = self.tmp_dir / "dist_pwa"
        build_portal_site(courses_dir, self.student_tpl, dist_dir)

        self.assertTrue((dist_dir / "manifest.webmanifest").exists())
        self.assertTrue((dist_dir / "sw.js").exists())
        self.assertTrue((dist_dir / "player.html").exists())
        self.assertTrue((dist_dir / "icons" / "icon-192.png").exists())
        self.assertTrue((dist_dir / "icons" / "icon-512.png").exists())

        manifest = json.loads((dist_dir / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest["display"], "standalone")
        self.assertIn("eduforge_custom_courses", (dist_dir / "index.html").read_text(encoding="utf-8"))
        self.assertIn("__DYNAMIC__", (dist_dir / "player.html").read_text(encoding="utf-8"))

        android_dir = self.project_root / "android_app"
        self.assertTrue((android_dir / "settings.gradle").exists())
        self.assertTrue((android_dir / "app" / "src" / "main" / "java" / "com" / "eduforge" / "app" / "MainActivity.kt").exists())
        self.assertTrue((self.project_root / ".github" / "workflows" / "build-android.yml").exists())
        self.assertTrue((self.project_root / ".github" / "workflows" / "deploy-pages.yml").exists())

    def test_channel_b_prompt_and_import(self) -> None:
        bundle = export_channel_b_bundle(
            source_text="impossible 不可能的; valuable 宝贵的",
            subject="english",
            stage="初中",
            grade="八年级上",
            title="Unit 7 词汇",
        )
        self.assertIn("impossible", bundle["combinedText"])
        self.assertIn("schemaVersion", bundle["prompt"])

        courses_dir = self.tmp_dir / "courses"
        imported = import_course_from_json_text(
            json.dumps(get_sample_course(), ensure_ascii=False),
            courses_dir,
        )
        self.assertTrue((courses_dir / f"{imported['meta']['courseId']}.json").exists())

    def test_server_http_endpoints(self) -> None:
        # 准备临时根目录并拷贝 templates
        root = self.tmp_dir / "srv_root"
        shutil.copytree(self.templates_dir, root / "templates")

        srv = create_server(host="127.0.0.1", port=0, root_dir=root)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{port}"

        try:
            # 1. GET / & /api/health
            with urllib.request.urlopen(f"{base}/") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("EduForge", r.read().decode("utf-8"))

            with urllib.request.urlopen(f"{base}/api/health") as r:
                health = json.loads(r.read().decode("utf-8"))
                self.assertTrue(health["ok"])

            # 2. 上传教材切片 + 本机路径直接导入
            req = urllib.request.Request(
                f"{base}/api/library/upload",
                data="Unit 7\ndepend on 取决于\nreplace 取代".encode("utf-8"),
                method="POST",
                headers={
                    "Content-Type": "application/octet-stream",
                    "X-Filename": urllib.parse.quote("测试教材.txt"),
                },
            )
            with urllib.request.urlopen(req) as r:
                up = json.loads(r.read().decode("utf-8"))
                self.assertTrue(up["ok"])
                doc_id = up["document"]["docId"]

            local_txt = self.tmp_dir / "本地大教材.txt"
            local_txt.write_text("# 第一章\ncreativity 创造力", encoding="utf-8")
            req_local = urllib.request.Request(
                f"{base}/api/library/ingest-local",
                data=json.dumps({"localPath": f'"{local_txt}"'}).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req_local) as r:
                loc = json.loads(r.read().decode("utf-8"))
                self.assertTrue(loc["ok"])
                self.assertEqual(loc["document"]["filename"], "本地大教材.txt")

            # 3. 通道 B 生成提示词
            req_prompt = urllib.request.Request(
                f"{base}/api/forge/prompt",
                data=json.dumps({
                    "docId": doc_id,
                    "subject": "english",
                    "stage": "初中",
                    "grade": "八年级上",
                    "title": "Unit 7 复习",
                }).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req_prompt) as r:
                pr = json.loads(r.read().decode("utf-8"))
                self.assertTrue(pr["ok"])
                self.assertIn("depend on", pr["combinedText"])

            # 4. 通道 B 导入 JSON 课程
            sample_json = json.dumps(get_sample_course(), ensure_ascii=False)
            req_imp = urllib.request.Request(
                f"{base}/api/forge/import",
                data=json.dumps({"jsonText": sample_json}).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req_imp) as r:
                imp = json.loads(r.read().decode("utf-8"))
                self.assertTrue(imp["ok"])
                cid = imp["course"]["courseId"]

            # 5. 预览与下载
            with urllib.request.urlopen(f"{base}/api/courses/preview?id={cid}") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("eduforge-course-data", r.read().decode("utf-8"))

            with urllib.request.urlopen(f"{base}/api/courses/download?id={cid}") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("attachment", r.headers.get("Content-Disposition", ""))

            # 6. 打包门户并访问 /dist/index.html
            req_build = urllib.request.Request(f"{base}/api/build", data=b"{}", method="POST")
            with urllib.request.urlopen(req_build) as r:
                b_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(b_res["ok"])
                self.assertGreaterEqual(b_res["courseCount"], 1)

            with urllib.request.urlopen(f"{base}/dist/index.html") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("全科互动复习与手机造课舱", r.read().decode("utf-8"))

            # 7. 删除课程接口
            req_del = urllib.request.Request(f"{base}/api/courses?id={cid}", method="DELETE")
            with urllib.request.urlopen(req_del) as r:
                d_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(d_res["deleted"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
