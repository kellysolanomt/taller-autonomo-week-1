"""Adaptador de salida pgvector: implementa `IncidentSemanticSearchPort`.

Persiste un embedding por incidente en PostgreSQL (extensión `pgvector`) y busca por
similitud coseno. Los embeddings los produce un proveedor inyectable con la interfaz
`embed_query(texto) -> list[float]` (la de LangChain); por defecto, Gemini
(`gemini-embedding-001`, 768 dimensiones) con `GEMINI_API_KEY`.
"""

import os
from typing import Any, Optional

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from src.domain.models import IncidentStatus, SimilarIncidentMatch

_EMBEDDING_MODEL = "gemini-embedding-001"
_EMBEDDING_DIM = 768
# Estados considerados abiertos para la búsqueda (constante interna fija).
_OPEN_STATUSES = ("OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED")
_SNIPPET_CHARS = 200


def _default_embeddings() -> Any:
    """Construye el proveedor Gemini por defecto (import perezoso: solo si hace falta)."""
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "Falta GEMINI_API_KEY: defínela o inyecta un proveedor de embeddings."
        )
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    return GoogleGenerativeAIEmbeddings(
        model=_EMBEDDING_MODEL,
        output_dimensionality=_EMBEDDING_DIM,
        google_api_key=api_key,
    )


class PgVectorIncidentSemanticStore:
    """Implementa `IncidentSemanticSearchPort` sobre PostgreSQL + pgvector."""

    def __init__(self, dsn: str, embeddings: Optional[Any] = None) -> None:
        self._embeddings = embeddings if embeddings is not None else _default_embeddings()
        self.conn = psycopg.connect(dsn, row_factory=dict_row)
        self._init_schema()

    def _init_schema(self) -> None:
        # La extensión debe existir y estar confirmada ANTES de register_vector(),
        # que consulta el catálogo en busca del tipo `vector`.
        with self.conn.cursor() as cursor:
            cursor.execute("CREATE EXTENSION IF NOT EXISTS vector")
        self.conn.commit()
        register_vector(self.conn)
        with self.conn.cursor() as cursor:
            cursor.execute(
                f"""
                CREATE TABLE IF NOT EXISTS incident_embeddings (
                    incident_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    component TEXT NOT NULL,
                    status TEXT NOT NULL,
                    embedding vector({_EMBEDDING_DIM}) NOT NULL
                )
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_incident_embeddings_hnsw
                ON incident_embeddings USING hnsw (embedding vector_cosine_ops)
                """
            )
        self.conn.commit()

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        vector = Vector(self._embeddings.embed_query(f"{title}\n{raw_text}"))
        with self.conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO incident_embeddings
                (incident_id, title, raw_text, component, status, embedding)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (incident_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    raw_text = EXCLUDED.raw_text,
                    component = EXCLUDED.component,
                    status = EXCLUDED.status,
                    embedding = EXCLUDED.embedding
                """,
                (incident_id, title, raw_text, component, status, vector),
            )
        self.conn.commit()

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        if limit < 1:
            raise ValueError("limit debe ser >= 1")
        query_vector = Vector(self._embeddings.embed_query(query_text))

        conditions: list[str] = []
        filter_params: list[Any] = []
        if only_open:
            placeholders = ", ".join("%s" for _ in _OPEN_STATUSES)
            conditions.append(f"status IN ({placeholders})")
            filter_params.extend(_OPEN_STATUSES)
        if exclude_incident_id is not None:
            conditions.append("incident_id <> %s")
            filter_params.append(exclude_incident_id)
        where = f"WHERE {' AND '.join(conditions)} " if conditions else ""

        query = (
            "SELECT incident_id, title, component, status, raw_text, "
            "1 - (embedding <=> %s::vector) AS similarity_score "
            f"FROM incident_embeddings {where}"
            "ORDER BY embedding <=> %s::vector LIMIT %s"
        )
        params = (query_vector, *filter_params, query_vector, limit)
        with self.conn.cursor() as cursor:
            cursor.execute(query, params)
            rows = cursor.fetchall()

        # Orden descendente por similitud: filtrar por umbral no rompe el ranking.
        return [
            SimilarIncidentMatch(
                incident_id=row["incident_id"],
                title=row["title"],
                component=row["component"],
                status=row["status"],
                similarity_score=float(row["similarity_score"]),
                snippet=row["raw_text"][:_SNIPPET_CHARS],
            )
            for row in rows
            if float(row["similarity_score"]) >= min_similarity
        ]

    def close(self) -> None:
        self.conn.close()
