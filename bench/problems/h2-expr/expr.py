"""A small expression language for pricing rules.

Arithmetic, comparisons (chainable), and/or/not, true/false, and variables from `env`.
Python semantics on purpose: integers never overflow, / is true division, // and % floor,
and/or return an operand, and bools count as integers.
"""
import re

TOKEN = re.compile(r"\s*(?:(\d+\.\d*|\.\d+|\d+)|([A-Za-z_][A-Za-z0-9_]*)|(\*\*|//|==|!=|<=|>=|[-+*/%()<>]))")
COMPARE = {"<": lambda a, b: a < b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b,
           ">=": lambda a, b: a >= b, "==": lambda a, b: a == b, "!=": lambda a, b: a != b}
ARITH = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b, "/": lambda a, b: a / b,
         "//": lambda a, b: a // b, "%": lambda a, b: a % b}
MAX_BITS = 4096


class ExprError(Exception):
    pass


def tokenize(src: str) -> list:
    src, pos, out = src.rstrip(), 0, []
    while pos < len(src):
        m = TOKEN.match(src, pos)
        if not m:
            raise ExprError(f"unexpected character at {pos}")
        num, name, op = m.groups()
        if num is not None:
            out.append(("num", float(num) if "." in num else int(num)))
        elif name is not None:
            out.append(("name", name))
        else:
            out.append(("op", op))
        pos = m.end()
    return out


class Parser:
    def __init__(self, tokens):
        self.toks, self.i = tokens, 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def at(self, *values):
        kind, value = self.peek()
        return kind in ("op", "name") and value in values

    def take(self):
        tok = self.peek()
        if tok[0] is None:
            raise ExprError("unexpected end of input")
        self.i += 1
        return tok

    def parse(self):
        node = self.or_()
        if self.i != len(self.toks):
            raise ExprError(f"unexpected {self.peek()[1]!r}")
        return node

    def or_(self):
        node = self.and_()
        while self.at("or"):
            self.take()
            node = ("or", node, self.and_())
        return node

    def and_(self):
        node = self.not_()
        while self.at("and"):
            self.take()
            node = ("and", node, self.not_())
        return node

    def not_(self):
        if self.at("not"):
            self.take()
            return ("not", self.not_())
        return self.comparison()

    def comparison(self):
        first = self.sum()
        ops, operands = [], [first]
        while self.at(*COMPARE):
            ops.append(self.take()[1])
            operands.append(self.sum())
        return ("cmp", ops, operands) if ops else first

    def sum(self):
        node = self.term()
        while self.at("+", "-"):
            node = ("bin", self.take()[1], node, self.term())
        return node

    def term(self):
        node = self.unary()
        while self.at("*", "/", "//", "%"):
            node = ("bin", self.take()[1], node, self.unary())
        return node

    def unary(self):
        if self.at("-", "+"):
            return ("neg" if self.take()[1] == "-" else "pos", self.unary())
        return self.power()

    def power(self):
        base = self.atom()
        if self.at("**"):
            self.take()
            return ("bin", "**", base, self.unary())
        return base

    def atom(self):
        kind, value = self.take()
        if kind == "num":
            return ("num", value)
        if kind == "name":
            if value in ("true", "false"):
                return ("num", value == "true")
            if value in ("and", "or", "not"):
                raise ExprError(f"unexpected {value!r}")
            return ("name", value)
        if value == "(":
            node = self.or_()
            if not self.at(")"):
                raise ExprError("missing )")
            self.take()
            return node
        raise ExprError(f"unexpected {value!r}")


def power(a, b):
    if isinstance(b, int) and abs(b) > 1000:
        raise ExprError("exponent too large")
    if isinstance(a, int) and isinstance(b, int) and b > 0 and abs(a).bit_length() * b > MAX_BITS:
        raise ExprError("result too large")
    result = a ** b
    if isinstance(result, complex):
        raise ExprError("complex result")
    return result


def evaluate_node(node, env):
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "name":
        if node[1] not in env:
            raise ExprError(f"unknown name {node[1]!r}")
        return env[node[1]]
    if kind == "neg":
        return -evaluate_node(node[1], env)
    if kind == "pos":
        return +evaluate_node(node[1], env)
    if kind == "not":
        return not evaluate_node(node[1], env)
    if kind == "and":
        left = evaluate_node(node[1], env)
        return evaluate_node(node[2], env) if left else left
    if kind == "or":
        left = evaluate_node(node[1], env)
        return left if left else evaluate_node(node[2], env)
    if kind == "cmp":
        left = evaluate_node(node[2][0], env)
        for op, right_node in zip(node[1], node[2][1:]):
            right = evaluate_node(right_node, env)
            if not COMPARE[op](left, right):
                return False
            left = right
        return True
    op, a, b = node[1], evaluate_node(node[2], env), evaluate_node(node[3], env)
    result = power(a, b) if op == "**" else ARITH[op](a, b)
    if isinstance(result, int) and not isinstance(result, bool) and result.bit_length() > MAX_BITS:
        raise ExprError("result too large")
    return result


def evaluate(src: str, env: dict) -> object:
    """Returns an int, float, or bool. Raises ExprError, ZeroDivisionError, or OverflowError."""
    return evaluate_node(Parser(tokenize(src)).parse(), env)
