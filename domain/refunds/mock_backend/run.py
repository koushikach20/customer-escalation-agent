"""Run the mock enterprise backend with Uvicorn."""

import uvicorn

from core.config import Settings
from domain.refunds.mock_backend.api import create_app
from domain.refunds.mock_backend.seed import build


def main() -> None:
    """Load settings, seed a missing database, and start serving."""
    settings = Settings.from_env()
    db_path = settings.mock_backend_db
    app = create_app(db_path, settings)
    if not db_path.exists():
        db_path.parent.mkdir(parents=True, exist_ok=True)
        build(db_path)
    uvicorn.run(app, host="0.0.0.0", port=8001)


if __name__ == "__main__":
    main()
