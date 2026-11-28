from functools import cache
from threading import Lock

from sentence_transformers import CrossEncoder
from torch.nn import Identity


_model_lock = Lock()
_predict_lock = Lock()


@cache
def _load_model(model_name: str, cache_dir: str) -> CrossEncoder:
    return CrossEncoder(model_name, cache_folder=cache_dir, device="cpu", activation_fn=Identity())


def rerank_chunks(query: str, chunks: list[dict], *, model_name: str, cache_dir: str) -> list[dict]:
    if not chunks:
        return []

    # Guard the first model load when multiple requests start together.
    with _model_lock:
        model = _load_model(model_name, cache_dir)

    # Avoid concurrent CPU forwards oversubscribing native Torch/OpenMP pools.
    with _predict_lock:
        scores = model.predict([(query, chunk["text"]) for chunk in chunks])
    ranked = [{**chunk, "rerank_score": float(score)} for chunk, score in zip(chunks, scores, strict=True)]
    return sorted(ranked, key=lambda chunk: chunk["rerank_score"], reverse=True)
