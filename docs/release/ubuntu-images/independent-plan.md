# Proposed Ubuntu CPU/Qdrant independent qualification — not activated

This is local source preparation only. The workflow definition is drafted but
not installed remotely. No GitHub owner label, model acquisition, check-run
reservation, release, rerun, or fresh authorization occurred. The verifier may
be tested with inert fixtures.
Do not substitute the existing guarded Ubuntu image matrix or local smoke
for independent acceptance.

## Candidate and approvals

PR #4 (open, draft) is the same-repository branch
`security/rag-ubuntu-candidate` historically into `security/docker-refresh-2026-12`. The local
[canonical transition proposal](canonical-transition.md) retargets main before
final source staging. Its previously measured source is `eae23815edf459944493f602c6199403eb26b92a`,
tree `4494b87aa42ac055ffe4cdc44ce465375a2859fe`. Source artifact
`16145757863` (ZIP SHA-256
`1a7e2830eb188cb9579e679e31354e44e54217b0b097f55a014dd8ebdba0d913`)
and guarded Ubuntu run `48011235722` are evidence for that source only.
These jobs uploaded reports with archive hashes, **not the image archives**.
A subsequent rebuild may yield a different image config or archive digest.
Do not say that it tested those earlier binary bytes.

The repository's original independent workflow is a **consumed** one-attempt
grant for PR #1 and historical source. The repository explicitly requires
an authenticated owner label after successful exact-source CI and source/artifact
review. The previous label, marker, dates, grant, and run must not be reused,
reset, repeated, edited, or reinterpreted. General release approval does not
issue the new exact-head label.

Smallest active follow-up: one separately reviewed new workflow + one fresh
authorization policy/reservation script; reuse the existing acquisition and
41-case runner unchanged. Do not enable the workflow while the workflow SHA,
exact candidate SHA, new UTC start/deadline and owner authorization are unset.
A new workflow committed to the PR adds to its source, so fresh source/Ubuntu
matrix checks must pass for the final head before the owner authorizes it.
The previous Ubuntu matrix is no substitute. Confirm active GitHub owner
identity (login and numeric ID), scope, exact HEAD, source artifact digest and
workflow SHA at activation; never authorize a moving branch or a foreign fork.

## Gate and workflow design for review

1. A fresh workflow listens only to the authenticated owner applying a new
   exact-SHA label on open Draft PR #4, in the exact repository and same-
   repository head, named base/head refs, within a short explicitly approved
   UTC window, pinned to the reviewed final main base
   `58c9eee3fbc0216a6f226a26cd8f39b6af167ed7`. No `pull_request_target`,
   manual arbitrary ref input, automatic
   retry, general pull-request execution, or automatic cost extension. Choose a
   distinct namespace/consumption marker; leave the historical workflow and
   artifacts untouched. Require run_attempt=1 and a single concurrency group
   with cancellation disabled. Proposed fresh label is `cpuu1:<exact-final-SHA>`;
   reserve within 10 minutes of the GitHub-recorded owner label and complete
   before 45 minutes elapse. Do not issue that label until exact source, scope
   and budget are authorized. Begin neither the download nor the 12-minute
   synthetic run without the remaining approved time for that whole step.
2. Separate short reservation step/job: check the event/API identity, live
   exact PR HEAD, trusted workflow identity, genuine just-completed exact
   locked-source/guarded Ubuntu jobs and signed-hash/allowlisted artifact
   receipts. Read bounded complete attempt/check history. Persist a durable
   GitHub reservation for this one event before any acquisition. If API/auth,
   duplicate attempts, missing/ambiguous history, stale hash, unapproved ref,
   failure, expiry, or artifact mutation occurs, stop. Permissions for the
   reservation only: contents/actions/pull requests read and scoped checks
   write. Prove nonce/marker persistence first. No personal tokens. Re-read
   exact head/reservation before acquiring model and before issuing result.
3. Fresh GitHub-hosted Ubuntu 24.04 x64 job, contents/read-only except the
   reservation as above, no repository secrets, publishing permissions or
   deployment environment. Proposed upper bound is 5 reservation minutes +
   one 30-minute hosted compute job, at most one official model download
   (90,871,461 bytes of model/tokenizer payload), zero LLM requests, zero
   paid-provider/registry deployment calls, and 14-day bounded small report
   artifacts. Confirm any hosted-run metering with the owner before activation.
4. Checkout full exact source, `uv sync --frozen` and lock check. Build
   Ubuntu Core and Qdrant on that runner, pinned Docker/OCI base and Qdrant
   digests plus Canonical APT snapshot and frozen uv dependencies. Use the
   reviewed canonical root Ubuntu recipes, not the former Debian defaults. Label them
   with exact source SHA; export each private image archive, record its SHA-256
   and image config/OCI identity, then scan those **same archives** with fresh
   checksum-verified Trivy, no ignored advisories and full Ubuntu/Python/Cargo
   inventories. Use the actual measured new Core/Qdrant image IDs as the only
   images executed in this run. Recheck tags and live container IDs before
   and after the campaign. Do not reconstruct a claim from the previous
   build outputs. UI stays covered by exact-head guarded CI, not by the
   CPU/Qdrant campaign.
5. On that same job tag only the measured images as
   `workspace-rag-core:local` and `workspace-rag-qdrant:local`.
   `scripts/isolated_acceptance.py` uses these exact aliases and existing
   Compose operations with `--no-build` (including restore), private Qdrant,
   loopback-only API, controlled resource limits, nonroot services and
   disposable private storage. Bind the exact source and both measured
   images in the raw report and projection. No external provider/LLM, no
   external credentials, no file or state access outside the synthetic job.
6. After runner/reservation/identity validation, use the existing bounded
   `scripts/acquire_model.py --accept-license-and-download`: only
   `sentence-transformers/all-MiniLM-L6-v2` at
   `10dbd2f06a8baf40ad285b037edda610c1b9a57c`, Apache-2.0; ONNX SHA-256
   `6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452`,
   tokenizer SHA-256
   `be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037`,
   upstream tokenizer Git blob `cb202bfe2e3c98645018a6d12f182a434c9d3e02`.
   Model step ≤4 min, existing bounded downloader limit retained. Keep model
   in private scratch, never in image/archive/public artifacts. No mirrors,
   download retries, credentials, or model retrieval after a failed record.
7. Run existing `scripts/isolated_acceptance.py --approved-local-model-test
   --model-dir <private scratch> --evidence <private scratch>` unchanged.
   Fresh synthetic TXT/PDF/DOCX, CPU-only pooling/normalization/truncation and
   padding, hybrid/rerank/retrieval and citation provenance, workspace isolation,
   exact restart fingerprints, durable queues, simulated outage, worker
   recovery, and independent backup/restore. Require all 41 cases, same
   names/order, each PASS, no resume, loosened tolerances or case skips.
   Runner's actual image IDs and source SHA must match the measured same-run
   archive records. Limit acceptance step to 12 minutes as before. Do not
   publish snapshots, database rows, mutable backup bytes, copied model, raw
   payloads, tokens, private paths or raw logs.
8. Store only allowlisted evidence: exact workflow SHA and actor/run/reservation
   identifiers, source artifact ID/ZIP digest, image/archive digests, Trivy DB
   timestamp, OS/language counts, pinned model hashes/sizes/license, fixed
   case names/status, synthetic result fingerprints and timings. Preserve
   sanitized terminal fail results, never turn partial evidence into PASS.
   Reuse the existing evidence guard/checksum ZIP policy (2,000,000 bytes per
   report; separate GitHub ZIP digest plus exact internal members). Independent
   reviewer must read back and verify the authoritative GitHub ZIP and gate
   outcomes. Record owner label/event and GitHub run provenance; these
   checksums are not detached signatures. Any additional OIDC attestation
   permission/signature policy is separate review, not implicitly enabled.

RAG-20 remains unqualified; current Debian RAG-21 remains failed until a
separate reviewed promotion path changes default artifacts without bypassing a
current security gate. RAG-15 remains unverified. No merge, image/source release,
production promotion, arm64 claim, or destructive cleanup follows automatically.

## Consumed attempt and two runtime-bound names

Run `48017556906` at commit `034f46bade888185d214ec6da3f3aa88e78574bd`
consumed owner marker `147310350343`. The pinned model and both same-run image
scans succeeded; the original unchanged test runner reported 41 PASS/0 FAIL.
The overall workflow and required receipt nevertheless **failed** when the
evidence gate compared that run with the historical list verbatim. Two
historical labels embed match IDs from their own fresh workspace. The
allowlisted terminal ZIP (artifact `16148751734`) contains counts, not the
new raw case names, so no attestable receipt can be reconstructed for that run.

The proposed verifier keeps strict equality for the ordered full case roster.
Only the two citation spellings are bound to the fresh run's two distinct
ordered search hits, confirmed against both restart observations and their
persisted workspace/document/chunk records. The public evidence emits stable
citation ordinals and per-binding SHA-256 fingerprints, never raw excerpts,
document IDs, workspace IDs or source rows. Tests use the authentic retained
historical hosted receipt plus explicitly inert derivative/rejection fixtures.
They do not rerun or qualify the consumed attempt.

A corrected immutable source needs exact-head source/image evidence and
separate owner approval before a fresh run. Do not rerun or reapply the previous
label. A separate switch of the default Docker/Compose/CI artifacts changes
packaging, even if the Ubuntu recipes and Python lock bytes are identical.
Reassess and independently verify the actual final candidate source and image
archives; the documentation-only carry-over exception does not apply.
