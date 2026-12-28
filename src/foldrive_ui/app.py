"""Foldrive UI 启动入口：默认启动 pywebview 桌面窗口，支持 --check 自检与 --browser 本地服务预览。"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, storage
from .backend import FoldriveAPI

WEB_DIR = Path(__file__).resolve().parent / "web"


def _make_handler(api: FoldriveAPI):
    class _FoldriveHTTPHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(WEB_DIR), **kwargs)

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:
            if not self.path.startswith("/api/"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            method_name = self.path[len("/api/") :].strip("/")
            if method_name.startswith("_") or not hasattr(api, method_name):
                self._write_json({"ok": False, "error": f"未知接口：{method_name}"}, HTTPStatus.NOT_FOUND)
                return

            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(body.decode("utf-8"))
                args = payload.get("args", [])
                kwargs = payload.get("kwargs", {})
            except Exception as exc:
                self._write_json({"ok": False, "error": f"请求解析失败：{exc}"}, HTTPStatus.BAD_REQUEST)
                return

            fn = getattr(api, method_name)
            result = fn(*args, **kwargs)
            self._write_json(result)

        def _write_json(self, data: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return _FoldriveHTTPHandler


def run_browser_server(api: FoldriveAPI, port: int = 0, open_browser: bool = True) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(api))
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/index.html"
    print(f"Foldrive UI 本地服务已启动：{url}")
    if open_browser:
        threading.Timer(0.4, functools.partial(webbrowser.open, url)).start()
    return server


def run_check(api: FoldriveAPI) -> int:
    overview = api.get_overview()
    if not overview.get("ok"):
        print(f"[FAIL] 后端自检失败：{overview.get('error')}", file=sys.stderr)
        return 1
    index_file = WEB_DIR / "index.html"
    if not index_file.exists():
        print(f"[FAIL] 缺少前端资源：{index_file}", file=sys.stderr)
        return 1
    data = overview["data"]
    print(f"[OK] foldrive-ui {__version__} / foldrive {data['foldrive_version']}")
    print(f"[OK] Python {data['python_version']} ({data['platform']})")
    print(f"[OK] 运行数据目录：{data['app_dir']}")
    print(f"[OK] 项目凭据目录：{data['credentials_dir']}")
    print(f"[OK] 已记录谷歌账号数：{data['accounts_count']}")
    print(f"[OK] 已绑定同步文件夹数：{len(data['folders'])}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="foldrive-ui",
        description="Foldrive 桌面图形界面 (pywebview)",
    )
    parser.add_argument("--version", action="version", version=f"foldrive-ui {__version__}")
    parser.add_argument("--check", action="store_true", help="运行环境与接口自检后退出")
    parser.add_argument("--browser", action="store_true", help="使用本地浏览器模式运行（无桌面窗口依赖）")
    parser.add_argument("--port", type=int, default=8765, help="浏览器模式监听端口（默认 8765）")
    parser.add_argument("--debug", action="store_true", help="开启 pywebview 开发者调试工具")
    args = parser.parse_args(argv)

    storage.bootstrap()
    api = FoldriveAPI()

    if args.check:
        return run_check(api)

    if args.browser:
        server = run_browser_server(api, port=args.port, open_browser=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.shutdown()
        return 0

    import webview

    # 传入本地路径字符串，让 pywebview 内置本地 HTTP 服务加载页面与静态资源，避免 Windows WebView2 file:// 限制
    index_path = str(WEB_DIR / "index.html")
    window = webview.create_window(
        title="Foldrive — Google Drive 双向同步工具",
        url=index_path,
        js_api=api,
        width=1260,
        height=820,
        min_size=(960, 640),
    )
    api.bind_window(window)
    webview.start(debug=args.debug)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
