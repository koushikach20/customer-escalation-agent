PYTHON ?= python

.PHONY: test lint seed

test:
	$(PYTHON) -m pytest -q

lint:
	$(PYTHON) -m ruff check .

seed:
	$(PYTHON) -m domain.refunds.mock_backend.seed --db domain/refunds/mock_backend/mock.db
