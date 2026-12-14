"""Code chunk writes and hybrid vector/full-text retrieval."""

from .embeddings import Embedder, vector_literal


def upsert_code_chunk(
    connection,
    embedder: Embedder,
    *,
    repository: str,
    source_revision: str,
    path: str,
    chunk_index: int,
    content: str,
    indexed_at=None,
) -> int:
    embedding = vector_literal(embedder, content)
    cursor = connection.cursor()
    try:
        cursor.execute(
            """INSERT INTO code_chunks
                   (repository, source_revision, path, chunk_index, content, embedding, last_indexed_at)
               VALUES (%s, %s, %s, %s, %s, %s::vector,
                       COALESCE(%s::timestamptz, clock_timestamp()))
               ON CONFLICT (repository, source_revision, path, chunk_index)
               DO UPDATE SET content = EXCLUDED.content,
                             embedding = EXCLUDED.embedding,
                             last_indexed_at = clock_timestamp()
               RETURNING chunk_id""",
            (repository, source_revision, path, chunk_index, content, embedding, indexed_at),
        )
        row = cursor.fetchone()
        connection.commit()
        return int(row[0])
    finally:
        cursor.close()


def search_code_chunks(
    connection,
    embedder: Embedder,
    *,
    repository: str,
    source_revision: str,
    query: str,
    limit: int = 5,
) -> list[dict[str, object]]:
    if not 1 <= limit <= 100:
        raise ValueError("Search limit must be between 1 and 100.")
    vector = vector_literal(embedder, query)
    candidates = max(20, limit * 4)
    cursor = connection.cursor()
    try:
        cursor.execute(
            """WITH vector_hits AS (
                   SELECT chunk_id,
                          row_number() OVER (ORDER BY embedding <=> %s::vector) AS rank
                   FROM code_chunks
                   WHERE repository = %s AND source_revision = %s
                   ORDER BY embedding <=> %s::vector
                   LIMIT %s
               ), text_hits AS (
                   SELECT chunk_id,
                          row_number() OVER (
                              ORDER BY ts_rank(search_document, plainto_tsquery('english', %s)) DESC
                          ) AS rank
                   FROM code_chunks
                   WHERE repository = %s AND source_revision = %s
                     AND search_document @@ plainto_tsquery('english', %s)
                   ORDER BY ts_rank(search_document, plainto_tsquery('english', %s)) DESC
                   LIMIT %s
               ), ranked AS (
                   SELECT chunk_id, 1.0 / (60 + rank) AS score FROM vector_hits
                   UNION ALL
                   SELECT chunk_id, 1.0 / (60 + rank) AS score FROM text_hits
               )
               SELECT c.chunk_id, c.repository, c.source_revision, c.path,
                      c.chunk_index, c.content, sum(r.score) AS score
               FROM ranked r JOIN code_chunks c USING (chunk_id)
               GROUP BY c.chunk_id, c.repository, c.source_revision,
                        c.path, c.chunk_index, c.content
               ORDER BY score DESC
               LIMIT %s""",
            (
                vector,
                repository,
                source_revision,
                vector,
                candidates,
                query,
                repository,
                source_revision,
                query,
                query,
                candidates,
                limit,
            ),
        )
        return [
            {
                "chunk_id": row[0],
                "repository": row[1],
                "source_revision": row[2],
                "path": row[3],
                "chunk_index": row[4],
                "content": row[5],
                "score": float(row[6]),
            }
            for row in cursor.fetchall()
        ]
    finally:
        cursor.close()
