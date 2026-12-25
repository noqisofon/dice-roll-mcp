"""Integration tests for the dice-roll-mcp server."""

from __future__ import annotations

import json
import sys

import anyio
from mcp import Client, StdioServerParameters

from dice_roll_mcp.dice import MAX_NUMBER_MAGNITUDE, MAX_TOTAL_ROLLS
from dice_roll_mcp.server import mcp


def test_mcp_list_tools_and_roll_dice_in_memory() -> None:
    async def _run() -> None:
        async with Client(mcp) as client:
            tools_result = await client.list_tools()
            tool_names = [t.name for t in tools_result.tools]
            assert "roll_dice" in tool_names

            roll_tool = next(t for t in tools_result.tools if t.name == "roll_dice")
            assert roll_tool.annotations is not None
            assert roll_tool.annotations.read_only_hint is True
            assert roll_tool.annotations.idempotent_hint is False

            res1 = await client.call_tool(
                "roll_dice", {"expression": "1d6+1", "seed": 42}
            )
            res2 = await client.call_tool(
                "roll_dice", {"expression": "1d6+1", "seed": 42}
            )

            assert not res1.is_error
            assert res1.structured_content is not None
            assert res1.structured_content == res2.structured_content
            assert res1.structured_content["expression"] == "1d6+1"
            assert res1.structured_content["count"] == 1
            assert res1.structured_content["seed"] == 42
            assert 2 <= res1.structured_content["total"] <= 7
            assert len(res1.structured_content["results"]) == 1

            # Text content should also be valid JSON matching the structured content.
            text_payload = json.loads(res1.content[0].text)
            assert text_payload["total"] == res1.structured_content["total"]

    anyio.run(_run)


def test_mcp_multiple_rolls_and_error_handling() -> None:
    async def _run() -> None:
        async with Client(mcp) as client:
            multi = await client.call_tool(
                "roll_dice", {"expression": "4d6kh3", "count": 6, "seed": 7}
            )
            assert not multi.is_error
            assert multi.structured_content is not None
            assert multi.structured_content["count"] == 6
            assert len(multi.structured_content["results"]) == 6
            assert multi.structured_content["total"] == sum(
                r["total"] for r in multi.structured_content["results"]
            )
            for item in multi.structured_content["results"]:
                assert 3 <= item["total"] <= 18
                assert len(item["rolls"][0]["rolls"]) == 4
                assert len(item["rolls"][0]["kept"]) == 3
                assert len(item["rolls"][0]["dropped"]) == 1

            err = await client.call_tool("roll_dice", {"expression": "1d0"})
            assert err.is_error
            assert "at least 1" in err.content[0].text

    anyio.run(_run)


def test_mcp_large_count_and_shared_roll_budget() -> None:
    async def _run() -> None:
        async with Client(mcp) as client:
            # 10 dice * 100 repetitions == 1000 rolls == MAX_TOTAL_ROLLS (allowed).
            at_limit = await client.call_tool(
                "roll_dice", {"expression": "10d6", "count": 100, "seed": 1}
            )
            assert not at_limit.is_error
            assert at_limit.structured_content is not None
            assert at_limit.structured_content["count"] == 100
            assert len(at_limit.structured_content["results"]) == 100

            # 11 dice * 100 repetitions == 1100 rolls > MAX_TOTAL_ROLLS (rejected).
            over_limit = await client.call_tool(
                "roll_dice", {"expression": "11d6", "count": 100, "seed": 1}
            )
            assert over_limit.is_error
            assert f"safety limit of {MAX_TOTAL_ROLLS}" in over_limit.content[0].text

            # 200 dice * 10 repetitions == 2000 rolls > MAX_TOTAL_ROLLS (rejected).
            over_limit_2 = await client.call_tool(
                "roll_dice", {"expression": "200d6", "count": 10}
            )
            assert over_limit_2.is_error
            assert f"safety limit of {MAX_TOTAL_ROLLS}" in over_limit_2.content[0].text

    anyio.run(_run)


def test_mcp_huge_numbers_return_clear_tool_errors() -> None:
    async def _run() -> None:
        async with Client(mcp) as client:
            for expr in (
                "9" * 400 + "/1",
                "9" * 400 + ".5",
                "1000000000 * 1000000000",
                "1000000000000 / 0.00001",
            ):
                err = await client.call_tool("roll_dice", {"expression": expr})
                assert err.is_error
                msg = err.content[0].text
                assert msg != "Error executing tool roll_dice"
                assert "exceeds" in msg or "finite" in msg

            # Repeated grand total exceeding MAX_NUMBER_MAGNITUDE is also caught cleanly.
            grand_total_err = await client.call_tool(
                "roll_dice", {"expression": str(MAX_NUMBER_MAGNITUDE), "count": 2}
            )
            assert grand_total_err.is_error
            assert "safety limit" in grand_total_err.content[0].text

    anyio.run(_run)


def test_mcp_stdio_end_to_end() -> None:
    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "dice_roll_mcp"],
        )
        async with Client(params) as client:
            tools_result = await client.list_tools()
            assert any(t.name == "roll_dice" for t in tools_result.tools)

            result = await client.call_tool(
                "roll_dice", {"expression": "2d6+3", "seed": 99}
            )
            assert not result.is_error
            assert result.structured_content is not None
            assert 5 <= result.structured_content["total"] <= 15

    anyio.run(_run)
