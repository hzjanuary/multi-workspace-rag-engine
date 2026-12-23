"""Compare the pinned MiniLM graph on CPU and CUDA; never use live RAG data."""

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter
from urllib.request import urlopen

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "10dbd2f06a8baf40ad285b037edda610c1b9a57c"
FILES = {
    "onnx/model.onnx": (
        90405214,
        "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452",
    ),
    "tokenizer.json": (466247, "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"),
}
TEXTS = (
    "Soil moisture sensors log data once every minute.",
    "The library closes at noon on Sundays.",
    "Bản sao lưu được kiểm tra trước khi khôi phục.",
    "Lượng mưa tháng này thấp hơn trung bình nhiều năm.",
    "A queue stores unfinished jobs for later processing.",
    "Văn phòng mở cửa lúc tám giờ vào ngày làm việc.",
    "This synthetic paragraph exists to check token truncation. " * 80,
    "The blue bus stops near the market.",
)
PROVIDERS = {"cpu": "CPUExecutionProvider", "cuda": "CUDAExecutionProvider"}


def checked_file(cache, relative, download):
    size, digest = FILES[relative]
    path = cache / relative
    if not path.exists():
        if not download:
            raise RuntimeError(f"Missing {relative}; use --download explicitly.")
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{relative}"
        with urlopen(url, timeout=60) as response:
            data = response.read(size + 1)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError(f"Download does not match the pinned {relative}.")
        path.write_bytes(data)
    if path.stat().st_size != size or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise RuntimeError(f"Cached {relative} does not match the pinned bytes.")
    return path


def run_backend(backend, model, tokenizer, repetitions, np, ort):
    name = PROVIDERS[backend]
    if name not in ort.get_available_providers():
        raise RuntimeError(f"{name} unavailable: {ort.get_available_providers()}")

    def make_session(profiling, prefix=""):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.enable_profiling = profiling
        if profiling:
            options.profile_file_prefix = prefix
        session = ort.InferenceSession(str(model), sess_options=options, providers=[name])
        session.disable_fallback()
        if session.get_providers()[0] != name:
            raise RuntimeError(f"{name} did not initialize (refusing fallback).")
        return session

    def run_batch(session, texts):
        tokens = tokenizer.encode_batch(texts)
        inputs = {
            "input_ids": np.asarray([x.ids for x in tokens], dtype=np.int64),
            "attention_mask": np.asarray([x.attention_mask for x in tokens], dtype=np.int64),
            "token_type_ids": np.asarray([x.type_ids for x in tokens], dtype=np.int64),
        }
        required = {x.name for x in session.get_inputs()}
        hidden = session.run(None, {k: v for k, v in inputs.items() if k in required})[0]
        mask = np.asarray(inputs["attention_mask"], dtype=np.float32)[..., None]
        pooled = (hidden * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1e-9, None)
        vectors = pooled / np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9, None)
        if vectors.shape != (len(texts), 384) or not np.isfinite(vectors).all():
            raise RuntimeError("Invalid embedding output.")
        return vectors

    session = make_session(False)
    vector_sample = run_batch(session, list(TEXTS))
    measurements = []
    for batch in (1, 4, 16):
        rows = [TEXTS[(i + 6) % len(TEXTS)] for i in range(batch)]
        for _ in range(2):
            run_batch(session, rows)
        timings = []
        for _ in range(repetitions):
            start = perf_counter()
            run_batch(session, rows)
            timings.append((perf_counter() - start) * 1000)
        median = statistics.median(timings)
        results = {
            "batch": batch,
            "median_ms": median,
            "p95_ms_nearest_rank": sorted(timings)[math.ceil(0.95 * len(timings)) - 1],
            "documents_per_second_at_median": batch * 1000 / median,
            "samples_ms": timings,
        }
        measurements.append(results)
    # Profile separately: profiler overhead must not contaminate timings. Count
    # node events, not layers or time fractions. CPU shape nodes may be present.
    with tempfile.TemporaryDirectory(prefix="ort-profile-") as directory:
        profile = make_session(True, str(Path(directory) / "trace"))
        run_batch(profile, list(TEXTS))
        trace = json.loads(Path(profile.end_profiling()).read_text(encoding="utf-8"))
    counts: dict[str, int] = {}
    for event in trace:
        provider = event.get("args", {}).get("provider")
        if event.get("cat") == "Node" and provider:
            counts[provider] = counts.get(provider, 0) + 1
    if not counts.get(name):
        raise RuntimeError(f"The probe did not observe execution on {name}: {counts}")
    return {"provider": name, "profile_node_events": counts, "batches": measurements}, vector_sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--provider", choices=("cpu", "cuda", "both"), default="cpu")
    parser.add_argument(
        "--repetitions", type=int, default=30, choices=range(5, 101), metavar="5..100"
    )
    parser.add_argument("--download", action="store_true", help="Download both pinned artifacts.")
    args = parser.parse_args()
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer
    from tokenizers import __version__ as tokenizer_version

    ort.disable_telemetry_events()
    model = checked_file(args.cache, "onnx/model.onnx", args.download)
    tokenizer = Tokenizer.from_file(str(checked_file(args.cache, "tokenizer.json", args.download)))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding()
    if len(tokenizer.encode(TEXTS[6]).ids) != 256:
        raise RuntimeError("Truncation fixture did not reach the production token cap.")
    backend_names = ("cpu", "cuda") if args.provider == "both" else (args.provider,)
    runs, samples = [], {}
    gpu = None
    if "cuda" in backend_names:
        try:
            gpu = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
                text=True,
                timeout=5,
            ).splitlines()
        except (OSError, subprocess.SubprocessError):
            gpu = None
    for backend in backend_names:
        run, vectors = run_backend(backend, model, tokenizer, args.repetitions, np, ort)
        runs.append(run)
        samples[backend] = vectors
    cpu_model = platform.processor() or platform.machine()
    procinfo = Path("/proc/cpuinfo")
    if procinfo.exists():
        cpu_model = next(
            (
                row.split(":", 1)[1].strip()
                for row in procinfo.read_text().splitlines()
                if row.startswith("model name")
            ),
            cpu_model,
        )
    visible_cpus = os.cpu_count()
    if hasattr(os, "sched_getaffinity"):
        visible_cpus = len(os.sched_getaffinity(0))
    report = {
        "schema_version": 2,
        "model_id": MODEL,
        "revision": REVISION,
        "verified_files": [
            {"path": path, "sha256": digest, "bytes": size}
            for path, (size, digest) in FILES.items()
        ],
        "fixture_sha256": hashlib.sha256(
            json.dumps(TEXTS, ensure_ascii=False).encode()
        ).hexdigest(),
        "environment": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "onnxruntime": ort.__version__,
            "tokenizers": tokenizer_version,
            "os": platform.system(),
            "cpu": cpu_model,
            "visible_logical_cpus": visible_cpus,
            "gpu_devices": gpu,
        },
        "method": {
            "max_tokens": 256,
            "repetitions": args.repetitions,
            "warmup_per_batch": 2,
            "intra_threads": 2,
            "inter_threads": 1,
        },
        "runs": runs,
    }
    if args.provider == "both":
        cpu, cuda = samples["cpu"], samples["cuda"]
        normalized = (cpu * cuda).sum(axis=1) / (
            np.linalg.norm(cpu, axis=1) * np.linalg.norm(cuda, axis=1)
        )
        report["parity"] = {
            "sample_count": len(normalized),
            "min_cosine": float(normalized.min()),
            "max_abs_diff": float(np.abs(cpu - cuda).max()),
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
