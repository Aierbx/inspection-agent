import shutil
import sys
from pathlib import Path

from huggingface_hub import snapshot_download


MODELS = ("BAAI/bge-small-zh-v1.5", "BAAI/bge-reranker-base")
REQUIRED_FILES = ("*.json", "*.txt", "*.model", "model.safetensors")


def bundle_models(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for model in MODELS:
        cache_name = "models--" + model.replace("/", "--")
        cache = source / cache_name
        ref = cache / "refs" / "main"
        if not ref.is_file():
            snapshot_download(model, cache_dir=target, allow_patterns=REQUIRED_FILES)
            continue
        revision = ref.read_text(encoding="utf-8").strip()
        snapshot = cache / "snapshots" / revision
        if not (snapshot / "model.safetensors").is_file():
            raise FileNotFoundError(f"Missing weights in local snapshot for {model}")
        dest_cache = target / cache_name
        (dest_cache / "refs").mkdir(parents=True, exist_ok=True)
        (dest_cache / "refs" / "main").write_text(revision, encoding="utf-8")
        for file in snapshot.rglob("*"):
            if file.is_file() and any(file.match(pattern) for pattern in REQUIRED_FILES):
                dest = dest_cache / "snapshots" / revision / file.relative_to(snapshot)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, dest)


if __name__ == "__main__":
    bundle_models(Path(sys.argv[1]), Path(sys.argv[2]))
