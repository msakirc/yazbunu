"""
Yazbunu — structured JSONL logging for the KutAI ecosystem.

Usage:
    from yazbunu import get_logger, init_logging

    init_logging(log_dir="./logs", project="kutai")
    logger = get_logger("core.orchestrator")
    logger.info("task dispatched", task="42", mission="m-7")
"""

import logging
import logging.handlers
import os
import shutil
import sys
import time

from yazbunu.formatter import YazFormatter

__all__ = ["get_logger", "init_logging", "safe_rotator", "YazFormatter"]

_project_prefix: str = ""
_initialized_projects: set[str] = set()

# ─── Reserved LogRecord attributes ───────────────────────────────────────────
_RESERVED = frozenset({
    "name", "msg", "args", "levelname", "levelno", "pathname",
    "filename", "module", "exc_info", "exc_text", "stack_info",
    "lineno", "funcName", "created", "msecs", "relativeCreated",
    "thread", "threadName", "process", "processName", "message",
})


class _ContextLogger:
    """
    Thin wrapper around stdlib logger supporting keyword-arg context fields.

    Usage:
        logger.info("msg", task="5", duration_ms=120)
    """

    def __init__(self, name: str):
        self._log = logging.getLogger(name)
        self.name = name

    def _emit(self, level: int, msg: str, args: tuple, ctx: dict, exc_info=None):
        # Must be called directly from a public level method (here or on
        # _BoundLogger): stacklevel=3 skips _emit and that method, so the
        # record's funcName/lineno/pathname name the user's call site.
        safe = {k: v for k, v in ctx.items() if k not in _RESERVED}
        extra = {**safe, "_yaz_extra": safe}
        self._log.log(level, msg, *args, extra=extra, exc_info=exc_info, stacklevel=3)

    def debug(self, msg: str, *args, **ctx):
        self._emit(logging.DEBUG, msg, args, ctx)

    def info(self, msg: str, *args, **ctx):
        self._emit(logging.INFO, msg, args, ctx)

    def warning(self, msg: str, *args, **ctx):
        self._emit(logging.WARNING, msg, args, ctx)

    def error(self, msg: str, *args, **ctx):
        self._emit(logging.ERROR, msg, args, ctx)

    def critical(self, msg: str, *args, **ctx):
        self._emit(logging.CRITICAL, msg, args, ctx)

    def exception(self, msg: str, *args, **ctx):
        self._emit(logging.ERROR, msg, args, ctx, exc_info=True)

    def bind(self, **ctx) -> "_BoundLogger":
        return _BoundLogger(self, ctx)


class _BoundLogger:
    """Logger with pre-bound context fields."""

    def __init__(self, parent: _ContextLogger, bound: dict):
        self._parent = parent
        self._bound = bound

    def _merge(self, ctx: dict) -> dict:
        return {**self._bound, **ctx}

    # Each calls _emit directly (not the parent's level method) so the call
    # depth matches _ContextLogger's and stacklevel lands on the caller.
    def debug(self, msg, *args, **ctx): self._parent._emit(logging.DEBUG, msg, args, self._merge(ctx))
    def info(self, msg, *args, **ctx): self._parent._emit(logging.INFO, msg, args, self._merge(ctx))
    def warning(self, msg, *args, **ctx): self._parent._emit(logging.WARNING, msg, args, self._merge(ctx))
    def error(self, msg, *args, **ctx): self._parent._emit(logging.ERROR, msg, args, self._merge(ctx))
    def critical(self, msg, *args, **ctx): self._parent._emit(logging.CRITICAL, msg, args, self._merge(ctx))
    def exception(self, msg, *args, **ctx):
        self._parent._emit(logging.ERROR, msg, args, self._merge(ctx), exc_info=True)
    def bind(self, **ctx): return _BoundLogger(self._parent, self._merge(ctx))


def get_logger(component: str) -> _ContextLogger:
    """
    Return a structured logger for the given component name.

    If init_logging(project="foo") was called, the logger name becomes
    "foo.component". Otherwise it's just "component".
    """
    name = f"{_project_prefix}.{component}" if _project_prefix else component
    return _ContextLogger(name)


def safe_rotator(source: str, dest: str) -> None:
    """Rename with retry — survives Dropbox/antivirus holding the file on Windows."""
    for attempt in range(5):
        try:
            if os.path.exists(dest):
                os.remove(dest)
            os.rename(source, dest)
            return
        except PermissionError:
            time.sleep(0.1 * (attempt + 1))
    # Last resort: copy + truncate so logging can continue
    try:
        shutil.copy2(source, dest)
        with open(source, "w"):
            pass
    except Exception:
        pass  # rotation failed — next cycle will retry


def init_logging(
    log_dir: str = "./logs",
    project: str = "app",
    console: bool = True,
    level: str = "DEBUG",
    max_bytes: int = 50_000_000,
    backup_count: int = 5,
    package_logs: dict[str, str] | None = None,
) -> None:
    """
    Configure logging sinks for a project.

    Args:
        log_dir: Directory for JSONL log files.
        project: Project name prefix — becomes the log filename and logger prefix.
        console: Enable console (stdout) output.
        level: Minimum log level.
        max_bytes: Max size per log file before rotation.
        backup_count: Number of rotated backup files to keep.
        package_logs: Map of logger prefix → JSONL filename for per-package
            log separation.  e.g. ``{"dallama": "dallama.jsonl"}``.
            Matched loggers write to their own file and do NOT propagate
            to the root (project) JSONL.
    """
    global _project_prefix

    if project in _initialized_projects:
        return
    _initialized_projects.add(project)
    _project_prefix = project

    os.makedirs(log_dir, exist_ok=True)
    log_level = getattr(logging, level.upper(), logging.DEBUG)

    root = logging.getLogger()
    root.setLevel(log_level)

    # JSONL file sink — rotating
    log_path = os.path.join(log_dir, f"{project}.jsonl")
    file_handler = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.rotator = safe_rotator
    file_handler.setLevel(log_level)
    file_handler.setFormatter(YazFormatter())
    root.addHandler(file_handler)

    # Per-package JSONL sinks — each writes to its own file,
    # does not propagate to the root handler above.
    # Multiple prefixes can share the same file (e.g. LiteLLM + openai → hallederiz_kadir.jsonl).
    _file_handlers: dict[str, logging.Handler] = {}
    _console_handlers: dict[str, logging.Handler] = {}
    for prefix, filename in (package_logs or {}).items():
        if filename not in _file_handlers:
            pkg_path = os.path.join(log_dir, filename)
            h = logging.handlers.RotatingFileHandler(
                pkg_path,
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
            )
            h.rotator = safe_rotator
            h.setLevel(log_level)
            h.setFormatter(YazFormatter())
            _file_handlers[filename] = h

            if console:
                ch = logging.StreamHandler(sys.stdout)
                ch.setLevel(log_level)
                ch.setFormatter(
                    logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
                )
                _console_handlers[filename] = ch

        pkg_logger = logging.getLogger(prefix)
        pkg_logger.addHandler(_file_handlers[filename])
        pkg_logger.propagate = False
        pkg_logger.setLevel(log_level)

        if console and filename in _console_handlers:
            pkg_logger.addHandler(_console_handlers[filename])

    # Console sink — human-readable
    if console:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(log_level)
        console_handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
        )
        root.addHandler(console_handler)

    # Quiet noisy libraries
    for lib in ("httpcore", "httpx", "aiosqlite", "asyncio", "urllib3",
                "telegram.ext", "aiohttp.access"):
        logging.getLogger(lib).setLevel(logging.WARNING)
