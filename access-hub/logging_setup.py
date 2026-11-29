"""
Logging configuration for the Hub.

Console always on; a rotating file handler under LOG_DIR when LOG_TO_FILE.
Call configure_logging() once at process start (main.py does).
"""
from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path

import config

_configured = False


_SECRET_IN_URL = re.compile(r"((?:login_token|token|key)=)[^&\s\"']+", re.IGNORECASE)


class _HideSecrets(logging.Filter):
    """The access log prints the whole URL, and a few pages take a sign-in token in the query string: keep the value out of the file."""

    def filter(self, record: logging.LogRecord) -> bool:
        text = record.getMessage()
        if "=" in text:
            record.msg, record.args = _SECRET_IN_URL.sub(r"\g<1>***", text), ()
        return True


def configure_logging() -> None:
    global _configured
    if _configured:
        return
    _configured = True

    level = getattr(logging, config.LOG_LEVEL, logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s | %(message)s", "%Y-%m-%d %H:%M:%S"
    )

    root = logging.getLogger()
    root.setLevel(level)
    # Drop handlers added by an earlier logging.basicConfig()
    for h in list(root.handlers):
        root.removeHandler(h)

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.addFilter(_HideSecrets())
    root.addHandler(console)

    if config.LOG_TO_FILE:
        try:
            Path(config.LOG_DIR).mkdir(parents=True, exist_ok=True)
            fileh = logging.handlers.RotatingFileHandler(
                Path(config.LOG_DIR) / "hub.log",
                maxBytes=config.LOG_MAX_BYTES,
                backupCount=config.LOG_BACKUP_COUNT,
                encoding="utf-8",
            )
            fileh.setFormatter(fmt)
            fileh.addFilter(_HideSecrets())
            root.addHandler(fileh)
            logging.getLogger("hub").info("file logging -> %s", config.LOG_DIR)
        except OSError as e:  # e.g. read-only dir; keep console logging
            logging.getLogger("hub").warning("file logging disabled: %s", e)

    # Quiet the noisiest third parties a notch
    logging.getLogger("uvicorn.access").setLevel(max(level, logging.INFO))
