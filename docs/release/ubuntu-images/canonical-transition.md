# Canonical Ubuntu amd64 proposal — not approved for activation or release

This is a proposed final source candidate for review, not a release statement.
It combines the two-citation evidence-roster fix with the default-image change
so one newly approved 41-case independent run can cover the exact final
executable and packaging inputs. It does not certify production, arm64, or
generative LLM answering. Previously consumed RAG attempts stay consumed.

## Scope and integrity

- Root `Dockerfile` contains the exact reviewed Ubuntu Core/UI recipe body
  followed by an alias that selects the existing Core stage for plain
  `docker build .`. It does not add application files or runtime instructions.
  `Dockerfile.ui` and `Dockerfile.qdrant` byte-match their reviewed optional
  recipes. The locked Python dependencies and exact upstream native Qdrant
  executable, SPDX, license and configs are unchanged. The reviewed Noble APT
  snapshot retains the exact `libc6`/`libc-bin` security pins from
  USN-9730-1 and adds exact `login`/`passwd` pins from USN-9867-1.
  `scripts/ubuntu_canonical_inputs.py` verifies these relationships and reports
  SHA-256 of the canonical entrypoints, Compose, build-context allowlist,
  public license and lock inputs.
- Compose selects Linux amd64; no new port, auth, volume, path, model,
  credential, export, write mount, provider, privileges, or data migration.
  Existing read-only roots, capability drops, no-new-privileges, Qdrant
  private network, loopback client paths and readiness remain. The only added
  Docker context entry is the exact upstream public Apache license.
- Both hosted image gates build the actual root entrypoints. Existing
  locked-source/repository-history/secret/license/Qdrant integration checks,
  per-image HIGH/CRITICAL exit status and unsuppressed findings remain.
  The separate matrix still validates fresh DB, complete OS/language
  inventories and exact archive/source/image identities. All source and
  all three current default-image jobs **and** the three matrix receipts must
  pass before authorizing a new independent attempt.
- The independent owner-only workflow builds the same root entrypoints on one
  hosted x64 job, scans those exact saved Core/Qdrant image archives and uses
  their measured IDs in the unchanged Compose `--no-build` acceptance,
  including restore. It verifies all 41 exact ordered cases and two
  fresh same-run citation bindings, emitting only allowlisted evidence.
  The separate UI archive gate remains mandatory. Old archive/image hashes
  are not promises about rebuilt images.

## Review, activation and rollback order

1. Review the full final source, support and licensing. If approved, keep the
   repository-owned draft PR #4 and retarget it to the exact reviewed main base
   `58c9eee3fbc0216a6f226a26cd8f39b6af167ed7` **before** staging the final
   descendant, so its normal synchronize event runs the right CI. The Debian
   #3 dependency repair already exists in the candidate ancestry; no separate
   merge of the red Debian draft is assumed or required. If main or PR intent
   changed, stop, review a new immutable candidate and update guards; do not
   force inflexible refs or bypass protection.
2. Verify source and all three strict default plus companion image checks on
   the actual final remote HEAD. Confirm no hidden policy changes, raw state,
   broad credential/log publication, or new architecture. Only then ask the
   authenticated owner to authorize and personally apply the fresh
   `cpuu1:<final-full-SHA>` label. Do not reuse the old label, reservation,
   runner or model grant. Budget: one ≤5-minute reservation and one ≤30-minute
   hosted x64 job, one verified 90,871,461-byte public CPU-model payload,
   no live generation/provider calls or deployment.
3. Independently verify the 41-case receipt, current gate metrics, exact image
   archive/source hashes, dependencies/OS licenses and published scope. Then
   normal protected review/merge only if separately authorized; no automatic
   update, release or promotion. If the merge changes executable/packaging
   inputs, or publication would use binaries not bound to the passing scan and
   acceptance, the previous result cannot be reused to claim qualification.
   If the merged source tree is exactly the reviewed tree, record the distinct
   reviewed runtime/head and merge identities; don't claim another OCI digest
   was tested merely because source inputs compare equal.
4. These jobs retain checksummed reports, **not full image archives**. An
   ordinary source-only release can reference the verified source and reports
   if that publication is separately approved. OCI publishing must arrange
   retention/attestation of the actual approved artifacts before spending a
   new grant, or prove exact reproducibility of the to-be-published digest
   under a separately reviewed plan; do not publish an unrelated rebuild.
   Do not upload image tarballs/model weights via the evidence-report allowlist.
5. Roll back by halting promotion and retaining exact prior source/artefacts;
   don't auto-deploy the known-vulnerable old Debian builds. For an actual
   installation, preserve private config and volumes/snapshots and use the
   last independently authorized digest and its matching runbook, or keep
   the installation stopped until verified. Rollbacks still need review;
   never delete or reset real data to make checks pass.

No public artifact, review-state toggle, label or network resource is
authorized by these notes alone. Unsupported architecture remains explicit:
native Linux arm64 has not been qualified, even if Docker can emulate amd64.
