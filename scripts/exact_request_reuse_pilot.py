"""Synthetic Vietnamese regression replay; no runtime integration or model inference."""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass

MODEL = "fixture-decoder-v1"
SYSTEM = "Select the first supplied policy with the requested subject; otherwise abstain."
SETTINGS = {"temperature": 0, "seed": 0, "max_tokens": 256, "stream": False}


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


@dataclass(frozen=True)
class Evidence:
    citation: str
    subject: str
    value: str


@dataclass(frozen=True)
class Request:
    # Scope is deliberately stricter than model input identity: never replay across
    # tenants, workspaces, principals, or authorization snapshots.
    tenant: str
    workspace: str
    principal: str
    authorization_snapshot: str
    payload: str  # Exact UTF-8 input consumed by the deterministic fixture decoder.

    def key_bytes(self):
        # No normalization of message content, array order, or evidence bytes.
        return canonical(self.__dict__).encode("utf-8")


def request(subject, evidence, **scope):
    payload = canonical(
        {
            "model": MODEL,
            "backend": "pure-python-fixture-v1",
            "settings": SETTINGS,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {
                    "role": "user",
                    "content": {
                        "question": f"Quy định hiện hành về {subject} là gì?",
                        "subject": subject,
                        "permitted_evidence": [item.__dict__ for item in evidence],
                    },
                },
            ],
            "tools": [],
            "tool_results": [],
        }
    )
    return Request(
        **{
            "tenant": "synthetic-tenant",
            "workspace": "synthetic-workspace",
            "principal": "synthetic-reader",
            "authorization_snapshot": "fixture-auth-v1",
            **scope,
        },
        payload=payload,
    )


def validated_content(req):
    """Only the closed, deterministic fixture protocol is eligible for replay.

    Do not infer determinism of an actual provider from temperature=0. Reject
    unknown model, backend, decoding configuration, tools and hidden inputs.
    """
    payload = json.loads(req.payload)
    if canonical(payload) != req.payload:
        raise ValueError("noncanonical fixture request")
    if set(payload) != {"model", "backend", "settings", "messages", "tools", "tool_results"}:
        raise ValueError("unknown fixture inputs")
    if (
        payload["model"] != MODEL
        or payload["backend"] != "pure-python-fixture-v1"
        or canonical(payload["settings"]) != canonical(SETTINGS)
        or payload["tools"] != []
        or payload["tool_results"] != []
    ):
        raise ValueError("unsupported or nondeterministic fixture configuration")
    messages = payload["messages"]
    if (
        len(messages) != 2
        or messages[0] != {"role": "system", "content": SYSTEM}
        or set(messages[1]) != {"role", "content"}
        or messages[1]["role"] != "user"
    ):
        raise ValueError("unsupported fixture messages")
    content = messages[1]["content"]
    if set(content) != {"question", "subject", "permitted_evidence"}:
        raise ValueError("unknown fixture context")
    subject = content["subject"]
    if (
        not isinstance(subject, str)
        or content["question"] != f"Quy định hiện hành về {subject} là gì?"
    ):
        raise ValueError("invalid fixture question")
    evidence = content["permitted_evidence"]
    if not isinstance(evidence, list) or any(
        not isinstance(item, dict)
        or set(item) != {"citation", "subject", "value"}
        or not all(isinstance(v, str) and v for v in item.values())
        for item in evidence
    ):
        raise ValueError("invalid fixture evidence")
    if len({item["citation"] for item in evidence}) != len(evidence):
        raise ValueError("ambiguous fixture citations")
    if not all(isinstance(v, str) and v for v in req.__dict__.values()):
        raise ValueError("missing fixture identity")
    return content


@dataclass(frozen=True)
class Answer:
    value: str | None
    citation: str | None


ABSTAIN = Answer(None, None)


class Decoder:
    def __init__(self):
        self.calls = 0

    def __call__(self, req):
        content = validated_content(req)
        self.calls += 1
        for item in content["permitted_evidence"]:
            if item["subject"] == content["subject"]:
                return Answer(item["value"], item["citation"])
        return ABSTAIN


class Archive:
    """Historical outputs only; retain full key bytes to guard digest collision."""

    def __init__(self):
        self.entries = {}

    def record(self, req, answer):
        validated_content(req)
        key = req.key_bytes()
        digest = hashlib.sha256(key).digest()
        if digest in self.entries and self.entries[digest] != (key, answer):
            raise ValueError("conflicting archive record")
        self.entries[digest] = (key, answer)

    def lookup(self, req):
        # Validate before even checking replay eligibility.
        validated_content(req)
        key = req.key_bytes()
        entry = self.entries.get(hashlib.sha256(key).digest())
        if entry is None or entry[0] != key:
            return None
        return entry[1]


@dataclass(frozen=True)
class Case:
    name: str
    old: Request
    current: Request
    old_gold: Answer
    current_gold: Answer


def cases():
    """Three distinct subjects per cell of the independently controlled 2x2 design."""

    def e(subject, version, value):
        return Evidence(f"{subject}/{version}", subject, value)

    def a(ev):
        return Answer(ev.value, ev.citation)

    ret = e("đổi trả", "v1", "14 ngày")
    war = e("bảo hành", "v1", "12 tháng")
    war2 = e("bảo hành", "v2", "6 tháng")
    refund = e("hoàn tiền", "v1", "3 ngày")
    ship = e("giao hàng", "v1", "2 ngày")
    support = e("hỗ trợ", "v1", "08:00–17:00")
    account = e("tài khoản", "v1", "miễn phí")
    limits = e("hạn mức", "v1", "10 lượt")
    limits2 = e("hạn mức", "v2", "5 lượt")
    fee = e("phí dịch vụ", "v1", "50 nghìn đồng")
    fee2 = e("phí dịch vụ", "v2", "30 nghìn đồng")
    pickup = e("nhận hàng", "v1", "tại quầy")
    cancel = e("hủy đơn", "v1", "trong 24 giờ")
    distractor = e("địa chỉ", "v1", "Cần Thơ")

    # Shared question, distinct subjects across cases. Gold is a separate manually-
    # authored reference, never an input to the decoder or cache lookup.
    return [
        Case(
            "stable-return",
            request(ret.subject, [ret]),
            request(ret.subject, [ret]),
            a(ret),
            a(ret),
        ),
        Case(
            "stable-support",
            request(support.subject, [support]),
            request(support.subject, [support]),
            a(support),
            a(support),
        ),
        Case("stable-abstain", request("đăng ký", []), request("đăng ký", []), ABSTAIN, ABSTAIN),
        Case(
            "stale-warranty",
            request(war.subject, [war]),
            request(war.subject, [war]),
            a(war),
            a(war2),
        ),
        Case(
            "stale-withdrawn",
            request(refund.subject, [refund]),
            request(refund.subject, [refund]),
            a(refund),
            ABSTAIN,
        ),
        Case(
            "stale-absence",
            request(account.subject, []),
            request(account.subject, []),
            ABSTAIN,
            a(account),
        ),
        Case(
            "reordered-shipping",
            request(ship.subject, [ship, distractor]),
            request(ship.subject, [distractor, ship]),
            a(ship),
            a(ship),
        ),
        Case(
            "changed-distractor",
            request(pickup.subject, [pickup]),
            request(pickup.subject, [pickup, distractor]),
            a(pickup),
            a(pickup),
        ),
        Case(
            "changed-abstain",
            request("đối tác", []),
            request("đối tác", [distractor]),
            ABSTAIN,
            ABSTAIN,
        ),
        Case(
            "updated-limit",
            request(limits.subject, [limits]),
            request(limits.subject, [limits2]),
            a(limits),
            a(limits2),
        ),
        Case(
            "updated-stale-first",
            request(fee.subject, [fee]),
            request(fee.subject, [fee, fee2]),
            a(fee),
            a(fee2),
        ),
        Case(
            "revoked-cancellation",
            request(cancel.subject, [cancel]),
            request(cancel.subject, [], authorization_snapshot="fixture-auth-v2"),
            a(cancel),
            ABSTAIN,
        ),
    ]


def score(req, output, gold):
    content = validated_content(req)
    abstained = output == ABSTAIN
    cited_support = abstained or any(
        (item["subject"], item["value"], item["citation"])
        == (content["subject"], output.value, output.citation)
        for item in content["permitted_evidence"]
    )
    # Request-local citation support is separate from present-day correctness.
    # A valid citation can still reference an obsolete policy.
    return {
        "correct": output == gold and cited_support,
        "abstained": abstained,
        "expected_abstention": gold == ABSTAIN,
        "citation_supported_in_request": None if abstained else cited_support,
        "current_reference_match": output == gold,
    }


def run():
    fixture = cases()
    historical, fresh, misses = Decoder(), Decoder(), Decoder()
    archive = Archive()
    historical_scores = {}
    for case in fixture:
        old_output = historical(case.old)
        archive.record(case.old, old_output)
        historical_scores[case.name] = score(case.old, old_output, case.old_gold)
    rows = []
    for case in fixture:
        old_score = historical_scores[case.name]
        fresh_output = fresh(case.current)
        replay = archive.lookup(case.current)
        reused = replay is not None
        if not reused:
            replay = misses(case.current)
        fresh_score = score(case.current, fresh_output, case.current_gold)
        replay_score = score(case.current, replay, case.current_gold)
        rows.append(
            {
                "case": case.name,
                "request_changed": case.old != case.current,
                "gold_changed": case.old_gold != case.current_gold,
                "reused": reused,
                "fresh": fresh_output.__dict__,
                "replay": replay.__dict__,
                "fresh_score": fresh_score,
                "replay_score": replay_score,
                "fresh_regression": old_score["correct"] and not fresh_score["correct"],
                "replay_regression": old_score["correct"] and not replay_score["correct"],
            }
        )
    cells = Counter((row["request_changed"], row["gold_changed"]) for row in rows)
    assert cells == {(False, False): 3, (False, True): 3, (True, False): 3, (True, True): 3}
    return {
        "protocol": "synthetic-deterministic-stub-only-v1",
        "cases": len(rows),
        "archive_calls": historical.calls,
        "fresh_post_update_calls": fresh.calls,
        "reuse_post_update_calls": misses.calls,
        "saved_stub_calls": fresh.calls - misses.calls,
        "historical_correct": sum(row["correct"] for row in historical_scores.values()),
        "fresh_correct": sum(row["fresh_score"]["correct"] for row in rows),
        "reuse_correct": sum(row["replay_score"]["correct"] for row in rows),
        "fresh_regressions": sum(row["fresh_regression"] for row in rows),
        "reuse_regressions": sum(row["replay_regression"] for row in rows),
        "fresh_abstentions": sum(row["fresh_score"]["abstained"] for row in rows),
        "reuse_abstentions": sum(row["replay_score"]["abstained"] for row in rows),
        "expected_abstentions": sum(row["fresh_score"]["expected_abstention"] for row in rows),
        "false_abstentions": sum(
            row["fresh_score"]["abstained"] and not row["fresh_score"]["expected_abstention"]
            for row in rows
        ),
        "missed_abstentions": sum(
            not row["fresh_score"]["abstained"] and row["fresh_score"]["expected_abstention"]
            for row in rows
        ),
        "stale_supported_citations": sum(
            row["fresh_score"]["citation_supported_in_request"] is True
            and not row["fresh_score"]["current_reference_match"]
            for row in rows
        ),
        "supported_factual_citations": sum(
            row["fresh_score"]["citation_supported_in_request"] is True for row in rows
        ),
        "equivalent_outputs_scores_and_regressions": all(
            row["fresh"] == row["replay"]
            and row["fresh_score"] == row["replay_score"]
            and row["fresh_regression"] == row["replay_regression"]
            for row in rows
        ),
        "rows": rows,
    }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
