"""Parse the policy markdown files into clause-level records.

One clause = one retrieval chunk (short enough for MiniLM), carrying the
metadata the retriever and the citation check need.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

POLICY_DIR = Path(__file__).parent / "policies"
_CLAUSE = re.compile(r"^(\d+\.\d+)\s+(.+)$")
_HEADING = re.compile(r"^##\s+(\d+)\.\s+(.+)$")


@dataclass(frozen=True)
class Clause:
    doc_id: str
    section: str      # e.g. "2.1"
    heading: str      # e.g. "Eligibility windows"
    text: str
    version: str
    status: str       # current | retired
    effective_date: str

    @property
    def chunk_id(self) -> str:
        return f"{self.doc_id}#{self.section}"


@dataclass(frozen=True)
class PolicyDoc:
    doc_id: str
    title: str
    version: str
    status: str
    effective_date: str
    clauses: tuple[Clause, ...]


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        raise ValueError("policy file must start with front matter")
    head, _, body = text[4:].partition("\n---\n")
    meta = {}
    for line in head.splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip().strip('"')
    return meta, body


def parse_policy(path: Path) -> PolicyDoc:
    meta, body = _front_matter(path.read_text())
    required = {"doc_id", "title", "version", "status", "effective_date"}
    missing = required - meta.keys()
    if missing:
        raise ValueError(f"{path.name}: missing front matter {sorted(missing)}")
    clauses, heading = [], ""
    for line in body.splitlines():
        h = _HEADING.match(line)
        if h:
            heading = h.group(2)
            continue
        c = _CLAUSE.match(line)
        if c:
            clauses.append(Clause(meta["doc_id"], c.group(1), heading, c.group(2),
                                  meta["version"], meta["status"], meta["effective_date"]))
    return PolicyDoc(meta["doc_id"], meta["title"], meta["version"], meta["status"],
                     meta["effective_date"], tuple(clauses))


def load_policies(directory: Path = POLICY_DIR) -> list[PolicyDoc]:
    return [parse_policy(p) for p in sorted(directory.glob("*.md"))]


def load_clauses(directory: Path = POLICY_DIR) -> list[Clause]:
    return [c for d in load_policies(directory) for c in d.clauses]
