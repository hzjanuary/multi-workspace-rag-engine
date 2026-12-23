import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import benchmark_embedding_runtime as bench


class EmbeddingRuntimeBenchmarkTests(unittest.TestCase):
    def test_digest_and_size_gate_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            filename = "weights.onnx"
            payload = b"fixture"
            expected = (len(payload), hashlib.sha256(payload).hexdigest())
            with patch.dict(bench.FILES, {filename: expected}, clear=True):
                with self.assertRaisesRegex(RuntimeError, "use --download explicitly"):
                    bench.checked_file(root, filename, download=False)
                asset = root / filename
                asset.write_bytes(payload)
                self.assertEqual(bench.checked_file(root, filename, download=False), asset)
                asset.write_bytes(b"corrupt")
                with self.assertRaisesRegex(RuntimeError, "does not match"):
                    bench.checked_file(root, filename, download=False)

    def test_unavailable_cuda_never_falls_through_to_cpu(self):
        ort = Mock()
        ort.get_available_providers.return_value = ["CPUExecutionProvider"]
        with self.assertRaisesRegex(RuntimeError, "CUDAExecutionProvider unavailable"):
            bench.run_backend("cuda", None, None, 5, None, ort)
        ort.InferenceSession.assert_not_called()

    def test_failed_cuda_initialization_detected_before_workload(self):
        ort = Mock()
        ort.get_available_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        ort.InferenceSession.return_value.get_providers.return_value = ["CPUExecutionProvider"]
        with self.assertRaisesRegex(RuntimeError, "did not initialize"):
            bench.run_backend("cuda", None, None, 5, None, ort)
        ort.InferenceSession.return_value.run.assert_not_called()
