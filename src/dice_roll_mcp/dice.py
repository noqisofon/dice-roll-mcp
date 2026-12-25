"""Safe parser and evaluator for dice roll expressions.

Supported syntax:
- Dice terms: ``1d6``, ``d20`` (implicit count 1), ``2D10``, ``d%`` (100-sided)
- Modifiers on dice terms:
  - Keep highest: ``4d6kh3``, ``4d6k3`` (omit count for 1, e.g. ``2d20kh``)
  - Keep lowest: ``2d20kl1``, ``2d20kl``
  - Drop lowest: ``4d6dl1``, ``4d6d1``, ``4d6dl``
  - Drop highest: ``4d6dh1``, ``4d6dh``
  - Exploding dice: ``1d6!`` (re-roll whenever the maximum face is rolled)
- Arithmetic: ``+``, ``-``, ``*``, ``/``, ``//``, unary ``+``/``-``, parentheses ``(...)``
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import random
import re
from typing import Literal

MAX_EXPRESSION_LENGTH = 500
MAX_DICE_COUNT = 200
MAX_DICE_SIDES = 1_000_000
MAX_TOTAL_ROLLS = 1000
MAX_NESTING_DEPTH = 32
MAX_NUMBER_DIGITS = 15
MAX_NUMBER_LITERAL_LENGTH = 32
MAX_NUMBER_MAGNITUDE = 10**15

KeepDropMode = Literal["kh", "kl", "dh", "dl"]
Number = int | float


class DiceExpressionError(ValueError):
    """Raised when a dice expression is invalid or exceeds safety limits."""


@dataclass
class RollBudget:
    """Shared die-roll counter enforced across one or more evaluations."""

    limit: int = MAX_TOTAL_ROLLS
    used: int = 0

    def consume(self) -> None:
        self.used += 1
        if self.used > self.limit:
            raise DiceExpressionError(
                f"Total dice rolls exceeded safety limit of {self.limit}."
            )


@dataclass(frozen=True)
class DiceTermDetail:
    """Detailed outcome of evaluating a single dice term."""

    notation: str
    count: int
    sides: int
    rolls: list[int]
    kept: list[int]
    dropped: list[int]
    exploded: int
    subtotal: int


@dataclass(frozen=True)
class RollResult:
    """Result of evaluating a complete dice expression once."""

    expression: str
    total: Number
    breakdown: str
    rolls: list[DiceTermDetail] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Token:
    kind: Literal["DICE", "NUMBER", "OP", "LPAREN", "RPAREN", "EOF"]
    value: str
    pos: int


_TOKEN_REGEX = re.compile(
    r"""
    (?P<WS>\s+)
    | (?P<DICE>(?:\d+)?[dD](?:\d+|%)(?:!|(?:[kK][hHlL]|[dD][hHlL]|[kKdD])\d*)*)
    | (?P<NUMBER>\d+(?:\.\d+)?)
    | (?P<OP>//|[+\-*/])
    | (?P<LPAREN>\()
    | (?P<RPAREN>\))
    | (?P<IDENT>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<UNKNOWN>.)
    """,
    re.VERBOSE,
)

_DICE_HEAD_REGEX = re.compile(r"^(?P<count>\d+)?[dD](?P<sides>\d+|%)(?P<mods>.*)$")
_MODIFIER_REGEX = re.compile(
    r"(?P<explode>!)|(?P<kd>kh|kl|dh|dl|k|d)(?P<num>\d*)", re.IGNORECASE
)


def _tokenize(expression: str) -> list[_Token]:
    if not expression or not expression.strip():
        raise DiceExpressionError("Expression must not be empty.")
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise DiceExpressionError(
            f"Expression is too long ({len(expression)} chars; max {MAX_EXPRESSION_LENGTH})."
        )

    tokens: list[_Token] = []
    for match in _TOKEN_REGEX.finditer(expression):
        kind = match.lastgroup
        text = match.group()
        pos = match.start()

        if kind == "WS":
            continue
        if kind == "DICE":
            # Ensure a dice token is not immediately glued to an unknown identifier/dot.
            end = match.end()
            if end < len(expression) and (
                expression[end].isalnum() or expression[end] in {"_", ".", "%"}
            ):
                raise DiceExpressionError(
                    f"Invalid dice notation near '{expression[pos:end + 1]}' at position {pos}."
                )
            tokens.append(_Token("DICE", text, pos))
        elif kind == "NUMBER":
            end = match.end()
            if end < len(expression) and expression[end] == ".":
                raise DiceExpressionError(f"Invalid number format at position {pos}.")
            tokens.append(_Token("NUMBER", text, pos))
        elif kind in ("OP", "LPAREN", "RPAREN"):
            tokens.append(_Token(kind, text, pos))  # type: ignore[arg-type]
        else:
            raise DiceExpressionError(
                f"Unexpected token '{text}' at position {pos}."
            )

    tokens.append(_Token("EOF", "", len(expression)))
    return tokens


# ---------------------------------------------------------------------------
# AST & Recursive Descent Parser
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _NumberNode:
    value: Number
    raw: str


@dataclass(frozen=True)
class _DiceNode:
    notation: str
    count: int
    sides: int
    keep_drop_mode: KeepDropMode | None = None
    keep_drop_count: int | None = None
    exploding: bool = False


@dataclass(frozen=True)
class _UnaryOpNode:
    op: Literal["+", "-"]
    operand: _ExprNode


@dataclass(frozen=True)
class _BinaryOpNode:
    op: Literal["+", "-", "*", "/", "//"]
    left: _ExprNode
    right: _ExprNode


@dataclass(frozen=True)
class _GroupNode:
    inner: _ExprNode


_ExprNode = _NumberNode | _DiceNode | _UnaryOpNode | _BinaryOpNode | _GroupNode


def _parse_bounded_int(raw: str, *, label: str, max_value: int, context: str) -> int:
    stripped = raw.lstrip("0") or "0"
    if len(stripped) > len(str(max_value)) + 1:
        raise DiceExpressionError(
            f"{label} exceeds maximum of {max_value} in '{context}'."
        )
    value = int(raw)
    if value > max_value:
        raise DiceExpressionError(
            f"{label} {value} exceeds maximum of {max_value} in '{context}'."
        )
    return value


def validate_number(value: Number) -> Number:
    """Validate that a numeric value is finite and within magnitude limits."""
    if isinstance(value, float) and not math.isfinite(value):
        raise DiceExpressionError("Numeric result is not finite.")
    if abs(value) > MAX_NUMBER_MAGNITUDE:
        raise DiceExpressionError(
            f"Numeric value exceeds safety limit of {MAX_NUMBER_MAGNITUDE}."
        )
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _parse_number_token(token: _Token) -> _NumberNode:
    raw = token.value
    if len(raw) > MAX_NUMBER_LITERAL_LENGTH:
        raise DiceExpressionError(
            f"Number literal at position {token.pos} exceeds maximum length of "
            f"{MAX_NUMBER_LITERAL_LENGTH} characters."
        )
    int_part = raw.split(".", 1)[0].lstrip("0") or "0"
    if len(int_part) > MAX_NUMBER_DIGITS + 1:
        raise DiceExpressionError(
            f"Number literal at position {token.pos} exceeds maximum of "
            f"{MAX_NUMBER_DIGITS} integer digits."
        )
    val: Number = float(raw) if "." in raw else int(raw)
    val = validate_number(val)
    return _NumberNode(val, raw)


def _parse_dice_token(token: _Token) -> _DiceNode:
    head = _DICE_HEAD_REGEX.match(token.value)
    if head is None:
        raise DiceExpressionError(
            f"Invalid dice notation '{token.value}' at position {token.pos}."
        )

    count_str = head.group("count")
    sides_str = head.group("sides")
    mods_str = head.group("mods")

    count = (
        _parse_bounded_int(
            count_str, label="Dice count", max_value=MAX_DICE_COUNT, context=token.value
        )
        if count_str is not None
        else 1
    )
    sides = (
        100
        if sides_str == "%"
        else _parse_bounded_int(
            sides_str, label="Dice sides", max_value=MAX_DICE_SIDES, context=token.value
        )
    )

    if count < 1:
        raise DiceExpressionError(
            f"Dice count must be at least 1 in '{token.value}'."
        )
    if sides < 1:
        raise DiceExpressionError(
            f"Dice sides must be at least 1 in '{token.value}'."
        )

    keep_drop_mode: KeepDropMode | None = None
    keep_drop_count: int | None = None
    exploding = False

    idx = 0
    while idx < len(mods_str):
        mod_match = _MODIFIER_REGEX.match(mods_str, idx)
        if mod_match is None:
            raise DiceExpressionError(
                f"Invalid dice modifier '{mods_str[idx:]}' in '{token.value}'."
            )
        idx = mod_match.end()
        if mod_match.group("explode"):
            if exploding:
                raise DiceExpressionError(
                    f"Duplicate exploding modifier '!' in '{token.value}'."
                )
            exploding = True
        else:
            raw_kd = mod_match.group("kd").lower()
            normalized_mode: KeepDropMode
            if raw_kd == "k":
                normalized_mode = "kh"
            elif raw_kd == "d":
                normalized_mode = "dl"
            else:
                normalized_mode = raw_kd  # type: ignore[assignment]

            if keep_drop_mode is not None:
                raise DiceExpressionError(
                    f"Multiple keep/drop modifiers are not supported in '{token.value}'."
                )
            num_str = mod_match.group("num")
            keep_drop_mode = normalized_mode
            keep_drop_count = (
                _parse_bounded_int(
                    num_str,
                    label="Keep/drop count",
                    max_value=MAX_TOTAL_ROLLS,
                    context=token.value,
                )
                if num_str
                else 1
            )

    if exploding and sides < 2:
        raise DiceExpressionError(
            f"Exploding dice requires at least 2 sides in '{token.value}'."
        )

    if keep_drop_mode is not None and keep_drop_count is not None:
        if keep_drop_count < 1:
            raise DiceExpressionError(
                f"Keep/drop count must be at least 1 in '{token.value}'."
            )
        if not exploding:
            if keep_drop_mode in ("dh", "dl") and keep_drop_count >= count:
                raise DiceExpressionError(
                    f"Cannot drop {keep_drop_count} dice from {count} rolled in '{token.value}'."
                )
            if keep_drop_mode in ("kh", "kl") and keep_drop_count > count:
                raise DiceExpressionError(
                    f"Cannot keep {keep_drop_count} dice from {count} rolled in '{token.value}'."
                )

    return _DiceNode(
        notation=token.value,
        count=count,
        sides=sides,
        keep_drop_mode=keep_drop_mode,
        keep_drop_count=keep_drop_count,
        exploding=exploding,
    )


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self._tokens = tokens
        self._pos = 0
        self._depth = 0

    def _current(self) -> _Token:
        return self._tokens[self._pos]

    def _consume(self) -> _Token:
        tok = self._tokens[self._pos]
        self._pos += 1
        return tok

    def parse(self) -> _ExprNode:
        node = self._parse_add()
        if self._current().kind != "EOF":
            tok = self._current()
            raise DiceExpressionError(
                f"Unexpected token '{tok.value}' at position {tok.pos}."
            )
        return node

    def _parse_add(self) -> _ExprNode:
        left = self._parse_mul()
        while self._current().kind == "OP" and self._current().value in ("+", "-"):
            op = self._consume().value
            right = self._parse_mul()
            left = _BinaryOpNode(op, left, right)  # type: ignore[arg-type]
        return left

    def _parse_mul(self) -> _ExprNode:
        left = self._parse_unary()
        while self._current().kind == "OP" and self._current().value in ("*", "/", "//"):
            op = self._consume().value
            right = self._parse_unary()
            left = _BinaryOpNode(op, left, right)  # type: ignore[arg-type]
        return left

    def _parse_unary(self) -> _ExprNode:
        if self._current().kind == "OP" and self._current().value in ("+", "-"):
            op = self._consume().value
            operand = self._parse_unary()
            return _UnaryOpNode(op, operand)  # type: ignore[arg-type]
        return self._parse_primary()

    def _parse_primary(self) -> _ExprNode:
        tok = self._current()
        if tok.kind == "DICE":
            self._consume()
            return _parse_dice_token(tok)
        if tok.kind == "NUMBER":
            self._consume()
            return _parse_number_token(tok)
        if tok.kind == "LPAREN":
            self._depth += 1
            if self._depth > MAX_NESTING_DEPTH:
                raise DiceExpressionError(
                    f"Parentheses nesting exceeds maximum depth of {MAX_NESTING_DEPTH}."
                )
            self._consume()
            inner = self._parse_add()
            if self._current().kind != "RPAREN":
                raise DiceExpressionError(
                    f"Expected ')' at position {self._current().pos}."
                )
            self._consume()
            self._depth -= 1
            return _GroupNode(inner)
        if tok.kind == "EOF":
            raise DiceExpressionError(
                f"Unexpected end of expression at position {tok.pos}."
            )
        raise DiceExpressionError(
            f"Unexpected token '{tok.value}' at position {tok.pos}."
        )


# ---------------------------------------------------------------------------
# Evaluator
# ---------------------------------------------------------------------------

class _Evaluator:
    def __init__(self, rng: random.Random, budget: RollBudget) -> None:
        self._rng = rng
        self._budget = budget
        self.roll_details: list[DiceTermDetail] = []

    def evaluate(self, node: _ExprNode) -> tuple[Number, str]:
        if isinstance(node, _NumberNode):
            return node.value, node.raw

        if isinstance(node, _DiceNode):
            return self._eval_dice(node)

        if isinstance(node, _UnaryOpNode):
            val, text = self.evaluate(node.operand)
            if node.op == "-":
                return validate_number(-val), f"-{text}"
            return validate_number(+val), f"+{text}"

        if isinstance(node, _GroupNode):
            val, text = self.evaluate(node.inner)
            return val, f"({text})"

        if isinstance(node, _BinaryOpNode):
            left_val, left_text = self.evaluate(node.left)
            right_val, right_text = self.evaluate(node.right)

            try:
                if node.op == "+":
                    result: Number = left_val + right_val
                elif node.op == "-":
                    result = left_val - right_val
                elif node.op == "*":
                    result = left_val * right_val
                elif node.op == "/":
                    if right_val == 0:
                        raise DiceExpressionError("Division by zero.")
                    result = left_val / right_val
                elif node.op == "//":
                    if right_val == 0:
                        raise DiceExpressionError("Division by zero.")
                    result = left_val // right_val
                else:  # pragma: no cover
                    raise DiceExpressionError(f"Unsupported operator '{node.op}'.")
            except OverflowError as exc:
                raise DiceExpressionError(
                    f"Numeric value exceeds safety limit of {MAX_NUMBER_MAGNITUDE}."
                ) from exc

            return validate_number(result), f"{left_text} {node.op} {right_text}"

        raise DiceExpressionError(f"Unsupported AST node: {type(node).__name__}")  # pragma: no cover

    def _roll_one(self, sides: int) -> int:
        self._budget.consume()
        return self._rng.randint(1, sides)

    def _eval_dice(self, node: _DiceNode) -> tuple[int, str]:
        rolls: list[int] = []
        exploded = 0

        for _ in range(node.count):
            roll = self._roll_one(node.sides)
            rolls.append(roll)
            while node.exploding and roll == node.sides:
                exploded += 1
                roll = self._roll_one(node.sides)
                rolls.append(roll)

        kept_indices = self._select_kept_indices(
            rolls, node.keep_drop_mode, node.keep_drop_count
        )
        kept = [val for i, val in enumerate(rolls) if i in kept_indices]
        dropped = [val for i, val in enumerate(rolls) if i not in kept_indices]
        subtotal = sum(kept)
        validate_number(subtotal)

        self.roll_details.append(
            DiceTermDetail(
                notation=node.notation,
                count=node.count,
                sides=node.sides,
                rolls=rolls,
                kept=kept,
                dropped=dropped,
                exploded=exploded,
                subtotal=subtotal,
            )
        )

        if dropped:
            kept_str = ", ".join(str(v) for v in kept)
            dropped_str = ", ".join(str(v) for v in dropped)
            breakdown = f"[{kept_str}; dropped: {dropped_str}]"
        else:
            breakdown = f"[{', '.join(str(v) for v in kept)}]"

        return subtotal, breakdown

    @staticmethod
    def _select_kept_indices(
        rolls: list[int],
        mode: KeepDropMode | None,
        count: int | None,
    ) -> set[int]:
        total = len(rolls)
        if mode is None or count is None:
            return set(range(total))

        indexed = list(enumerate(rolls))
        if mode == "kh":
            ordered = sorted(indexed, key=lambda pair: (-pair[1], pair[0]))
            return {idx for idx, _ in ordered[: min(count, total)]}
        if mode == "kl":
            ordered = sorted(indexed, key=lambda pair: (pair[1], pair[0]))
            return {idx for idx, _ in ordered[: min(count, total)]}
        if mode == "dh":
            ordered = sorted(indexed, key=lambda pair: (-pair[1], pair[0]))
            drop_set = {idx for idx, _ in ordered[: min(count, total)]}
            return set(range(total)) - drop_set
        if mode == "dl":
            ordered = sorted(indexed, key=lambda pair: (pair[1], pair[0]))
            drop_set = {idx for idx, _ in ordered[: min(count, total)]}
            return set(range(total)) - drop_set
        return set(range(total))  # pragma: no cover


def roll_expression(
    expression: str,
    rng: random.Random | None = None,
    *,
    budget: RollBudget | None = None,
) -> RollResult:
    """Parse and evaluate a dice expression, returning the total and breakdown.

    Args:
        expression: Dice expression string such as ``"1d6+1"`` or ``"4d6kh3"``.
        rng: Optional :class:`random.Random` instance for deterministic rolls.
        budget: Optional shared :class:`RollBudget` to cap total die rolls across
            multiple evaluations.

    Returns:
        A :class:`RollResult` with the evaluated total and per-term roll details.

    Raises:
        DiceExpressionError: If the expression is malformed or exceeds limits.
    """
    tokens = _tokenize(expression)
    ast = _Parser(tokens).parse()
    evaluator = _Evaluator(
        rng if rng is not None else random.Random(),
        budget if budget is not None else RollBudget(),
    )
    total, expr_breakdown = evaluator.evaluate(ast)
    total = validate_number(total)
    return RollResult(
        expression=expression.strip(),
        total=total,
        breakdown=f"{expr_breakdown} = {total}",
        rolls=evaluator.roll_details,
    )
