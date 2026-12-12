"""Lightweight httpx REST client for Gemini and Groq LLM APIs."""

import json
import logging
import os
from pathlib import Path
import random
import re
import time

from dotenv import load_dotenv
import httpx

from resilience import CircuitBreaker, CircuitOpenError, UpstreamServiceError

# Load root .env when running locally; inside Docker, env vars are passed directly.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

logger = logging.getLogger("ai-service.llm")

REQUEST_TIMEOUT_SECONDS = 20.0
MAX_RETRIES = 2  # 1 initial call + 2 retries = 3 attempts total on 429/5xx

# Shared circuit breaker protecting external LLM API calls.
llm_circuit = CircuitBreaker(name="llm-api")


class LLMUnavailableError(Exception):
    """Raised when the LLM API is unconfigured, timed out, failing, or circuit-open."""


class LLMInvalidJsonError(Exception):
    """Raised when the LLM returns a response that is not valid JSON."""


class _RateLimitRetryError(UpstreamServiceError):
    """Internal retryable error carrying optional Retry-After delay from HTTP 429."""

    def __init__(self, retry_after: float | None = None):
        self.retry_after = retry_after
        super().__init__(429, "LLM API rate limited (429)")


def get_llm_config() -> tuple[str, str, str]:
    """Return (provider, model, api_key) from environment variables."""
    provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower() or "gemini"
    default_model = (
        "gemini-2.5-flash" if provider == "gemini" else "llama-3.3-70b-versatile"
    )
    model = os.getenv("LLM_MODEL", default_model).strip() or default_model
    api_key = os.getenv("LLM_API_KEY", "").strip()
    return provider, model, api_key


def _parse_retry_after(header_value: str | None) -> float | None:
    """Parse numeric Retry-After seconds safely (capped at 5s)."""
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
        return max(0.1, min(seconds, 5.0))
    except ValueError:
        return None


def _extract_json_dict(raw_text: str) -> dict:
    """Parse JSON text (stripping optional markdown fences) into a dict."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMInvalidJsonError("LLM returned malformed JSON") from exc

    if not isinstance(parsed, dict):
        raise LLMInvalidJsonError("LLM JSON response must be an object")
    return parsed


def _call_gemini(model: str, api_key: str, system_prompt: str, user_prompt: str) -> str:
    """Call Google Generative Language REST API asking for JSON output."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    # Pass API key in header rather than URL query params so it never leaks in logs.
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    body = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    response = httpx.post(
        url,
        headers=headers,
        json=body,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code == 429:
        raise _RateLimitRetryError(_parse_retry_after(response.headers.get("Retry-After")))
    if response.status_code >= 500:
        raise UpstreamServiceError(response.status_code, "Gemini API 5xx")
    if response.status_code >= 400:
        raise LLMUnavailableError(f"Gemini API returned HTTP {response.status_code}")

    data = response.json()
    try:
        return data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMInvalidJsonError("Unexpected Gemini response structure") from exc


def _call_groq(model: str, api_key: str, system_prompt: str, user_prompt: str) -> str:
    """Call Groq OpenAI-compatible chat completions REST API in JSON mode."""
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    body = {
        "model": model,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    response = httpx.post(
        url,
        headers=headers,
        json=body,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code == 429:
        raise _RateLimitRetryError(_parse_retry_after(response.headers.get("Retry-After")))
    if response.status_code >= 500:
        raise UpstreamServiceError(response.status_code, "Groq API 5xx")
    if response.status_code >= 400:
        raise LLMUnavailableError(f"Groq API returned HTTP {response.status_code}")

    data = response.json()
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMInvalidJsonError("Unexpected Groq response structure") from exc


def generate_json(system_prompt: str, user_prompt: str) -> dict:
    """Call the configured LLM provider with retries and circuit breaker.

    Never logs API keys or full prompts.
    """
    provider, model, api_key = get_llm_config()
    if not api_key:
        raise LLMUnavailableError("LLM_API_KEY is not configured")

    def _call_once() -> str:
        if provider == "gemini":
            return _call_gemini(model, api_key, system_prompt, user_prompt)
        if provider == "groq":
            return _call_groq(model, api_key, system_prompt, user_prompt)
        raise LLMUnavailableError(f"Unsupported LLM_PROVIDER: {provider}")

    def _call_with_retries() -> dict:
        for attempt in range(MAX_RETRIES + 1):
            try:
                raw_text = _call_once()
                return _extract_json_dict(raw_text)
            except (_RateLimitRetryError, UpstreamServiceError, httpx.RequestError) as exc:
                if attempt >= MAX_RETRIES:
                    raise
                retry_after = getattr(exc, "retry_after", None)
                exp_delay = min(0.5 * (2 ** attempt), 4.0)
                jitter_delay = min(exp_delay * (0.5 + random.random() * 0.5), 4.0)
                delay = retry_after if retry_after is not None else jitter_delay
                logger.warning(
                    "LLM retry %d/%d in %.2fs (provider=%s, model=%s, error=%s)",
                    attempt + 1,
                    MAX_RETRIES,
                    delay,
                    provider,
                    model,
                    type(exc).__name__,
                )
                time.sleep(delay)
        raise LLMUnavailableError("LLM retries exhausted")

    try:
        return llm_circuit.call(_call_with_retries)
    except CircuitOpenError as exc:
        raise LLMUnavailableError(str(exc)) from exc
    except (UpstreamServiceError, httpx.RequestError) as exc:
        logger.warning(
            "LLM request failed (provider=%s, model=%s, error=%s)",
            provider,
            model,
            type(exc).__name__,
        )
        raise LLMUnavailableError(f"LLM API unavailable ({type(exc).__name__})") from exc
