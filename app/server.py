"""跨馆检索 HTTP 服务：双馆并行扇出，受理时刻决定资格快照。"""
from __future__ import annotations

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .engine import TOP_K
from .storage import load_catalog

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
}


def pin_to_cpus(count: int) -> str:
    if not hasattr(os, "sched_getaffinity"):
        return "平台不支持 CPU 亲和性，跳过绑定"
    available = sorted(os.sched_getaffinity(0))
    chosen = available[:count]
    os.sched_setaffinity(0, chosen)
    return f"已绑定 CPU 核心: {chosen}"


class SearchHandler(BaseHTTPRequestHandler):
    searcher = None
    meta = None
    queries = None
    web_root = None

    def log_message(self, *_args) -> None:  # 静默默认访问日志
        return

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_static(self, rel_path: str) -> None:
        # 只允许 web 目录内的文件，阻断路径穿越
        safe = os.path.normpath(os.path.join(self.web_root, rel_path))
        if not safe.startswith(os.path.abspath(self.web_root) + os.sep) and safe != os.path.abspath(
            self.web_root
        ):
            self.send_error(403)
            return
        if os.path.isdir(safe) or not os.path.isfile(safe):
            self.send_error(404)
            return
        ext = os.path.splitext(safe)[1]
        with open(safe, "rb") as fh:
            body = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/search":
            self._handle_search(parse_qs(parsed.query))
        elif parsed.path == "/api/queries":
            self._send_json({"queries": self.queries, "meta": self.meta})
        elif parsed.path.startswith("/api/item/"):
            self._handle_item(parsed.path[len("/api/item/"):])
        elif parsed.path == "/api/health":
            self._send_json({"status": "ok"})
        else:
            rel = "index.html" if parsed.path in ("", "/") else parsed.path.lstrip("/")
            self._send_static(rel)

    def _handle_item(self, item_id: str) -> None:
        for shard in self.searcher.shards:
            item = shard.get(item_id)
            if item is not None:
                self._send_json(
                    {
                        "item_id": item.item_id,
                        "shard_id": item.shard_id,
                        "title": item.title,
                        "terms": list(item.terms),
                        "events": [
                            {"at_ms": e.at_ms, "borrowable": e.borrowable}
                            for e in item.events
                        ],
                    }
                )
                return
        self._send_json({"error": "未找到藏品"}, status=404)

    def _handle_search(self, params: dict[str, list[str]]) -> None:
        query = params.get("q", [""])[0].strip()
        only_borrowable = params.get("only_borrowable", ["false"])[0] == "true"
        parallel = params.get("mode", ["parallel"])[0] != "sequential"
        page = max(1, int(params.get("page", ["1"])[0] or 1))
        page_size = max(1, int(params.get("page_size", [str(TOP_K)])[0] or TOP_K))
        # 受理时刻：以服务器收到请求的瞬间为资格快照基准；at 仅用于可复现测试
        accepted_at = int(params["at"][0]) if params.get("at") else int(time.time() * 1000)

        started = time.perf_counter()
        rows, total, mode = self.searcher.search(
            query=query,
            only_borrowable=only_borrowable,
            at_ms=accepted_at,
            page=page,
            page_size=page_size,
            parallel=parallel,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000

        payload_rows = [
            {
                "item_id": s.item.item_id,
                "shard_id": s.item.shard_id,
                "title": s.item.title,
                "score": s.score,
                "borrowable": s.item.borrowable_at(accepted_at),
            }
            for s in rows
        ]
        self._send_json(
            {
                "query": query,
                "only_borrowable": only_borrowable,
                "at_ms": accepted_at,
                "page": page,
                "page_size": page_size,
                "total_hits": len(payload_rows),
                "total_matched": total,
                "mode": mode,
                "elapsed_ms": round(elapsed_ms, 3),
                "rows": payload_rows,
            }
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="跨馆检索 HTTP 服务")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--pin-cpus", type=int, default=4, help="绑定的 CPU 核心数（0 表示不绑定）")
    args = parser.parse_args()

    if args.pin_cpus > 0:
        print(pin_to_cpus(args.pin_cpus))

    searcher, meta, queries = load_catalog(args.data_dir)
    SearchHandler.searcher = searcher
    SearchHandler.meta = meta
    SearchHandler.queries = queries
    SearchHandler.web_root = os.path.join(os.path.dirname(os.path.dirname(__file__)), "web")

    server = ThreadingHTTPServer((args.host, args.port), SearchHandler)
    print(
        f"检索服务已启动: http://{args.host}:{args.port}  "
        f"({meta['items']} 件藏品 / {meta['shards']} 馆 / {len(queries)} 查询)"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        searcher.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
