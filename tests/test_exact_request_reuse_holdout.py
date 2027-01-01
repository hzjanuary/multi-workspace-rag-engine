"""Frozen held-out workload and archive isolation checks."""

import unicodedata
import unittest

from scripts.exact_request_reuse_holdout import heldout_cases, run
from scripts.exact_request_reuse_pilot import cases, validated_content

# Fixed after declaring the input set, before evaluating changes to v1.
FIXTURE_SHA = "2616e6345fd3b7c1d38a82a3dff1b5d5fc439e68b8e78868ee1223cb3548f545"


class HeldoutReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = run()

    def test_frozen_fixture_and_subject_disjointness(self):
        self.assertEqual(self.report["fixture_sha256"], FIXTURE_SHA)
        old_subjects = {validated_content(case.old)["subject"] for case in cases()}
        heldout_subjects = {validated_content(case.old)["subject"] for case in heldout_cases()}
        self.assertEqual(len(heldout_subjects), 20)
        self.assertFalse(old_subjects & heldout_subjects)

    def test_varied_workload_calls_and_regressions(self):
        expected = {
            "cold": (15, 15, 14, 1),
            "mixed": (20, 15, 16, 4),
            "burst": (20, 4, 12, 8),
            "warm": (34, 4, 15, 19),
            "burst-reversed": (20, 4, 12, 8),
        }
        for name, (fresh, replay, correct, regressions) in expected.items():
            with self.subTest(trace=name):
                trace = self.report["traces"][name]
                self.assertEqual(trace["fresh_calls"], fresh)
                self.assertEqual(trace["replay_calls"], replay)
                self.assertEqual(trace["saved_stub_calls"], fresh - replay)
                self.assertEqual(trace["fresh_correct"], correct)
                self.assertEqual(trace["replay_correct"], correct)
                self.assertEqual(trace["fresh_regressions"], regressions)
                self.assertEqual(trace["replay_regressions"], regressions)
                self.assertEqual(trace["historical_correct"], 20)
                self.assertTrue(trace["frozen_archive"])
                self.assertEqual(trace["hit_errors"], 0)
                self.assertEqual(trace["equivalence_errors"], 0)

    def test_order_and_repeated_misses(self):
        traces = self.report["traces"]
        forward, backward = traces["burst"], traces["burst-reversed"]
        self.assertEqual(forward["rows"], backward["rows"][::-1])
        tenant_events = [r for r in forward["rows"] if r["case"] == "tenant"]
        self.assertEqual(len(tenant_events), 3)
        self.assertTrue(all(not r["hit"] for r in tenant_events))

    def test_separate_scope_fields_with_identical_payload(self):
        fixture = {case.name: case for case in heldout_cases()}
        rows = {row["case"]: row for row in self.report["traces"]["mixed"]["rows"]}
        for field in ("tenant", "workspace", "principal", "authorization_snapshot"):
            with self.subTest(field=field):
                self.assertEqual(fixture[field].old.payload, fixture[field].current.payload)
                self.assertFalse(rows[field]["hit"])
                self.assertEqual(rows[field]["fresh"], rows[field]["replay"])
                self.assertTrue(rows[field]["replay_score"]["correct"])

    def test_byte_identity_not_normalized(self):
        fixture = {case.name: case for case in heldout_cases()}
        rows = {row["case"]: row for row in self.report["traces"]["mixed"]["rows"]}
        for name, form in (("byte-difference", "NFKC"), ("unicode-difference", "NFC")):
            case = fixture[name]
            self.assertNotEqual(case.old.payload, case.current.payload)
            self.assertEqual(
                unicodedata.normalize(form, case.old.payload),
                unicodedata.normalize(form, case.current.payload),
            )
            self.assertFalse(rows[name]["hit"])

    def test_stale_and_abstention_errors_remain_visible(self):
        trace = self.report["traces"]["mixed"]
        rows = {row["case"]: row for row in trace["rows"]}
        self.assertEqual(trace["stale_supported_citations"], 3)
        self.assertEqual(trace["false_abstentions"], 1)
        self.assertEqual(trace["missed_abstentions"], 1)
        for name in ("gold-revised", "gold-withdrawn", "stale-first"):
            self.assertTrue(rows[name]["replay_score"]["citation_supported_in_request"])
            self.assertTrue(rows[name]["replay_regression"])
        self.assertTrue(rows["gold-added"]["replay_regression"])
        self.assertTrue(rows["gold-added"]["hit"])
        self.assertFalse(rows["revoke"]["hit"])
        self.assertTrue(rows["revoke"]["replay_score"]["correct"])
        self.assertFalse(rows["reorder-conflict"]["hit"])
        self.assertTrue(rows["reorder-conflict"]["replay_score"]["correct"])

    def test_citation_revision_fails_exact_reuse_even_when_value_same(self):
        row = next(
            item
            for item in self.report["traces"]["mixed"]["rows"]
            if item["case"] == "citation-version"
        )
        self.assertFalse(row["hit"])
        self.assertEqual(row["replay"]["value"], "25 nghìn đồng")
        self.assertTrue(row["replay"]["citation"].endswith("/v2"))
        self.assertTrue(row["replay_score"]["correct"])


if __name__ == "__main__":
    unittest.main()
