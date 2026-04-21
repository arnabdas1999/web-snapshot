"""Structured logging configuration for production."""

import logging
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Optional
from dataclasses import dataclass, field, asdict
from functools import lru_cache


@dataclass
class LogContext:
    """Context for structured logging."""
    correlation_id: Optional[str] = None
    user_id: Optional[str] = None
    request_id: Optional[str] = None
    service: str = "web-snapshot"
    environment: str = "development"
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}


class JSONFormatter(logging.Formatter):
    """
    JSON formatter for structured logging.

    Outputs log records as JSON objects suitable for log aggregation systems
    like ELK, Datadog, or CloudWatch.
    """

    def __init__(self, context: Optional[LogContext] = None, include_extra: bool = True):
        super().__init__()
        self.context = context or LogContext()
        self.include_extra = include_extra

    def format(self, record: logging.LogRecord) -> str:
        """Format the log record as JSON."""
        log_data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
        }

        # Add context
        context_dict = self.context.to_dict()
        if context_dict:
            log_data["context"] = context_dict

        # Add exception info if present
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)

        # Add extra fields from the record
        if self.include_extra:
            extra_fields = {}
            for key, value in record.__dict__.items():
                if key not in {
                    'name', 'msg', 'args', 'created', 'filename', 'funcName',
                    'levelname', 'levelno', 'lineno', 'module', 'msecs',
                    'pathname', 'process', 'processName', 'relativeCreated',
                    'stack_info', 'exc_info', 'exc_text', 'message', 'asctime'
                }:
                    try:
                        json.dumps(value)  # Check if serializable
                        extra_fields[key] = value
                    except (TypeError, ValueError):
                        extra_fields[key] = str(value)

            if extra_fields:
                log_data["extra"] = extra_fields

        return json.dumps(log_data)


class TextFormatter(logging.Formatter):
    """
    Human-readable text formatter for development.

    Includes colors and readable formatting for terminal output.
    """

    COLORS = {
        'DEBUG': '\033[36m',    # Cyan
        'INFO': '\033[32m',     # Green
        'WARNING': '\033[33m',  # Yellow
        'ERROR': '\033[31m',    # Red
        'CRITICAL': '\033[35m', # Magenta
    }
    RESET = '\033[0m'

    def __init__(self, include_correlation: bool = True):
        super().__init__()
        self.include_correlation = include_correlation

    def format(self, record: logging.LogRecord) -> str:
        """Format the log record as human-readable text."""
        color = self.COLORS.get(record.levelname, '')
        reset = self.RESET if color else ''

        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        parts = [
            f"{timestamp}",
            f"{color}{record.levelname:8}{reset}",
            f"[{record.name}]",
            f"{record.getMessage()}"
        ]

        # Add correlation ID if present
        if self.include_correlation:
            correlation_id = getattr(record, 'correlation_id', None)
            if correlation_id:
                parts.insert(2, f"[{correlation_id[:8]}]")

        # Add exception info if present
        if record.exc_info:
            parts.append(self.formatException(record.exc_info))

        return " | ".join(parts)


class CorrelationIdFilter(logging.Filter):
    """
    Filter that adds correlation ID to log records.

    This filter can be added to handlers to automatically include
    correlation IDs in log records.
    """

    def __init__(self, get_correlation_id_func=None):
        super().__init__()
        self.get_correlation_id = get_correlation_id_func or (lambda: None)

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, 'correlation_id'):
            record.correlation_id = self.get_correlation_id()
        return True


def get_log_level() -> str:
    """Get log level from environment."""
    return os.getenv("LOG_LEVEL", "INFO").upper()


def get_log_format() -> str:
    """Get log format from environment (json or text)."""
    return os.getenv("LOG_FORMAT", "json" if os.getenv("ENVIRONMENT", "development") == "production" else "text").lower()


def get_environment() -> str:
    """Get environment name from environment variable."""
    return os.getenv("ENVIRONMENT", "development")


@lru_cache()
def get_log_context() -> LogContext:
    """Get or create the global log context."""
    return LogContext(
        service="web-snapshot",
        environment=get_environment()
    )


def setup_logging(
    log_level: Optional[str] = None,
    log_format: Optional[str] = None,
    include_correlation: bool = True,
    context: Optional[LogContext] = None
) -> None:
    """
    Setup structured logging for the application.

    Args:
        log_level: Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
        log_format: Output format ('json' or 'text')
        include_correlation: Whether to include correlation IDs
        context: Optional log context
    """
    level = log_level or get_log_level()
    fmt = log_format or get_log_format()
    ctx = context or get_log_context()

    # Get root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, level, logging.INFO))

    # Remove existing handlers
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)

    # Create handler
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(getattr(logging, level, logging.INFO))

    # Set formatter based on format
    if fmt == "json":
        formatter = JSONFormatter(context=ctx)
    else:
        formatter = TextFormatter(include_correlation=include_correlation)

    handler.setFormatter(formatter)

    # Add correlation ID filter if needed
    if include_correlation:
        handler.addFilter(CorrelationIdFilter())

    root_logger.addHandler(handler)

    # Set log levels for noisy libraries
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)
    logging.getLogger("botocore").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """
    Get a logger with the given name.

    Args:
        name: Logger name (usually __name__)

    Returns:
        Configured logger instance
    """
    return logging.getLogger(name)


class LoggerAdapter(logging.LoggerAdapter):
    """
    Logger adapter that adds extra context to log messages.

    Usage:
        logger = get_logger(__name__)
        adapter = LoggerAdapter(logger, {'user_id': '123'})
        adapter.info("User action")  # Includes user_id in log
    """

    def process(self, msg, kwargs):
        extra = kwargs.get('extra', {})
        extra.update(self.extra)
        kwargs['extra'] = extra
        return msg, kwargs


# Context manager for timing operations
class LogTimer:
    """
    Context manager for timing operations and logging the duration.

    Usage:
        with LogTimer(logger, "Processing document"):
            # ... do work
        # Logs: "Processing document completed in 0.123s"
    """

    def __init__(self, logger: logging.Logger, operation: str, level: int = logging.INFO):
        self.logger = logger
        self.operation = operation
        self.level = level
        self.start_time = None

    def __enter__(self):
        self.start_time = datetime.now()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        duration = (datetime.now() - self.start_time).total_seconds()
        if exc_type is None:
            self.logger.log(self.level, f"{self.operation} completed in {duration:.3f}s")
        else:
            self.logger.error(f"{self.operation} failed after {duration:.3f}s: {exc_val}")
        return False  # Don't suppress exceptions


if __name__ == "__main__":
    # Demo
    setup_logging(log_level="DEBUG", log_format="text")

    logger = get_logger(__name__)

    logger.debug("Debug message")
    logger.info("Info message")
    logger.warning("Warning message")
    logger.error("Error message")

    # With extra context
    logger.info("User action", extra={"user_id": "123", "action": "login"})

    # With timer
    import time
    with LogTimer(logger, "Processing"):
        time.sleep(0.1)

    print("\n--- JSON Format ---\n")
    setup_logging(log_level="DEBUG", log_format="json")
    logger = get_logger(__name__)
    logger.info("JSON formatted message", extra={"request_id": "abc123"})
