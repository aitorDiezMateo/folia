"""Build the standalone Folia Python sidecar that ships inside the Tauri installers.

It is a folder, not a single file. A single file unpacks 300 MB into the temporary folder on every
start, which takes over ten seconds, and leaves them there when the app closes.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BINARIES_DIR = REPO_ROOT / "src-tauri" / "binaries"
WORK_DIR = REPO_ROOT / "build" / "pyinstaller"
NAME = "folia-sidecar"
ENTRY_SCRIPT = REPO_ROOT / "backend" / "sidecar_entry.py"


def main() -> int:
    BINARIES_DIR.mkdir(parents=True, exist_ok=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--clean",
        "--noconfirm",
        "--console",
        "--name",
        NAME,
        "--distpath",
        str(BINARIES_DIR),
        "--workpath",
        str(WORK_DIR),
        "--specpath",
        str(WORK_DIR),
        "--paths",
        str(REPO_ROOT),
        "--add-data",
        f"{REPO_ROOT / 'backend' / 'mcp' / 'icon.png'}{os.pathsep}backend/mcp",
        "--collect-all",
        "onnxruntime",
        "--collect-all",
        "tokenizers",
        "--exclude-module",
        "onnxruntime.quantization",
        "--exclude-module",
        "onnxruntime.transformers",
        "--exclude-module",
        "onnxruntime.tools",
        "--collect-all",
        "pymupdf",
        "--collect-all",
        "pymupdf4llm",
        "--collect-data",
        "mcp",
        "--collect-submodules",
        "mcp.server",
        "--collect-submodules",
        "mcp.shared",
        "--collect-submodules",
        "mcp.types",
        "--exclude-module",
        "mcp.cli",
        "--collect-submodules",
        "sse_starlette",
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "sklearn.cluster._kmeans",
        "--hidden-import",
        "sklearn.utils._typedefs",
        "--hidden-import",
        "sklearn.neighbors._partition_nodes",
        "--hidden-import",
        "scipy.special.cython_special",
        "--hidden-import",
        "backend.main",
        "--hidden-import",
        "backend.api.routes",
        "--hidden-import",
        "backend.agent.routes",
        "--hidden-import",
        "backend.agent.a2a",
        "--hidden-import",
        "backend.mcp.server",
        "--collect-submodules",
        "backend.research",
        "--collect-submodules",
        "backend.rag",
        str(ENTRY_SCRIPT),
    ]
    print(" ".join(cmd))
    subprocess.run(cmd, check=True, cwd=str(REPO_ROOT))

    folder = BINARIES_DIR / NAME
    program = folder / (f"{NAME}.exe" if sys.platform == "win32" else NAME)
    if not program.is_file():
        print(f"ERROR: expected sidecar program missing at {program}", file=sys.stderr)
        return 1
    size_mb = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) / (1024 * 1024)
    print(f"Built sidecar successfully: {folder} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
