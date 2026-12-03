"""اختبارات الحاكم الكامل للمنطق القضيّ الكلاسيكي ضمن حدود التعيين المعلنة."""

from __future__ import annotations

import json

import pytest

import zyko.tools.logic as logic
from zyko.cli import build_parser
from zyko.tools.logic import (
    MAX_ATOMS,
    LogicLimitError,
    LogicSyntaxError,
    check_entailment,
    check_equivalence,
    check_satisfiable,
    check_validity,
    main,
    prove_entailment,
)


@pytest.mark.parametrize(
    "formula",
    [
        "P or not P",
        "P ∨ ¬P",
        "P | !P",
        "((P -> Q) and P) -> Q",
        "(P ∧ (P → Q)) → Q",
        "((P -> Q) and (Q -> R)) -> (P -> R)",
        "(P -> Q) <-> (not P or Q)",
        "not (P and Q) <-> (not P or not Q)",
        "(P and (P or Q)) <-> P",
        "(P xor Q) <-> ((P or Q) and not (P and Q))",
        "true",
        "⊤",
    ],
)
def test_classical_tautologies_and_equivalences(formula: str) -> None:
    report = check_validity(formula)
    assert report.valid
    assert report.verdict == "tautology"
    assert report.valuations_checked == 1 << len(report.atoms)


def test_invalid_formula_returns_deterministic_counterexample() -> None:
    first = check_validity("P -> Q")
    second = check_validity("P -> Q")

    assert not first.valid
    assert first.verdict == "not_tautology"
    assert first.counterexample == {"P": True, "Q": False}
    assert first.to_json() == second.to_json()


def test_entailment_and_modus_ponens() -> None:
    report = check_entailment(["P", "P -> Q"], "Q")

    assert report.valid
    assert report.verdict == "entailed"
    assert report.premises_satisfiable is True
    assert report.valuations_checked == 4


def test_resolution_proof_includes_a_checkable_empty_clause_derivation() -> None:
    report = prove_entailment(["P", "P -> Q"], "Q")

    assert report.valid is True
    assert report.verdict == "entailed"
    assert report.proof[-1]["clause"] == []

    clauses_by_id = {step["id"]: step["clause"] for step in report.proof}

    def literals(clause):
        return {
            (literal[1:], False) if literal.startswith("¬") else (literal, True)
            for literal in clause
        }

    for step in report.proof:
        parents = step["parents"]
        if parents is None:
            continue
        assert all(parent < step["id"] for parent in parents)
        first = literals(clauses_by_id[parents[0]])
        second = literals(clauses_by_id[parents[1]])
        pivot = step["pivot"]
        resolvents = [
            (first - {(pivot, positive)}) | (second - {(pivot, not positive)})
            for positive in (True, False)
            if (pivot, positive) in first and (pivot, not positive) in second
        ]
        assert literals(step["clause"]) in resolvents


def test_resolution_proof_returns_counterexample_or_vacuous_proof() -> None:
    counterexample = prove_entailment(["P -> Q"], "P")
    vacuous = prove_entailment(["P", "not P"], "Q")

    assert counterexample.valid is False
    assert counterexample.counterexample == {"P": False, "Q": False}
    assert vacuous.valid is True
    assert vacuous.verdict == "vacuously_entailed"
    assert vacuous.premises_satisfiable is False
    assert vacuous.proof[-1]["clause"] == []


@pytest.mark.parametrize(
    ("limit_name", "limit", "premises", "conclusion"),
    [
        ("MAX_CNF_CLAUSES", 1, ["P or (Q and R)"], "true"),
        ("MAX_RESOLUTION_CLAUSES", 2, ["P"], "P"),
        ("MAX_RESOLUTION_PAIRS", 0, ["P"], "P"),
    ],
)
def test_resolution_reports_resource_limit_without_claiming_a_verdict(
    monkeypatch, limit_name, limit, premises, conclusion
) -> None:
    monkeypatch.setattr(logic, limit_name, limit)

    report = prove_entailment(premises, conclusion)

    assert report.valid is None
    assert report.verdict == "resource_limit"
    assert report.proof == ()


@pytest.mark.parametrize(
    ("premises", "conclusion"),
    [
        (["P -> Q", "not Q"], "not P"),
        (["P -> Q", "Q -> R"], "P -> R"),
        (["P or Q", "not P"], "Q"),
        (["P -> R", "Q -> S", "P or Q"], "R or S"),
        (["P", "Q"], "P and Q"),
        (["P and Q"], "P"),
        (["P"], "P or Q"),
        (["P or Q", "not P or R"], "Q or R"),
    ],
)
def test_classical_inference_rules(premises: list[str], conclusion: str) -> None:
    report = check_entailment(premises, conclusion)
    assert report.valid, report.to_json()


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("P and Q", "Q and P"),
        ("P or Q", "Q or P"),
        ("(P and Q) and R", "P and (Q and R)"),
        ("(P or Q) or R", "P or (Q or R)"),
        ("P and P", "P"),
        ("P or P", "P"),
        ("P and true", "P"),
        ("P or false", "P"),
        ("P and false", "false"),
        ("P or true", "true"),
        ("P and not P", "false"),
        ("P or not P", "true"),
        ("not not P", "P"),
        ("P and (P or Q)", "P"),
        ("P or (P and Q)", "P"),
        ("P and (Q or R)", "(P and Q) or (P and R)"),
        ("P or (Q and R)", "(P or Q) and (P or R)"),
        ("not (P and Q)", "not P or not Q"),
        ("not (P or Q)", "not P and not Q"),
        ("P -> Q", "not P or Q"),
        ("P <-> Q", "(P -> Q) and (Q -> P)"),
    ],
)
def test_classical_boolean_algebra_laws(left: str, right: str) -> None:
    report = check_equivalence(left, right)
    assert report.valid, report.to_json()


def test_invalid_entailment_returns_a_model_of_premises_and_not_conclusion() -> None:
    report = check_entailment(["P -> Q"], "P")

    assert not report.valid
    assert report.verdict == "not_entailed"
    assert report.counterexample == {"P": False, "Q": False}


def test_inconsistent_premises_are_reported_as_vacuous_not_proven_by_witness() -> None:
    report = check_entailment(["P", "not P"], "Q")

    assert report.valid
    assert report.verdict == "vacuously_entailed"
    assert report.premises_satisfiable is False
    assert report.counterexample is None


def test_satisfiability_returns_model_and_proves_contradiction_unsatisfiable() -> None:
    model = check_satisfiable("P and (Q or not Q)")
    contradiction = check_satisfiable("P and not P")

    assert model.valid and model.witness == {"P": True, "Q": False}
    assert not contradiction.valid
    assert contradiction.verdict == "unsatisfiable"
    assert contradiction.valuations_checked == 2


def test_equivalence_returns_counterexample_when_laws_do_not_match() -> None:
    assert check_equivalence("P -> Q", "not P or Q").valid
    report = check_equivalence("P and Q", "P or Q")
    assert not report.valid
    assert report.counterexample == {"P": True, "Q": False}


def test_atoms_are_limited_with_an_explicit_non_proof_result() -> None:
    formula = " and ".join(f"P{index}" for index in range(MAX_ATOMS + 1))
    with pytest.raises(LogicLimitError, match="يتجاوز الحد"):
        check_validity(formula)


@pytest.mark.parametrize(
    "formula",
    ["", "P and", "(P or Q", "P <-> Q <-> R", "P + Q", "P )"],
)
def test_malformed_or_ambiguous_formula_is_rejected(formula: str) -> None:
    with pytest.raises(LogicSyntaxError):
        check_validity(formula)


def test_json_receipt_is_machine_readable() -> None:
    data = json.loads(check_validity("P or not P").to_json())
    assert data["verdict"] == "tautology"
    assert data["valuations_checked"] == 2


def test_standalone_cli_and_top_level_cli(capsys) -> None:
    assert main(["entails", "--premise", "P", "--premise", "P -> Q", "--conclusion", "Q"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "entailed"

    assert main(["prove", "--premise", "P", "--premise", "P -> Q", "--conclusion", "Q"]) == 0
    assert json.loads(capsys.readouterr().out)["proof"][-1]["clause"] == []

    args = build_parser().parse_args(["logic", "check", "P or not P"])
    assert args.func(args) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "tautology"


def test_cli_returns_distinct_code_for_invalid_formula(capsys) -> None:
    assert main(["check", "P and"]) == 2
    assert "خطأ:" in capsys.readouterr().err

    args = build_parser().parse_args(["logic", "check", "P and"])
    assert args.func(args) == 2
    assert "خطأ:" in capsys.readouterr().err
