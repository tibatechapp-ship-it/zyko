"""حاكم المنطق القضيّ الكلاسيكي — جداول صدق حتمية بلا تنفيذ أو اعتماديات."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from typing import Callable, Sequence

MAX_FORMULA_CHARS = 4096
MAX_TOKENS = 256
MAX_ATOMS = 16
MAX_CNF_CLAUSES = 2048
MAX_RESOLUTION_CLAUSES = 4096
MAX_RESOLUTION_PAIRS = 100_000

_TOKEN = re.compile(
    r"\s*(<->|<=>|&&|\|\||->|=>|[()!~&|^¬∧∨→↔⊕⊤⊥]|[^\W\d]\w*|.)",
    re.UNICODE | re.DOTALL,
)

_Node = tuple
_Token = tuple[str, str, int]


class LogicSyntaxError(ValueError):
    """صياغة منطقية خارج النحو القضيّ المعلن."""


class LogicLimitError(ValueError):
    """الصيغة صحيحة، لكن حجمها يتجاوز حد التحقق المعلن."""


class ResolutionLimitError(LogicLimitError):
    """اكتمل بناء الصيغة، لكن حد برهان الدقة تجاوز السقف المعلن."""


@dataclass(frozen=True)
class LogicReport:
    """حكم دلالي حتمي مع دليل شاهد أو نموذج مضاد."""

    operation: str
    verdict: str
    valid: bool
    formulas: tuple[str, ...]
    atoms: tuple[str, ...]
    valuations_checked: int
    witness: dict[str, bool] | None = None
    counterexample: dict[str, bool] | None = None
    premises_satisfiable: bool | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "atoms": list(self.atoms),
            "counterexample": self.counterexample,
            "formulas": list(self.formulas),
            "operation": self.operation,
            "premises_satisfiable": self.premises_satisfiable,
            "valid": self.valid,
            "valuations_checked": self.valuations_checked,
            "verdict": self.verdict,
            "witness": self.witness,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class ResolutionReport:
    """برهان دقة قضيّ أو نموذج مضاد أو توقف صريح عند حد الموارد."""

    verdict: str
    valid: bool | None
    premises: tuple[str, ...]
    conclusion: str
    proof: tuple[dict[str, object], ...] = ()
    counterexample: dict[str, bool] | None = None
    premises_satisfiable: bool | None = None
    pairs_checked: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "conclusion": self.conclusion,
            "counterexample": self.counterexample,
            "pairs_checked": self.pairs_checked,
            "premises": list(self.premises),
            "premises_satisfiable": self.premises_satisfiable,
            "proof": list(self.proof),
            "valid": self.valid,
            "verdict": self.verdict,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _tokenize(source: str) -> tuple[_Token, ...]:
    if not isinstance(source, str):
        raise LogicSyntaxError("الصيغة يجب أن تكون نصًا")
    if not source.strip():
        raise LogicSyntaxError("الصيغة فارغة")
    if len(source) > MAX_FORMULA_CHARS:
        raise LogicLimitError(f"طول الصيغة يتجاوز الحد {MAX_FORMULA_CHARS}")

    tokens: list[_Token] = []
    position = 0
    while position < len(source):
        match = _TOKEN.match(source, position)
        if match is None:
            if source[position:].strip():
                raise LogicSyntaxError(f"رمز غير صالح عند الموضع {position}")
            break
        value = match.group(1)
        start = match.start(1)
        position = match.end()
        if value.isspace():
            continue
        lower = value.casefold()
        aliases = {
            "(": "LPAREN",
            ")": "RPAREN",
            "!": "NOT",
            "~": "NOT",
            "¬": "NOT",
            "not": "NOT",
            "&": "AND",
            "&&": "AND",
            "∧": "AND",
            "and": "AND",
            "|": "OR",
            "||": "OR",
            "∨": "OR",
            "or": "OR",
            "^": "XOR",
            "⊕": "XOR",
            "xor": "XOR",
            "->": "IMPLIES",
            "=>": "IMPLIES",
            "→": "IMPLIES",
            "implies": "IMPLIES",
            "<->": "IFF",
            "<=>": "IFF",
            "↔": "IFF",
            "iff": "IFF",
            "⊤": "TRUE",
            "⊥": "FALSE",
        }
        kind = aliases.get(value, aliases.get(lower))
        if kind is None and lower in ("true", "false"):
            kind = lower.upper()
        if kind is None and re.fullmatch(r"[^\W\d]\w*", value, re.UNICODE):
            kind = "ATOM"
        if kind is None:
            raise LogicSyntaxError(f"رمز غير صالح {value!r} عند الموضع {start}")
        tokens.append((kind, value, start))
        if len(tokens) > MAX_TOKENS:
            raise LogicLimitError(f"عدد الرموز يتجاوز الحد {MAX_TOKENS}")
    return tuple(tokens)


class _Parser:
    def __init__(self, source: str) -> None:
        self.tokens = _tokenize(source)
        self.index = 0

    def _peek(self) -> str | None:
        return self.tokens[self.index][0] if self.index < len(self.tokens) else None

    def _take(self, kind: str) -> _Token:
        token = self.tokens[self.index]
        if token[0] != kind:
            raise LogicSyntaxError(f"متوقع {kind} عند الموضع {token[2]}")
        self.index += 1
        return token

    def parse(self) -> _Node:
        node = self._iff()
        if self.index < len(self.tokens):
            token = self.tokens[self.index]
            raise LogicSyntaxError(f"رمز زائد {token[1]!r} عند الموضع {token[2]}")
        return node

    def _iff(self) -> _Node:
        left = self._implies()
        if self._peek() == "IFF":
            self.index += 1
            right = self._implies()
            if self._peek() == "IFF":
                token = self.tokens[self.index]
                raise LogicSyntaxError(
                    f"التكافؤ المتسلسل ملتبس عند الموضع {token[2]} — استخدم الأقواس"
                )
            return ("iff", left, right)
        return left

    def _implies(self) -> _Node:
        left = self._or()
        if self._peek() == "IMPLIES":
            self.index += 1
            return ("implies", left, self._implies())
        return left

    def _or(self) -> _Node:
        node = self._xor()
        while self._peek() == "OR":
            self.index += 1
            node = ("or", node, self._xor())
        return node

    def _xor(self) -> _Node:
        node = self._and()
        while self._peek() == "XOR":
            self.index += 1
            node = ("xor", node, self._and())
        return node

    def _and(self) -> _Node:
        node = self._unary()
        while self._peek() == "AND":
            self.index += 1
            node = ("and", node, self._unary())
        return node

    def _unary(self) -> _Node:
        kind = self._peek()
        if kind == "NOT":
            self.index += 1
            return ("not", self._unary())
        if kind == "LPAREN":
            self.index += 1
            node = self._iff()
            if self._peek() != "RPAREN":
                position = self.tokens[self.index][2] if self.index < len(self.tokens) else -1
                raise LogicSyntaxError(f"قوس إغلاق مفقود قرب الموضع {position}")
            self.index += 1
            return node
        if kind in ("TRUE", "FALSE"):
            self.index += 1
            return ("const", kind == "TRUE")
        if kind == "ATOM":
            self.index += 1
            return ("atom", self.tokens[self.index - 1][1])
        if self.index < len(self.tokens):
            token = self.tokens[self.index]
            raise LogicSyntaxError(f"متوقع متغير أو نفي أو قوس عند الموضع {token[2]}")
        raise LogicSyntaxError("انتهت الصيغة قبل اكتمالها")


def _parse(source: str) -> _Node:
    return _Parser(source).parse()


def _atoms(nodes: Sequence[_Node]) -> tuple[str, ...]:
    found: set[str] = set()

    def visit(node: _Node) -> None:
        if node[0] == "atom":
            found.add(node[1])
        else:
            for child in node[1:]:
                if isinstance(child, tuple):
                    visit(child)

    for node in nodes:
        visit(node)
    atoms = tuple(sorted(found, key=lambda value: (value.casefold(), value)))
    if len(atoms) > MAX_ATOMS:
        raise LogicLimitError(f"عدد المتغيرات {len(atoms)} يتجاوز الحد الكامل المعلن {MAX_ATOMS}")
    return atoms


def _evaluate(node: _Node, assignment: dict[str, bool]) -> bool:
    operation = node[0]
    if operation == "atom":
        return assignment[node[1]]
    if operation == "const":
        return node[1]
    if operation == "not":
        return not _evaluate(node[1], assignment)
    left = _evaluate(node[1], assignment)
    right = _evaluate(node[2], assignment)
    if operation == "and":
        return left and right
    if operation == "or":
        return left or right
    if operation == "xor":
        return left != right
    if operation == "implies":
        return not left or right
    if operation == "iff":
        return left == right
    raise AssertionError(f"عملية منطقية داخلية غير معروفة: {operation}")


def _assignments(atoms: tuple[str, ...]):
    for mask in range(1 << len(atoms)):
        yield {name: bool(mask & (1 << index)) for index, name in enumerate(atoms)}


def check_validity(formula: str) -> LogicReport:
    """افحص الصدق الكلي للصيغة؛ يعيد أول نموذج مضاد عند الإبطال."""
    node = _parse(formula)
    atoms = _atoms((node,))
    checked = 0
    for assignment in _assignments(atoms):
        checked += 1
        if not _evaluate(node, assignment):
            return LogicReport(
                "validity",
                "not_tautology",
                False,
                (formula,),
                atoms,
                checked,
                counterexample=assignment,
                premises_satisfiable=True,
            )
    return LogicReport(
        "validity", "tautology", True, (formula,), atoms, checked, premises_satisfiable=True
    )


def check_satisfiable(formula: str) -> LogicReport:
    """افحص قابلية الإشباع؛ يعيد نموذجًا يحقق الصيغة أو برهان استنفاد."""
    node = _parse(formula)
    atoms = _atoms((node,))
    checked = 0
    for assignment in _assignments(atoms):
        checked += 1
        if _evaluate(node, assignment):
            return LogicReport(
                "satisfiability",
                "satisfiable",
                True,
                (formula,),
                atoms,
                checked,
                witness=assignment,
            )
    return LogicReport("satisfiability", "unsatisfiable", False, (formula,), atoms, checked)


def check_entailment(premises: Sequence[str], conclusion: str) -> LogicReport:
    """افحص اللزوم الدلالي؛ النموذج المضاد يحقق المقدمات وينقض النتيجة."""
    if isinstance(premises, str):
        raise LogicSyntaxError("المقدمات يجب أن تكون قائمة صيغ لا نصًا واحدًا")
    premise_sources = tuple(premises)
    premise_nodes = tuple(_parse(source) for source in premise_sources)
    conclusion_node = _parse(conclusion)
    atoms = _atoms(premise_nodes + (conclusion_node,))
    checked = 0
    consistent = False
    for assignment in _assignments(atoms):
        checked += 1
        if all(_evaluate(node, assignment) for node in premise_nodes):
            consistent = True
            if not _evaluate(conclusion_node, assignment):
                return LogicReport(
                    "entailment",
                    "not_entailed",
                    False,
                    premise_sources + (conclusion,),
                    atoms,
                    checked,
                    counterexample=assignment,
                    premises_satisfiable=True,
                )
    if consistent:
        return LogicReport(
            "entailment",
            "entailed",
            True,
            premise_sources + (conclusion,),
            atoms,
            checked,
            premises_satisfiable=True,
        )
    return LogicReport(
        "entailment",
        "vacuously_entailed",
        True,
        premise_sources + (conclusion,),
        atoms,
        checked,
        premises_satisfiable=False,
    )


def check_equivalence(left: str, right: str) -> LogicReport:
    """افحص التكافؤ لكل التعيينات؛ يعيد تعيينًا مضادًا إن اختلف الطرفان."""
    left_node, right_node = _parse(left), _parse(right)
    atoms = _atoms((left_node, right_node))
    checked = 0
    for assignment in _assignments(atoms):
        checked += 1
        if _evaluate(left_node, assignment) != _evaluate(right_node, assignment):
            return LogicReport(
                "equivalence",
                "not_equivalent",
                False,
                (left, right),
                atoms,
                checked,
                counterexample=assignment,
            )
    return LogicReport("equivalence", "equivalent", True, (left, right), atoms, checked)


def _eliminate_connectives(node: _Node) -> _Node:
    operation = node[0]
    if operation in ("atom", "const"):
        return node
    if operation == "not":
        return ("not", _eliminate_connectives(node[1]))
    left = _eliminate_connectives(node[1])
    right = _eliminate_connectives(node[2])
    if operation == "and" or operation == "or":
        return (operation, left, right)
    if operation == "implies":
        return ("or", ("not", left), right)
    if operation == "iff":
        return ("and", ("or", ("not", left), right), ("or", ("not", right), left))
    if operation == "xor":
        return ("or", ("and", left, ("not", right)), ("and", ("not", left), right))
    raise AssertionError(f"عملية منطقية داخلية غير معروفة: {operation}")


_Literal = tuple[str, bool]
_Clause = frozenset[_Literal]


def _to_nnf(node: _Node, negate: bool = False) -> _Node:
    operation = node[0]
    if operation == "not":
        return _to_nnf(node[1], not negate)
    if operation == "atom":
        return ("lit", node[1], not negate)
    if operation == "const":
        return ("const", node[1] != negate)
    if operation in ("and", "or"):
        connective = operation
        if negate:
            connective = "or" if operation == "and" else "and"
        return (
            connective,
            _to_nnf(node[1], negate),
            _to_nnf(node[2], negate),
        )
    raise AssertionError(f"صيغة داخلية ليست في صورة NNF: {operation}")


def _to_cnf(node: _Node) -> list[_Clause]:
    operation = node[0]
    if operation == "const":
        return [] if node[1] else [frozenset()]
    if operation == "lit":
        return [frozenset(((node[1], node[2]),))]
    left = _to_cnf(node[1])
    right = _to_cnf(node[2])
    if operation == "and":
        combined = left + right
    elif operation == "or":
        if not left or not right:
            return []
        if len(left) * len(right) > MAX_CNF_CLAUSES:
            raise ResolutionLimitError(f"تحويل CNF يتجاوز الحد {MAX_CNF_CLAUSES} بندًا")
        combined = [first | second for first in left for second in right]
    else:
        raise AssertionError(f"عملية NNF داخلية غير معروفة: {operation}")
    if len(combined) > MAX_CNF_CLAUSES:
        raise ResolutionLimitError(f"تحويل CNF يتجاوز الحد {MAX_CNF_CLAUSES} بندًا")
    return list(dict.fromkeys(clause for clause in combined if not _is_tautology(clause)))


def _is_tautology(clause: _Clause) -> bool:
    return any((name, not positive) in clause for name, positive in clause)


def _format_clause(clause: _Clause) -> list[str]:
    return [
        ("" if positive else "¬") + name
        for name, positive in sorted(clause, key=lambda literal: (literal[0], not literal[1]))
    ]


def _resolve(first: _Clause, second: _Clause) -> tuple[tuple[_Clause, str], ...]:
    resolvents = []
    for name, positive in sorted(first):
        opposite = (name, not positive)
        if opposite in second:
            clause = frozenset((first - {(name, positive)}) | (second - {opposite}))
            if not _is_tautology(clause):
                resolvents.append((clause, name))
    return tuple(resolvents)


def _resolution_refutation(formulas: Sequence[_Node]) -> tuple[tuple[dict[str, object], ...], int]:
    """أغلق مجموعة البنود تحت الدقة؛ كل خطوة تسجل والديها ومحور الدقة."""
    initial: list[_Clause] = []
    for formula in formulas:
        cnf = _to_cnf(_to_nnf(_eliminate_connectives(formula)))
        initial.extend(clause for clause in cnf if clause not in initial)
    if len(initial) > MAX_RESOLUTION_CLAUSES:
        raise ResolutionLimitError(f"مجموعة البنود تتجاوز الحد {MAX_RESOLUTION_CLAUSES}")

    clauses = list(initial)
    identifiers = {clause: index + 1 for index, clause in enumerate(clauses)}
    proof: list[dict[str, object]] = [
        {"id": index + 1, "clause": _format_clause(clause), "parents": None, "pivot": None}
        for index, clause in enumerate(clauses)
    ]
    if frozenset() in identifiers:
        return tuple(proof[: identifiers[frozenset()]]), 0

    pending = 0
    processed = 0
    pairs_checked = 0
    while pending < len(clauses):
        current = clauses[pending]
        for other_index in range(processed):
            pairs_checked += 1
            if pairs_checked > MAX_RESOLUTION_PAIRS:
                raise ResolutionLimitError(f"عدد أزواج الدقة يتجاوز الحد {MAX_RESOLUTION_PAIRS}")
            other = clauses[other_index]
            for resolvent, pivot in _resolve(current, other):
                if resolvent in identifiers:
                    continue
                if len(clauses) >= MAX_RESOLUTION_CLAUSES:
                    raise ResolutionLimitError(
                        f"عدد بنود الدقة يتجاوز الحد {MAX_RESOLUTION_CLAUSES}"
                    )
                identifier = len(clauses) + 1
                identifiers[resolvent] = identifier
                clauses.append(resolvent)
                proof.append(
                    {
                        "id": identifier,
                        "clause": _format_clause(resolvent),
                        "parents": [pending + 1, other_index + 1],
                        "pivot": pivot,
                    }
                )
                if not resolvent:
                    return tuple(proof), pairs_checked
        pending += 1
        processed += 1
    return (), pairs_checked


def prove_entailment(premises: Sequence[str], conclusion: str) -> ResolutionReport:
    """أثبت اللزوم بدقة كاملة أو أعد نموذجًا مضادًا/حد موارد صريحًا."""
    if isinstance(premises, str):
        raise LogicSyntaxError("المقدمات يجب أن تكون قائمة صيغ لا نصًا واحدًا")
    premise_sources = tuple(premises)
    premise_nodes = tuple(_parse(source) for source in premise_sources)
    conclusion_node = _parse(conclusion)
    _atoms(premise_nodes + (conclusion_node,))

    semantic_result = check_entailment(premise_sources, conclusion)
    if not semantic_result.valid:
        return ResolutionReport(
            "not_entailed",
            False,
            premise_sources,
            conclusion,
            counterexample=semantic_result.counterexample,
            premises_satisfiable=True,
        )

    try:
        proof, pairs_checked = _resolution_refutation(premise_nodes + (("not", conclusion_node),))
    except ResolutionLimitError:
        return ResolutionReport(
            "resource_limit",
            None,
            premise_sources,
            conclusion,
            premises_satisfiable=semantic_result.premises_satisfiable,
        )
    if not proof:
        raise AssertionError("الدقة الكاملة لم تنتج برهانًا لاستدلال صحيح")
    return ResolutionReport(
        "vacuously_entailed" if semantic_result.premises_satisfiable is False else "entailed",
        True,
        premise_sources,
        conclusion,
        proof=proof,
        premises_satisfiable=semantic_result.premises_satisfiable,
        pairs_checked=pairs_checked,
    )


def _print_report(report: LogicReport) -> int:
    print(report.to_json())
    return 0 if report.valid else 1


def _print_resolution_report(report: ResolutionReport) -> int:
    print(report.to_json())
    return 2 if report.valid is None else (0 if report.valid else 1)


def _execute(action: Callable[[], LogicReport]) -> int:
    try:
        return _print_report(action())
    except (LogicSyntaxError, LogicLimitError) as exc:
        print(f"خطأ: {exc}", file=sys.stderr)
        return 2


def _execute_resolution(action: Callable[[], ResolutionReport]) -> int:
    try:
        return _print_resolution_report(action())
    except (LogicSyntaxError, LogicLimitError) as exc:
        print(f"خطأ: {exc}", file=sys.stderr)
        return 2


def register_to(sub: argparse._SubParsersAction) -> None:
    """سجّل أوامر المنطق للاستخدام في ``zyko logic`` أو CLI المستقل."""
    parser = sub.add_parser("check", help="تحقق من الصدق الكلي لصيغة")
    parser.add_argument("formula")
    parser.set_defaults(func=lambda args: _execute(lambda: check_validity(args.formula)))

    parser = sub.add_parser("sat", help="تحقق من الإشباع وأعد نموذجًا عند وجوده")
    parser.add_argument("formula")
    parser.set_defaults(func=lambda args: _execute(lambda: check_satisfiable(args.formula)))

    parser = sub.add_parser("entails", help="تحقق من لزوم نتيجة عن مقدمات")
    parser.add_argument("--premise", action="append", default=[])
    parser.add_argument("--conclusion", required=True)
    parser.set_defaults(
        func=lambda args: _execute(lambda: check_entailment(args.premise, args.conclusion))
    )

    parser = sub.add_parser("prove", help="أثبت اللزوم بقواعد الدقة وأعد شهادة")
    parser.add_argument("--premise", action="append", default=[])
    parser.add_argument("--conclusion", required=True)
    parser.set_defaults(
        func=lambda args: _execute_resolution(
            lambda: prove_entailment(args.premise, args.conclusion)
        )
    )

    parser = sub.add_parser("equivalent", help="تحقق من تكافؤ صيغتين منطقيًا")
    parser.add_argument("left")
    parser.add_argument("right")
    parser.set_defaults(
        func=lambda args: _execute(lambda: check_equivalence(args.left, args.right))
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="zyko logic",
        description="حاكم المنطق القضيّ الكلاسيكي — برهان دلالي حتمي حتى 16 متغيرًا",
    )
    register_to(parser.add_subparsers(dest="logic_cmd", required=True))
    args = parser.parse_args(argv)
    return int(args.func(args))


__all__ = [
    "MAX_ATOMS",
    "MAX_CNF_CLAUSES",
    "MAX_FORMULA_CHARS",
    "MAX_RESOLUTION_CLAUSES",
    "MAX_RESOLUTION_PAIRS",
    "MAX_TOKENS",
    "LogicLimitError",
    "LogicReport",
    "LogicSyntaxError",
    "ResolutionReport",
    "ResolutionLimitError",
    "check_entailment",
    "check_equivalence",
    "check_satisfiable",
    "check_validity",
    "main",
    "prove_entailment",
    "register_to",
]


if __name__ == "__main__":
    raise SystemExit(main())
