import json

import httpx
import pytest
from pydantic import ValidationError
from qdrant_client import QdrantClient, models

from rag_core import backup
from rag_core.errors import RagError
from rag_core.service import Service
from rag_core.settings import CLOUD_KEY_ENV, CLOUD_MODEL_ID, initialize, load_settings
from rag_core.store import Store
from rag_core.vectors import Vectors, collection

CLOUD_URL = "https://cluster.us-example.aws.cloud.qdrant.io"


def enable(settings):
    return type(settings).model_validate(
        {**settings.model_dump(), "qdrant_url": CLOUD_URL, "embedding_backend": "qdrant-cloud"}
    )


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://cluster.us-example.aws.cloud.qdrant.io",
        "https://127.0.0.1:6333",
        "https://cluster.cloud.qdrant.io.invalid",
        "https://cluster.cloud.qdrant.io/path",
        "https://example.com@cluster.cloud.qdrant.io",
    ],
)
def test_cloud_rejects_non_managed_endpoints(settings, endpoint):
    with pytest.raises(ValidationError):
        type(settings).model_validate(
            {**settings.model_dump(), "qdrant_url": endpoint, "embedding_backend": "qdrant-cloud"}
        )


def test_cloud_fresh_state_and_no_default_migration(settings, tmp_path, monkeypatch):
    config, state = tmp_path / "config" / "cloud.json", tmp_path / "cloud-state"
    initialize(config, state, CLOUD_URL)
    cloud = load_settings(config)
    assert cloud.generation_enabled is False and cloud.model_dir is None
    assert cloud.index_metadata["model_id"] == CLOUD_MODEL_ID
    assert settings.index_metadata != cloud.index_metadata
    assert settings.dimension == cloud.dimension == 384
    Store(settings)
    with pytest.raises(RagError, match="embedding_backend_requires_separate_state"):
        Store(enable(settings))
    Store(cloud)
    with pytest.raises(RagError, match="embedding_backend_requires_separate_state"):
        Store(settings.model_copy(update={"state_dir": state}))
    monkeypatch.delenv(CLOUD_KEY_ENV, raising=False)
    with pytest.raises(RagError, match="qdrant_cloud_key_missing"):
        Vectors(cloud)


def test_qdrant_cloud_wire_protocol_and_isolation(settings, monkeypatch):
    cloud = enable(settings)
    monkeypatch.setenv(CLOUD_KEY_ENV, "synthetic-test-key")
    true_local = QdrantClient(":memory:")
    config = models.VectorParams(size=384, distance=models.Distance.COSINE)
    true_local.create_collection("stub", vectors_config=config)
    collection_info = true_local.get_collection("stub").model_dump(mode="json")
    requests = []
    index = {}
    payload_indexes = {}
    outage = False

    def handle(request):
        nonlocal outage
        assert request.url.host == "cluster.us-example.aws.cloud.qdrant.io"
        assert request.headers["api-key"] == "synthetic-test-key"
        requests.append(request)
        path = request.url.path
        if path.endswith("/exists"):
            result = {"exists": path.split("/")[-2] in index}
        elif path.endswith("/points/query"):
            if outage:
                return httpx.Response(503, text="synthetic withheld provider content")
            result = {
                "points": [
                    {"id": cid, "version": 1, "score": 0.88} for cid in index[path.split("/")[-3]]
                ]
            }
        elif path.endswith("/points") and request.method == "PUT":
            coll = path.split("/")[-2]
            index[coll].extend(point["id"] for point in json.loads(request.content)["points"])
            result = {"operation_id": 1, "status": "completed"}
        elif path.endswith("/index") and request.method == "PUT":
            body = json.loads(request.content)
            assert body["field_schema"] == "keyword"
            payload_indexes[path.split("/")[-2]][body["field_name"]] = {
                "data_type": "keyword",
                "points": 0,
            }
            result = {"operation_id": 1, "status": "completed"}
        elif request.method == "PUT":
            index[path.split("/")[-1]] = []
            payload_indexes[path.split("/")[-1]] = {}
            result = True
        else:
            result = {**collection_info, "payload_schema": payload_indexes[path.split("/")[-1]]}
        return httpx.Response(200, json={"result": result, "status": "ok", "time": 0})

    def factory(**kwargs):
        assert kwargs["cloud_inference"] is True
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return QdrantClient(**kwargs, transport=httpx.MockTransport(handle))

    monkeypatch.setattr("rag_core.vectors.QdrantClient", factory)
    service = Service(
        cloud,
        extractor=lambda *_: [
            {"text": "Vườn cam dùng nước mưa.", "page": None, "ordinal": 0, "start": 0, "end": 22}
        ],
    )
    wid = service.store.create_workspace("owner", "cloud-test")["id"]
    job = service.submit("owner", wid, "garden.txt", b"test")
    assert service.run_one()
    assert service.job("owner", wid, job["id"])["state"] == "COMPLETED"
    remote_name = service.vectors.collection_name(wid)
    assert remote_name != collection(wid)
    assert set(index) == {remote_name}
    assert set(payload_indexes[remote_name]) == {"workspace", "document"}
    wire_put = next(json.loads(r.content) for r in requests if r.url.path.endswith("/points"))
    assert wire_put["points"][0]["vector"] == {
        "text": "passage: Vườn cam dùng nước mưa.",
        "model": CLOUD_MODEL_ID,
    }
    assert set(wire_put["points"][0]["payload"]) == {"workspace", "document", "chunk"}
    assert service.search("owner", wid, "Vườn dùng nước gì?")["status"] == "matched"
    wire_query = json.loads(requests[-1].content)
    assert wire_query["query"]["nearest"] == {
        "text": "query: Vườn dùng nước gì?",
        "model": CLOUD_MODEL_ID,
    }
    assert wire_query["filter"]["must"][0]["match"]["value"] == wid
    assert wire_query["filter"]["must"][1]["match"]["any"] == [job["document"]]
    with pytest.raises(RagError, match="workspace_not_found"):
        service.search("a" * 32, wid, "unauthorized")
    with pytest.raises(RagError, match="embedding_dimension_error"):
        service.vectors.search(wid, [1.0] * 384, [job["document"]])
    with pytest.raises(RagError, match="embedding_dimension_error"):
        service.vectors.search(wid, models.Document(text="query: wrong", model="paid/route"), [])
    outage = True
    with pytest.raises(RagError, match="qdrant_unavailable"):
        service.search("owner", wid, "Vườn dùng nước gì?")


def test_cloud_manifest_cannot_restore_into_local(settings, tmp_path):
    source = tmp_path / "backup"
    source.mkdir(mode=0o700)
    manifest = source / "manifest.json"
    manifest.write_text(json.dumps({"format": 1, "index": enable(settings).index_metadata}))
    manifest.chmod(0o600)
    with pytest.raises(RagError, match="backup_version_mismatch"):
        backup.restore(settings, source)
