# Pinned MiniLM: CPU and CUDA embedding latency

Research-only experiment. Production stays CPU-first; there is no new
provider, dependency, Docker image, or automatic GPU/model download. Do not
use these results as release qualification or as proof of retrieval quality.

## Question and controls

For the exact graph used by RAG Engine, how does embedding latency vary
across batch sizes 1, 4 and 16 when only the ONNX execution provider
changes? The eight fixed, synthetic English/Vietnamese fixtures include
one string truncated to 256 tokens. The benchmark reproduces the current
attention-mask mean pooling, L2 normalization and 384-dimensional output.
Batch throughput comes from warmed median latency. P95 is nearest rank;
all measurements are published with the software/hardware metadata.
Timings include tokenization, ONNX inference, GPU-to-host output (on CUDA),
and NumPy pooling; they do not include download, session creation,
indexing, retrieval, or generation.

## Reproduce

Use a clean Python environment. Benchmark wheels are independent of the
application lockfile; compare CPU and CUDA in the **same** GPU runtime
using the same wheel and fixtures before making a speedup claim.

```bash
python -m venv /tmp/rag-embedding-cpu
/tmp/rag-embedding-cpu/bin/pip install numpy==2.2.6 tokenizers==0.22.1 onnxruntime==1.23.2
/tmp/rag-embedding-cpu/bin/python scripts/benchmark_embedding_runtime.py \
  --cache /tmp/rag-embedding-model --output /tmp/rag-embedding-cpu.json \
  --provider cpu --repetitions 30 --download
```

On Colab select an NVIDIA GPU runtime and use the following shell commands
from the cloned checkout (e.g. in a `%%bash` cell). The install may be
large because it supplies GPU runtime libraries. No mounting Drive or
entering credentials is required.

```bash
set -e
nvidia-smi
uv venv --python "$(command -v python)" /tmp/rag-embedding-gpu
uv pip install --python /tmp/rag-embedding-gpu/bin/python numpy==2.2.6 tokenizers==0.22.1 \
  'onnxruntime-gpu[cuda,cudnn]==1.23.2'
/tmp/rag-embedding-gpu/bin/python -c \
  "import onnxruntime as ort, runpy, sys; ort.preload_dlls(directory=''); sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')" \
  scripts/benchmark_embedding_runtime.py \
  --cache /tmp/rag-embedding-model --output /tmp/rag-embedding-both.json \
  --provider both --repetitions 30 --download
```

If CUDA can't initialize or the profiler cannot confirm CUDA node execution,
the benchmark fails instead of timing only CPU under a CUDA label. A
separate un-timed profiling pass counts node events by provider; CPU nodes
in a CUDA session are reported, not treated as GPU work. The parity metrics
are minimum cosine similarity and maximum absolute coordinate difference
on the eight texts; they are descriptive, not a general quality claim.

`--download` explicitly retrieves ~91 MB from the pinned public Hugging
Face revision, without sending fixture text. Both assets are SHA-256
verified on every run. Omit the flag to run entirely offline against an
already populated cache. Do not publish model weights, caches or profiles.
See [provider models](../provider-models.md#explicit-local-embeddings).

## Evidence and limitations

The [CPU smoke result](embedding-runtime-cpu.json) is an actual Linux
shared-cloud run (AMD EPYC 7763; Python 3.12.16; ORT 1.23.2; 30
samples per batch). The profile recorded 284 CPU execution events.

| Batch size | Median (ms) | P95 (ms) | Docs/s at median |
|---:|---:|---:|---:|
| 1 | 211.94 | 677.95 | 4.72 |
| 4 | 523.88 | 1096.64 | 7.64 |
| 16 | 2470.02 | 8477.05 | 6.48 |

The shared host shows substantial timing variance; do not generalize these
figures or compare this host against Colab to claim a GPU speedup. Batch
groups have different fixture mixes, so the table is not a controlled
claim about optimal batch size. Use the paired Colab CPU/CUDA mode instead.

## Paired Colab T4 run

The [paired raw result](embedding-runtime-colab.json) was collected on one
Colab runtime (two visible Intel Xeon logical CPUs and one NVIDIA Tesla T4,
driver 580.82.07, Python 3.13.18, ORT GPU 1.23.2). The CPU and CUDA paths
ran the exact same graph, tokenizer, and batch fixtures. All 30 trials per
batch/provider are retained. The version-2 report represents each verified
artifact as a typed path, digest and byte-count record; timing and parity
values are unchanged from the captured runs.

| Batch | CPU median ms | CPU P95 ms | T4 median ms | T4 P95 ms | Median speedup |
|---:|---:|---:|---:|---:|---:|
| 1 | 71.10 | 98.68 | 9.07 | 10.95 | 7.84x |
| 4 | 323.86 | 671.02 | 15.03 | 16.47 | 21.55x |
| 16 | 1314.87 | 2285.02 | 49.56 | 52.86 | 26.53x |

The CUDA profile recorded 214 CUDA and 76 CPU node events; this was mixed
execution, not an assertion that every operation ran on the T4. Minimum
cosine similarity across eight vectors rounded to 1.0; maximum coordinate
difference was 1.6391e-7. This is a single synthetic microbenchmark
on one Colab runtime, not a claim about production support, full RAG
throughput, multilingual retrieval quality, energy use, or other GPUs.
