# Project 12 – Customer Escalation & Refund Resolver

## Data and golden set (items 6 and 7)

```bash
pip install pydantic pytest
python -m domain.refunds.mock_backend.seed --db domain/refunds/mock_backend/mock.db   # seed the mock backend
python -m pytest -q                                                                  # contracts, data and policy tests
```

| Path | What it is |
|---|---|
| `domain/refunds/mock_backend/schema.sql` | SQLite schema of the simulated company systems |
| `domain/refunds/mock_backend/seed.py` | Deterministic seed (fixed date 2026-11-16, seed 42) with planted rows |
| `domain/refunds/mock_backend/repository.py` | Reads rows into the domain contracts; the mock API will wrap this |
| `domain/refunds/policies/*.md` | 18 policy documents, one numbered clause per retrieval chunk |
| `domain/refunds/policy_loader.py` | Parses policy files into clauses with metadata |
| `domain/refunds/data/planted_scenarios.json` | 11 planted scenarios (S1 to S11) with expected outcomes |
| `domain/refunds/data/golden_set.json` | 47-case golden evaluation set (S1 to S11 plus G12 to G47) |
| `domain/refunds/golden.py` | Golden-set models, loader and a database precondition checker |
| `tools/build_golden_set.py` | Regenerates `golden_set.json` |
