import json
from pathlib import Path

from domain.refunds import risk_policy
from domain.refunds.policy_loader import POLICY_DIR, load_clauses, load_policies

SCENARIOS = json.loads(
    (Path(__file__).parents[1] / "domain/refunds/data/planted_scenarios.json").read_text())
DOCS = {d.doc_id: d for d in load_policies()}


def test_document_count():
    assert 15 <= len(DOCS) <= 30


def test_front_matter_and_filenames():
    for path in POLICY_DIR.glob("*.md"):
        doc = DOCS[path.stem]
        assert doc.title and doc.version and doc.effective_date
        assert doc.status in {"current", "retired"}
        assert doc.clauses, path.name


def test_clause_sections_unique_and_short():
    for doc in DOCS.values():
        sections = [c.section for c in doc.clauses]
        assert len(sections) == len(set(sections)), doc.doc_id
        for c in doc.clauses:
            assert len(c.text.split()) <= 80, c.chunk_id  # keeps chunks small for MiniLM


def test_tricky_versions_exist():
    assert DOCS["refund-policy-v2"].status == "retired"
    assert DOCS["refund-policy-v3"].status == "current"
    assert "2026-10-15" in DOCS["refund-policy-v3"].effective_date


def test_planted_citations_resolve():
    for s in SCENARIOS:
        for cite in s["expected"]["citations"]:
            doc = DOCS[cite["doc_id"]]
            assert cite["section"] in {c.section for c in doc.clauses}, (s["id"], cite)


def test_policies_agree_with_risk_rules():
    text = {c.chunk_id: c.text for c in load_clauses()}
    assert f"{int(risk_policy.AGENT_APPROVAL_LIMIT):,}" in text["approval-authority-matrix#1.1"]
    assert f"{int(risk_policy.MANAGER_APPROVAL_LIMIT):,}" in text["approval-authority-matrix#1.2"]
    assert f"{int(risk_policy.MANAGER_APPROVAL_LIMIT):,}" in text["escalation-matrix#1.3"]
    fraud = text["fraud-and-abuse-guidelines#1.1"]
    assert f"{risk_policy.REPEAT_REFUND_MAX} or more" in fraud
    assert f"{risk_policy.REPEAT_REFUND_WINDOW_DAYS}-day" in fraud
    assert f"{risk_policy.APPROVAL_TTL_HOURS} hours" in text["approval-authority-matrix#2.1"]
