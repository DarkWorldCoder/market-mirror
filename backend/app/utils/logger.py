"""
日志配置模块
提供统一的日志管理，同时输出到控制台和文件
"""

import os
import sys
import logging
from datetime import datetime
from logging.handlers import RotatingFileHandler


def _ensure_utf8_stdout():
    """
    确保 stdout/stderr 使用 UTF-8 编码
    解决 Windows 控制台中文乱码问题
    """
    if sys.platform == 'win32':
        # Windows 下重新配置标准输出为 UTF-8
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        if hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')


# 日志目录
LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'logs')


def _file_log_level() -> int:
    """
    文件日志级别: MM_LOG_LEVEL 优先; 否则生产环境(MM_ENV=production)为 INFO, 其余为 DEBUG
    """
    configured = os.environ.get('MM_LOG_LEVEL', '').strip().upper()
    if configured:
        level = logging.getLevelName(configured)
        if isinstance(level, int):
            return level
    if os.environ.get('MM_ENV', '').strip().lower() == 'production':
        return logging.INFO
    return logging.DEBUG


ROOT_LOGGER_NAME = 'mirofish'


def _attach_handlers(root: logging.Logger) -> None:
    """Attach the file and console handlers to the 'mirofish' logger, once per process."""
    if root.handlers:
        return

    # 日志格式
    detailed_formatter = logging.Formatter(
        '[%(asctime)s] %(levelname)s [%(name)s.%(funcName)s:%(lineno)d] %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    simple_formatter = logging.Formatter(
        '[%(asctime)s] %(levelname)s: %(message)s',
        datefmt='%H:%M:%S'
    )
    
    # 1. 文件处理器 - 详细日志（按日期命名，带轮转）
    log_filename = datetime.now().strftime('%Y-%m-%d') + '.log'
    file_handler = RotatingFileHandler(
        os.path.join(LOG_DIR, log_filename),
        maxBytes=10 * 1024 * 1024,  # 10MB
        backupCount=5,
        encoding='utf-8'
    )
    file_handler.setLevel(_file_log_level())
    file_handler.setFormatter(detailed_formatter)
    
    # 2. 控制台处理器 - 简洁日志（INFO及以上）
    # 确保 Windows 下使用 UTF-8 编码，避免中文乱码
    _ensure_utf8_stdout()
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(simple_formatter)
    
    # 添加处理器
    root.addHandler(file_handler)
    root.addHandler(console_handler)


def setup_logger(name: str = 'mirofish', level: int = logging.DEBUG) -> logging.Logger:
    """
    设置日志器

    子日志器（如 'mirofish.xxx'）不挂载自己的处理器，日志向上传播到
    'mirofish' 父日志器，由它唯一的文件处理器和控制台处理器输出（issue #836）。

    Args:
        name: 日志器名称
        level: 日志级别

    Returns:
        配置好的日志器
    """
    # 确保日志目录存在
    os.makedirs(LOG_DIR, exist_ok=True)

    # 创建日志器
    logger = logging.getLogger(name)
    logger.setLevel(min(level, _file_log_level()))

    if name.startswith(ROOT_LOGGER_NAME + '.'):
        logger.propagate = True
        _attach_handlers(logging.getLogger(ROOT_LOGGER_NAME))
        return logger

    # 阻止日志向上传播到根 logger，避免重复输出
    logger.propagate = False
    _attach_handlers(logger)
    return logger


def get_logger(name: str = 'mirofish') -> logging.Logger:
    """
    获取日志器（如果不存在则创建）
    
    Args:
        name: 日志器名称
        
    Returns:
        日志器实例
    """
    logger = logging.getLogger(name)
    if not logger.handlers and name.startswith(ROOT_LOGGER_NAME + '.'):
        root_logger = logging.getLogger(ROOT_LOGGER_NAME)
        if root_logger.handlers:
            # Child loggers inherit the configured root's handlers and level.
            # Avoid setup_logger's default level from overwriting a level set
            # explicitly by the caller when the child logger is retrieved again.
            logger.propagate = True
            return logger

    if not logger.handlers:
        return setup_logger(name)
    return logger


# 创建默认日志器
logger = setup_logger()


# 便捷方法
def debug(msg: str, *args, **kwargs) -> None:
    logger.debug(msg, *args, **kwargs)

def info(msg: str, *args, **kwargs) -> None:
    logger.info(msg, *args, **kwargs)

def warning(msg: str, *args, **kwargs) -> None:
    logger.warning(msg, *args, **kwargs)

def error(msg: str, *args, **kwargs) -> None:
    logger.error(msg, *args, **kwargs)

def critical(msg: str, *args, **kwargs) -> None:
    logger.critical(msg, *args, **kwargs)

