# Exact request reuse: offline regression replay pilot

This evaluation-only experiment is inspired by [Exact Request Reuse for Regression Testing in Retrieval-Augmented Generation (arXiv:2612.14597)](https://arxiv.org/abs/2612.14597). The paper reported 81/172 avoided post-update generations in a replay of software documentation transitions, but only 12/128 in its uncached temporal-question evaluation with four retrieved passages. Those are the authors' results, not measurements of this engine.

## Reproduce

From the repository root, using Python 3.12, without starting the engine, loading a model, or connecting to a service:

```sh
python scripts/exact_request_reuse_pilot.py
python -m unittest discover -s tests -p test_exact_request_reuse_pilot.py
```

The first command emits a deterministic JSON report with per-case outputs, scores, decision flags and measured decoder invocation counts. The existing pytest suite also discovers the tests. This is **not** a runtime feature: `rag_core`, API endpoints, provider settings, deployment configuration and authorization are unchanged. No live workspaces, credentials, or customer data are read.

## Protocol

Twelve independently authored Vietnamese policy questions cover the four cells of request-change × reference-change (three cases per cell). Each question has a historical and a current synthetic policy snapshot. The decoder takes only the ordered, permitted evidence in the request; it returns the first matching subject's value and citation, or abstains. Gold references are separately declared and never passed to the decoder or used for cache eligibility. An intentionally stale retrieval can therefore retain an obsolete citation even though the reference changes.

A complete historical archive is built first. The baseline independently regenerates all current responses. The alternative replays only exact historical request matches and computes missing responses without adding them to the historical archive. **Both paths score every response against the current reference**, including abstentions and citations. Correctness is exact equality of the synthetic reference value plus citation (or expected abstention) and support within the request; this is not an open-ended answer or semantic entailment evaluation.

Identity is SHA-256 over canonical UTF-8 key bytes, with the full bytes retained and compared on lookup. The key includes a tenant, workspace, principal and authorization snapshot plus the complete fixture generation input, including model and backend revision, fixed settings, ordered messages, question, evidence IDs/text and order, and explicit empty tools/tool results. A changed permission snapshot or evidence bytes cannot reuse the old answer. The decoder validates its closed schema before lookup, including fixed deterministic settings, and rejects other model/backend revisions, unknown inputs, changed system rules, tool calls and unsupported settings. The authorization snapshot is synthetic; this script does not enforce real access permissions, and a future evaluator must assemble current permitted evidence using the existing service's authorization policy before constructing the key.

## Measured results (CPU fixture; January 2027)

| Request changed | Gold changed | Cases | Reused | Correct now | Regressed |
| --- | --- | ---: | ---: | ---: | ---: |
| No | No | 3 | 3 | 3 | 0 |
| No | Yes | 3 | 3 | 0 | 3 |
| Yes | No | 3 | 0 | 3 | 0 |
| Yes | Yes | 3 | 0 | 2 | 1 |
| **Total** | | **12** | **6** | **8** | **4** |

- Historical archive generation: 12 calls, 12/12 correct before update.
- Fresh rerun: 12 post-update stub calls, 8/12 correct, four regressions.
- Exact replay: six post-update stub calls, 8/12 correct, the same four regressions. All 12 output objects, score objects and regression decisions exactly match full rerunning.
- Four abstentions in both paths; four were expected, but one answer should have abstained and one abstention should have answered. Aggregate counts alone hide these two errors.
- All eight factual answers are supported by their supplied structured evidence; three nevertheless mismatch the current reference because the evidence is obsolete or no longer an acceptable basis for an answer. Citation membership/support does not establish current correctness.
- The six avoided calls (50%) follow by construction from six exact request matches; this is **not a measured LLM accuracy gain, cost reduction, latency result, or production savings estimate**. Including archive construction, the separate full-rerun experiment and replay experiment make 12 + 12 + 6 = 30 fixture calls.

The fixture deliberately exposes a regression produced by a changed request that still ranks old evidence first, and a successful fresh response after a permission change removes evidence. It does not solve retrieval freshness or authorization. Exact reuse only preserves deterministic evaluation behavior relative to full reruns; production provider outputs may be stochastic even at temperature zero. A future evaluation should verify determinism empirically, capture all actual generation inputs (including model/backend revisions, order, settings and external context), keep replay artifacts isolated and protected, and compare on a separate held-out corpus before drawing any workload-wide conclusion. Never reuse an output solely because the question or a document ID matches.
