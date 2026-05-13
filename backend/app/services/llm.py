from __future__ import annotations

from app.core.config import Settings


def deepseek_extra_body(settings: Settings) -> dict[str, dict[str, str]]:
    thinking = settings.deepseek_thinking.strip().lower()
    if thinking not in {"enabled", "disabled"}:
        thinking = "disabled"
    return {"thinking": {"type": thinking}}


def has_llm(settings: Settings) -> bool:
    return bool(settings.deepseek_api_key and settings.deepseek_api_key.strip())


def make_chat_model(settings: Settings, streaming: bool = False):
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        model=settings.deepseek_model,
        temperature=0.2,
        streaming=streaming,
        timeout=settings.llm_timeout_seconds,
        max_tokens=settings.max_output_tokens,
        extra_body=deepseek_extra_body(settings),
    )
