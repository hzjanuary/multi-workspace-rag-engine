"""Fresh PR #4 Ubuntu acceptance authorization; independent of the old PR #1 grant."""

import argparse
import datetime as dt
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

REPO = "hzjanuary/multi-workspace-rag-engine"
REPO_ID = 1157806659
OWNER = "hzjanuary"
OWNER_ID = 155146535
PR = 4
HEAD = "security/rag-ubuntu-candidate"
BASE = "main"
BASE_SHA = "58c9eee3fbc0216a6f226a26cd8f39b6af167ed7"
WORKFLOW = ".github/workflows/ubuntu-independent-cpu.yml"
MARKER = "rag-ubuntu-amd64-pr4-cpuu1-reservation"
PREFIX = "cpuu1:"
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
BASE_URL = "https://api.github.com/repos/" + REPO + "/"
FRESH_MARKER_DELAYS = (0, 1, 2, 4)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class API:
    def __init__(self):
        self.opener = urllib.request.build_opener(NoRedirect)
        self.calls = 0

    def request(self, route, value=None):
        self.calls += 1
        require(self.calls <= 32, "github_request_limit")
        return urllib.request.Request(
            BASE_URL + route,
            data=None if value is None else json.dumps(value).encode(),
            headers={
                "Authorization": "Bearer " + os.environ["GH_TOKEN"],
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "User-Agent": "rag-exact-head-independent-approval",
            },
        )

    def __call__(self, route, value=None):
        with self.opener.open(self.request(route, value), timeout=12) as response:
            raw = response.read(2_000_001)
        require(len(raw) <= 2_000_000, "github_response_limit")
        return json.loads(raw)

    def archive(self, artifact):
        try:
            try:
                response = self.opener.open(
                    self.request(f"actions/artifacts/{int(artifact['id'])}/zip"), timeout=12
                )
            except urllib.error.HTTPError as err:
                require(err.code == 302, "invalid_artifact_redirect")
                url = urllib.parse.urlsplit(err.headers["Location"])
                host = url.hostname or ""
                require(
                    url.scheme == "https"
                    and not url.username
                    and not url.password
                    and url.port in (None, 443)
                    and host.endswith((".githubusercontent.com", ".blob.core.windows.net")),
                    "invalid_artifact_origin",
                )
                response = self.opener.open(urllib.request.Request(url.geturl()), timeout=12)
            with response:
                data = response.read(2_000_001)
        except Exception:
            raise ValueError("artifact_transfer_failed") from None
        require(len(data) <= 2_000_000, "artifact_zip_budget")
        return data


def checkout_event(event, env, checkout):
    pr = event.get("pull_request", {})
    head = pr.get("head", {})
    target = head.get("sha", "")
    sender = event.get("sender", {})
    repo = event.get("repository", {})
    require(
        env.get("GITHUB_EVENT_NAME") == "pull_request"
        and event.get("action") == "labeled"
        and env.get("GITHUB_RUN_ATTEMPT") == "1"
        and env.get("GITHUB_RUN_ID", "").isdigit(),
        "invalid_event_or_attempt",
    )
    require(
        env.get("GITHUB_REPOSITORY") == REPO
        and repo.get("full_name") == REPO
        and repo.get("id") == REPO_ID
        and repo.get("owner", {}).get("id") == OWNER_ID,
        "wrong_repository",
    )
    require(
        env.get("GITHUB_ACTOR") == OWNER
        and env.get("GITHUB_ACTOR_ID") == str(OWNER_ID)
        and sender.get("login") == OWNER
        and sender.get("id") == OWNER_ID,
        "not_the_repository_owner",
    )
    require(
        pr.get("number") == PR
        and pr.get("state") == "open"
        and pr.get("draft") is True
        and head.get("ref") == HEAD
        and head.get("repo", {}).get("id") == REPO_ID
        and pr.get("base", {}).get("ref") == BASE
        and pr.get("base", {}).get("sha") == BASE_SHA,
        "wrong_pr_or_refs",
    )
    require(
        SHA.fullmatch(target)
        and target == checkout
        and event.get("label", {}).get("name") == PREFIX + target
        and SHA.fullmatch(env.get("WORKFLOW_SHA", "")),
        "wrong_label_checkout_or_workflow",
    )
    return target


def live_bounds(api, target, env, phase, now=None):
    clock = now or dt.datetime.now(dt.UTC)
    pr = api(f"pulls/{PR}")
    require(
        pr.get("state") == "open"
        and pr.get("draft") is True
        and pr["head"]["sha"] == target
        and pr["head"]["ref"] == HEAD
        and pr["head"]["repo"]["id"] == REPO_ID
        and pr["base"]["ref"] == BASE
        and pr["base"]["sha"] == BASE_SHA
        and PREFIX + target in {x["name"] for x in pr["labels"]},
        "approval_or_head_changed",
    )
    events = api(f"issues/{PR}/events?per_page=100")
    require(isinstance(events, list) and len(events) < 100, "incomplete_owner_event_history")
    approved = [
        e
        for e in events
        if e.get("event") == "labeled" and e.get("label", {}).get("name") == PREFIX + target
    ]
    require(len(approved) == 1, "missing_or_repeated_label")
    label = approved[0]
    require(
        label["actor"]["id"] == OWNER_ID and label["actor"]["login"] == OWNER,
        "label_not_from_owner",
    )
    start = dt.datetime.fromisoformat(label["created_at"])
    deadline = start + dt.timedelta(minutes=45)
    require(start <= clock < deadline, "approval_window_expired")
    if phase == "reserve":
        require(clock < start + dt.timedelta(minutes=10), "reservation_window_expired")
    run = api(f"actions/runs/{int(env['GITHUB_RUN_ID'])}")
    require(
        run["head_sha"] == target
        and run["head_branch"] == HEAD
        and run["event"] == "pull_request"
        and run["run_attempt"] == 1
        and run["path"].split("@")[0] == WORKFLOW
        and run["repository"]["id"] == REPO_ID
        and run["actor"]["id"] == OWNER_ID
        and run["actor"]["login"] == OWNER
        and run["triggering_actor"]["id"] == OWNER_ID
        and start - dt.timedelta(seconds=30)
        <= dt.datetime.fromisoformat(run["created_at"])
        <= start + dt.timedelta(minutes=10),
        "wrong_current_hosted_run",
    )
    actual = api(f"contents/{WORKFLOW}?ref={env['WORKFLOW_SHA']}")
    require(
        actual["type"] == "file" and actual["sha"] == git("hash-object", WORKFLOW),
        "workflow_bytes_not_equal_to_reviewed_checkout",
    )
    return label["id"], start.isoformat(), deadline.isoformat()


def bounded(api, route, key):
    ans = api(route + ("&" if "?" in route else "?") + "per_page=100")
    rows = ans[key]
    require(0 <= ans["total_count"] < 100 and len(rows) == ans["total_count"], "incomplete_ci_list")
    require(len({r["id"] for r in rows}) == len(rows), "duplicate_ci_object")
    return rows


def zip_members(payload, digest):
    require(DIGEST.fullmatch(digest), "missing_github_zip_hash")
    require("sha256:" + hashlib.sha256(payload).hexdigest() == digest, "github_zip_hash_mismatch")
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        files = z.infolist()
        require(
            0 < len(files) <= 40 and sum(f.file_size for f in files) <= 10_000_000, "zip_budget"
        )
        require(
            all(
                f.file_size <= 2_000_000
                and re.fullmatch(r"[\w.-]+", f.filename)
                and f.filename not in {".", ".."}
                and not stat.S_ISLNK(f.external_attr >> 16)
                for f in files
            ),
            "bad_zip_member",
        )
        names = {f.filename for f in files}
        require(len(names) == len(files) and z.testzip() is None, "duplicate_or_corrupt_zip")
        entries = {name: z.read(name) for name in names}
    listed = json.loads(entries["checksums.json"])["files"]
    require(
        len(listed) == len(names) - 1 and {v["path"] for v in listed} == names - {"checksums.json"},
        "zip_inventory_mismatch",
    )
    for item in listed:
        data = entries[item["path"]]
        require(
            len(data) == item["bytes"] and hashlib.sha256(data).hexdigest() == item["sha256"],
            "zip_member_digest_mismatch",
        )
    return entries


def qualifying_run(api, workflow, target, jobs):
    runs = bounded(
        api,
        f"actions/workflows/{workflow}/runs?head_sha={target}&event=pull_request",
        "workflow_runs",
    )
    successes = []
    for run in runs:
        if (
            run["head_sha"] == target
            and run["head_branch"] == HEAD
            and run["event"] == "pull_request"
            and run["path"].split("@")[0] == f".github/workflows/{workflow}"
            and run["repository"]["id"] == REPO_ID
            and run["head_repository"]["id"] == REPO_ID
            and run["run_attempt"] == 1
            and run["status"] == "completed"
        ):
            complete = bounded(api, f"actions/runs/{run['id']}/jobs", "jobs")
            if jobs <= {job["name"] for job in complete if job["conclusion"] == "success"}:
                finished = dt.datetime.fromisoformat(run["updated_at"])
                require(
                    dt.timedelta() <= dt.datetime.now(dt.UTC) - finished <= dt.timedelta(hours=24),
                    "qualifying_run_not_recent",
                )
                successes.append(run["id"])
    require(len(successes) == 1, "no_unique_successful_exact_head_hosted_gate")
    return successes[0]


def prereqs(api, target):
    source = qualifying_run(
        api, "ci.yml", target, {"source", "images (core)", "images (qdrant)", "images (ui)"}
    )
    ubuntu = qualifying_run(
        api,
        "ubuntu-image-candidate.yml",
        target,
        {f"Strict Ubuntu image ({name})" for name in ("core", "ui", "qdrant")},
    )
    items = bounded(api, f"actions/runs/{source}/artifacts", "artifacts")
    matches = [a for a in items if a["name"] == f"source-{source}" and not a["expired"]]
    require(len(matches) == 1, "missing_source_artifact")
    item = matches[0]
    members = zip_members(api.archive(item), item["digest"])
    env = json.loads(members["environment.json"])
    verified = json.loads(members["archive-verification.json"])
    require(
        env["github_hosted"]
        and env["source_sha"] == verified["source_sha"] == target
        and verified["result"] == "PASS"
        and hashlib.sha256(members["source.tar"]).hexdigest() == verified["archive_sha256"],
        "exact_source_proof_missing",
    )
    ubuntu_items = bounded(api, f"actions/runs/{ubuntu}/artifacts", "artifacts")
    ubuntu_proofs = {}
    for variant in ("core", "qdrant", "ui"):
        options = [
            a
            for a in ubuntu_items
            if a["name"] == f"ubuntu-image-{variant}-{ubuntu}-1" and not a["expired"]
        ]
        require(len(options) == 1, "ubuntu_gate_artifact_missing")
        item_gate = options[0]
        package = zip_members(api.archive(item_gate), item_gate["digest"])
        proof = json.loads(package["candidate-proof.json"])
        gate_env = json.loads(package["environment.json"])
        require(
            gate_env["github_hosted"]
            and proof["variant"] == variant
            and proof["source_sha"] == gate_env["source_sha"] == target
            and proof["inventory_check"] == "PASS"
            and proof["severity"] == "HIGH,CRITICAL"
            and DIGEST.fullmatch(proof["image_id"])
            and re.fullmatch(r"[0-9a-f]{64}", proof["archive_sha256"]),
            "ubuntu_gate_artifact_unqualified",
        )
        ubuntu_proofs[variant] = {"id": item_gate["id"], "zip_sha256": item_gate["digest"]}
    return {
        "source_run": source,
        "ubuntu_artifacts": ubuntu_proofs,
        "ubuntu_run": ubuntu,
        "source_artifact": item["id"],
        "source_zip_sha256": item["digest"],
        "source_tar_sha256": verified["archive_sha256"],
    }


def mark(api, target, env, info):
    existing = bounded(
        api, f"commits/{target}/check-runs?filter=all&check_name={MARKER}", "check_runs"
    )
    require(not existing, "approval_already_consumed")
    marker = api(
        "check-runs",
        {
            "name": MARKER,
            "head_sha": target,
            "external_id": "cpuu1:" + env["GITHUB_RUN_ID"],
            "status": "completed",
            "conclusion": "neutral",
            "output": {"title": "One owner-approved attempt reserved", "summary": json.dumps(info)},
        },
    )
    return marker["id"]


def verify_marker(api, receipt):
    marker_id = receipt["marker_id"]
    require(type(marker_id) is int and marker_id > 0, "invalid_reservation_id")
    marker = api(f"check-runs/{marker_id}")
    require(
        isinstance(marker, dict)
        and type(marker.get("id")) is int
        and marker["id"] == marker_id
        and marker["name"] == MARKER
        and marker["head_sha"] == receipt["source_sha"]
        and marker["external_id"] == "cpuu1:" + receipt["run_id"]
        and marker["status"] == "completed"
        and marker["conclusion"] == "neutral"
        and marker["app"]["slug"] == "github-actions",
        "untrusted_or_missing_reservation",
    )
    originally = json.loads(marker["output"]["summary"])
    require(
        originally == {k: v for k, v in receipt.items() if k != "marker_id"}, "reservation_changed"
    )


def utc_now():
    return dt.datetime.now(dt.UTC)


def confirm_fresh_marker(api, receipt):
    """Allow only bounded post-creation read visibility for this exact marker GET."""
    marker_id = receipt["marker_id"]
    require(type(marker_id) is int and marker_id > 0, "invalid_reservation_id")
    url = BASE_URL + f"check-runs/{marker_id}"
    owner_at = dt.datetime.fromisoformat(receipt["owner_labeled_at"])
    expires_at = dt.datetime.fromisoformat(receipt["expires_at"])
    deadline = min(expires_at, owner_at + dt.timedelta(minutes=10))
    for wait_seconds in FRESH_MARKER_DELAYS:
        now = utc_now()
        require(
            owner_at <= now and now + dt.timedelta(seconds=wait_seconds) < deadline,
            "reservation_window_expired",
        )
        if wait_seconds:
            time.sleep(wait_seconds)
        require(owner_at <= utc_now() < deadline, "reservation_window_expired")
        try:
            verify_marker(api, receipt)
        except urllib.error.HTTPError as error:
            if error.code != 404 or error.geturl() != url:
                raise
            error.close()
        else:
            require(owner_at <= utc_now() < deadline, "reservation_window_expired")
            return
    raise ValueError("new_reservation_marker_not_visible")


def reserve_verified(api, target, env, bound):
    # POST remains strictly once; only the follow-up exact-ID GET can be retried.
    receipt = {**bound, "marker_id": mark(api, target, env, bound)}
    confirm_fresh_marker(api, receipt)
    return receipt


def main():
    p = argparse.ArgumentParser()
    p.add_argument("phase", choices=("reserve", "verify"))
    p.add_argument("--minimum-minutes", type=int, choices=(0, 4, 12), default=0)
    ns = p.parse_args()
    require(ns.phase == "verify" or ns.minimum_minutes == 0, "invalid_time_budget_mode")
    env = dict(os.environ)
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
    target = checkout_event(event, env, git("rev-parse", "HEAD"))
    api = API()
    label, start, deadline = live_bounds(api, target, env, ns.phase)
    bound = {
        "source_sha": target,
        "workflow_sha": env["WORKFLOW_SHA"],
        "run_id": env["GITHUB_RUN_ID"],
        "label_event_id": label,
        "owner_id": OWNER_ID,
        "owner_labeled_at": start,
        "expires_at": deadline,
    }
    if ns.phase == "reserve":
        bound.update(prereqs(api, target))
        require(
            live_bounds(api, target, env, "reserve") == (label, start, deadline), "approval_changed"
        )
        receipt = reserve_verified(api, target, env, bound)
        with Path(env["GITHUB_OUTPUT"]).open("a") as output:
            print("receipt=" + json.dumps(receipt, separators=(",", ":")), file=output)
    else:
        receipt = json.loads(env["RESERVATION"])
        require(
            all(receipt[k] == expected for k, expected in bound.items()),
            "reservation_bounds_changed",
        )
        verify_marker(api, receipt)
        artifact = api(f"actions/artifacts/{int(receipt['source_artifact'])}")
        require(
            not artifact["expired"] and artifact["digest"] == receipt["source_zip_sha256"],
            "source_artifact_changed",
        )
        for item in receipt["ubuntu_artifacts"].values():
            native_artifact = api(f"actions/artifacts/{int(item['id'])}")
            require(
                not native_artifact["expired"] and native_artifact["digest"] == item["zip_sha256"],
                "ubuntu_gate_artifact_changed",
            )
        require(
            dt.datetime.now(dt.UTC) + dt.timedelta(minutes=ns.minimum_minutes)
            < dt.datetime.fromisoformat(deadline),
            "too_little_approved_time_remaining",
        )
        print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
