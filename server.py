"""本地运行的东部智脑静态站点与钉钉机器人安全转发服务。"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler


ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_BODY_BYTES = 256 * 1024
ALLOWED_DINGTALK_HOSTS = {"oapi.dingtalk.com"}


class EastBrainRequestHandler(SimpleHTTPRequestHandler):
    """提供静态资源，并将经过校验的钉钉消息由服务端发出。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT_DIR, **kwargs)

    def do_POST(self):  # noqa: N802 - HTTP handler naming convention
        if self.path != "/api/dingtalk-proxy":
            self._send_json(HTTPStatus.NOT_FOUND, {"message": "接口不存在"})
            return
        self._forward_dingtalk_webhook()

    def _forward_dingtalk_webhook(self):
        content_length = self.headers.get("Content-Length", "0")
        try:
            length = int(content_length)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"message": "请求长度无效"})
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"message": "请求内容无效或过大"})
            return

        try:
            request_data = json.loads(self.rfile.read(length).decode("utf-8"))
            webhook = str(request_data["webhook"])
            payload = request_data["payload"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"message": "推送参数格式不正确"})
            return

        if not self._is_allowed_webhook(webhook):
            self._send_json(HTTPStatus.BAD_REQUEST, {"message": "仅支持官方钉钉机器人 Webhook 地址"})
            return

        try:
            upstream_request = urllib.request.Request(
                webhook,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            with urllib.request.urlopen(upstream_request, timeout=15) as response:  # noqa: S310 - webhook host is validated above
                upstream_body = response.read().decode("utf-8", errors="replace")
                status = response.status
        except urllib.error.HTTPError as error:
            upstream_body = error.read().decode("utf-8", errors="replace")
            self._send_upstream_error(error.code, upstream_body)
            return
        except (urllib.error.URLError, TimeoutError) as error:
            self._send_json(HTTPStatus.BAD_GATEWAY, {"message": f"钉钉机器人连接失败：{error.reason if hasattr(error, 'reason') else str(error)}"})
            return

        try:
            result = json.loads(upstream_body) if upstream_body else {"errcode": 0}
        except json.JSONDecodeError:
            result = {"errcode": 0 if 200 <= status < 300 else -1, "errmsg": upstream_body}
        self._send_json(status, result)

    @staticmethod
    def _is_allowed_webhook(webhook: str) -> bool:
        try:
            parsed = urllib.parse.urlparse(webhook)
            query = urllib.parse.parse_qs(parsed.query)
        except ValueError:
            return False
        return (
            parsed.scheme == "https"
            and parsed.hostname in ALLOWED_DINGTALK_HOSTS
            and parsed.path == "/robot/send"
            and bool(query.get("access_token"))
        )

    def _send_upstream_error(self, status: int, body: str):
        try:
            result = json.loads(body)
        except json.JSONDecodeError:
            result = {"message": body or f"钉钉机器人返回 HTTP {status}"}
        self._send_json(HTTPStatus.BAD_GATEWAY, result)

    def _send_json(self, status: HTTPStatus | int, data: dict):
        encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 4173), EastBrainRequestHandler)
    print("东部智脑服务已启动：http://127.0.0.1:4173/")
    print("钉钉转发接口：http://127.0.0.1:4173/api/dingtalk-proxy")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("服务已停止")
    finally:
        server.server_close()
