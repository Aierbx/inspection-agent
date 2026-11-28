import asyncio
import re

from app.rag.ingest import create_embeddings, get_or_create_collection, load_catalog, load_manifest
from app.rag.bm25_index import BM25Index
from app.rag.rerank import rerank_chunks
from app.rag.tokenize import extract_ids
from app.config import Settings
from app.evidence_policy import report_citable_only
from app.workload import limit_retrieval

settings = Settings()

def rrf_fuse(vector_hits: list[dict], bm25_hits: list[dict], k: int = 60) -> list[dict]:
    hits_by_id: dict[str, dict] = {}
    scores_by_id: dict[str, float] = {}

    for hits in (vector_hits, bm25_hits):
        seen: set[str] = set()

        for rank, hit in enumerate(hits, start=1):
            chunk_id = hit["chunk_id"]
            if chunk_id in seen:
                continue
            seen.add(chunk_id)

            hits_by_id.setdefault(chunk_id, hit)
            scores_by_id[chunk_id] = (scores_by_id.get(chunk_id, 0.0) + 1 / (k + rank))

    ranked_ids = sorted(
        scores_by_id,
        key=scores_by_id.__getitem__,
        reverse=True,
    )

    return [{**hits_by_id[chunk_id], "rrf_score": scores_by_id[chunk_id]} for chunk_id in ranked_ids]


@limit_retrieval
async def search_knowledge_base(
    query: str,
    mode: str,
    top_k: int = 5,
    strategy: str = "hybrid",
    manual_family: str | None = None,
):
    top_k = min(top_k, 5)
    candidate_k = top_k
    if strategy == "hybrid":
        candidate_k = top_k * 2
    elif strategy == "hybrid_rerank":
        candidate_k = settings.RERANK_CANDIDATE_K
    filters = {}
    if mode == "current" or report_citable_only.get():
        filters["citation_eligible"] = True
    if manual_family is not None:
        filters["manual_family"] = manual_family

    if extract_ids(query):
        catalog = await asyncio.to_thread(load_catalog)
        known_manuals = {
            document_id
            for versions in catalog["manual_families"].values()
            for document_id in versions.values()
            if isinstance(document_id, str)
        }
        manifest = await asyncio.to_thread(load_manifest)
        known_manuals.update(record['document_id'] for record in manifest.get('documents', {}).values()
                             if isinstance(record.get('document_id'), str))
        explicit_manuals = [
            document_id for document_id in known_manuals
            if re.search(r"(?<![A-Za-z0-9-])" + re.escape(document_id) + r"(?![A-Za-z0-9-])",
                         query, flags=re.IGNORECASE)
        ]
        # Scope one named indexed document by metadata, including report IDs
        # absent from chunk bodies. Multiple documents remain a comparison.
        if len(explicit_manuals) == 1:
            filters["document_id"] = explicit_manuals[0]

    bm25_where = filters or None
    chroma_where = bm25_where
    if len(filters) > 1:
        chroma_where = {"$and": [{key: value} for key, value in filters.items()]}

    if strategy in ("vector", "hybrid", "hybrid_rerank"):
        query_embeddings = await asyncio.to_thread(
            create_embeddings,
            [query]
        )
        query_embedding = query_embeddings[0]

        collection = await asyncio.to_thread(
            get_or_create_collection
        )

        result = await asyncio.to_thread(
            collection.query,
            query_embeddings = [query_embedding],
            n_results = candidate_k,
            where = chroma_where,
            include = ["documents", "metadatas", "distances"]
        )

        vector_hits  = []
        for chunk_id, text, metadata, distances in zip(
            result["ids"][0],
            result["documents"][0],
            result["metadatas"][0],
            result["distances"][0],
        ):
            vector_hits .append({
                "chunk_id": chunk_id,
                "text": text,
                "metadata": metadata,
                "distances": distances,
                "source_path": metadata["source_path"],
                "chapter_id": metadata["chapter_id"],
                "section_id": metadata["section_id"],
                "version_status": metadata["version_status"],
                "citation_eligible": metadata["citation_eligible"],
            })

    if strategy in ("bm25", "hybrid", "hybrid_rerank"):
        index_path = settings.DATA_DIR / "bm25_index.pkl"
        index = await asyncio.to_thread(BM25Index.load, index_path)

        bm25_hits = await asyncio.to_thread(
            index.search, query, top_k=candidate_k, where=bm25_where
        )

    if strategy == "vector":
        top_k_chunks = vector_hits
    elif strategy == "bm25":
        top_k_chunks = bm25_hits
    elif strategy in ("hybrid", "hybrid_rerank"):
        identifiers = extract_ids(query)
        exact_hits = []
        if identifiers and top_k > 0:
            exact_hits = await asyncio.to_thread(
                index.search, query, top_k=min(2, top_k), where=bm25_where,
                required_terms=identifiers,
            )
        exact_chunk_ids = {hit["chunk_id"] for hit in exact_hits}
        fused_hits = rrf_fuse(vector_hits, bm25_hits)
        remaining_hits = [hit for hit in fused_hits if hit["chunk_id"] not in exact_chunk_ids]
        candidates = exact_hits + remaining_hits
        if strategy == "hybrid_rerank" and top_k > 0:
            candidates = await asyncio.to_thread(
                rerank_chunks, query, candidates[:candidate_k],
                model_name=settings.RERANK_MODEL_NAME,
                cache_dir=str(settings.EMBEDDING_MODEL_DIR),
            )
            if identifiers:
                # Preserve the exact-match slots after semantic ranking.
                exact_hits = [hit for hit in candidates if identifiers & extract_ids(hit["text"])][:2]
                exact_chunk_ids = {hit["chunk_id"] for hit in exact_hits}
                candidates = exact_hits + [hit for hit in candidates if hit["chunk_id"] not in exact_chunk_ids]
        top_k_chunks = candidates[:top_k]
    else:
        raise ValueError(f"不支持的检索策略：{strategy}")


    return {
        "success": True,
        "mode": mode,
        "top_k_chunks": top_k_chunks,
    }
