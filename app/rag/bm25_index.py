import pickle
from pathlib import Path
from tempfile import NamedTemporaryFile

from rank_bm25 import BM25Okapi

from app.rag.tokenize import tokenize


_TOKENIZER_VERSION = 1


class BM25Index:
    def __init__(self):
        self.chunks: list[dict] = []
        self.model: BM25Okapi | None = None

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        return tokenize(text)

    def build(self, chunks: list[dict]) -> None:
        corpus = [self._tokenize(chunk["text"]) for chunk in chunks]
        model = BM25Okapi(corpus) if any(corpus) else None

        self.chunks = list(chunks)
        self.model = model

    def search(
        self, query: str, top_k: int = 5, where: dict | None = None,
        *, required_terms: set[str] | None = None,
    ) -> list[dict]:
        if self.model is None or top_k < 1:
            return []

        query_tokens = self._tokenize(query)
        if not query_tokens:
            return []

        scores = self.model.get_scores(query_tokens)
        match_terms = required_terms or set(query_tokens)
        hits = []

        for chunk, score, term_counts in zip(self.chunks, scores, self.model.doc_freqs):
            metadata = chunk["metadata"]

            if where and any(key not in metadata or metadata[key] != value for key, value in where.items()):
                continue

            if not match_terms.intersection(term_counts):
                continue

            hits.append({
                **chunk,
                "source_path": metadata.get("source_path"),
                "chapter_id": metadata.get("chapter_id"),
                "section_id": metadata.get("section_id"),
                "version_status": metadata.get("version_status"),
                "citation_eligible": metadata.get("citation_eligible"),
                "score": float(score),
            })

        hits.sort(key=lambda hit: hit["score"], reverse=True)
        return hits[:top_k]

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        state = {
            "chunks": self.chunks,
            "model": self.model,
            "tokenizer_version": _TOKENIZER_VERSION,
        }
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary_path = Path(file.name)
            try:
                pickle.dump(state, file)
                file.close()
                temporary_path.replace(path)
            finally:
                file.close()
                temporary_path.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: str | Path) -> "BM25Index":
        with Path(path).open("rb") as file:
            state = pickle.load(file)

        index = cls()
        if state.get("tokenizer_version") == _TOKENIZER_VERSION:
            index.chunks = state["chunks"]
            index.model = state["model"]
        else:
            index.build(state["chunks"])
        return index
