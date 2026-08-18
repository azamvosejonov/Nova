"""Structured, privacy-aware logging and observability for NOVA.

Two rules govern this module:

1. Anything that could contain personal content is redacted before it is logged.
2. Every agent run emits a structured record so we can answer: what did the
   agent do, which tools did it call, how long did it take, what did it decide.
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from nova.core.config import get_settings

# Correlation id shared across a request / pulse / agent run.
_trace_id: contextvars.ContextVar[str] = contextvars.ContextVar("nova_trace_id", default="-")

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_TOKEN_RE = re.compile(r"\b(ya29|1//|sk-|AKIA|ASIA)[A-Za-z0-9_\-./+]{8,}")
_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,16}\b")

_SENSITIVE_KEYS = {
    "body", "raw", "content", "snippet", "text", "password", "token",
    "access_token", "refresh_token", "client_secret", "authorization",
    "api_key", "secret",
}


def redact(value: Any, *, depth: int = 0) -> Any:
    """Recursively strip personal content and credentials from log payloads."""
    if depth > 6:
        return "<deep>"
    if isinstance(value, str):
        out = _TOKEN_RE.sub("<token>", value)
        out = _EMAIL_RE.sub(lambda m: _mask_email(m.group(0)), out)
        out = _CARD_RE.sub("<card>", out)
        return out if len(out) <= 240 else out[:240] + "…"
    if isinstance(value, dict):
        return {
            k: ("<redacted>" if k.lower() in _SENSITIVE_KEYS else redact(v, depth=depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(v, depth=depth + 1) for v in value][:20]
    return value


def _mask_email(addr: str) -> str:
    local, _, domain = addr.partition("@")
    keep = local[:2] if len(local) > 2 else local[:1]
    return f"{keep}***@{domain}"


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "trace_id": _trace_id.get(),
            "msg": record.getMessage(),
        }
        extra = getattr(record, "nova", None)
        if extra:
            payload["data"] = redact(extra)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class _TextFormatter(logging.Formatter):
    _COLORS = {"DEBUG": "\033[38;5;245m", "INFO": "\033[38;5;39m",
               "WARNING": "\033[38;5;214m", "ERROR": "\033[38;5;203m",
               "CRITICAL": "\033[48;5;203m\033[38;5;231m"}
    _RESET = "\033[0m"

    def format(self, record: logging.LogRecord) -> str:
        color = self._COLORS.get(record.levelname, "") if sys.stderr.isatty() else ""
        reset = self._RESET if color else ""
        tid = _trace_id.get()
        tid_part = f" \033[38;5;245m[{tid[:8]}]{reset}" if tid != "-" and color else (f" [{tid[:8]}]" if tid != "-" else "")
        base = f"{color}{record.levelname:<7}{reset}{tid_part} {record.name}: {record.getMessage()}"
        extra = getattr(record, "nova", None)
        if extra:
            base += f"  {json.dumps(redact(extra), ensure_ascii=False, default=str)}"
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


_configured = False


def configure_logging() -> None:
    global _configured
    if _configured:
        return
    settings = get_settings()
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_JsonFormatter() if settings.log_format == "json" else _TextFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.log_level.upper())
    for noisy in ("botocore", "urllib3", "google", "googleapiclient", "opentelemetry", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(name)


def log(logger: logging.Logger, level: int, msg: str, **data: Any) -> None:
    logger.log(level, msg, extra={"nova": data} if data else None)


@contextmanager
def trace_context(trace_id: str | None = None) -> Iterator[str]:
    tid = trace_id or uuid.uuid4().hex
    token = _trace_id.set(tid)
    try:
        yield tid
    finally:
        _trace_id.reset(token)


def current_trace_id() -> str:
    return _trace_id.get()


# --------------------------------------------------------------------------
# Agent run records — the backbone of the in-product "Agent Trace" panel.
# --------------------------------------------------------------------------


@dataclass
class ToolCallRecord:
    name: str
    input_summary: dict[str, Any]
    success: bool
    duration_ms: int


@dataclass
class AgentRunRecord:
    """A single agent invocation, captured for explainability and ops."""

    agent: str
    model_id: str
    trace_id: str
    started_at: float = field(default_factory=time.time)
    duration_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cycles: int = 0
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    stop_reason: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "model_id": self.model_id,
            "trace_id": self.trace_id,
            "duration_ms": self.duration_ms,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cycles": self.cycles,
            "stop_reason": self.stop_reason,
            "error": self.error,
            "tool_calls": [
                {
                    "name": t.name,
                    "input": t.input_summary,
                    "success": t.success,
                    "duration_ms": t.duration_ms,
                }
                for t in self.tool_calls
            ],
        }


_METRIC_LOGGER = get_logger("nova.metrics")
_cw_client = None


def emit_agent_metrics(record: AgentRunRecord) -> None:
    """Log the run and, when enabled, push latency/token metrics to CloudWatch."""
    log(
        _METRIC_LOGGER,
        logging.INFO,
        "agent_run",
        agent=record.agent,
        model=record.model_id,
        duration_ms=record.duration_ms,
        tokens=record.input_tokens + record.output_tokens,
        cycles=record.cycles,
        tools=[t.name for t in record.tool_calls],
        error=record.error,
    )

    settings = get_settings()
    if not settings.cloudwatch_metrics:
        return
    global _cw_client
    try:
        if _cw_client is None:
            import boto3

            _cw_client = boto3.client("cloudwatch", region_name=settings.aws_region)
        dims = [{"Name": "Agent", "Value": record.agent}]
        _cw_client.put_metric_data(
            Namespace=settings.cloudwatch_namespace,
            MetricData=[
                {"MetricName": "Latency", "Dimensions": dims, "Unit": "Milliseconds",
                 "Value": float(record.duration_ms)},
                {"MetricName": "Tokens", "Dimensions": dims, "Unit": "Count",
                 "Value": float(record.input_tokens + record.output_tokens)},
                {"MetricName": "Errors", "Dimensions": dims, "Unit": "Count",
                 "Value": 1.0 if record.error else 0.0},
                {"MetricName": "ToolCalls", "Dimensions": dims, "Unit": "Count",
                 "Value": float(len(record.tool_calls))},
            ],
        )
    except Exception as exc:  # observability must never break the product
        _METRIC_LOGGER.warning("cloudwatch metric emit failed: %s", exc)
