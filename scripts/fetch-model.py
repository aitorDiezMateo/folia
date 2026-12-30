"""Download a search model into a folder, checking its checksums, to ship it with the installer.

    uv run --project backend python scripts/fetch-model.py [--model ID] [--to FOLDER]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend.rag.local_models import DEFAULT_MODEL, MODELS, ModelDownloader  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--model", choices=list(MODELS), default=DEFAULT_MODEL)
    parser.add_argument("--to", type=Path, default=REPO_ROOT / "src-tauri" / "models")
    args = parser.parse_args()
    fetcher = ModelDownloader()
    fetcher.download(args.model, root=args.to)
    if fetcher.error:
        print(f"ERROR: {fetcher.error}", file=sys.stderr)
        return 1
    print(f"{MODELS[args.model].label}: {fetcher.done_bytes / 1e6:.0f} MB in {args.to / args.model}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
