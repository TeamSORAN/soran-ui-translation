"""OpenAI API client and repo-local .env key resolution for evaluation."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from dotenv import dotenv_values

EVALUATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALUATION_DIR.parent
DEFAULT_DATASET = REPO_ROOT / "datasets" / "interactive-graph-eval-100" / "dataset.jsonl"


def _candidate_env_files(env_file: Path | None = None) -> list[Path]:
    if env_file is not None:
        return [Path(env_file)]
    return [
        EVALUATION_DIR / ".env",
        REPO_ROOT / ".env",
        REPO_ROOT / "graph_agent" / ".env",
    ]


def resolve_openai_api_key(env_file: Path | None = None) -> tuple[str, str]:
    """Resolve OPENAI_API_KEY from repo-local .env files, falling back to process env."""
    if env_file is not None:
        p = Path(env_file)
        if not p.is_file():
            raise RuntimeError(f"Specified --env-file does not exist: {p}")
        val = (dotenv_values(p, interpolate=False).get("OPENAI_API_KEY") or "").strip()
        if not val:
            raise RuntimeError(f"OPENAI_API_KEY is missing or empty in {p}")
        return val, str(p)

    for p in _candidate_env_files(None):
        if p.is_file():
            val = (dotenv_values(p, interpolate=False).get("OPENAI_API_KEY") or "").strip()
            if val:
                return val, str(p)

    env_val = os.environ.get("OPENAI_API_KEY", "").strip()
    if env_val:
        return env_val, "env:OPENAI_API_KEY"

    searched = ", ".join(str(p) for p in _candidate_env_files(None))
    raise RuntimeError(f"OPENAI_API_KEY not found in [{searched}] or process environment")


def read_setting_from_env(name: str, default: str, env_file: Path | None = None) -> str:
    """Read optional configuration value (e.g. OPENAI_MODEL) from repo .env files or os.environ."""
    for p in _candidate_env_files(env_file):
        if p.is_file():
            val = (dotenv_values(p, interpolate=False).get(name) or "").strip()
            if val:
                return val
    return os.environ.get(name, "").strip() or default


def _is_hard_error(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    msg = str(exc).lower()
    if status in (400, 401, 403, 404):
        return True
    if any(p in msg for p in ("invalid_api_key", "no credits remaining", "insufficient_quota", "model_not_found")):
        return True
    return False


def _is_retryable(exc: Exception) -> bool:
    if _is_hard_error(exc):
        return False
    status = getattr(exc, "status_code", None)
    if status in (429, 500, 502, 503, 504):
        return True
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return any(tok in name or tok in msg for tok in ("timeout", "timed out", "connection", "overloaded", "rate_limit", "rate limit", "temporarily unavailable"))


def call_openai(
    messages: list[dict[str, str]],
    model: str = "gpt-6.2-sol",
    api_mode: str = "responses",
    reasoning_effort: str | None = "low",
    env_file: Path | None = None,
    timeout: int = 120,
) -> dict:
    """Call OpenAI official API (Responses or Chat Completions) with retries."""
    from openai import OpenAI

    if api_mode not in ("responses", "chat"):
        raise ValueError(f"Unsupported api_mode: {api_mode!r} (expected 'responses' or 'chat')")

    api_key, key_source = resolve_openai_api_key(env_file)
    client = OpenAI(
        api_key=api_key,
        base_url="https://api.openai.com/v1",
        timeout=timeout,
        max_retries=0,
    )

    last_exc: Exception | None = None
    resp = None
    for attempt in range(4):
        try:
            if api_mode == "responses":
                kwargs: dict = {"model": model, "input": messages, "store": False}
                if reasoning_effort:
                    kwargs["reasoning"] = {"effort": reasoning_effort}
                resp = client.responses.create(**kwargs)
            else:
                kwargs = {"model": model, "messages": messages}
                if reasoning_effort:
                    kwargs["reasoning_effort"] = reasoning_effort
                resp = client.chat.completions.create(**kwargs)
            break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if not _is_retryable(exc) or attempt == 3:
                raise
            time.sleep(1.5 * (2**attempt))

    if resp is None:
        raise last_exc  # pragma: no cover

    returned_model = getattr(resp, "model", None) or ""
    if returned_model and not re.fullmatch(re.escape(model) + r"(?:-\d{4}-\d{2}-\d{2})?", returned_model):
        raise RuntimeError(f"Unexpected model returned: {returned_model!r} (expected {model!r})")

    if api_mode == "responses":
        status = getattr(resp, "status", "completed")
        if status != "completed":
            raise RuntimeError(f"Incomplete response status: {status!r}")
        text = (getattr(resp, "output_text", None) or "").strip()
        if not text:
            raise RuntimeError("Empty output_text from OpenAI Responses API")
        usage_obj = getattr(resp, "usage", None)
        usage = None
        if usage_obj is not None:
            in_details = getattr(usage_obj, "input_tokens_details", None)
            usage = {
                "input_tokens": getattr(usage_obj, "input_tokens", 0) or 0,
                "output_tokens": getattr(usage_obj, "output_tokens", 0) or 0,
                "total_tokens": getattr(usage_obj, "total_tokens", 0) or 0,
                "cached_tokens": (getattr(in_details, "cached_tokens", 0) or 0) if in_details else 0,
            }
    else:
        choices = getattr(resp, "choices", None) or []
        if not choices:
            raise RuntimeError("Empty choices from OpenAI Chat Completions API")
        choice = choices[0]
        finish_reason = getattr(choice, "finish_reason", None)
        if finish_reason not in (None, "stop"):
            raise RuntimeError(f"Incomplete response finish_reason={finish_reason!r}")
        msg_obj = getattr(choice, "message", None)
        text = (getattr(msg_obj, "content", None) or "").strip()
        if not text:
            raise RuntimeError("Empty message.content from OpenAI Chat Completions API")
        usage_obj = getattr(resp, "usage", None)
        usage = None
        if usage_obj is not None:
            usage = {
                "input_tokens": getattr(usage_obj, "prompt_tokens", 0) or 0,
                "output_tokens": getattr(usage_obj, "completion_tokens", 0) or 0,
                "total_tokens": getattr(usage_obj, "total_tokens", 0) or 0,
                "cached_tokens": 0,
            }

    return {
        "text": text,
        "model": returned_model or model,
        "response_id": getattr(resp, "id", None),
        "usage": usage,
        "api_key_source": key_source,
    }
