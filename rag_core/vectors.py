import os
from collections.abc import Sequence

from qdrant_client import QdrantClient, models

from .errors import RagError
from .settings import CLOUD_KEY_ENV, CLOUD_MODEL_ID, Settings, identifier


def collection(wid: str) -> str:
    return "rag_" + identifier(wid)


class Vectors:
    def __init__(self, settings: Settings):
        self.dimension = settings.dimension
        self.cloud = settings.embedding_backend == "qdrant-cloud"
        key = os.environ.get(CLOUD_KEY_ENV, "").strip() if self.cloud else settings.qdrant_key
        if self.cloud and not key:
            raise RagError("qdrant_cloud_key_missing", 503)
        self.client = QdrantClient(
            url=settings.qdrant_url,
            api_key=key,
            timeout=5,
            check_compatibility=False,
            cloud_inference=self.cloud,
            trust_env=not self.cloud,
            follow_redirects=False,
        )

    def collection_name(self, wid: str) -> str:
        return "rag_qc_e5v1_" + identifier(wid) if self.cloud else collection(wid)

    def embedding_input(self, text: str, *, query: bool = False) -> models.Document:
        if not self.cloud:
            raise RagError("qdrant_cloud_embedding_not_enabled", 409)
        prefix = "query: " if query else "passage: "
        return models.Document(text=prefix + text, model=CLOUD_MODEL_ID)

    def _valid_vector(self, vector: list[float] | models.Document, *, query: bool = False) -> bool:
        if isinstance(vector, models.Document):
            prefix = "query: " if query else "passage: "
            return (
                self.cloud
                and vector.model == CLOUD_MODEL_ID
                and vector.text.startswith(prefix)
                and not vector.options
            )
        return not self.cloud and len(vector) == self.dimension

    def ready(self) -> bool:
        try:
            self.client.get_collections()
            return True
        except Exception:
            return False

    def ensure(self, wid: str, create: bool = False):
        name = self.collection_name(wid)
        try:
            if not self.client.collection_exists(name):
                if not create:
                    raise RagError("index_missing", 503)
                self.client.create_collection(
                    name,
                    vectors_config=models.VectorParams(
                        size=self.dimension, distance=models.Distance.COSINE
                    ),
                )
            info = self.client.get_collection(name)
            config = info.config.params.vectors
            if (
                not isinstance(config, models.VectorParams)
                or config.size != self.dimension
                or config.distance != models.Distance.COSINE
            ):
                raise RagError("index_dimension_mismatch", 409)
            if self.cloud:
                # Managed Cloud collections use strict filtering by default.
                for field in ("workspace", "document"):
                    payload_index = info.payload_schema.get(field)
                    if payload_index is None and create:
                        self.client.create_payload_index(
                            name, field, models.PayloadSchemaType.KEYWORD, wait=True
                        )
                    elif (
                        payload_index is None
                        or payload_index.data_type != models.PayloadSchemaType.KEYWORD
                    ):
                        raise RagError("index_payload_schema_mismatch", 409)
        except RagError:
            raise
        except Exception:
            raise RagError("qdrant_unavailable", 503) from None

    def upsert(
        self, wid: str, chunks: list[dict], vectors: Sequence[list[float] | models.Document]
    ):
        if len(chunks) != len(vectors) or any(not self._valid_vector(v) for v in vectors):
            raise RagError("embedding_dimension_error", 409)
        self.ensure(wid, create=True)
        try:
            for start in range(0, len(chunks), 32):
                points = [
                    models.PointStruct(
                        id=c["id"],
                        vector=v,
                        payload={"workspace": wid, "document": c["document"], "chunk": c["id"]},
                    )
                    for c, v in zip(
                        chunks[start : start + 32], vectors[start : start + 32], strict=True
                    )
                ]
                self.client.upsert(self.collection_name(wid), points=points, wait=True)
        except Exception:
            raise RagError("qdrant_unavailable", 503) from None

    def search(
        self, wid: str, vector: list[float] | models.Document, documents: list[str]
    ) -> list[tuple[str, float]]:
        if not self._valid_vector(vector, query=True):
            raise RagError("embedding_dimension_error", 409)
        self.ensure(wid)
        try:
            points = self.client.query_points(
                self.collection_name(wid),
                query=vector,
                query_filter=models.Filter(
                    must=[
                        models.FieldCondition(key="workspace", match=models.MatchValue(value=wid)),
                        models.FieldCondition(key="document", match=models.MatchAny(any=documents)),
                    ]
                ),
                limit=64,
                with_payload=False,
            ).points
            return [(str(p.id).replace("-", ""), p.score) for p in points]
        except Exception:
            raise RagError("qdrant_unavailable", 503) from None

    def delete(self, wid: str):
        try:
            if self.client.collection_exists(self.collection_name(wid)):
                self.client.delete_collection(self.collection_name(wid))
        except Exception:
            raise RagError("qdrant_unavailable", 503) from None
