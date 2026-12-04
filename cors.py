"""跨來源請求（CORS）設定，給 ledger-web 單頁畫面使用。

放行的來源：
- http://127.0.0.1 與 http://localhost，任意連接埠（本機靜態伺服器）。
- 環境變數 WEB_ORIGIN 指定的來源（部署後的畫面網址）。

另外：
- Access-Control-Allow-Private-Network: true，Chrome 對本機跨來源請求會做私有網路預檢。
- Vary: Origin 與 Cache-Control: no-store，避免沒有 CORS 標頭的舊回應被快取後拿來回答跨來源請求。
"""

import os
import re

from flask import request

LOCAL_ORIGIN = re.compile(r"^http://(127\.0\.0\.1|localhost)(:\d{1,5})?$")
ALLOW_METHODS = "GET, POST, PATCH, OPTIONS"
NO_CACHE = "no-store, no-cache, must-revalidate"


def _extra_origin():
    return os.environ.get("WEB_ORIGIN", "").strip().rstrip("/")


def is_allowed_origin(origin):
    if not origin:
        return False
    if LOCAL_ORIGIN.match(origin):
        return True
    extra = _extra_origin()
    return bool(extra) and origin == extra


def _is_preflight():
    return (
        request.method == "OPTIONS"
        and "Origin" in request.headers
        and "Access-Control-Request-Method" in request.headers
    )


def register_cors(app):
    @app.before_request
    def answer_preflight():
        # 預檢直接回 204，不進路由；CORS 標頭由下面的 after_request 補上。
        if _is_preflight():
            return app.response_class(status=204)
        return None

    @app.after_request
    def add_cors_headers(response):
        response.headers.add("Vary", "Origin")
        response.headers["Cache-Control"] = NO_CACHE

        origin = request.headers.get("Origin")
        if not is_allowed_origin(origin):
            return response

        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Private-Network"] = "true"
        if _is_preflight():
            response.headers["Access-Control-Allow-Methods"] = ALLOW_METHODS
            requested = request.headers.get("Access-Control-Request-Headers")
            response.headers["Access-Control-Allow-Headers"] = requested or "Content-Type"
            response.headers["Access-Control-Max-Age"] = "600"
        return response
