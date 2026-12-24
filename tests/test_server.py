"""Integration tests for the dice-roll-mcp server."""

from __future__ import annotations

import json
import sys

import anyio
from mcp import Client, StdioServerParameters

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
