from __future__ import annotations

import logging
from typing import Any

from app.pipeline_diagnostics import record_model_request


def prepare_chat_request(request: dict[str, Any]) -> dict[str, Any]:
    """Adapt Luna reasoning requests without changing other model requests."""
    prepared = dict(request)
    if not str(prepared.get("model", "")).startswith("gpt-6-luna"):
        return prepared
    # Luna's Chat Completions tool calling requires reasoning to be disabled.
    effort = "none" if prepared.get("tools") else prepared.get("reasoning_effort", "medium")
    prepared["reasoning_effort"] = effort
    if effort != "none":
        for key in ("temperature", "top_p", "top_logprobs", "logprobs"):
            prepared.pop(key, None)
    tokens = prepared.pop("max_tokens", None)
    if tokens is not None:
        prepared.setdefault("max_completion_tokens", tokens)
    if effort != "none" and "max_completion_tokens" in prepared:
        # Reasoning shares this budget with the visible/structured answer.
        prepared["max_completion_tokens"] = max(4096, prepared["max_completion_tokens"])
    return prepared


async def chat_completion(api_key: str, base_url: str, request: dict[str, Any]) -> Any:
    """Finish an LLM request and close its HTTP transport before its event loop exits."""
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    try:
        prepared = prepare_chat_request(request)
        record_model_request(prepared)
        logging.getLogger(__name__).info("LLM request model=%s reasoning_effort=%s",
                                        prepared.get("model"), prepared.get("reasoning_effort", "not set"))
        return await client.chat.completions.create(**prepared)
    finally:
        close = getattr(client, "close", None)
        if close is not None:
            await close()


async def socratic_chat_completion(api_key: str, base_url: str, request: dict[str, Any]) -> Any:
    """Keep Luna requests on OpenAI and preserve legacy model fallback behavior."""
    from openai import APIConnectionError, APIStatusError
    from app import settings

    if str(request.get("model", "")).startswith("gpt-6-luna"):
        return await chat_completion(api_key, base_url, request)

    try:
        return await chat_completion(api_key, base_url, request)
    except (APIConnectionError, APIStatusError) as error:
        status = getattr(error, "status_code", None)
        retryable = status in {401, 403, 408, 409, 429} or (status is not None and status >= 500)
        openai_request = base_url.rstrip("/") == settings.OPENAI_API_BASE_URL.rstrip("/")
        if not openai_request or not settings.GROQ_API_KEY or not (retryable or isinstance(error, APIConnectionError)):
            raise

        fallback = {**request, "model": settings.GROQ_MODEL}
        # Groq's reasoning models use completion tokens and do not accept OpenAI's
        # verbosity and service tier parameters.
        token_limit = fallback.pop("max_tokens", None)
        if token_limit is not None:
            fallback.setdefault("max_completion_tokens", token_limit)
        fallback.pop("verbosity", None)
        fallback.pop("service_tier", None)
        fallback["reasoning_effort"] = "low"
        return await chat_completion(settings.GROQ_API_KEY, settings.GROQ_API_BASE_URL, fallback)
