from __future__ import annotations

import logging
from typing import Any

from app.monitoring.pipeline_diagnostics import record_model_error, record_model_request, record_model_response


# [G4] chat_completion() calls this helper with the caller's existing request.
# It copies/adapts local SDK parameters and returns that dictionary to the
# transport below. It does not build the student text/system prompt, choose
# the request's model, or contact a model provider.
def prepare_chat_request(request: dict[str, Any]) -> dict[str, Any]:
    """Adapt Luna reasoning requests without changing other model requests."""
    # Keep the caller's request dictionary intact while adapting this copy.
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

# [G4] socratic_chat_completion() calls this transport; its callers include
# classifier.py for LLM-based request grouping and rag.py for generation.
# The completed SDK response returns to the wrapper, then to its caller.
async def chat_completion(api_key: str, base_url: str, request: dict[str, Any]) -> Any:
    """Finish an LLM request and close its HTTP transport before its event loop exits."""
    from openai import AsyncOpenAI

    # Construct the SDK client; the model request is sent at the await below.
    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    try:
        # [G4] Local adaptation returns here before the remote request begins.
        prepared = prepare_chat_request(request)
        call_id = record_model_request(prepared)
        logging.getLogger(__name__).info("LLM request model=%s reasoning_effort=%s",
                                        prepared.get("model"), prepared.get("reasoning_effort", "not set"))
        try:
            # [G4] This SDK await sends the prepared request to the configured
            # provider and waits for the remote model's completion response.
            response = await client.chat.completions.create(**prepared)
        except BaseException as error:
            record_model_error(call_id, error)
            raise
        record_model_response(call_id, response)
        # Return the SDK response through socratic_chat_completion(). In the
        # grouping path, classifier._classify_with_llm() then reads/validates
        # its completion content; this transport does not interpret the group.
        return response
    finally:
        close = getattr(client, "close", None)
        if close is not None:
            await close()

# [G4] classifier.py imports this function as its local `chat_completion`
# alias. _classify_with_llm() calls that alias and awaits this wrapper, which
# delegates to the transport above and returns its response to the classifier.
# This same wrapper is reused for classification, evaluation, and Guide
# generation. Each stage must explicitly invoke it to request a completion;
# defining/importing the wrapper does not make those separate model calls.
async def socratic_chat_completion(api_key: str, base_url: str, request: dict[str, Any]) -> Any:
    """Keep Luna requests on OpenAI and preserve legacy model fallback behavior."""
    from openai import APIConnectionError, APIStatusError
    from app import settings

    # Luna goes directly to the transport; other models can use the fallback
    # path below if an eligible OpenAI request fails.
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

        # An eligible failure can explicitly trigger another provider call
        # with adapted fallback parameters, rather than a new tutoring stage.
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
