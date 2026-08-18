"""Shared machinery for NOVA's Strands agents.

Every agent in NOVA is a real Strands `Agent` backed by Amazon Bedrock. This
module owns the three things they all need:

* a configured `BedrockModel` (retries, timeouts, optional Guardrail),
* a run wrapper that turns Strands' metrics into a NOVA `AgentRunRecord`,
  which is what the product shows the user under "How NOVA worked this out",
* honest degradation: if Bedrock is unreachable the caller is told so rather
  than being handed a fabricated answer.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Sequence, TypeVar

from botocore.config import Config as BotoConfig
from pydantic import BaseModel
from strands import Agent
from strands.models.bedrock import BedrockModel

from nova.agents.local_reasoner import ENGINE_ID as LOCAL_ENGINE_ID
from nova.agents.local_reasoner import LocalReasoningModel
from nova.core.config import get_settings
from nova.core.logging import (
    AgentRunRecord, ToolCallRecord, current_trace_id, emit_agent_metrics, get_logger, redact,
)

logger = get_logger("nova.agents")

T = TypeVar("T", bound=BaseModel)


class AgentUnavailable(RuntimeError):
    """Raised when the reasoning service could not be reached at all."""

    def __init__(self, message: str, *, agent: str, cause: str) -> None:
        super().__init__(message)
        self.agent = agent
        self.cause = cause


_model_cache: dict[tuple[str, int, float], Any] = {}

#: Set once Bedrock has refused for a quota/permission reason, so that under
#: `model_provider="auto"` the rest of the pulse doesn't retry a service that
#: has already said no for the day. Cleared by `reset_provider_state()`.
_bedrock_blocked: dict[str, str] = {}

#: Bedrock refusals that `auto` should degrade past rather than fail on.
#: Quota and permission problems, plus the credential and connectivity failures
#: that look identical to the user: NOVA cannot think, so say so and carry on
#: with the local engine.
_QUOTA_ERRORS = (
    # Quota and permission
    "ThrottlingException", "ModelThrottledException", "ServiceQuotaExceededException",
    "AccessDeniedException", "ResourceNotFoundException", "ValidationException",
    # Credentials — absent, expired, or needing re-login
    "NoCredentialsError", "PartialCredentialsError", "CredentialRetrievalError",
    "TokenRetrievalError", "UnauthorizedSSOTokenError", "LoginRefreshRequired",
    "SSOTokenLoadError", "ProfileNotFound", "NoRegionError",
    "MissingDependencyException",
    # Reachability
    "EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError",
    "ConnectionError",
)


def active_engine() -> str:
    """Which reasoner will actually run right now — reported to the user."""
    provider = get_settings().model_provider
    if provider == "local":
        return "local"
    if provider == "bedrock":
        return "bedrock"
    return "local" if _bedrock_blocked else "bedrock"


def engine_status() -> dict[str, Any]:
    settings = get_settings()
    engine = active_engine()
    return {
        "engine": engine,
        "provider_setting": settings.model_provider,
        "model_id": (settings.bedrock_model_id if engine == "bedrock" else LOCAL_ENGINE_ID),
        "region": settings.aws_region,
        "degraded": engine == "local" and settings.model_provider != "local",
        "reason": _bedrock_blocked.get("reason"),
    }


def note_bedrock_blocked(cause: str, detail: str = "") -> None:
    """Record that Bedrock has refused, so `auto` can fall back with an honest reason."""
    if cause in _QUOTA_ERRORS and "reason" not in _bedrock_blocked:
        _bedrock_blocked["reason"] = f"{cause}: {detail[:200]}"
        logger.warning("Bedrock unavailable (%s) — falling back to the local "
                       "deterministic reasoner, which is labelled as such in the UI", cause)


def reset_provider_state() -> None:
    _bedrock_blocked.clear()
    _model_cache.clear()


def build_model(*, fast: bool = False, max_tokens: int | None = None,
                temperature: float | None = None) -> Any:
    """The reasoning model for this call.

    Adaptive retries and an explicit `max_tokens` matter here: leaving max_tokens
    unset makes Bedrock reserve the model's full output budget against the
    account quota, which is a common and confusing source of throttling.
    """
    settings = get_settings()

    if active_engine() == "local":
        return LocalReasoningModel(model_id=LOCAL_ENGINE_ID)

    model_id = settings.bedrock_fast_model_id if fast else settings.bedrock_model_id
    tokens = max_tokens or settings.bedrock_max_tokens
    temp = settings.bedrock_temperature if temperature is None else temperature

    cache_key = (model_id, tokens, temp)
    if cache_key in _model_cache:
        return _model_cache[cache_key]

    boto_config = BotoConfig(
        retries={"max_attempts": settings.bedrock_max_retries, "mode": "adaptive"},
        read_timeout=settings.bedrock_read_timeout,
        connect_timeout=settings.bedrock_connect_timeout,
        user_agent_extra="nova-attention-agent/1.0",
    )

    kwargs: dict[str, Any] = {
        "model_id": model_id,
        "region_name": settings.aws_region,
        "boto_client_config": boto_config,
        "max_tokens": tokens,
        "temperature": temp,
    }
    if settings.bedrock_guardrail_id:
        kwargs["guardrail_id"] = settings.bedrock_guardrail_id
        kwargs["guardrail_version"] = settings.bedrock_guardrail_version or "DRAFT"
        kwargs["guardrail_redact_input"] = True
        kwargs["guardrail_redact_output"] = True

    model = BedrockModel(**kwargs)
    _model_cache[cache_key] = model
    return model


def clear_model_cache() -> None:
    _model_cache.clear()


@dataclass
class AgentOutcome[TOut: BaseModel]:
    """What a NOVA agent run produced, plus how it produced it."""

    output: TOut | None
    text: str
    record: AgentRunRecord
    degraded: bool = False


def run_structured(
    *,
    name: str,
    system_prompt: str,
    prompt: str,
    output_model: type[T],
    tools: Sequence[Any] | None = None,
    fast: bool = False,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> AgentOutcome[T]:
    """Invoke a Strands agent and coerce its answer into `output_model`."""
    model = build_model(fast=fast, max_tokens=max_tokens, temperature=temperature)
    record = AgentRunRecord(agent=name, model_id=str(model.get_config().get("model_id", "")),
                            trace_id=current_trace_id())
    started = time.perf_counter()

    try:
        agent = Agent(
            model=model,
            tools=list(tools or []),
            system_prompt=system_prompt,
            name=name,
            callback_handler=None,  # NOVA renders its own trace; no stdout noise
        )
        result = agent(prompt, structured_output_model=output_model)
    except Exception as exc:
        cause = type(exc).__name__
        if _can_fall_back(model, cause):
            note_bedrock_blocked(cause, str(exc))
            return run_structured(name=name, system_prompt=system_prompt, prompt=prompt,
                                  output_model=output_model, tools=tools, fast=fast,
                                  max_tokens=max_tokens, temperature=temperature)
        record.duration_ms = int((time.perf_counter() - started) * 1000)
        record.error = f"{cause}: {exc}"
        emit_agent_metrics(record)
        raise AgentUnavailable(str(exc), agent=name, cause=cause) from exc

    record.duration_ms = int((time.perf_counter() - started) * 1000)
    _absorb_metrics(record, result)
    emit_agent_metrics(record)

    output = result.structured_output if isinstance(result.structured_output, output_model) else None
    return AgentOutcome(output=output, text=_result_text(result), record=record)


def run_conversational(
    *,
    name: str,
    system_prompt: str,
    prompt: str,
    tools: Sequence[Any],
    output_model: type[T] | None = None,
    max_tokens: int | None = None,
) -> AgentOutcome[Any]:
    """Invoke a tool-using agent that reasons over multiple steps."""
    model = build_model(max_tokens=max_tokens or 3000)
    record = AgentRunRecord(agent=name, model_id=str(model.get_config().get("model_id", "")),
                            trace_id=current_trace_id())
    started = time.perf_counter()

    try:
        agent = Agent(model=model, tools=list(tools), system_prompt=system_prompt,
                      name=name, callback_handler=None)
        result = agent(prompt, structured_output_model=output_model) if output_model \
            else agent(prompt)
    except Exception as exc:
        cause = type(exc).__name__
        if _can_fall_back(model, cause):
            note_bedrock_blocked(cause, str(exc))
            return run_conversational(name=name, system_prompt=system_prompt, prompt=prompt,
                                      tools=tools, output_model=output_model,
                                      max_tokens=max_tokens)
        record.duration_ms = int((time.perf_counter() - started) * 1000)
        record.error = f"{cause}: {exc}"
        emit_agent_metrics(record)
        raise AgentUnavailable(str(exc), agent=name, cause=cause) from exc

    record.duration_ms = int((time.perf_counter() - started) * 1000)
    _absorb_metrics(record, result)
    emit_agent_metrics(record)
    return AgentOutcome(output=result.structured_output, text=_result_text(result), record=record)


def _can_fall_back(model: Any, cause: str) -> bool:
    """Only Bedrock failures, only under `auto`, and only once per process."""
    return (get_settings().model_provider == "auto"
            and not isinstance(model, LocalReasoningModel)
            and cause in _QUOTA_ERRORS)


def _result_text(result: Any) -> str:
    try:
        content = result.message.get("content", []) if isinstance(result.message, dict) else []
        return "\n".join(block["text"] for block in content if isinstance(block, dict)
                         and "text" in block).strip()
    except Exception:  # pragma: no cover - defensive
        return ""


def _absorb_metrics(record: AgentRunRecord, result: Any) -> None:
    """Translate Strands' metrics into NOVA's explainability record."""
    record.stop_reason = getattr(result, "stop_reason", None)
    metrics = getattr(result, "metrics", None)
    if metrics is None:
        return
    try:
        summary = metrics.get_summary()
    except Exception:  # pragma: no cover - defensive
        return

    usage = summary.get("accumulated_usage", {}) or {}
    record.input_tokens = int(usage.get("inputTokens", 0) or 0)
    record.output_tokens = int(usage.get("outputTokens", 0) or 0)
    record.cycles = int(summary.get("total_cycles", 0) or 0)

    for tool_name, info in (summary.get("tool_usage") or {}).items():
        stats = info.get("execution_stats", {}) or {}
        tool_info = info.get("tool_info", {}) or {}
        record.tool_calls.append(ToolCallRecord(
            name=tool_name,
            input_summary=redact(tool_info.get("input_params", {}) or {}),
            success=bool(stats.get("error_count", 0) == 0),
            duration_ms=int(float(stats.get("total_time", 0) or 0) * 1000),
        ))


def bedrock_health() -> dict[str, Any]:
    """Cheap reachability probe used by /health and the degraded-state banner."""
    settings = get_settings()
    started = time.perf_counter()
    try:
        import boto3

        client = boto3.client(
            "bedrock-runtime", region_name=settings.aws_region,
            config=BotoConfig(retries={"max_attempts": 1, "mode": "standard"},
                              read_timeout=12, connect_timeout=6),
        )
        client.converse(
            modelId=settings.bedrock_fast_model_id,
            messages=[{"role": "user", "content": [{"text": "ping"}]}],
            inferenceConfig={"maxTokens": 5},
        )
        return {"ok": True, "model": settings.bedrock_fast_model_id,
                "region": settings.aws_region,
                "latency_ms": int((time.perf_counter() - started) * 1000)}
    except Exception as exc:
        return {"ok": False, "model": settings.bedrock_fast_model_id,
                "region": settings.aws_region, "error": type(exc).__name__,
                "detail": str(exc)[:300]}
