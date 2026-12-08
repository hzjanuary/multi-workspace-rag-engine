"""Proposed evidence projection, not an activation or authorization mechanism."""

import argparse
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs/release/evidence"
HEX32 = re.compile(r"[0-9a-f]{32}")
HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
CITATION_PREFIX = "persisted authorized citation "
CITATION_SLOTS = (13, 14)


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


def citation_binding(hit):
    cited = hit["citation"].split(":")
    require(len(cited) == 3 and all(identity(v, HEX32) for v in cited), "invalid citation identity")
    workspace, document, chunk = cited
    require(
        (document, chunk) == (hit["document"], hit["id"])
        and hit.get("workspace", workspace) == workspace,
        "citation identity does not match its hit",
    )
    return workspace, document, chunk


def validated_case_roster(raw):
    cases = expected_cases()
    require(len(cases) == len(set(cases)) == 41, "invalid historical check roster")
    slots = tuple(i for i, name in enumerate(cases) if name.startswith(CITATION_PREFIX))
    require(
        slots == CITATION_SLOTS
        and all(identity(cases[i].removeprefix(CITATION_PREFIX), HEX32) for i in slots),
        "unexpected historical citation slots",
    )
    search = raw["search_results"]
    require(
        search["status"] == "matched" and len(search["matches"]) == 2, "two ranked hits required"
    )
    ranked = [citation_binding(hit) for hit in search["matches"]]
    require(
        ranked[0][0] == ranked[1][0] and ranked[0][2] != ranked[1][2],
        "citations must be two distinct hits in the same synthetic workspace",
    )
    observed = raw["api_restart"]
    for phase in ("before", "after"):
        snapshot = observed[phase]
        matched = snapshot["search"]
        require(
            snapshot["search_http_status"] == 200
            and matched["status"] == "matched"
            and [citation_binding(hit) for hit in matched["matches"]] == ranked,
            "ordered citations do not match before and after restart",
        )
        documents = {(doc["workspace"], doc["id"]) for doc in snapshot["documents"]}
        chunks = {
            (entry["workspace"], entry["document"], entry["id"]) for entry in snapshot["chunks"]
        }
        require(
            all(binding in chunks and binding[:2] in documents for binding in ranked),
            "citation is not bound to the observed workspace document and chunk",
        )
    for slot, binding in zip(slots, ranked, strict=True):
        cases[slot] = CITATION_PREFIX + binding[2]
    require(
        raw["checks"] == [{"name": case, "status": "PASS"} for case in cases],
        "incomplete, different or unsuccessful independent cases",
    )
    public = [{"name": case, "status": "PASS"} for case in cases]
    fingerprints = []
    for ordinal, (slot, binding) in enumerate(zip(slots, ranked, strict=True), start=1):
        public[slot]["name"] = f"{CITATION_PREFIX}#{ordinal}"
        fingerprints.append(
            {
                "ordinal": ordinal,
                "binding_sha256": hashlib.sha256(":".join(binding).encode("ascii")).hexdigest(),
            }
        )
    return public, fingerprints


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
    cases, fingerprints = validated_case_roster(raw)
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
        "cases": cases,
        "citation_bindings": fingerprints,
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
