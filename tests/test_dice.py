"""Unit tests for the dice expression parser and evaluator."""

from __future__ import annotations

import random

import pytest

from dice_roll_mcp.dice import (
    MAX_DICE_COUNT,
    MAX_DICE_SIDES,
    MAX_EXPRESSION_LENGTH,
    MAX_NESTING_DEPTH,
    MAX_NUMBER_MAGNITUDE,
    DiceExpressionError,
    RollBudget,
    roll_expression,
)


class _FixedRandom(random.Random):
    """Deterministic RNG that returns values from a fixed sequence."""

    def __init__(self, values: list[int]) -> None:
        super().__init__(0)
        self._iter = iter(values)

    def randint(self, a: int, b: int) -> int:
        val = next(self._iter)
        assert a <= val <= b
        return val


def test_basic_dice_and_addition() -> None:
    res = roll_expression("1d6+1", rng=_FixedRandom([4]))
    assert res.total == 5
    assert res.expression == "1d6+1"
    assert res.breakdown == "[4] + 1 = 5"
    assert len(res.rolls) == 1
    assert res.rolls[0].notation == "1d6"
    assert res.rolls[0].rolls == [4]
    assert res.rolls[0].kept == [4]
    assert res.rolls[0].dropped == []
    assert res.rolls[0].subtotal == 4


def test_implicit_count_uppercase_and_percentile() -> None:
    res = roll_expression("d20 + 2D6 + d%", rng=_FixedRandom([15, 3, 5, 87]))
    assert res.total == 15 + 8 + 87
    assert [r.sides for r in res.rolls] == [20, 6, 100]
    assert [r.count for r in res.rolls] == [1, 2, 1]


def test_arithmetic_precedence_parentheses_and_unary() -> None:
    assert roll_expression("1 + 2 * 3").total == 7
    assert roll_expression("(1 + 2) * 3").total == 9
    assert roll_expression("10 - 3 - 2").total == 5
    assert roll_expression("7 // 2").total == 3
    assert roll_expression("5 / 2").total == 2.5
    assert roll_expression("6 / 2").total == 3
    assert type(roll_expression("6 / 2").total) is int
    assert roll_expression("-1d6 + 10", rng=_FixedRandom([4])).total == 6
    assert roll_expression("+(2d6 - 1) * 2", rng=_FixedRandom([3, 4])).total == 12
    assert roll_expression("(1d6 + 2) * 3", rng=_FixedRandom([4])).breakdown == "([4] + 2) * 3 = 18"


def test_keep_and_drop_modifiers() -> None:
    res_kh = roll_expression("4d6kh3", rng=_FixedRandom([4, 1, 6, 3]))
    assert res_kh.total == 13
    assert res_kh.rolls[0].kept == [4, 6, 3]
    assert res_kh.rolls[0].dropped == [1]
    assert res_kh.breakdown == "[4, 6, 3; dropped: 1] = 13"

    res_k = roll_expression("4D6K3", rng=_FixedRandom([4, 1, 6, 3]))
    assert res_k.total == 13

    res_kl = roll_expression("2d20kl1", rng=_FixedRandom([17, 5]))
    assert res_kl.total == 5
    assert res_kl.rolls[0].kept == [5]
    assert res_kl.rolls[0].dropped == [17]

    res_kl_default = roll_expression("2d20kl", rng=_FixedRandom([17, 5]))
    assert res_kl_default.total == 5

    res_dl = roll_expression("4d6dl1", rng=_FixedRandom([2, 6, 5, 2]))
    assert res_dl.total == 13
    assert res_dl.rolls[0].kept == [6, 5, 2]
    assert res_dl.rolls[0].dropped == [2]

    res_d_default = roll_expression("4d6d", rng=_FixedRandom([2, 6, 5, 2]))
    assert res_d_default.total == 13

    res_dh = roll_expression("4d6dh1", rng=_FixedRandom([2, 6, 5, 6]))
    assert res_dh.total == 13
    assert res_dh.rolls[0].kept == [2, 5, 6]
    assert res_dh.rolls[0].dropped == [6]


def test_keep_drop_boundaries_and_ties() -> None:
    res_tie = roll_expression("4d6kh2", rng=_FixedRandom([4, 4, 4, 1]))
    assert res_tie.rolls[0].kept == [4, 4]
    assert res_tie.rolls[0].dropped == [4, 1]
    assert res_tie.total == 8

    # Keeping all rolled dice and dropping count - 1 dice are valid boundaries.
    assert roll_expression("2d6kh2", rng=_FixedRandom([3, 5])).total == 8
    assert roll_expression("2d6dl1", rng=_FixedRandom([3, 5])).total == 5

    # Exploding dice may roll more dice than the initial count, so kh > count is allowed.
    res_exp_keep = roll_expression("1d6!kh2", rng=_FixedRandom([6, 4]))
    assert res_exp_keep.rolls[0].rolls == [6, 4]
    assert res_exp_keep.rolls[0].kept == [6, 4]
    assert res_exp_keep.total == 10


def test_exploding_dice_and_combined_modifiers() -> None:
    res = roll_expression("1d6!", rng=_FixedRandom([6, 6, 2]))
    assert res.total == 14
    assert res.rolls[0].rolls == [6, 6, 2]
    assert res.rolls[0].exploded == 2

    res_combo = roll_expression("2d6!kh2", rng=_FixedRandom([6, 3, 4]))
    assert res_combo.rolls[0].rolls == [6, 3, 4]
    assert res_combo.rolls[0].exploded == 1
    assert res_combo.rolls[0].kept == [6, 4]
    assert res_combo.rolls[0].dropped == [3]
    assert res_combo.total == 10

    res_drop_exp = roll_expression("2d6!dl1", rng=_FixedRandom([6, 2, 4]))
    assert res_drop_exp.rolls[0].rolls == [6, 2, 4]
    assert res_drop_exp.rolls[0].exploded == 1
    assert res_drop_exp.rolls[0].kept == [6, 4]
    assert res_drop_exp.rolls[0].dropped == [2]
    assert res_drop_exp.total == 10

    res_drop_no_exp = roll_expression("2d6!dh1", rng=_FixedRandom([5, 3]))
    assert res_drop_no_exp.rolls[0].rolls == [5, 3]
    assert res_drop_no_exp.rolls[0].exploded == 0
    assert res_drop_no_exp.rolls[0].kept == [3]
    assert res_drop_no_exp.rolls[0].dropped == [5]
    assert res_drop_no_exp.total == 3


def test_seed_reproducibility() -> None:
    r1 = roll_expression("3d6 + 2d10 + 5", rng=random.Random(12345))
    r2 = roll_expression("3d6 + 2d10 + 5", rng=random.Random(12345))
    assert r1 == r2


def test_shared_roll_budget_enforced_across_evaluations() -> None:
    budget = RollBudget(limit=5)
    roll_expression("3d6", rng=_FixedRandom([1, 2, 3]), budget=budget)
    roll_expression("2d6", rng=_FixedRandom([4, 5]), budget=budget)
    assert budget.used == 5

    with pytest.raises(DiceExpressionError, match="safety limit of 5"):
        roll_expression("1d6", rng=_FixedRandom([6]), budget=budget)


def test_number_magnitude_boundary() -> None:
    exact = roll_expression(str(MAX_NUMBER_MAGNITUDE))
    assert exact.total == MAX_NUMBER_MAGNITUDE


@pytest.mark.parametrize(
    "expr",
    [
        "",
        "   ",
        "1d6 + foo",
        "__import__('os').system('echo hi')",
        "1d6foo",
        "2 d6",
        "0d6",
        "1d0",
        "1d1!",
        "1d6!!",
        "4d6kh3dl1",
        "1d6d6",
        "1d6!dl1",
        "1d6!dh1",
        "2d6!dl2",
        "2d6!dh3",
        "2d6dl2",
        "2d6dl5",
        "2d6dh2",
        "4d6kh0",
        "4d6kl0",
        "4d6dl0",
        "2d6kh5",
        "2d6kl3",
        "(1d6+1",
        "1d6+1)",
        "1d6+",
        "1d6 / 0",
        "1d6 // 0",
        "1..2",
        "9" * 400,
        "9" * 400 + "/1",
        "9" * 400 + ".5",
        "1000000000 * 1000000000",
        "1000000000000 / 0.00001",
        f"{MAX_NUMBER_MAGNITUDE} + 1",
        f"{MAX_DICE_COUNT + 1}d6",
        f"1d{MAX_DICE_SIDES + 1}",
        "1+" * (MAX_EXPRESSION_LENGTH // 2 + 1) + "1",
        "(" * (MAX_NESTING_DEPTH + 1) + "1d6" + ")" * (MAX_NESTING_DEPTH + 1),
    ],
)
def test_invalid_expressions_raise_error(expr: str) -> None:
    with pytest.raises(DiceExpressionError):
        roll_expression(expr)


def test_exploding_hits_total_roll_safety_limit() -> None:
    class _AlwaysMaxRandom(random.Random):
        def randint(self, a: int, b: int) -> int:
            return b

    with pytest.raises(DiceExpressionError, match="safety limit"):
        roll_expression("1d6!", rng=_AlwaysMaxRandom())
