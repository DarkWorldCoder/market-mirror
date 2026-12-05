"""Named loggers share the one file handler on the 'mirofish' parent (issue #836)."""

import logging
from logging.handlers import RotatingFileHandler

from app.utils.logger import get_logger


def test_named_loggers_share_one_file_handler():
    for name in ("mirofish.alpha", "mirofish.beta", "mirofish.gamma"):
        get_logger(name)

    file_handlers = []
    for name, lg in logging.Logger.manager.loggerDict.items():
        if name == "mirofish" or name.startswith("mirofish."):
            file_handlers += [
                h for h in getattr(lg, "handlers", [])
                if isinstance(h, RotatingFileHandler)
            ]

    assert len(file_handlers) == 1, f"expected 1 file handler, found {len(file_handlers)}"


def test_get_logger_preserves_named_logger_level():
    name = "mirofish.test_preserve_level"
    get_logger()
    logger = logging.getLogger(name)
    logger.handlers.clear()
    logger.setLevel(logging.WARNING)

    assert get_logger(name) is logger
    assert logger.level == logging.WARNING
    assert logger.propagate
    assert not logger.handlers
