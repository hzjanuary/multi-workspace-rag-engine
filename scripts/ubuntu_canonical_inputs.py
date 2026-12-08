"""Record exact inputs and verify default entrypoints retain the reviewed recipes."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECIPES = "docs/release/ubuntu-images"
LICENSE = RECIPES + "/licenses/qdrant-v1.20.3-LICENSE.txt"
CORE_ALIAS = (
    b"\n# Preserve docker build . as the Core image, without adding runtime files/layers.\n"
    b"FROM core AS default-core\n"
)
ALLOWED_CONTEXT = {
    "!pyproject.toml",
    "!uv.lock",
    "!rag_core/",
    "!rag_core/*.py",
    "!LICENSE",
    "!NOTICE",
    "!app.py",
    "!" + LICENSE,
}


def verify(root):
    def raw(filename):
        return (root / filename).read_bytes()

    python_variants = raw(RECIPES + "/core-ui.dockerfile.txt")
    pairs = {
        "Dockerfile": python_variants + CORE_ALIAS,
        "Dockerfile.ui": python_variants,
        "Dockerfile.qdrant": raw(RECIPES + "/qdrant.dockerfile.txt"),
    }
    for filename, expected in pairs.items():
        if raw(filename) != expected:
            raise ValueError(f"canonical {filename} diverges from the reviewed Ubuntu recipe")
    ignore_lines = raw(".dockerignore").decode().splitlines()
    if ignore_lines[0] != "**" or {x for x in ignore_lines if x.startswith("!")} != ALLOWED_CONTEXT:
        raise ValueError("canonical Docker context allowlist changed")
    checked = [
        *pairs,
        RECIPES + "/core-ui.dockerfile.txt",
        RECIPES + "/qdrant.dockerfile.txt",
        LICENSE,
        ".dockerignore",
        "docker-compose.yml",
        "docker-compose.ui.yml",
        "pyproject.toml",
        "requirements.txt",
        "uv.lock",
    ]
    return {name: hashlib.sha256(raw(name)).hexdigest() for name in checked}


if __name__ == "__main__":
    print(json.dumps({"platform": "linux/amd64", "inputs": verify(ROOT)}, indent=2))
