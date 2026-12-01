"""Pruebas del adaptador pgvector (`PgVectorIncidentSemanticStore`).

Las pruebas de integración requieren PostgreSQL con pgvector y se omiten si no está
definida `PGVECTOR_TEST_DSN`.
"""

import hashlib
import inspect
import os

import pytest

from src.adapters.outbound import pgvector_semantic_store as module
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore
from src.application.ports import IncidentSemanticSearchPort


class FakeEmbeddings:
    """Embeddings deterministas (bolsa de palabras hasheada, 768 dims, normalizado)."""

    def embed_query(self, text: str) -> list[float]:
        vec = [0.0] * 768
        for word in text.lower().split():
            idx = int(hashlib.md5(word.encode()).hexdigest(), 16) % 768
            vec[idx] += 1.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]


def test_cumple_el_puerto_semantico():
    store = object.__new__(PgVectorIncidentSemanticStore)
    assert isinstance(store, IncidentSemanticSearchPort)


def test_extension_se_crea_antes_de_register_vector():
    source = inspect.getsource(module.PgVectorIncidentSemanticStore._init_schema)
    assert source.index("CREATE EXTENSION") < source.index("commit()") < source.index(
        "register_vector(self.conn)"
    )
    assert "hnsw (embedding vector_cosine_ops)" in source


def test_sin_api_key_falla_con_mensaje_claro(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        module._default_embeddings()


DSN = os.environ.get("PGVECTOR_TEST_DSN")


@pytest.fixture
def store():
    s = PgVectorIncidentSemanticStore(DSN, embeddings=FakeEmbeddings())
    with s.conn.cursor() as cur:
        cur.execute("TRUNCATE incident_embeddings")
    s.conn.commit()
    yield s
    s.close()


@pytest.mark.skipif(not DSN, reason="PGVECTOR_TEST_DSN no definida")
def test_indexa_y_busca_con_filtros(store):
    store.index_incident("A", "Base de datos caída", "postgres no responde conexiones", "db", "OPEN")
    store.index_incident("B", "Base de datos lenta", "postgres no responde conexiones", "db", "RESOLVED")
    store.index_incident("C", "Botón desalineado", "ajuste visual de interfaz", "ui", "OPEN")

    abiertos = store.search_similar("postgres no responde conexiones", min_similarity=0.5)
    assert [m.incident_id for m in abiertos] == ["A"]
    assert abiertos[0].similarity_score > 0.9

    todos = store.search_similar("postgres no responde conexiones", only_open=False, min_similarity=0.5)
    assert {m.incident_id for m in todos} == {"A", "B"}

    sin_a = store.search_similar(
        "postgres no responde conexiones", only_open=False, exclude_incident_id="A", min_similarity=0.5
    )
    assert [m.incident_id for m in sin_a] == ["B"]
