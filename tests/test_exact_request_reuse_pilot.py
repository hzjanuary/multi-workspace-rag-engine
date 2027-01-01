"""Regression replay checks independent of retrieval/provider dependencies."""

import json
import unittest
from dataclasses import replace

from scripts.exact_request_reuse_pilot import (
    ABSTAIN,
    Answer,
    Archive,
    Decoder,
    canonical,
    cases,
    run,
    score,
)


class ExactRequestReuseTests(unittest.TestCase):
    def setUp(self):
        self.req = cases()[0].old
        self.decoder = Decoder()
        self.answer = self.decoder(self.req)
        self.archive = Archive()
        self.archive.record(self.req, self.answer)

    def change_payload(self, fn):
        payload = json.loads(self.req.payload)
        fn(payload)
        return replace(self.req, payload=canonical(payload))

    def test_crossed_design_and_full_equivalence(self):
        result = run()
        self.assertEqual(result["cases"], 12)
        self.assertEqual(result["archive_calls"], 12)
        self.assertEqual(result["fresh_post_update_calls"], 12)
        self.assertEqual(result["reuse_post_update_calls"], 6)
        self.assertEqual(result["saved_stub_calls"], 6)
        self.assertEqual(result["historical_correct"], 12)
        self.assertEqual(result["fresh_correct"], 8)
        self.assertEqual(result["false_abstentions"], 1)
        self.assertEqual(result["missed_abstentions"], 1)
        self.assertEqual(result["stale_supported_citations"], 3)
        self.assertEqual(result["supported_factual_citations"], 8)
        self.assertEqual(result["reuse_correct"], 8)
        self.assertEqual(result["fresh_regressions"], 4)
        self.assertEqual(result["reuse_regressions"], 4)
        self.assertTrue(result["equivalent_outputs_scores_and_regressions"])
        self.assertEqual(len({row.name for row in cases()}), 12)
        self.assertEqual(len({row.old.payload for row in cases()}), 12)
        for changed_req in False, True:
            for changed_gold in False, True:
                selected = [
                    row
                    for row in result["rows"]
                    if row["request_changed"] == changed_req and row["gold_changed"] == changed_gold
                ]
                self.assertEqual(len(selected), 3)
                self.assertTrue(all(row["reused"] == (not changed_req) for row in selected))

    def test_stale_but_valid_citations_are_rescored(self):
        rows = {row["case"]: row for row in run()["rows"]}
        for case in "stale-warranty", "stale-withdrawn", "updated-stale-first":
            row = rows[case]
            self.assertTrue(row["replay_score"]["citation_supported_in_request"])
            self.assertFalse(row["replay_score"]["current_reference_match"])
            self.assertTrue(row["replay_regression"])
        self.assertTrue(rows["stale-warranty"]["reused"])
        self.assertFalse(rows["updated-stale-first"]["reused"])

    def test_abstention_is_rescored(self):
        rows = {row["case"]: row for row in run()["rows"]}
        self.assertTrue(rows["stale-absence"]["replay_score"]["abstained"])
        self.assertFalse(rows["stale-absence"]["replay_score"]["correct"])
        self.assertTrue(rows["stale-withdrawn"]["replay_score"]["expected_abstention"])
        self.assertFalse(rows["stale-withdrawn"]["replay_score"]["abstained"])
        self.assertTrue(rows["revoked-cancellation"]["replay_score"]["correct"])
        self.assertIsNone(
            rows["revoked-cancellation"]["replay_score"]["citation_supported_in_request"]
        )

    def test_unchanged_request_reuses_without_decoder(self):
        self.assertEqual(self.archive.lookup(self.req), self.answer)
        self.assertEqual(self.decoder.calls, 1)

    def test_scope_components_each_force_miss(self):
        for field in "tenant", "workspace", "principal", "authorization_snapshot":
            with self.subTest(field=field):
                revised = replace(self.req, **{field: "different-scope"})
                self.assertIsNone(self.archive.lookup(revised))
                self.assertEqual(self.req.payload, revised.payload)

    def test_changed_permitted_evidence_forces_miss(self):
        revised = self.change_payload(
            lambda p: p["messages"][1]["content"]["permitted_evidence"][0].update(value="7 ngày")
        )
        self.assertIsNone(self.archive.lookup(revised))
        self.assertNotEqual(self.decoder(revised), self.answer)

    def test_ordered_evidence_forces_miss_even_if_output_same(self):
        case = next(row for row in cases() if row.name == "reordered-shipping")
        self.archive.record(case.old, self.decoder(case.old))
        self.assertIsNone(self.archive.lookup(case.current))
        self.assertEqual(self.decoder(case.current), self.decoder(case.old))

    def test_withdrawn_evidence_never_replays_old_answer(self):
        case = next(row for row in cases() if row.name == "revoked-cancellation")
        self.archive.record(case.old, self.decoder(case.old))
        self.assertIsNone(self.archive.lookup(case.current))
        self.assertEqual(self.decoder(case.current), ABSTAIN)

    def test_nondeterministic_or_unknown_inputs_fail_closed(self):
        for mutate in (
            lambda p: p["settings"].update(temperature=0.5),
            lambda p: p["settings"].update(seed=1),
            lambda p: p["settings"].update(temperature=False),
            lambda p: p.update(model="different-version"),
            lambda p: p.update(backend="different-backend"),
            lambda p: p.update(tools=[{"name": "search"}]),
            lambda p: p.update(tool_results=["external context"]),
            lambda p: p.update(hidden_context="changed"),
            lambda p: p["messages"].reverse(),
            lambda p: p["messages"][0].update(content="new instruction"),
        ):
            revised = self.change_payload(mutate)
            with self.assertRaises(ValueError):
                self.archive.lookup(revised)
            with self.assertRaises(ValueError):
                self.decoder(revised)
        self.assertEqual(self.decoder.calls, 1)

    def test_conflicting_archive_output_rejected(self):
        with self.assertRaises(ValueError):
            self.archive.record(self.req, ABSTAIN)

    def test_cache_digest_hit_is_not_full_key_match(self):
        digest = next(iter(self.archive.entries))
        self.archive.entries[digest] = (b"wrong-full-key", self.answer)
        self.assertIsNone(self.archive.lookup(self.req))

    def test_scorer_rejects_fabricated_or_unsupported_citations(self):
        for output in [
            Answer(self.answer.value, "fabricated"),
            Answer("7 ngày", self.answer.citation),
        ]:
            scored = score(self.req, output, output)
            self.assertFalse(scored["citation_supported_in_request"])
            self.assertFalse(scored["correct"])

    def test_archive_misses_are_not_inserted_during_replay(self):
        case = next(row for row in cases() if row.name == "updated-limit")
        self.archive.record(case.old, self.decoder(case.old))
        self.assertIsNone(self.archive.lookup(case.current))
        self.decoder(case.current)
        self.assertIsNone(self.archive.lookup(case.current))


if __name__ == "__main__":
    unittest.main()
