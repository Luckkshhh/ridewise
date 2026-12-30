"""Logging for the API. Tracebacks are written in full, but database passwords never are.

FastAPI turns `raise HTTPException(500, ...) from exc` into a plain response and does not log
the original traceback, so handlers call `logger.exception(...)` themselves.
"""

from __future__ import annotations

import logging
import re

# user:password@host inside a URL or DSN  ->  user:***@host
_URL_PASSWORD = re.compile(r"(://[^:/@\s]+:)[^@\s]+(@)")
# password=... / pwd=... in a key-value DSN
_KV_PASSWORD = re.compile(r"(?i)\b(password|passwd|pwd)\s*=\s*[^\s&;,]+")


def redact(text: str) -> str:
    return _KV_PASSWORD.sub(r"\1=***", _URL_PASSWORD.sub(r"\1***\2", text))


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def get_logger(name: str = "ridewise") -> logging.Logger:
    log = logging.getLogger(name)
    if not any(getattr(h, "_ridewise", False) for h in log.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler._ridewise = True  # type: ignore[attr-defined]
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False
    return log
