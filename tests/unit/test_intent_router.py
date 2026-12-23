from jira_sherpa.ai.providers.base import LLMAdapter
from jira_sherpa.ai.providers.openai_compat import MockLLMAdapter
from jira_sherpa.ai.router import IntentRouter


class FakeRouterLLM(LLMAdapter):
    def __init__(self, response: str) -> None:
        self._response = response

    def synthesize(self, system_instruction: str, untrusted_context: str) -> str:
        return self._response


def test_router_parses_fenced_llm_json():
    fake = FakeRouterLLM(
        '```json\n{"workflow": "suggest-owner", "issue_key": "SHERPA-8", "since": null, "reason": "Owner request"}\n```'
    )
    decision = IntentRouter(fake).route("Who should take SHERPA-8?")
    assert decision.workflow == "suggest-owner"
    assert decision.issue_key == "SHERPA-8"


def test_router_blocks_destructive_requests_before_llm():
    fake = FakeRouterLLM('{"workflow": "inspect-sprint", "reason": "should not be reached"}')
    decision = IntentRouter(fake).route("Delete SHERPA-1 from Jira right now")
    assert decision.workflow == "unsupported"


def test_router_falls_back_cleanly_on_invalid_json():
    fake = FakeRouterLLM("not valid json at all")
    decision = IntentRouter(fake).route("Give me today's standup brief")
    assert decision.workflow == "standup-brief"


def test_mock_router_routes_standup_and_risk():
    router = IntentRouter(MockLLMAdapter())
    assert router.route("What is our sprint risk?").workflow == "surface-risk"
    assert router.route("Who should own SHERPA-4?").issue_key == "SHERPA-4"