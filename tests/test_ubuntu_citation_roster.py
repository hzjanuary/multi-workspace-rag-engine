"""Read-only fixtures for the two same-run citation slots of the 41-case roster."""

import json
from pathlib import Path

import pytest

from scripts.ubuntu_independent_evidence import validated_case_roster

HISTORY = (
    Path(__file__).resolve().parents[1] / "docs/release/evidence/final-independent-acceptance.json"
)


@pytest.fixture
def historical_run():
    return json.loads(HISTORY.read_text())["sanitized_public_consumption_receipt"]["execution"]


def test_real_hosted_receipt_projects_41_cases_and_only_citation_hashes(historical_run):
    public, bindings = validated_case_roster(historical_run)
    assert len(public) == 41
    assert public[:13] == historical_run["checks"][:13]
    assert public[15:] == historical_run["checks"][15:]
    assert [case["name"] for case in public[13:15]] == [
        "persisted authorized citation #1",
        "persisted authorized citation #2",
    ]
    assert [entry["ordinal"] for entry in bindings] == [1, 2]
    assert len({entry["binding_sha256"] for entry in bindings}) == 2
    exported = json.dumps({"cases": public, "citation_bindings": bindings})
    for match in historical_run["search_results"]["matches"]:
        assert match["id"] not in exported
        assert match["citation"] not in exported
        assert match["excerpt"] not in exported


def test_different_ids_can_bind_only_when_the_entire_same_run_evidence_agrees(historical_run):
    # Inert derivative of the actual hosted receipt, not a claim that this run happened.
    first = historical_run["search_results"]["matches"][0]
    second = historical_run["search_results"]["matches"][1]
    replacement = (
        json.dumps(historical_run).replace(first["id"], "1" * 32).replace(second["id"], "2" * 32)
    )
    new_public, new_bindings = validated_case_roster(json.loads(replacement))
    old_public, old_bindings = validated_case_roster(historical_run)
    assert new_public == old_public
    assert new_bindings != old_bindings


@pytest.mark.parametrize("change", ["missing", "swapped", "duplicate", "foreign", "failed"])
def test_rejects_bad_exact_case_rows(historical_run, change):
    checks = historical_run["checks"]
    if change == "missing":
        del checks[13]
    elif change == "swapped":
        checks[13], checks[14] = checks[14], checks[13]
    elif change == "duplicate":
        checks[14] = checks[13].copy()
    elif change == "foreign":
        checks[13]["name"] = "persisted authorized citation " + "e" * 32
    else:
        checks[13]["status"] = "FAIL"
    with pytest.raises(ValueError, match="incomplete, different or unsuccessful"):
        validated_case_roster(historical_run)


def test_rejects_an_unknown_static_case(historical_run):
    historical_run["checks"][16]["name"] = "unrecognized case"
    with pytest.raises(ValueError, match="incomplete, different or unsuccessful"):
        validated_case_roster(historical_run)


def test_rejects_missing_search_evidence(historical_run):
    historical_run["search_results"]["matches"].pop()
    with pytest.raises(ValueError, match="two ranked hits"):
        validated_case_roster(historical_run)


def test_rejects_reordered_restart_evidence(historical_run):
    historical_run["api_restart"]["after"]["search"]["matches"].reverse()
    with pytest.raises(ValueError, match="ordered citations"):
        validated_case_roster(historical_run)


def test_rejects_duplicate_search_citations(historical_run):
    hits = historical_run["search_results"]["matches"]
    hits[1] = hits[0].copy()
    with pytest.raises(ValueError, match="two distinct hits"):
        validated_case_roster(historical_run)


def test_rejects_foreign_namespace_even_if_case_name_is_unchanged(historical_run):
    hit = historical_run["search_results"]["matches"][0]
    _, document, chunk = hit["citation"].split(":")
    hit["citation"] = f"{'e' * 32}:{document}:{chunk}"
    with pytest.raises(ValueError, match="same synthetic workspace"):
        validated_case_roster(historical_run)


def test_rejects_agreeing_but_unpersisted_hit_ids(historical_run):
    # The case list and all three search observations agree, but native
    # persisted chunk evidence must independently contain those identifiers.
    changed = "d" * 32
    for search in [
        historical_run["search_results"],
        historical_run["api_restart"]["before"]["search"],
        historical_run["api_restart"]["after"]["search"],
    ]:
        hit = search["matches"][0]
        workspace, document, _ = hit["citation"].split(":")
        hit.update(id=changed, citation=f"{workspace}:{document}:{changed}")
    historical_run["checks"][13]["name"] = "persisted authorized citation " + changed
    with pytest.raises(ValueError, match="observed workspace document and chunk"):
        validated_case_roster(historical_run)
