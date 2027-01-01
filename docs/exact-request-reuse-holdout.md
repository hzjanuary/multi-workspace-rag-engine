# Exact request reuse: synthetic holdout traces

This extends the [12-case pilot](exact-request-reuse-pilot.md), not the serving
engine. The frozen v1 decoder, key construction, archive and scorer are reused
without modification or threshold tuning. The 20 new Vietnamese policy subjects
are disjoint from the original 12; all are invented. Five explicit traces vary
the frequency/order of repeated requests. This is a controlled holdout of cases,
not a random sample of real workloads.

## Reproduce

From the repository root, with Python 3.12:

```sh
python -m scripts.exact_request_reuse_holdout > holdout.json
python -m pytest -q tests/test_exact_request_reuse_holdout.py tests/test_exact_request_reuse_pilot.py
```

The runner needs only the standard library. The fixture-and-schedule SHA-256
is `2616e6345fd3b7c1d38a82a3dff1b5d5fc439e68b8e78868ee1223cb3548f545`;
the pretty-printed report (UTF-8, LF) SHA-256 is
`cb30ea76e0d4833414de41a7edd2594583f406e5dcb60fe6babe03b533229253`.
The original 12-case output remains byte-identical
(`985c911200ea433f9564881728cfd10302abd5bf5aee8aec8b8412a205e0a9dd`).

Every trace independently builds 20 historical records. For every current
event the baseline decodes afresh, while replay looks up only the frozen
archive and decodes misses. New misses do not enter the archive even when
repeated. Both branches rescore every event with the same current reference.
A separately declared expected hit and direct full-request equality across
the historical records must agree with the actual archive decision. All
outputs, score dictionaries and regression decisions are compared event
by event. Historical references are separate from the request/cache key.

The cases cover stable factual and abstaining requests, unchanged inputs
whose references change or disappear, four independently changed scope
components despite byte-identical payloads, evidence reordering (including
conflicting values), changed distractors, same-value citation version changes,
authorization revocation, permitted-evidence changes, nonbreaking spaces and
decomposed Unicode. Original tests still cover rejection of unsupported
or nondeterministic configurations and digest collisions; no such requests
are counted as cache misses or decoded in this trace.

## Results

| Trace | Events | Distinct cases | Fresh calls | Replay calls | Saved calls | Correct (both) | Regressions (both) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Cold (no exact matches) | 15 | 15 | 15 | 15 | 0 (0%) | 14 | 1 |
| Mixed (all unique) | 20 | 20 | 20 | 15 | 5 (25%) | 16 | 4 |
| Burst (frequent repeats) | 20 | 7 | 20 | 4 | 16 (80%) | 12 | 8 |
| Warm (repeat-heavy) | 34 | 9 | 34 | 4 | 30 (88.2%) | 15 | 19 |
| Burst, reversed | 20 | 7 | 20 | 4 | 16 (80%) | 12 | 8 |

Across 109 trace events there were zero hit-decision disagreements and
zero output/score/regression disagreements. No archive changed. The reversed
burst produced the exact row sequence in reverse; three repeated tenant
misses still required three decoder calls. Every historical record was
correct. Across the 20 distinct mixed cases, three supported citations
were stale under current gold, one abstention was incorrect and one expected
abstention was missed. Those four regressions were detected identically by
fresh and replay. In the warm trace, high reuse coexists with 19 erroneous
events, showing that the cache does not improve request quality. These repeated
errors are not independent observations.

The table counts **post-update** decoder calls only, with an already-existing
archive. A newly built archive costs 20 extra historical calls per trace
(100 across all five independent runs); constructing it solely for replay may
cost more than a fresh-only evaluation. Comparing fresh and replay including
the same historical grading adds 20 calls to both columns.

These designed workloads vary savings from 0% to 88.2%; the 50% observed in
the original balanced pilot is not a general rate. No averaging these traces
into a production estimate is justified. The deterministic stub does no model
inference or retrieval; these are not model quality, latency, storage, money,
or energy measurements. Real authorized traces and independently validated
decoder determinism would be required before any production decision.
No data from real tenants, external model calls, GPU, service configuration,
or deployment is involved.
