from typing import Any

import pytest

from app.core.config import Settings
from app.core.json import loads
from app.models.ocr import LiveStatus
from app.services.ocr_agent import (
    MAX_TOOL_CALLS,
    LiveLookupAgent,
    ModelTurn,
    ToolCall,
    build_instructions,
    build_lookup_agent,
    build_tools,
)


class FakeSource:
    def __init__(self, platform: str, live: set[str] = frozenset(), known: set[str] | None = None) -> None:
        self.platform = platform
        self.live = live
        self.known = known
        self.checked: list[str] = []
        self.searched: list[str] = []

    async def check(self, handle: str) -> LiveStatus:
        self.checked.append(handle)
        found = self.known is None or handle in self.known
        return LiveStatus(platform=self.platform, handle=handle, found=found, is_live=handle in self.live)

    async def search(self, query: str) -> list[LiveStatus]:
        self.searched.append(query)
        return [LiveStatus(platform=self.platform, handle="shroud", found=True, is_live=True)]


class ScriptedModel:
    def __init__(self, turns: list[ModelTurn]) -> None:
        self.turns = list(turns)
        self.requests: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> ModelTurn:
        self.requests.append(kwargs)
        if not self.turns:
            raise RuntimeError("model unavailable")
        return self.turns.pop(0)


def _call(call_id: str, name: str, **arguments: Any) -> ToolCall:
    return ToolCall(call_id=call_id, name=name, arguments=arguments)


@pytest.mark.anyio
async def test_tool_loop_records_check_results_not_model_claims() -> None:
    twitch = FakeSource("twitch", live={"shroud"}, known={"shroud"})
    kick = FakeSource("kick")
    model = ScriptedModel(
        [
            ModelTurn("r1", calls=[_call("c1", "check_live", platform="twitch", handle="shr0ud")]),
            ModelTurn(
                "r2",
                calls=[
                    _call("c2", "search_channels", platform="twitch", query="shroud"),
                    _call("c3", "check_live", platform="kick", handle="shroud"),
                ],
            ),
            ModelTurn("r3", calls=[_call("c4", "check_live", platform="twitch", handle="shroud")]),
            ModelTurn("r4", text="shroud is live on Twitch and also on YouTube with 1M viewers."),
        ]
    )
    agent = LiveLookupAgent(sources={"twitch": twitch, "kick": kick}, model=model, model_name="m", max_steps=6)

    outcome = await agent.run("SHR0UD", "opponent name", "example")

    assert outcome.status == "completed"
    assert outcome.model == "m"
    # Only tool results are stored; the YouTube claim in the summary has no check behind it.
    assert {(check.platform, check.handle, check.found, check.is_live) for check in outcome.checks} == {
        ("twitch", "shr0ud", False, False),
        ("kick", "shroud", True, False),
        ("twitch", "shroud", True, True),
    }
    assert twitch.searched == ["shroud"]

    first = model.requests[0]
    assert first["previous_response_id"] is None
    assert "<ocr_text>\nSHR0UD\n</ocr_text>" in first["items"][0]["content"]
    assert "opponent name" in first["items"][0]["content"]
    # Later turns chain on the previous response and carry only tool outputs.
    second = model.requests[1]
    assert second["previous_response_id"] == "r1"
    assert second["items"][0]["type"] == "function_call_output"
    assert second["items"][0]["call_id"] == "c1"
    assert loads(second["items"][0]["output"])["found"] is False
    assert [item["call_id"] for item in model.requests[2]["items"]] == ["c2", "c3"]


@pytest.mark.anyio
async def test_no_tool_calls_completes_with_no_checks() -> None:
    model = ScriptedModel([ModelTurn("r1", text="This is a scoreboard, no channels named.")])
    agent = LiveLookupAgent(sources={"twitch": FakeSource("twitch")}, model=model)

    outcome = await agent.run("12 - 7", "", "example")

    assert outcome.status == "completed"
    assert outcome.checks == []
    assert outcome.summary.startswith("This is a scoreboard")


@pytest.mark.anyio
async def test_step_cap_stops_the_loop() -> None:
    turns = [ModelTurn(f"r{i}", calls=[_call(f"c{i}", "check_live", platform="twitch", handle=f"user{i}")]) for i in range(10)]
    model = ScriptedModel(turns)
    twitch = FakeSource("twitch")
    agent = LiveLookupAgent(sources={"twitch": twitch}, model=model, max_steps=3)

    outcome = await agent.run("names", "", "example")

    assert len(model.requests) == 3
    assert len(twitch.checked) == 3
    assert outcome.status == "completed"
    assert outcome.summary == "Stopped after 3 steps."


@pytest.mark.anyio
async def test_tool_call_budget_caps_lookups_in_one_turn() -> None:
    calls = [_call(f"c{i}", "check_live", platform="twitch", handle=f"user{i}") for i in range(MAX_TOOL_CALLS + 5)]
    model = ScriptedModel([ModelTurn("r1", calls=calls), ModelTurn("r2", text="done")])
    twitch = FakeSource("twitch")
    agent = LiveLookupAgent(sources={"twitch": twitch}, model=model)

    outcome = await agent.run("names", "", "example")

    assert len(twitch.checked) == MAX_TOOL_CALLS
    assert len(outcome.checks) == MAX_TOOL_CALLS
    assert "budget" in loads(model.requests[1]["items"][-1]["output"])["error"]


@pytest.mark.anyio
async def test_unknown_platform_and_tool_return_errors_to_the_model() -> None:
    model = ScriptedModel(
        [
            ModelTurn(
                "r1",
                calls=[
                    _call("c1", "check_live", platform="facebook", handle="x"),
                    _call("c2", "delete_everything", platform="twitch"),
                ],
            ),
            ModelTurn("r2", text="nothing"),
        ]
    )
    twitch = FakeSource("twitch")
    agent = LiveLookupAgent(sources={"twitch": twitch}, model=model)

    outcome = await agent.run("text", "", "example")

    outputs = [loads(item["output"]) for item in model.requests[1]["items"]]
    assert "unknown platform" in outputs[0]["error"]
    assert "unknown tool" in outputs[1]["error"]
    assert outcome.checks == [] and twitch.checked == []


@pytest.mark.anyio
async def test_model_failure_keeps_checks_and_reports_sanitized_error() -> None:
    model = ScriptedModel([ModelTurn("r1", calls=[_call("c1", "check_live", platform="twitch", handle="shroud")])])
    agent = LiveLookupAgent(sources={"twitch": FakeSource("twitch", live={"shroud"})}, model=model)

    outcome = await agent.run("shroud", "", "example")

    assert outcome.status == "failed"
    assert outcome.error == "RuntimeError"
    assert [check.handle for check in outcome.checks] == ["shroud"]


@pytest.mark.anyio
async def test_skipped_without_model_or_platforms() -> None:
    no_model = await LiveLookupAgent(sources={"twitch": FakeSource("twitch")}, model=None).run("x", "", "c")
    assert no_model.status == "skipped"
    no_platforms = await LiveLookupAgent(sources={}, model=ScriptedModel([])).run("x", "", "c")
    assert no_platforms.status == "skipped"


def test_tools_and_instructions_are_limited_to_enabled_platforms() -> None:
    tools = build_tools(["twitch", "kick"])
    assert [tool["name"] for tool in tools] == ["check_live", "search_channels"]
    for tool in tools:
        assert tool["parameters"]["properties"]["platform"]["enum"] == ["twitch", "kick"]
        assert tool["parameters"]["additionalProperties"] is False
    assert "twitch, kick" in build_instructions(["twitch", "kick"])


@pytest.mark.anyio
async def test_build_lookup_agent_follows_settings() -> None:
    settings = Settings(_env_file=None, ocr_lookup_platforms="kick, youtube, myspace", openai_summary_model="summary-model")
    agent = build_lookup_agent(settings)
    assert list(agent._sources) == ["kick", "youtube"]
    assert agent._model is None  # no API key
    assert (await agent.run("x", "", "c")).status == "skipped"

    keyed = build_lookup_agent(
        Settings(_env_file=None, openai_api_key="k", openai_ocr_agent_model="agent-model", ocr_agent_max_steps=2)
    )
    assert keyed._model is not None
    assert keyed._model_name == "agent-model"
    assert keyed._max_steps == 2
    assert list(keyed._sources) == ["twitch", "kick", "youtube"]
