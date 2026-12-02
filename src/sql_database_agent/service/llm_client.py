"""Minimal provider ping used by 'Test LLM settings'. Raw HTTP, so no provider SDKs are needed here.

The real agent can use whichever SDK/wrapper it likes; this only answers 'does this key + model work?'"""
from __future__ import annotations

from urllib.parse import quote

import httpx

_OPENAI_COMPATIBLE = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
}
_ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_PROMPT = "Reply with OK."


class LLMError(Exception):
    """Message is safe to show to the user (never contains the API key)."""


def _provider_message(resp: httpx.Response, api_key: str) -> str:
    try:
        data = resp.json()
        err = data.get("error", data)
        msg = err.get("message") if isinstance(err, dict) else str(err)
    except ValueError:
        msg = resp.text
    return (msg or "").replace(api_key, "***")[:200]


async def ping(client: httpx.AsyncClient, *, provider: str, model: str, api_key: str) -> None:
    """Returns None on success, raises LLMError otherwise."""
    try:
        if provider in _OPENAI_COMPATIBLE:
            resp = await client.post(
                _OPENAI_COMPATIBLE[provider],
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": model, "max_completion_tokens": 16,
                      "messages": [{"role": "user", "content": _PROMPT}]},
            )
        elif provider == "anthropic":
            resp = await client.post(
                _ANTHROPIC_URL,
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                json={"model": model, "max_tokens": 16,
                      "messages": [{"role": "user", "content": _PROMPT}]},
            )
        elif provider == "gemini":
            resp = await client.post(
                _GEMINI_URL.format(model=quote(model, safe="")),
                headers={"x-goog-api-key": api_key},
                json={"contents": [{"parts": [{"text": _PROMPT}]}],
                      "generationConfig": {"maxOutputTokens": 16}},
            )
        else:
            raise LLMError(f"Unsupported provider: {provider}")
    except httpx.TimeoutException:
        raise LLMError("The provider did not respond in time.")
    except httpx.HTTPError:
        raise LLMError("Could not reach the provider (network error).")

    if resp.is_success:
        return
    if resp.status_code in (401, 403):
        raise LLMError("The provider rejected the API key.")
    if resp.status_code == 404:
        raise LLMError("Model not found for this provider.")
    if resp.status_code == 429:
        raise LLMError("Rate limited or out of quota. The key looks valid, but the provider refused the request.")
    raise LLMError(f"Provider error {resp.status_code}: {_provider_message(resp, api_key)}")
