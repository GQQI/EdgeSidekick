"""Small shared logging helpers — prefer these over silent `except: pass`."""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

LOG_FILE_NAME = "sidekick.log"
LOG_MAX_BYTES = 2_000_000
LOG_BACKUP_COUNT = 3
_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"

_shared_file_handler: logging.Handler | None = None
_shared_file_handler_ready = False


class _RedactingFormatter(logging.Formatter):
    """Mask API keys / tokens / passwords in every log line."""

    def format(self, record: logging.LogRecord) -> str:
        out = super().format(record)
        try:
            from .security_policy import redact_secrets

            return redact_secrets(out)
        except Exception:
            return out


def _file_handler() -> logging.Handler | None:
    """One rotating file under the data dir, shared by every logger.

    stderr disappears with the console window, so a failed turn would leave no
    trace at all. Falls back to stderr-only when the data dir is unavailable.
    """
    global _shared_file_handler, _shared_file_handler_ready
    if not _shared_file_handler_ready:
        _shared_file_handler_ready = True
        try:
            from .config import get_settings

            log_dir = Path(get_settings().data_dir) / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(
                log_dir / LOG_FILE_NAME,
                maxBytes=LOG_MAX_BYTES,
                backupCount=LOG_BACKUP_COUNT,
                encoding="utf-8",
            )
            handler.setFormatter(_RedactingFormatter(_FORMAT, "%Y-%m-%d %H:%M:%S"))
            _shared_file_handler = handler
        except Exception:
            _shared_file_handler = None
    return _shared_file_handler


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(_RedactingFormatter(_FORMAT, "%H:%M:%S"))
        logger.addHandler(handler)
        file_handler = _file_handler()
        if file_handler is not None:
            logger.addHandler(file_handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def log_exception(logger: logging.Logger, msg: str, exc: BaseException | None = None) -> None:
    if exc is not None:
        logger.error("%s: %s", msg, exc, exc_info=True)
    else:
        logger.error("%s", msg)
