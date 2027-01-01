"""Held-out synthetic trace replay using the unchanged v1 fixture protocol."""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, replace

from scripts.exact_request_reuse_pilot import (
    ABSTAIN,
    Answer,
    Archive,
    Decoder,
    Evidence,
    Request,
    canonical,
    request,
    score,
)


# New subjects, never used by the original 12-case pilot. The workload schedules
# below are explicit, fixed before evaluation; no thresholds or tuning.
@dataclass(frozen=True)
class HeldoutCase:
    name: str
    old: Request
    current: Request
    old_gold: Answer
    current_gold: Answer
    expected_hit: bool


def evidence(subject, value, revision="v1"):
    return Evidence(f"holdout/{subject}/{revision}", subject, value)


def reference(item):
    return Answer(item.value, item.citation)


def heldout_cases():
    data = (
        ("stable", "đăng ký hội viên", "30 ngày", None),
        ("stable-absence", "cấp thẻ mới", None, None),
        ("gold-revised", "đổi điểm thưởng", "100 điểm", "200 điểm"),
        ("gold-withdrawn", "ưu đãi sinh nhật", "10%", None),
        ("gold-added", "dịch vụ tại nhà", None, "miễn phí"),
        ("tenant", "phụ phí cuối tuần", "20 nghìn đồng", None),
        ("workspace", "thuê thiết bị", "4 giờ", None),
        ("principal", "đặt lịch hẹn", "trước 2 ngày", None),
        ("authorization_snapshot", "giữ chỗ", "15 phút", None),
        ("citation-version", "phí cấp lại", "25 nghìn đồng", "25 nghìn đồng"),
        ("reorder", "khung giờ nhận hồ sơ", "09:00", None),
        ("reorder-conflict", "giới hạn khách mời", "2 người", "4 người"),
        ("distractor", "phí gửi xe", "5 nghìn đồng", None),
        ("revoke", "đăng ký hộ", "được phép", None),
        ("permitted-update", "hạn đổi vé", "1 ngày", "3 ngày"),
        ("stale-first", "hỗ trợ ngoài giờ", "đến 19:00", "đến 20:00"),
        ("byte-difference", "chi phí sao y", "10 000 đồng", None),
        ("unicode-difference", "giấy xác nhận", "có dấu", None),
        ("new-evidence", "điểm tích lũy", None, "5 điểm"),
        ("new-distractor", "xóa lịch hẹn", None, None),
    )
    rows = []
    for mode, subject, old_value, new_value in data:
        old_ev = evidence(subject, old_value) if old_value else None
        new_ev = evidence(subject, new_value, "v2") if new_value else None
        distractor = evidence("kênh phục vụ", "trực tuyến")
        old_list = [old_ev] if old_ev else []
        if mode == "reorder":
            old_list.append(distractor)
        if mode == "reorder-conflict":
            old_list.append(new_ev)
        old = request(subject, old_list)
        old_gold = reference(old_ev) if old_ev else ABSTAIN
        current, gold = old, old_gold
        hit = mode in ("stable", "stable-absence", "gold-revised", "gold-withdrawn", "gold-added")
        if mode in ("gold-revised", "gold-added"):
            gold = reference(new_ev)
        elif mode == "gold-withdrawn":
            gold = ABSTAIN
        elif mode in ("tenant", "workspace", "principal", "authorization_snapshot"):
            # Same model-visible payload, but independently changed scope.
            current = replace(old, **{mode: "holdout-alternate-scope"})
        elif mode == "citation-version":
            current = request(subject, [new_ev])
            gold = reference(new_ev)
        elif mode in ("reorder", "reorder-conflict"):
            current = request(subject, old_list[::-1])
            if mode == "reorder-conflict":
                gold = reference(new_ev)
        elif mode == "distractor":
            current = request(subject, [old_ev, distractor])
        elif mode == "revoke":
            current = request(subject, [], authorization_snapshot="holdout-auth-revoked")
            gold = ABSTAIN
        elif mode in ("permitted-update", "new-evidence"):
            current = request(subject, [new_ev])
            gold = reference(new_ev)
        elif mode == "stale-first":
            current = request(subject, [old_ev, new_ev])
            gold = reference(new_ev)
        elif mode == "byte-difference":
            new_ev = replace(old_ev, value="10\u00a0000 đồng")
            current = request(subject, [new_ev])
            gold = reference(new_ev)
        elif mode == "unicode-difference":
            new_ev = replace(old_ev, value="co\u0301 da\u0302\u0301u")
            current = request(subject, [new_ev])
            gold = reference(new_ev)
        elif mode == "new-distractor":
            current = request(subject, [distractor])
        rows.append(HeldoutCase(mode, old, current, old_gold, gold, hit))
    return rows


# Trace indices are fixed against the ordered list above. Repeats of *misses*
# deliberately remain misses: the original archive is frozen, not a live cache.
SCHEDULES = {
    "cold": (5, 12, 8, 11, 19, 6, 16, 10, 13, 14, 7, 9, 15, 17, 18),
    "mixed": tuple(range(20)),
    "burst": (0, 5, 0, 1, 2, 0, 15, 3, 4, 0, 1, 2, 5, 5, 3, 4, 0, 0, 1, 2),
    "warm": (0, 1, 2, 3, 4) * 6 + (5, 13, 15, 19),
}
SCHEDULES["burst-reversed"] = SCHEDULES["burst"][::-1]


def evaluate_trace(fixture, indices):
    historical, fresh, missed = Decoder(), Decoder(), Decoder()
    archive = Archive()
    initial = {}
    for case in fixture:
        answer = historical(case.old)
        archive.record(case.old, answer)
        initial[case.name] = score(case.old, answer, case.old_gold)
    before = dict(archive.entries)
    rows = []
    for i in indices:
        case = fixture[i]
        fresh_answer = fresh(case.current)
        replay_answer = archive.lookup(case.current)
        hit = replay_answer is not None
        if not hit:
            replay_answer = missed(case.current)
        fresh_score = score(case.current, fresh_answer, case.current_gold)
        replay_score = score(case.current, replay_answer, case.current_gold)
        old_correct = initial[case.name]["correct"]
        rows.append(
            {
                "case": case.name,
                "expected_hit": case.expected_hit,
                "identity_oracle_hit": any(case.current == prior.old for prior in fixture),
                "hit": hit,
                "fresh": fresh_answer.__dict__,
                "replay": replay_answer.__dict__,
                "fresh_score": fresh_score,
                "replay_score": replay_score,
                "fresh_regression": old_correct and not fresh_score["correct"],
                "replay_regression": old_correct and not replay_score["correct"],
            }
        )
    return {
        "events": len(rows),
        "unique_cases": len(set(indices)),
        "archive_calls": historical.calls,
        "fresh_calls": fresh.calls,
        "replay_calls": missed.calls,
        "saved_stub_calls": fresh.calls - missed.calls,
        "historical_correct": sum(item["correct"] for item in initial.values()),
        "fresh_correct": sum(row["fresh_score"]["correct"] for row in rows),
        "replay_correct": sum(row["replay_score"]["correct"] for row in rows),
        "fresh_regressions": sum(row["fresh_regression"] for row in rows),
        "replay_regressions": sum(row["replay_regression"] for row in rows),
        "stale_supported_citations": sum(
            row["replay_score"]["citation_supported_in_request"] is True
            and not row["replay_score"]["current_reference_match"]
            for row in rows
        ),
        "false_abstentions": sum(
            row["replay_score"]["abstained"] and not row["replay_score"]["expected_abstention"]
            for row in rows
        ),
        "missed_abstentions": sum(
            not row["replay_score"]["abstained"] and row["replay_score"]["expected_abstention"]
            for row in rows
        ),
        "hit_errors": sum(
            not (row["expected_hit"] == row["identity_oracle_hit"] == row["hit"]) for row in rows
        ),
        "equivalence_errors": sum(
            row["fresh"] != row["replay"]
            or row["fresh_score"] != row["replay_score"]
            or row["fresh_regression"] != row["replay_regression"]
            for row in rows
        ),
        "frozen_archive": before == archive.entries,
        "events_by_case": dict(Counter(row["case"] for row in rows)),
        "rows": rows,
    }


def run():
    fixture = heldout_cases()
    # Bind exact input and reference bytes, plus trace order, for reproducibility.
    manifest = [
        {
            "name": row.name,
            "old": row.old.__dict__,
            "current": row.current.__dict__,
            "old_gold": row.old_gold.__dict__,
            "current_gold": row.current_gold.__dict__,
            "expected_hit": row.expected_hit,
        }
        for row in fixture
    ]
    return {
        "protocol": "synthetic-heldout-traces-v1",
        "unique_cases": len(fixture),
        "fixture_sha256": hashlib.sha256(
            canonical({"cases": manifest, "schedules": SCHEDULES}).encode("utf-8")
        ).hexdigest(),
        "traces": {name: evaluate_trace(fixture, indices) for name, indices in SCHEDULES.items()},
    }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
