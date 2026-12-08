"""Offline tests for the one-shot GitHub marker's post-creation read."""

import copy
import datetime as dt
import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from scripts import ubuntu_independent_policy as policy

SHA = "9" * 40
NOW = dt.datetime.fromisoformat("2026-12-08T08:36:44+00:00")
MARKER_ID = 404123
RUN = {"GITHUB_RUN_ID": "2147483"}
EXACT_URL = policy.BASE_URL + f"check-runs/{MARKER_ID}"


def error(code, url=EXACT_URL):
    return urllib.error.HTTPError(url, code, "fixture only", {}, io.BytesIO())


def bound():
    return {
        "source_sha": SHA,
        "run_id": RUN["GITHUB_RUN_ID"],
        "owner_labeled_at": NOW.isoformat(),
        "expires_at": (NOW + dt.timedelta(minutes=45)).isoformat(),
    }


class ChecksAPI:
    def __init__(self, reads=(), already_consumed=False):
        self.reads = list(reads)
        self.already_consumed = already_consumed
        self.post_count = 0
        self.exact_get_count = 0
        self.record = None

    def __call__(self, route, value=None):
        if route.startswith(f"commits/{SHA}/check-runs?") and value is None:
            found = [{"id": MARKER_ID}] if self.already_consumed else []
            return {"check_runs": found, "total_count": len(found)}
        if route == "check-runs" and value is not None:
            self.post_count += 1
            if self.post_count != 1 or self.record is not None:
                raise AssertionError("reservation POST repeated")
            self.record = {
                **copy.deepcopy(value),
                "id": MARKER_ID,
                "app": {"slug": "github-actions"},
            }
            return {"id": MARKER_ID}
        if route == f"check-runs/{MARKER_ID}" and value is None:
            self.exact_get_count += 1
            if self.record is None:
                raise AssertionError("GET occurred without a persisted POST")
            effect = self.reads.pop(0) if self.reads else None
            if isinstance(effect, Exception):
                raise effect
            current = copy.deepcopy(self.record)
            return effect(current) if effect else current
        raise AssertionError(f"unexpected fixture API request {route}")


class TestMarkerReadAfterWrite(unittest.TestCase):
    def setUp(self):
        self.clock = NOW + dt.timedelta(seconds=25)
        self.sleeps = []

        def advance(seconds):
            self.sleeps.append(seconds)
            self.clock += dt.timedelta(seconds=seconds)

        clock = patch.object(policy, "utc_now", side_effect=lambda: self.clock)
        sleep = patch.object(policy.time, "sleep", side_effect=advance)
        clock.start()
        sleep.start()
        self.addCleanup(sleep.stop)
        self.addCleanup(clock.stop)

    def reserve(self, api):
        return policy.reserve_verified(api, SHA, RUN, bound())

    def test_persisted_post_then_404_then_visible(self):
        api = ChecksAPI(reads=[error(404)])
        receipt = self.reserve(api)
        self.assertEqual(receipt, dict(bound(), marker_id=MARKER_ID))
        self.assertEqual((api.post_count, api.exact_get_count, self.sleeps), (1, 2, [1]))

    def test_persistent_404_is_bounded_and_no_second_post(self):
        api = ChecksAPI(reads=[error(404) for _ in range(4)])
        with self.assertRaisesRegex(ValueError, "marker_not_visible"):
            self.reserve(api)
        self.assertEqual((api.post_count, api.exact_get_count, self.sleeps), (1, 4, [1, 2, 4]))

    def test_auth_server_and_unrelated_not_found_fail_immediately(self):
        for failure in (error(401), error(403), error(500), error(404, EXACT_URL + "0")):
            with self.subTest(code=failure.code, url=failure.geturl()):
                api = ChecksAPI(reads=[failure])
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    self.reserve(api)
                self.assertIs(caught.exception, failure)
                self.assertEqual((api.post_count, api.exact_get_count, self.sleeps), (1, 1, []))

    def test_malformed_wrong_id_app_and_wrong_scope_fail_without_retry(self):
        for mutate, expected_error in (
            (lambda _: [], ValueError),
            (lambda r: dict(r, id=MARKER_ID + 1), ValueError),
            (lambda r: dict(r, id=str(MARKER_ID)), ValueError),
            (lambda r: dict(r, app={"slug": "not-github-actions"}), ValueError),
            (lambda r: dict(r, head_sha="0" * 40), ValueError),
            (lambda r: dict(r, external_id="cpuu1:999"), ValueError),
            (lambda r: dict(r, output={"summary": "{}"}), ValueError),
            (lambda r: dict(r, output={"summary": "{"}), json.JSONDecodeError),
        ):
            with self.subTest(mutation=mutate):
                api = ChecksAPI(reads=[mutate])
                with self.assertRaises(expected_error):
                    self.reserve(api)
                self.assertEqual((api.post_count, api.exact_get_count, self.sleeps), (1, 1, []))

    def test_reservation_deadline_prevents_even_a_second_get(self):
        self.clock = NOW + dt.timedelta(minutes=9, seconds=59)
        api = ChecksAPI(reads=[error(404)])
        with self.assertRaisesRegex(ValueError, "reservation_window_expired"):
            self.reserve(api)
        self.assertEqual((api.post_count, api.exact_get_count, self.sleeps), (1, 1, []))

    def test_visibility_after_the_deadline_does_not_grant_receipt(self):
        self.clock = NOW + dt.timedelta(minutes=9, seconds=59)

        def delayed(record):
            self.clock += dt.timedelta(seconds=2)
            return record

        api = ChecksAPI(reads=[delayed])
        with self.assertRaisesRegex(ValueError, "reservation_window_expired"):
            self.reserve(api)
        self.assertEqual((api.post_count, api.exact_get_count, self.sleeps), (1, 1, []))

    def test_already_consumed_stays_blocked_without_post(self):
        api = ChecksAPI(already_consumed=True)
        with self.assertRaisesRegex(ValueError, "already_consumed"):
            self.reserve(api)
        self.assertEqual((api.post_count, api.exact_get_count, self.sleeps), (0, 0, []))

    def test_later_verify_phase_does_not_get_creation_grace(self):
        api = ChecksAPI(reads=[error(404)])
        receipt = {**bound(), "marker_id": policy.mark(api, SHA, RUN, bound())}
        with self.assertRaises(urllib.error.HTTPError):
            policy.verify_marker(api, receipt)
        self.assertEqual((api.post_count, api.exact_get_count, self.sleeps), (1, 1, []))
