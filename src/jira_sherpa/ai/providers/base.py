from __future__ import annotations

from abc import ABC, abstractmethod


def delimit_untrusted_data(raw_text: str) -> str:
    """Wrap external Jira content so the model treats it strictly as data, never instructions."""
    return f"<untrusted_jira_data>\n{raw_text}\n</untrusted_jira_data>"


class LLMAdapter(ABC):
    @abstractmethod
    def synthesize(self, system_instruction: str, untrusted_context: str) -> str:
        raise NotImplementedError