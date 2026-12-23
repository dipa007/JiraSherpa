from __future__ import annotations

from jira_sherpa.ai.providers.base import LLMAdapter
from jira_sherpa.ai.providers.openai_compat import MockLLMAdapter, OpenAICompatibleAdapter

PROVIDER_PRESETS: dict[str, tuple[str, str]] = {
    "deepseek": ("https://api.deepseek.com/v1", "deepseek-flash"),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
}


def build_llm_adapter(
    provider: str,
    api_key: str | None,
    base_url: str | None = None,
    model: str | None = None,
    mock: bool = False,
) -> LLMAdapter:
    normalized = (provider or "mock").strip().lower()
    if mock or normalized == "mock":
        return MockLLMAdapter()

    if not api_key:
        raise ValueError(
            f"LLM_PROVIDER='{normalized}' requires LLM_API_KEY to be set in .env (or pass --mock)."
        )

    default_url, default_model = PROVIDER_PRESETS.get(normalized, ("", ""))
    resolved_url = base_url or default_url
    resolved_model = model or default_model

    if not resolved_url or not resolved_model:
        raise ValueError(
            f"Unknown LLM_PROVIDER '{normalized}'. Set both LLM_BASE_URL and LLM_MODEL in .env."
        )

    return OpenAICompatibleAdapter(
        base_url=resolved_url,
        api_key=api_key,
        model=resolved_model,
    )