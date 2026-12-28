"""Warnings before a limit is reached, and checking an example response."""

import asyncio
import time
from collections.abc import AsyncIterator

import httpx
import pytest

from tests.conftest import SignUp
from tests.test_runs import SCHEMA, FakeOllama, config, ollama, run, says
from tyrantera.harness.runtime.output import check_value

__all__ = ["ollama"]


class Slow(httpx.AsyncByteStream):
    def __init__(self, content: bytes) -> None:
        self.content = content

    async def __aiter__(self) -> AsyncIterator[bytes]:
        await asyncio.sleep(0.2)
        yield self.content


def warned(result: dict) -> dict[str, str]:
    steps = [s for s in result["run"]["steps"] if s["type"] == "warning"]
    assert len({s["limit"] for s in steps}) == len(steps)
    return {s["limit"]: s["detail"] for s in steps}


@pytest.mark.parametrize(
    ("limits", "limit", "detail"),
    [
        ({"max_output_tokens": 6}, "output_tokens", "The answer took 5 of 6 output tokens."),
        ({"max_input_tokens": 100, "warn_at_percent": 1}, "input_tokens", "of 100 input tokens."),
        ({"max_wall_clock_seconds": 2, "warn_at_percent": 5}, "time", "of 2 seconds of run time"),
    ],
)
async def test_a_run_near_a_limit_says_so_and_goes_on(
    sign_up: SignUp, ollama: FakeOllama, limits: dict, limit: str, detail: str
):
    ollama.script = [httpx.Response(200, stream=Slow(says("Hello").content))]
    ada = await sign_up()
    events, result = await run(ada, config(limits=limits))
    assert result["output"] == "Hello"
    assert detail in warned(result)[limit]
    assert any(e["type"] == "warning" for e in events)
    harnesses = (await ada.http.get(f"{ada.ws}/harnesses")).json()["items"]
    usage = await ada.http.get(f"{ada.ws}/harnesses/{harnesses[0]['id']}/usage")
    assert usage.json()["near_limit"] == 1


async def test_a_run_with_room_to_spare_does_not_warn(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says("Hello")]
    # A limit of one is there to be used.
    _, result = await run(await sign_up(), config(limits={"max_steps": 1}))
    assert warned(result) == {}


async def test_an_example_is_checked_as_a_run_would(sign_up: SignUp):
    ada = await sign_up()
    url = "/v1/harness-config/output"
    cfg = config(output={"format": "json", "json_schema": SCHEMA})

    async def problems(text: str) -> list[str]:
        response = await ada.http.post(url, json={"config": cfg, "text": text})
        assert response.status_code == 200, response.text
        return response.json()["problems"]

    assert await problems('{"answer": "yes"}') == []
    assert await problems('{"answer": 1}') == ['$.answer: does not meet type "string".']
    assert await problems("yes") == ["The response is not valid JSON."]

    free = await ada.http.post(url, json={"config": config(), "text": "{}"})
    assert free.status_code == 422
    pattern = {"type": "object", "properties": {"a": {"type": "string", "pattern": "(a+)+$"}}}
    cfg = config(output={"format": "json", "json_schema": pattern})
    refused = await ada.http.post(url, json={"config": cfg, "text": '{"a": "b"}'})
    assert refused.json()["error"]["details"][0]["code"] == "pattern_not_checked"


def test_a_schema_that_multiplies_itself_is_given_up_on():
    twice = {f"d{n}": {"allOf": [{"$ref": f"#/$defs/d{n + 1}"}] * 2} for n in range(40)}
    schema = {"$ref": "#/$defs/d0", "$defs": {**twice, "d40": {"type": "object"}}}
    started = time.monotonic()
    assert check_value({}, schema)[0].startswith("The schema takes too long")
    assert time.monotonic() - started < 10
