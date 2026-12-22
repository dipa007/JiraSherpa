from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

_SECRET_PATTERN = re.compile(
    r"(api[_-]?key|token|secret|password|authorization)\s*[:=]\s*['\"]?([^\s,'\"]+)",
    re.IGNORECASE,
)


def sanitize_text(text: str) -> str:
    return _SECRET_PATTERN.sub(r"\1=***REDACTED***", text)


class SanitizedJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": sanitize_text(record.getMessage()),
        }
        for field in ("run_id", "correlation_id", "workflow", "stage", "status"):
            val = getattr(record, field, None)
            if val is not None:
                payload[field] = val
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("jira_sherpa")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(SanitizedJsonFormatter())
        logger.addHandler(handler)
    return logger