"""MCP server exposing the dice roll expression evaluator."""

from __future__ import annotations

import argparse
import random
from typing import Annotated, Literal

from mcp import types
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from dice_roll_mcp import __version__
from dice_roll_mcp.dice import (
    MAX_TOTAL_ROLLS,
    DiceExpressionError,
    Number,
    RollBudget,
    roll_expression,
    validate_number,
)

MAX_REPEAT_COUNT = 100


class DiceTermOutput(BaseModel):
    """Detailed result for a single dice term inside an expression."""

    notation: str = Field(description="Original dice notation token, e.g. '4d6kh3'.")
    count: int = Field(description="Initial number of dice rolled.")
    sides: int = Field(description="Number of sides on each die.")
    rolls: list[int] = Field(description="All individual die results in roll order.")
    kept: list[int] = Field(description="Die results kept after keep/drop modifiers.")
    dropped: list[int] = Field(description="Die results dropped by keep/drop modifiers.")
    exploded: int = Field(description="Number of extra rolls triggered by '!'.")
    subtotal: int = Field(description="Sum of the kept die results.")


class SingleRollOutput(BaseModel):
    """Outcome of a single evaluation of the dice expression."""

    total: Number = Field(description="Final evaluated value of this roll.")
    breakdown: str = Field(description="Human-readable expansion of the evaluated expression.")
    rolls: list[DiceTermOutput] = Field(
        description="Per-term breakdown for each dice term in the expression."
    )


class RollDiceResponse(BaseModel):
    """Structured response returned by the roll_dice tool."""

    expression: str = Field(description="Normalized input expression.")
    count: int = Field(description="Number of times the expression was rolled.")
    total: Number = Field(
        description="Total value (equal to results[0].total when count is 1, or the sum of all rolls)."
    )
    results: list[SingleRollOutput] = Field(description="Individual roll outcomes.")
    seed: int | None = Field(
        default=None,
        description="Seed used for the pseudo-random number generator, if specified.",
    )


mcp = MCPServer(
    name="dice-roll-mcp",
    title="Dice Roll MCP",
    version=__version__,
    description="Evaluate dice roll expressions (e.g. 1d6+1, 4d6kh3, 1d6!) and return pseudo-random results.",
    instructions=(
        "Use the roll_dice tool whenever the user wants to roll dice or evaluate a "
        "dice expression such as 1d6+1, 2d20kh1, 4d6dl1, d%, or (2d6+3)*2."
    ),
)


@mcp.tool(
    title="Roll Dice",
    description=(
        "Evaluate a dice roll expression (such as '1d6+1', '2d20kh1+5', '4d6dl1', "
        "'1d6!', 'd%', or '(2d6+3)*2') and return pseudo-random results with a detailed breakdown."
    ),
    annotations=types.ToolAnnotations(
        title="Roll Dice",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def roll_dice(
    expression: Annotated[
        str,
        Field(
            description=(
                "Dice expression to evaluate. Supports NdM, dM, d%, keep/drop "
                "(kh/k, kl, dh, dl/d), exploding (!), +, -, *, /, //, and parentheses."
            )
        ),
    ],
    count: Annotated[
        int,
        Field(
            default=1,
            ge=1,
            le=MAX_REPEAT_COUNT,
            description=f"Number of times to roll the expression (1 to {MAX_REPEAT_COUNT}).",
        ),
    ] = 1,
    seed: Annotated[
        int | None,
        Field(
            default=None,
            description="Optional integer seed for reproducible pseudo-random results.",
        ),
    ] = None,
) -> RollDiceResponse:
    """Roll dice according to a dice expression."""
    if count < 1 or count > MAX_REPEAT_COUNT:
        raise ToolError(
            f"Roll count must be between 1 and {MAX_REPEAT_COUNT}, got {count}."
        )

    rng = random.Random(seed)
    budget = RollBudget(limit=MAX_TOTAL_ROLLS)
    results: list[SingleRollOutput] = []
    normalized_expr = expression.strip()

    try:
        for _ in range(count):
            outcome = roll_expression(expression, rng=rng, budget=budget)
            normalized_expr = outcome.expression
            results.append(
                SingleRollOutput(
                    total=outcome.total,
                    breakdown=outcome.breakdown,
                    rolls=[
                        DiceTermOutput(
                            notation=detail.notation,
                            count=detail.count,
                            sides=detail.sides,
                            rolls=detail.rolls,
                            kept=detail.kept,
                            dropped=detail.dropped,
                            exploded=detail.exploded,
                            subtotal=detail.subtotal,
                        )
                        for detail in outcome.rolls
                    ],
                )
            )

        grand_total: Number = (
            results[0].total if count == 1 else sum(r.total for r in results)
        )
        grand_total = validate_number(grand_total)
    except DiceExpressionError as exc:
        raise ToolError(str(exc)) from exc

    return RollDiceResponse(
        expression=normalized_expr,
        count=count,
        total=grand_total,
        results=results,
        seed=seed,
    )


def main(argv: list[str] | None = None) -> None:
    """CLI entrypoint for running the dice-roll-mcp server."""
    parser = argparse.ArgumentParser(
        prog="dice-roll-mcp",
        description="Run the dice-roll-mcp server.",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http", "sse"),
        default="stdio",
        help="MCP transport to use (default: stdio).",
    )
    args = parser.parse_args(argv)
    transport: Literal["stdio", "streamable-http", "sse"] = args.transport
    mcp.run(transport=transport)


if __name__ == "__main__":
    main()
