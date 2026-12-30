"""Build the standalone Folia Python sidecar binary for Tauri externalBin bundling."""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BINARIES_DIR = REPO_ROOT / "src-tauri" / "binaries"
WORK_DIR = REPO_ROOT / "build" / "pyinstaller"
ENTRY_SCRIPT = REPO_ROOT / "backend" / "sidecar_entry.py"


def detect_target_triple(explicit: str | None) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    try:
        out = subprocess.check_output(["rustc", "-vV"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            if line.startswith("host:"):
                return line.split(":", 1)[1].strip()
    except Exception:
        pass

    machine = platform.machine().lower()
    if sys.platform == "win32":
        return "aarch64-pc-windows-msvc" if "arm" in machine else "x86_64-pc-windows-msvc"
    if sys.platform == "darwin":
        return "aarch64-apple-darwin" if "arm" in machine else "x86_64-apple-darwin"
    return "aarch64-unknown-linux-gnu" if "arm" in machine else "x86_64-unknown-linux-gnu"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Folia standalone sidecar with PyInstaller.")
    parser.add_argument("--target", help="Rust target triple for Tauri externalBin naming.")
    args = parser.parse_args()

    triple = detect_target_triple(args.target)
    name = f"folia-sidecar-{triple}"
    BINARIES_DIR.mkdir(parents=True, exist_ok=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--clean",
        "--noconfirm",
        "--console",
        "--name",
        name,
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
    print(f"Building sidecar: {name}")
    print(" ".join(cmd))
    subprocess.run(cmd, check=True, cwd=str(REPO_ROOT))

    suffix = ".exe" if "windows" in triple else ""
    out_path = BINARIES_DIR / f"{name}{suffix}"
    if not out_path.is_file():
        print(f"ERROR: expected sidecar binary missing at {out_path}", file=sys.stderr)
        return 1
    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"Built sidecar successfully: {out_path} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
