import asyncio

from app.config import Settings
from app.rag.ingest import sync_knowledge_base
from app.report_store import ReportStore
from app.session_store import init_db


async def seed_data() -> None:
    settings = Settings()
    init_db()
    ReportStore(settings.SESSION_DB_PATH).init()
    plan = await sync_knowledge_base(mode="dry_run")
    vector_missing = not (settings.CHROMA_DIR / "chroma.sqlite3").is_file()
    changed = any(plan[key] for key in (
        "requires_rebuild", "new_files", "changed_files", "deleted_files", "eligibility_changed_files",
    ))
    if changed or vector_missing or not (settings.DATA_DIR / "bm25_index.pkl").is_file():
        result = await sync_knowledge_base(mode="apply", force_rebuild=vector_missing)
        print(result["message"])
    else:
        print("Knowledge base and report database are ready.")


if __name__ == "__main__":
    asyncio.run(seed_data())
