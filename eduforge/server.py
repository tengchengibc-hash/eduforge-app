"""标准库 ThreadingHTTPServer 本地控制台服务与 CLI 启动入口。"""

from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import sys
import threading
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse
import webbrowser

from . import (
    __version__,
    get_dist_dir,
    get_project_root,
    get_templates_dir,
    get_workspace_dir,
)
from .builder import build_portal_site, render_course_html
from .generator import (
    delete_course,
    export_channel_b_bundle,
    generate_course_via_gemini,
    has_configured_env_key,
    import_course_from_json_text,
    list_courses,
    load_course,
    save_course_json,
)
from .parser import delete_document, get_chunk_text, ingest_file, ingest_local_file, list_documents
from .schema import get_sample_chinese_course, get_sample_course

MAX_UPLOAD_BYTES = 300 * 1024 * 1024
MAX_JSON_BYTES = 10 * 1024 * 1024


class EduForgeHTTPServer(ThreadingHTTPServer):
    """绑定工程目录上下文的线程化 HTTP 服务器。"""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], RequestHandlerClass: type[BaseHTTPRequestHandler], root_dir: Path):
        self.root_dir = root_dir.resolve()
        self.templates_dir = get_templates_dir(self.root_dir)
        self.workspace_dir = get_workspace_dir(self.root_dir)
        self.library_dir = self.workspace_dir / "library"
        self.courses_dir = self.workspace_dir / "courses"
        self.dist_dir = get_dist_dir(self.root_dir)
        super().__init__(server_address, RequestHandlerClass)


class EduForgeHandler(BaseHTTPRequestHandler):
    """处理控制台界面、教材解析、双通道制课与门户静态托管请求。"""

    protocol_version = "HTTP/1.1"
    server: EduForgeHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        # 仅在非静默需要时输出简洁日志，避免测试过程刷屏
        sys.stderr.write(f"[EduForge] {self.address_string()} - {format % args}\n")

    def _send_bytes(
        self,
        status: int,
        payload: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _read_body(self, max_bytes: int) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            raise ValueError("缺少 Content-Length 请求头。")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("非法的 Content-Length 请求头。") from exc
        if length <= 0:
            raise ValueError("请求体不能为空。")
        if length > max_bytes:
            raise ValueError(f"请求体积 {length // (1024 * 1024)} MB 超过上限 {max_bytes // (1024 * 1024)} MB，请改用【本机路径直接导入】。")
        chunks: list[bytes] = []
        remaining = length
        while remaining > 0:
            part = self.rfile.read(min(remaining, 1024 * 1024))
            if not part:
                break
            chunks.append(part)
            remaining -= len(part)
        data = b"".join(chunks)
        if len(data) != length:
            raise ValueError("文件上传中途断开，请重试或改用【本机路径直接导入】。")
        return data

    def _read_json_body(self) -> dict[str, Any]:
        raw = self._read_body(MAX_JSON_BYTES)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"JSON 请求体解析失败：{exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError("请求体必须为 JSON 对象。")
        return obj

    def _extract_source_text(self, body: dict[str, Any]) -> tuple[str, str]:
        doc_id = str(body.get("docId") or "").strip()
        if not doc_id:
            manual = str(body.get("sourceText") or "").strip()
            if not manual:
                raise ValueError("请先在私有教材库选择一份教材或切片。")
            return manual, "手动输入教材文本"

        chunk_ids = body.get("chunkIds")
        if isinstance(chunk_ids, list):
            chunk_ids = [str(x) for x in chunk_ids if str(x).strip()]
        else:
            chunk_ids = None

        p_start = body.get("pageStart")
        p_end = body.get("pageEnd")
        page_start = int(p_start) if p_start not in (None, "") else None
        page_end = int(p_end) if p_end not in (None, "") else None

        text, meta = get_chunk_text(
            self.server.library_dir,
            doc_id=doc_id,
            chunk_ids=chunk_ids,
            page_start=page_start,
            page_end=page_end,
        )
        return text, meta["sourceDesc"]

    def _serve_dist(self, rel_path: str) -> None:
        clean_rel = rel_path.lstrip("/")
        if not clean_rel:
            clean_rel = "index.html"
        dist_root = self.server.dist_dir.resolve()
        target = (dist_root / clean_rel).resolve()
        if not target.is_relative_to(dist_root):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "禁止访问目录外的路径。"})
            return
        if target.is_dir():
            target = (target / "index.html").resolve()
        if not target.exists() or not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "门户资源不存在，请先点击“一键打包门户”。"})
            return
        mime, _ = mimetypes.guess_type(str(target))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type += "; charset=utf-8"
        self._send_bytes(HTTPStatus.OK, target.read_bytes(), content_type)

    def do_GET(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/":
                studio = self.server.templates_dir / "studio.html"
                if not studio.exists():
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "缺少 studio.html 模板文件。"})
                    return
                self._send_bytes(HTTPStatus.OK, studio.read_bytes(), "text/html; charset=utf-8")
                return

            if path == "/dist" or path.startswith("/dist/"):
                self._serve_dist(path[len("/dist"):])
                return

            if path == "/api/health":
                docs = list_documents(self.server.library_dir)
                courses = list_courses(self.server.courses_dir)
                self._send_json(HTTPStatus.OK, {
                    "ok": True,
                    "version": __version__,
                    "hasEnvKey": has_configured_env_key(self.server.root_dir),
                    "libraryCount": len(docs),
                    "courseCount": len(courses),
                    "distReady": (self.server.dist_dir / "index.html").exists(),
                })
                return

            if path == "/api/library":
                self._send_json(HTTPStatus.OK, {"ok": True, "documents": list_documents(self.server.library_dir)})
                return

            if path == "/api/courses":
                self._send_json(HTTPStatus.OK, {"ok": True, "courses": list_courses(self.server.courses_dir)})
                return

            if path == "/api/courses/preview":
                cid = (qs.get("id") or [""])[0]
                data = load_course(self.server.courses_dir, cid)
                html_str = render_course_html(data, self.server.templates_dir / "student_app.html")
                self._send_bytes(HTTPStatus.OK, html_str.encode("utf-8"), "text/html; charset=utf-8")
                return

            if path == "/api/courses/download":
                cid = (qs.get("id") or [""])[0]
                data = load_course(self.server.courses_dir, cid)
                html_str = render_course_html(data, self.server.templates_dir / "student_app.html")
                fname = quote(f"{cid}.html")
                self._send_bytes(
                    HTTPStatus.OK,
                    html_str.encode("utf-8"),
                    "text/html; charset=utf-8",
                    {"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"未知接口路径：{path}"})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:
        try:
            path = urlparse(self.path).path

            if path == "/api/library/upload":
                raw_bytes = self._read_body(MAX_UPLOAD_BYTES)
                raw_name = self.headers.get("X-Filename") or "document.txt"
                filename = unquote(raw_name)
                doc_summary = ingest_file(raw_bytes, filename, self.server.library_dir)
                self._send_json(HTTPStatus.OK, {"ok": True, "document": doc_summary})
                return

            if path == "/api/library/ingest-local":
                body = self._read_json_body()
                doc_summary = ingest_local_file(str(body.get("localPath") or ""), self.server.library_dir)
                self._send_json(HTTPStatus.OK, {"ok": True, "document": doc_summary})
                return

            if path == "/api/forge/prompt":
                body = self._read_json_body()
                source_text, source_desc = self._extract_source_text(body)
                bundle = export_channel_b_bundle(
                    source_text=source_text,
                    subject=str(body.get("subject") or "english"),
                    stage=str(body.get("stage") or "初中"),
                    grade=str(body.get("grade") or "八年级上"),
                    title=str(body.get("title") or ""),
                    extra_instruction=str(body.get("extra") or ""),
                    source_doc=source_desc,
                )
                self._send_json(HTTPStatus.OK, {"ok": True, "sourceDoc": source_desc, **bundle})
                return

            if path == "/api/forge/auto":
                body = self._read_json_body()
                source_text, source_desc = self._extract_source_text(body)
                res = generate_course_via_gemini(
                    source_text=source_text,
                    courses_dir=self.server.courses_dir,
                    subject=str(body.get("subject") or "english"),
                    stage=str(body.get("stage") or "初中"),
                    grade=str(body.get("grade") or "八年级上"),
                    title=str(body.get("title") or ""),
                    extra_instruction=str(body.get("extra") or ""),
                    source_doc=source_desc,
                    api_key=str(body.get("apiKey") or "").strip() or None,
                    project_root=self.server.root_dir,
                )
                self._send_json(HTTPStatus.OK, {
                    "ok": True,
                    "model": res["model"],
                    "course": res["course"]["meta"],
                })
                return

            if path == "/api/forge/import":
                body = self._read_json_body()
                course = import_course_from_json_text(
                    json_text=str(body.get("jsonText") or ""),
                    courses_dir=self.server.courses_dir,
                    override_subject=str(body.get("subject") or "").strip() or None,
                    override_stage=str(body.get("stage") or "").strip() or None,
                    override_grade=str(body.get("grade") or "").strip() or None,
                    override_title=str(body.get("title") or "").strip() or None,
                )
                self._send_json(HTTPStatus.OK, {"ok": True, "course": course["meta"]})
                return

            if path == "/api/courses/init-samples":
                save_course_json(get_sample_course(), self.server.courses_dir)
                save_course_json(get_sample_chinese_course(), self.server.courses_dir)
                self._send_json(HTTPStatus.OK, {"ok": True, "courses": list_courses(self.server.courses_dir)})
                return

            if path == "/api/build":
                summary = build_portal_site(
                    self.server.courses_dir,
                    self.server.templates_dir / "student_app.html",
                    self.server.dist_dir,
                )
                self._send_json(HTTPStatus.OK, {"ok": True, **summary})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"未知接口路径：{path}"})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def do_DELETE(self) -> None:
        try:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            item_id = (qs.get("id") or [""])[0]

            if parsed.path == "/api/courses":
                deleted = delete_course(self.server.courses_dir, item_id)
                self._send_json(HTTPStatus.OK, {"ok": True, "deleted": deleted})
                return

            if parsed.path == "/api/library":
                deleted = delete_document(self.server.library_dir, item_id)
                self._send_json(HTTPStatus.OK, {"ok": True, "deleted": deleted})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"未知接口路径：{parsed.path}"})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})


def create_server(host: str = "127.0.0.1", port: int = 8765, root_dir: Path | None = None) -> EduForgeHTTPServer:
    """创建并配置 EduForge 本地 HTTP 服务实例。"""
    root = root_dir if root_dir is not None else get_project_root()
    return EduForgeHTTPServer((host, port), EduForgeHandler, root)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="EduForge 带私有教材记忆的零代码教育软件工厂")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8765, help="监听端口，默认 8765")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args(argv)

    srv = create_server(host=args.host, port=args.port)
    actual_port = srv.server_address[1]
    url = f"http://{args.host}:{actual_port}"
    print(f"[EduForge v{__version__}] 零代码教育软件工厂已启动：{url}")
    print(f"[EduForge] 私有教材库：{srv.library_dir}")
    print(f"[EduForge] 课程包目录：{srv.courses_dir}")
    print(f"[EduForge] 静态门户目录：{srv.dist_dir}")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[EduForge] 服务已安全退出。")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
