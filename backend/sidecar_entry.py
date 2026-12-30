"""Standalone PyInstaller entrypoint for the Folia FastAPI sidecar."""

from __future__ import annotations

import multiprocessing


def main() -> None:
    multiprocessing.freeze_support()
    import uvicorn

    from backend.config import settings
    from backend.main import app

    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
