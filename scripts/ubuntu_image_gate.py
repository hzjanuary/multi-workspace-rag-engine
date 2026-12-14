"""Fail-closed inventory and provenance for an exact Ubuntu candidate image."""

import argparse
import datetime as dt
import json
import re
import subprocess
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def packages(rows):
    return {
        (canonicalize_name(package["Name"]), package["Version"])
        for row in rows
        for package in row.get("Packages") or []
    }


def expected_python(requirements):
    result = set()
    for line in requirements.read_text().splitlines():
        if line and not line.startswith(("#", " ", "--")):
            requirement = Requirement(line.rstrip(" " + chr(92)))
            if requirement.marker is None or requirement.marker.evaluate():
                specs = list(requirement.specifier)
                require(len(specs) == 1 and specs[0].operator == "==", "expected exact Python pin")
                result.add((canonicalize_name(requirement.name), specs[0].version))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    result.add((canonicalize_name(project["name"]), project["version"]))
    require(len(result) >= 35, "missing expected frozen Python package inventory")
    return result


def verify(variant, evidence, requirements, expected_image, archive_sha):
    def read(filename):
        return json.loads((evidence / filename).read_text())

    source = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    inspected = read("image-inspect.json")[0]
    report = read("image-vulnerabilities.json")
    metadata = report["Metadata"]
    require(
        bool(re.fullmatch(r"sha256:[0-9a-f]{64}", expected_image))
        and expected_image == inspected["Id"] == metadata["ImageID"],
        "Trivy/image inspect target does not match exact built image",
    )
    require(bool(re.fullmatch(r"[0-9a-f]{64}", archive_sha)), "invalid archive digest")
    require(inspected["Os"] == "linux" and inspected["Architecture"] == "amd64", "amd64 required")
    require(inspected["Config"]["User"] == "10001:10001", "unexpected runtime identity")
    require(
        inspected["Config"]["Labels"]["org.opencontainers.image.revision"] == source,
        "image is not bound to the checked out source",
    )
    require(
        metadata["OS"]["Family"] == "ubuntu" and metadata["OS"]["Name"] == "24.04",
        "Ubuntu 24.04 not recognized",
    )
    db = read("trivy-db.json")
    updated = dt.datetime.fromisoformat(db["UpdatedAt"])
    age = dt.datetime.now(dt.UTC) - updated
    require(dt.timedelta(minutes=-5) <= age <= dt.timedelta(hours=48), "stale scanner database")

    evidence_targets = report["Results"]
    os_rows = [row for row in evidence_targets if row.get("Class") == "os-pkgs"]
    os_packages = packages(os_rows)
    os_names = {name for name, _ in os_packages}
    require(len(os_rows) == 1 and len(os_packages) >= 90, "OS inventory is absent or incomplete")
    require(
        {"bash", "libc6", "libc-bin", "ubuntu-keyring", "ca-certificates"} <= os_names,
        "missing native runtime dependencies",
    )

    def package_version(name):
        matches = [
            (package["Version"], package.get("Release"))
            for row in os_rows
            for package in row["Packages"]
            if canonicalize_name(package["Name"]) == name
        ]
        require(len(matches) == 1, f"unexpected {name} package count")
        return matches[0]

    require(
        package_version("libc6") == ("2.39", "0ubuntu8.13")
        and package_version("libc-bin") == ("2.39", "0ubuntu8.13"),
        "runtime libc pin differs",
    )
    require(
        not any(row.get("Type") in {"node-pkg", "npm", "yarn", "pnpm"} for row in evidence_targets),
        "unexpected Node dependencies in candidate",
    )
    if variant == "qdrant":
        lang_rows = [row for row in evidence_targets if row.get("Type") == "cargo"]
        require(
            len(lang_rows) == 1 and lang_rows[0]["Target"] == "qdrant/qdrant.spdx.json",
            "exact upstream Cargo SPDX missing",
        )
        require(
            any(
                (package["Name"], package["Version"], package.get("Release"))
                == ("libunwind8", "1.6.2", "3build1.1")
                for row in os_rows
                for package in row["Packages"]
            ),
            "runtime libunwind pin differs",
        )
        require(len(packages(lang_rows)) == 758, "exact upstream image Cargo coverage differs")
        source_rows = [
            row
            for row in read("cargo-lock-vulnerabilities.json")["Results"]
            if row.get("Type") == "cargo"
        ]
        locked_packages = packages(source_rows)
        require(
            len(source_rows) == 1 and len(locked_packages) == 920, "upstream Cargo lock incomplete"
        )
        require(
            packages(lang_rows) <= locked_packages, "upstream SPDX differs from signed-tag lock"
        )
        require(
            not any(row.get("Vulnerabilities") for row in source_rows), "upstream Cargo lock fails"
        )
    else:
        lang_rows = [row for row in evidence_targets if row.get("Type") == "python-pkg"]
        require(
            bool(lang_rows) and requirements is not None, "missing Python source or image inventory"
        )
        require(
            packages(lang_rows) == expected_python(requirements),
            "Python image package inventory differs from evaluated frozen lock",
        )
    require(
        not any(row.get("Vulnerabilities") for row in evidence_targets), "Ubuntu image scan fails"
    )
    return {
        "variant": variant,
        "source_sha": source,
        "image_id": expected_image,
        "archive_sha256": archive_sha,
        "ubuntu_packages": len(os_packages),
        "language_packages": len(packages(lang_rows)),
        "trivy_db_updated_at": db["UpdatedAt"],
        "severity": "HIGH,CRITICAL",
        "inventory_check": "PASS",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("variant", choices=["core", "ui", "qdrant"])
    parser.add_argument("evidence", type=Path)
    parser.add_argument("expected_image")
    parser.add_argument("archive_sha")
    parser.add_argument("--requirements", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(**vars(args)), indent=2))


if __name__ == "__main__":
    main()
