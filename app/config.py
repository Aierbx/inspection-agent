from pathlib import Path
from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

# 获取项目根目录
BASE_DIR = Path(__file__).resolve().parent.parent
RetrievalStrategy = Literal["vector", "bm25", "hybrid", "hybrid_rerank"]

class Settings(BaseSettings):
    # 大模型配置与agent_loop循环上限
    API_KEY: str
    BASE_URL: str
    model_name: str = "deepseek-flash"
    MAX_STEPS: int = 10
    TOOL_TIMEOUT_SECONDS: float = 30.0
    REPORT_STAGE_TIMEOUT_SECONDS: float = Field(default=90, gt=0)
    REPORT_JOB_TIMEOUT_SECONDS: float = Field(default=300, gt=0)
    REPORT_JOB_CONCURRENCY: int = Field(default=2, ge=1, le=8)
    REPORT_JOB_MAX_TASKS: int = Field(default=20,ge=1,le=128)
    REPORT_JOB_QUEUE_TIMEOUT_SECONDS: float = Field(default=120,gt=0)
    CHAT_CONCURRENCY: int = Field(default=8,ge=1,le=64)
    CHAT_QUEUE_LIMIT: int = Field(default=16,ge=0,le=256)
    SYNC_REPORT_CONCURRENCY: int = Field(default=2,ge=1,le=16)
    SYNC_REPORT_QUEUE_LIMIT: int = Field(default=4,ge=0,le=64)
    REQUEST_QUEUE_TIMEOUT_SECONDS: float = Field(default=5,gt=0)
    CHAT_TIMEOUT_SECONDS: float = Field(default=120,gt=0)
    MODEL_CONCURRENCY: int = Field(default=8,ge=1,le=64)
    MODEL_QUEUE_LIMIT: int = Field(default=16,ge=0,le=256)
    MODEL_QUEUE_TIMEOUT_SECONDS: float = Field(default=30,gt=0)
    RAG_CONCURRENCY: int = Field(default=2,ge=1,le=8)
    RAG_QUEUE_LIMIT: int = Field(default=8,ge=0,le=64)
    RAG_QUEUE_TIMEOUT_SECONDS: float = Field(default=15,gt=0)

    # Langfuse 本地观测服务
    LANGFUSE_BASE_URL: str = "http://localhost:3000"
    LANGFUSE_BROWSER_URL: str = ""
    LANGFUSE_PROJECT_ID: str = ""
    LANGFUSE_PUBLIC_KEY: str = ""
    LANGFUSE_SECRET_KEY: str = Field(default="", repr=False)
    EVAL_API_BASE_URL: str = "http://127.0.0.1:8000"

    # 历史会话存储路径
    SESSION_DB_PATH: Path = BASE_DIR / "data" / "sessions.db"
    CHAT_HISTORY_MAX_TURNS: int = Field(default=10, ge=0)
    CHAT_CONTEXT_TOKEN_BUDGET: int = Field(default=12000, gt=0)

    # 知识库文件路径与文档切块大小限制
    DATA_DIR: Path = BASE_DIR / "data"
    STANDARDS_DIR: Path = DATA_DIR / "standards"
    REPORTS_DIR: Path = DATA_DIR / "reports"
    RAG_CHUNK_MAX_CHARS: int = 1000
    RAG_CHUNK_OVERLAP_CHARS: int = 150

    # 向量库文件路径
    CHROMA_DIR: Path = DATA_DIR / "chroma"
    INDEX_MANIFEST_DIR: Path = DATA_DIR / "index_manifest"
    CATALOG_PATH: Path = DATA_DIR / "catalog.json"
    EMBEDDING_MODEL_NAME: str = "BAAI/bge-small-zh-v1.5"
    EMBEDDING_MODEL_DIR: Path = DATA_DIR / "models"
    RETRIEVE_STRATEGY: RetrievalStrategy = "hybrid_rerank"
    RERANK_MODEL_NAME: str = "BAAI/bge-reranker-base"
    RERANK_CANDIDATE_K: int = Field(default=20, ge=5)
    REINSPECTION_CONFIDENCE_THRESHOLD: float = 0.8

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

if __name__ == "__main__":
    import os

    print("配置文件路径:", BASE_DIR / ".env")
    print("文件是否存在:", os.path.exists(BASE_DIR / ".env"))

    settings = Settings()
