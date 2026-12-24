"""Dice roll expression parser and MCP server."""

from dice_roll_mcp.dice import DiceExpressionError, DiceTermDetail, RollResult, roll_expression

__version__ = "0.1.0"

__all__ = [
    "DiceExpressionError",
    "DiceTermDetail",
    "RollResult",
    "__version__",
    "roll_expression",
]
