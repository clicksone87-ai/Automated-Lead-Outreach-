"""Claude designer: each call is charged against the budget first and settled to the real usage;
over the cap no request is made. Fake client, no live calls."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select

from app.adapters.claude import ClaudeDesigner
from app.adapters.llm import LLMOutputError, LLMRequest
from app.agents.branding.logos import LogoSpec
from app.db.models import Cost
from app.db.session import session_scope
from app.orchestrator.budget import BudgetExceededError
from app.services.runtime_settings import ModelPrice

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]

SPEC = LogoSpec.mock({"text": "Big Tree"}).model_dump_json()


class _Stream:
    def __init__(self, message: Any) -> None:
        self._message = message

    async def __aenter__(self) -> _Stream:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def get_final_message(self) -> Any:
        return self._message


class _Client:
    def __init__(self, *answers: tuple[str, str]) -> None:
        self.answers = list(answers)
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw: Any) -> _Stream:
        self.requests.append(kw)
        text, stop = self.answers.pop(0)
        return _Stream(SimpleNamespace(
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
            stop_reason=stop,
            usage=SimpleNamespace(input_tokens=1_000, output_tokens=2_000),
        ))  # fmt: skip


def _designer(client: _Client, price: float = 4.0) -> ClaudeDesigner:
    prices = {"claude-opus-5-5": ModelPrice(input_per_mtok=price, output_per_mtok=price * 5)}
    return ClaudeDesigner("k", "claude-opus-5-5", prices=prices, client=client)


async def _spent() -> float:
    async with session_scope() as s:
        return float(
            (await s.execute(select(func.coalesce(func.sum(Cost.amount_usd), 0)))).scalar_one()
        )


async def test_a_logo_call_is_charged_at_its_real_usage() -> None:
    client = _Client((SPEC, "end_turn"))
    async with session_scope() as s:
        spec = await _designer(client).structured(
            s, LLMRequest(agent="branding", task="logo", kind="logo"), LogoSpec
        )
    assert spec.text_in_logo == "Big Tree"
    assert client.requests[0]["model"] == "claude-opus-5-5"
    assert client.requests[0]["output_config"] == {"effort": "medium"}
    assert client.requests[0]["fallbacks"] == "default"
    # 1,000 in at $4/M + 2,000 out at $20/M
    assert await _spent() == pytest.approx(0.044)


async def test_invalid_json_gets_one_repair_and_is_charged_twice() -> None:
    client = _Client(("not json", "end_turn"), (SPEC, "end_turn"))
    async with session_scope() as s:
        await _designer(client).structured(s, LLMRequest(agent="branding", task="logo"), LogoSpec)
    assert len(client.requests) == 2
    assert await _spent() == pytest.approx(0.088)


async def test_a_refusal_is_an_output_error() -> None:
    client = _Client(("", "refusal"))
    async with session_scope() as s:
        with pytest.raises(LLMOutputError):
            await _designer(client).write(s, LLMRequest(agent="website_builder", task="page"))


async def test_over_the_budget_no_request_is_made(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _Client(("<html></html>", "end_turn"))
    async with session_scope() as s:
        with pytest.raises(BudgetExceededError):
            # $1000/M output: the reserved worst case is far over any daily cap
            await _designer(client, price=200.0).write(
                s, LLMRequest(agent="website_builder", task="page")
            )
    assert client.requests == []
