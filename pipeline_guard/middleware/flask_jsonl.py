"""
Copy-pasteable JSONL request logging hook for Flask apps.
Zero dependency on PipelineGuard — drop this file directly into any Flask project.

Usage:
    from flask import Flask
    from flask_jsonl import register_jsonl_logging

    app = Flask(__name__)
    register_jsonl_logging(app, log_path="logs/requests.jsonl", service="my-flask-api")
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time
import traceback
from typing import Optional

from flask import Flask, g, got_request_exception, request


def _format_exception(exc: BaseException) -> str:
    tb = traceback.extract_tb(exc.__traceback__)
    if tb:
        last = tb[-1]
        filename = Path(last.filename).name
        return f"{type(exc).__name__}: {exc} ({filename}:{last.lineno})"
    return f"{type(exc).__name__}: {exc}"


def register_jsonl_logging(
    app: Flask,
    log_path: str = "logs/requests.jsonl",
    service: str = "app",
) -> None:
    """Attaches before/after/teardown hooks to emit PipelineGuard JSONL logs."""
    target = Path(log_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()

    def write_record(record: dict) -> None:
        line = json.dumps(record, default=str) + "\n"
        with lock:
            with open(target, "a", encoding="utf-8") as f:
                f.write(line)

    def _pg_record_exception(sender, exception: BaseException, **extra):
        g._pg_error = _format_exception(exception)

    try:
        got_request_exception.connect(_pg_record_exception, app, weak=False)
    except Exception:
        pass

    @app.before_request
    def _pg_start_timer():
        g._pg_start = time.perf_counter()
        g._pg_logged = False
        g._pg_error = None

    @app.after_request
    def _pg_log_response(response):
        start = getattr(g, "_pg_start", None)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2) if start else 0.0
        endpoint = str(request.url_rule.rule) if request.url_rule else request.path
        write_record({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "service": service,
            "endpoint": endpoint,
            "method": request.method,
            "status_code": response.status_code,
            "latency_ms": latency_ms,
            "error": getattr(g, "_pg_error", None),
        })
        g._pg_logged = True
        return response

    @app.teardown_request
    def _pg_log_exception(exc: Optional[BaseException]):
        if exc is None or getattr(g, "_pg_logged", False):
            return
        start = getattr(g, "_pg_start", None)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2) if start else 0.0
        endpoint = str(request.url_rule.rule) if request.url_rule else request.path
        write_record({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "service": service,
            "endpoint": endpoint,
            "method": request.method,
            "status_code": 500,
            "latency_ms": latency_ms,
            "error": _format_exception(exc),
        })
        g._pg_logged = True
