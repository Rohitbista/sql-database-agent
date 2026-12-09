"""Provider-agnostic chat model wrapper + error classification.

The user's provider / model / key come from `llm_settings_service.load_llm_config`.
Provider packages are imported lazily so only the one in use needs to load.
"""
from __future__ import annotations

import asyncio
from typing import Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

LLMErrorCode = Literal["llm_auth", "llm_model", "llm_rate_limit", "llm_unavailable", "llm_error"]

REQUEST_TIMEOUT_SECONDS = 60
MAX_OUTPUT_TOKENS = 2048


class LLMCallError(Exception):
    """`str(exc)` is safe to show to the user (never contains the API key). `code` is stored on the message."""

    def __init__(self, code: LLMErrorCode, message: str):
        super().__init__(message)
        self.code = code


def build_chat_model(provider: str, model: str, api_key: str) -> BaseChatModel:
    # temperature=0 only where accepted; recent OpenAI / Anthropic models reject or ignore it.
    common = {"timeout": REQUEST_TIMEOUT_SECONDS, "max_retries": 1}
    if provider == "openai":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model=model, api_key=api_key, **common)
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model=model, api_key=api_key, max_tokens=MAX_OUTPUT_TOKENS, **common)
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=model, google_api_key=api_key, temperature=0,
                                      max_output_tokens=MAX_OUTPUT_TOKENS, **common)
    if provider == "groq":
        from langchain_groq import ChatGroq
        return ChatGroq(model=model, api_key=api_key, temperature=0, max_tokens=MAX_OUTPUT_TOKENS, **common)
    raise LLMCallError("llm_error", f"Unsupported provider: {provider}")


def message_text(msg) -> str:
    """Chat models return either a str or a list of content blocks (Anthropic / Gemini)."""
    content = getattr(msg, "content", msg)
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for block in content or []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    return "".join(parts)


def classify_llm_error(exc: Exception, api_key: str, model: str = "") -> LLMCallError:
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if not isinstance(status, int):
        status = getattr(exc, "code", None)
    text = str(exc).lower()

    if status in (401, 403) or "api key not valid" in text or "invalid api key" in text or "incorrect api key" in text:
        return LLMCallError("llm_auth", "The AI provider rejected your API key. Update it in your LLM settings.")
    if status == 404 or ("model" in text and ("not found" in text or "does not exist" in text)):
        return LLMCallError("llm_model", f"The AI provider doesn't recognise the model '{model}'. Check your LLM settings.")
    if status == 429 or "rate limit" in text or "quota" in text or "resource_exhausted" in text:
        return LLMCallError("llm_rate_limit",
                            "The AI provider is rate-limiting this key or it is out of quota. Try again shortly.")
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or "timed out" in text or "timeout" in text:
        return LLMCallError("llm_unavailable", "The AI provider did not respond in time. Please try again.")
    if "connection" in text and ("error" in text or "refused" in text):
        return LLMCallError("llm_unavailable", "Could not reach the AI provider (network error).")
    detail = str(exc).replace(api_key, "***")[:200]
    return LLMCallError("llm_error", f"The AI provider returned an error: {detail}")


class LLMClient:
    """What the nodes see: `await llm.complete(system, user) -> str`."""

    def __init__(self, chat_model: BaseChatModel, *, api_key: str, model: str):
        self._chat = chat_model
        self._api_key = api_key
        self._model = model

    @classmethod
    def create(cls, *, provider: str, model: str, api_key: str) -> "LLMClient":
        return cls(build_chat_model(provider, model, api_key), api_key=api_key, model=model)

    async def complete(self, system: str, user: str) -> str:
        try:
            msg = await self._chat.ainvoke([SystemMessage(content=system), HumanMessage(content=user)])
        except Exception as exc:  # provider SDKs raise many different types
            raise classify_llm_error(exc, self._api_key, self._model) from None  # never chain the raw error
        text = message_text(msg)
        if not text.strip():
            raise LLMCallError("llm_error", "The AI provider returned an empty response.")
        return text
