import json
from collections import Counter
from pathlib import Path

import pytest

from domain.refunds.golden import Category, check_preconditions, load_golden
from domain.refunds.mock_backend import repository as repo
from domain.refunds.mock_backend.seed import REF, build
from domain.refunds.policy_loader import load_policies
from domain.refunds.risk_policy import required_approver

CASES = load_golden()
PLANTED = json.loads(
    (Path(__file__).parents[1] / "domain/refunds/data/planted_scenarios.json").read_text())
DOCS = {d.doc_id: {c.section for c in d.clauses} for d in load_policies()}


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    path = tmp_path_factory.mktemp("golden") / "mock.db"
    build(path)
    c = repo.connect(str(path))
    yield c
    c.close()


def test_size_and_unique_ids():
    assert 40 <= len(CASES) <= 50
    assert len({c.id for c in CASES}) == len(CASES)
    assert len({c.request_text for c in CASES if c.fault is None}) == \
        len([c for c in CASES if c.fault is None])


def test_every_category_is_covered():
    counts = Counter(c.category for c in CASES)
    for cat in Category:
        assert counts[cat] >= 2, cat
    assert counts[Category.NORMAL] >= 12


def test_decision_mix_is_balanced():
    decisions = Counter(c.expected.decision.value for c in CASES)
    for d in ("eligible", "not_eligible", "needs_info", "escalate"):
        assert decisions[d] >= 6, d


def test_planted_scenarios_are_included_unchanged():
    by_id = {c.id: c for c in CASES}
    for p in PLANTED:
        c = by_id[p["id"]]
        assert c.request_text == p["request_text"]
        assert c.expected.decision.value == p["expected"]["decision"]
        assert c.expected.amount == p["expected"]["amount"]
        assert c.expected.escalation_reasons == [r for r in p["expected"]["escalation_reasons"]]


def test_citations_resolve_to_real_clauses():
    for c in CASES:
        for cite in c.expected.citations:
            assert cite.section in DOCS[cite.doc_id], (c.id, cite)


def test_eligible_cases_have_consistent_amount_and_approver():
    for c in CASES:
        e = c.expected
        if e.decision.value == "eligible":
            assert required_approver("issue_refund", e.amount).value == e.approver, c.id


def test_fault_cases_exist_for_tools_and_llm():
    targets = {c.fault.target for c in CASES if c.fault}
    assert "llm_primary" in targets and len(targets) >= 3


def test_preconditions_hold_in_seeded_database(conn):
    problems = []
    for c in CASES:
        problems += check_preconditions(conn, c, REF)
    assert problems == []


def test_every_referenced_order_exists_unless_expected_missing(conn):
    for c in CASES:
        if c.order_id and "order_missing" not in c.preconditions:
            assert repo.get_order(conn, c.order_id) is not None, c.id
