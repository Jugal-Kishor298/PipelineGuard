"""
Copy-pasteable JSONL request logging middleware for FastAPI / Starlette apps.
Zero dependency on PipelineGuard — drop this file directly into any FastAPI project.

Usage:
    from fastapi import FastAPI
    from fastapi_jsonl import JsonlRequestLoggingMiddleware

    app = FastAPI()
    app.add_middleware(
        JsonlRequestLoggingMiddleware,
        log_path="logs/requests.jsonl",
        service="my-api",
    )
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time
import traceback
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request


class JsonlRequestLoggingMiddleware(BaseHTTPMiddleware):
    """Logs every HTTP request as one JSONL record compatible with PipelineGuard."""

    def __init__(self, app, log_path: str = "logs/requests.jsonl", service: str = "app"):
        super().__init__(app)
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.service = service
        self._lock = threading.Lock()

    def _write_record(self, record: dict) -> None:
        line = json.dumps(record, default=str) + "\n"
        with self._lock:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line)

    @staticmethod
    def _format_exception(exc: BaseException) -> str:
        tb = traceback.extract_tb(exc.__traceback__)
        if tb:
            last = tb[-1]
            filename = Path(last.filename).name
            return f"{type(exc).__name__}: {exc} ({filename}:{last.lineno})"
        return f"{type(exc).__name__}: {exc}"

    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        status_code = 500
        error_text: Optional[str] = None
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception as exc:
            error_text = self._format_exception(exc)
            raise
        finally:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            route = request.scope.get("route")
            endpoint = getattr(route, "path", None) or request.url.path
            self._write_record({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "service": self.service,
                "endpoint": endpoint,
                "method": request.method,
                "status_code": status_code,
                "latency_ms": latency_ms,
                "error": error_text,
            })
