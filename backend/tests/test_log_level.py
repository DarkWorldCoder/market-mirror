"""Production file logs stay at INFO by default (no DEBUG lines written to disk)."""

import logging
import uuid
from logging.handlers import RotatingFileHandler

from app.utils.logger import setup_logger


def test_production_file_log_is_info_by_default(monkeypatch):
    monkeypatch.delenv('MM_LOG_LEVEL', raising=False)
    monkeypatch.setenv('MM_ENV', 'production')
    logger = setup_logger(f'test_log_level_{uuid.uuid4().hex}')
    handler = next(h for h in logger.handlers if isinstance(h, RotatingFileHandler))
    assert handler.level == logging.INFO
