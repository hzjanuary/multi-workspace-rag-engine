"""Proposed evidence projection, not an activation or authorization mechanism."""

import argparse
import datetime as dt
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs/release/evidence"
HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def identity(digest, pattern):
    return isinstance(digest, str) and bool(pattern.fullmatch(digest))


def expected_cases():
    # This old receipt supplies only names/order, never identity, status or authorization.
    historic = json.loads((EVIDENCE / "final-independent-acceptance.json").read_text())
    return [
        e["name"] for e in historic["sanitized_public_consumption_receipt"]["execution"]["checks"]
    ]


def project(raw, proof, source, run_id):
    require(identity(source, HEX40), "invalid reviewed source SHA")
    require(isinstance(run_id, int) and run_id > 0, "invalid independent hosted run ID")
    require(
        proof["run_id"] == run_id
        and proof["source_sha"] == source
        and proof["runner"] == "github-hosted"
        and proof["architecture"] == "X64",
        "image checks not bound to the independent hosted run",
    )
    require(
        raw["source_sha"] == source and raw["result"] == "PASS" and not raw.get("prior_attempts"),
        "independent execution failed, resumed or wrong source",
    )
    model = json.loads((EVIDENCE / "model-acquisition.json").read_text())
    require(raw["model"] == model, "reviewed Apache CPU model sizes/digests do not match")
    cases = expected_cases()
    require(len(cases) == len(set(cases)) == 41, "invalid historical check roster")
    require(
        raw["checks"] == [{"name": case, "status": "PASS"} for case in cases],
        "incomplete, different or unsuccessful independent cases",
    )
    archive = {}
    for variant in ("core", "qdrant"):
        item = proof["images"][variant]
        verify_id = raw["image_id" if variant == "core" else "qdrant_image_id"]
        require(
            verify_id == item["image_id"]
            and verify_id.startswith("sha256:")
            and identity(verify_id.removeprefix("sha256:"), HEX64)
            and identity(item["archive_sha256"], HEX64),
            "runner image does not match same-run measured archive",
        )
        require(
            item["scan_exit"] == 0
            and item["severity"] == "HIGH,CRITICAL"
            and item["inventory_check"] == "PASS"
            and item["ubuntu_packages"] >= 90
            and item["language_packages"] == {"core": 39, "qdrant": 758}[variant],
            "incomplete or unsuccessful strict archive scan",
        )
        db_updated = dt.datetime.fromisoformat(item["trivy_db_updated_at"])
        scan_time = dt.datetime.fromisoformat(item["scan_completed_at"])
        require(
            dt.timedelta(minutes=-5) <= scan_time - db_updated <= dt.timedelta(hours=48),
            "missing fresh archive scan database",
        )
        archive[variant] = {
            key: item[key]
            for key in (
                "image_id",
                "archive_sha256",
                "trivy_db_updated_at",
                "scan_completed_at",
                "ubuntu_packages",
                "language_packages",
            )
        }
    return {
        "source_sha": source,
        "run_id": run_id,
        "model": model,
        "images": archive,
        "cases": raw["checks"],
        "result": "PASS",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("raw", type=Path)
    parser.add_argument("same_run_proof", type=Path)
    parser.add_argument("expected_source")
    parser.add_argument("expected_run_id", type=int)
    args = parser.parse_args()
    evidence = project(
        json.loads(args.raw.read_text()),
        json.loads(args.same_run_proof.read_text()),
        args.expected_source,
        args.expected_run_id,
    )
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
