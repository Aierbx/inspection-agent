import hashlib
from pathlib import Path
import json
from json import JSONDecodeError
import chromadb
import re
import asyncio
from sentence_transformers import SentenceTransformer
from threading import Lock

from app.config import Settings, BASE_DIR
from app.rag.bm25_index import BM25Index

"""
sync_knowledge_base()        # 总入口：预览或执行知识库同步
collect_source_files()       # 扫描 standards / reports 中的 Markdown 文件
load_manifest()              # 读取 index_manifest.json
load_catalog()               # 读取 catalog.json，获取当前手册版本关系
calculate_content_hash()     # 计算源文件内容 hash
parse_document()             # 解析 front matter 和 Markdown 正文
is_citation_eligible()       # 判断文档当前是否允许被引用
split_markdown()             # 按章节切分 Markdown，生成知识块
build_change_plan()          # 对比源文件和 manifest，生成新增/变更/删除计划
apply_change_plan()          # 根据变更计划更新或删除 Chroma 向量
save_manifest()              # 保存最新 index_manifest.json
get_or_create_collection()   # 创建或打开 Chroma 持久化 collection
"""

settings = Settings()
# v5 preserves product applicability on every standard chunk for evidence gates.
INDEX_SCHEMA = 5

embedding_model = None
_embedding_model_lock = Lock()

def get_embedding_model() -> SentenceTransformer:
    """
    加载embedding模型
    """
    global embedding_model

    if embedding_model is None:
        with _embedding_model_lock:
            if embedding_model is None:
                embedding_model = SentenceTransformer(
                    model_name_or_path=settings.EMBEDDING_MODEL_NAME,
                    cache_folder=str(settings.EMBEDDING_MODEL_DIR),
                    device="cpu",
                )

    return embedding_model

def create_embeddings(texts: list[str]) -> list[list[float]]:
    """
    文本向量化
    """
    model = get_embedding_model()

    vetors = model.encode(
            texts,
            normalize_embeddings=True,
            convert_to_numpy=True
    )

    return vetors.tolist()

def get_embedding_config() -> dict:
    return {
        "provider": "sentence_transformers",
        "model_name": settings.EMBEDDING_MODEL_NAME,
        "normalize_embeddings": True,
    }

async def collect_source_files(
        scope: str,
):
    """
    获取知识库文件路径
    """
    source_dirs = {
        "standards": settings.STANDARDS_DIR,
        "reports": settings.REPORTS_DIR,
    }

    if scope == "all":
        selected_scopes = ["standards", "reports"]
    else:
        selected_scopes = [scope]

    files: list[Path] = []
    for selected_scope in selected_scopes:
        folder = source_dirs[selected_scope]

        if folder.exists():
            files.extend(folder.rglob("*.md"))

    return files

def create_empty_manifest() -> dict:
    """
    新建清单字典，清单结构如下：
    {
        "schema": 1,                    # manifest结构的版本
        "embedding": {
            ”provider“      # embedding模型来源库
            "model_name"    # 模型名称
            "normalize_embeddings"  # 是否进行标准化
        },                # embedding模型信息
        "catalog": {                    # 上次同步时catalog.json对应的SHA-256
            "content_sha256": None
        },
        "documents": {                  # 每个已入库的文件索引记录
            data_path:{
                "document_id"           # 文件id
                "document_type"         # 文件类型
                "content_sha256"        # 正文的SHA-256
                "version_status"        # 文档版本
                "citation_eligible"     # 是否可被引用
                "chunk_ids"             # 该文件有哪些chunk，对应的chunk_id是哪些
            }

        },
    }
    """
    return {
        "schema": INDEX_SCHEMA,
        "embedding": {
            "provider": None,
            "model_name": None,
            "normalize_embeddings": False,
        },                # embedding模型信息
        "catalog": {                    # 上次同步时catalog.json对应的SHA-256
            "content_sha256": None
        },
        "documents": {},                 # 每个已入库的文件索引记录
    }

def load_manifest():
    """
    加载清单json
    """
    manifest_path = settings.INDEX_MANIFEST_DIR

    if not (manifest_path / "manifest.json").is_file():
        return create_empty_manifest()

    try:
        with open(manifest_path / "manifest.json") as f:
            manifest = json.load(f)

    except JSONDecodeError:
        raise ValueError(
            f"Manifest 文件不是合法 JSON：{manifest_path}"
        )

    if not isinstance(manifest, dict):
        raise ValueError(
            f"Manifest 根节点必须是 JSON 对象：{manifest_path}"
        )

    if "documents" not in manifest:
        raise ValueError(
            f"Manifest 缺少 documents 字段：{manifest_path}"
        )

    return manifest

def load_catalog():
    """
    加载目录文件
    """
    catalog_path = settings.CATALOG_PATH
    if not catalog_path.exists():
        raise FileNotFoundError(
            f"未找到手册版本目录文件：{catalog_path}"
        )
    else:
        with catalog_path.open("r", encoding="utf-8") as f:
            catalog = json.load(f)

    return catalog

def calculate_content_hash(file_path: Path):
    # 获取对应文件的sha256
    content = file_path.read_bytes()

    return hashlib.sha256(content).hexdigest()

def get_or_create_collection():
    """
    获取或创建chromadb
    """
    settings.EMBEDDING_MODEL_DIR.mkdir(parents=True, exist_ok=True)

    client = chromadb.PersistentClient(
        path=str(settings.CHROMA_DIR),
    )

    return client.get_or_create_collection(
        name="inspection-knowledge",
    )

def reset_collection():
    client = chromadb.PersistentClient(
        path=str(settings.CHROMA_DIR)
    )

    try:
        client.delete_collection("inspection-knowledge")
    except chromadb.errors.NotFoundError:
        pass

    return client.get_or_create_collection(
        name="inspection-knowledge",
    )

def rebuild_bm25_index():
    collection = get_or_create_collection()
    result = collection.get(include=["documents", "metadatas"])

    chunks = [
        {
            "chunk_id": chunk_id,
            "text": text,
            "metadata": metadata,
        }
        for chunk_id, text, metadata in zip(
            result["ids"],
            result["documents"],
            result["metadatas"],
            strict=True,
        )
    ]

    index = BM25Index()
    index.build(chunks)
    index.save(settings.DATA_DIR / "bm25_index.pkl")


def parse_document(file_path: str) -> dict:
    """
    读取 Markdown 文档，返回包含文档 ID、来源和正文的字典。
    文档解析结构包含：
    文档路径
    文档名
    文档正文
    文档类型
    文档引用

    """

    path = Path(file_path)

    # 1. 检查文件是否存在
    if not path.is_file():
        raise FileNotFoundError(f"文件不存在：{file_path}")

    # 2. 读取 Markdown 文件内容
    content = path.read_text(encoding="utf-8")
    # Applicability is a controlled slug in source frontmatter, never inferred
    # from free prose or a document identifier. Missing values stay absent.
    frontmatter = re.match(r'\A---\s*\n(.*?)\n---(?:\s*\n|$)', content, flags=re.DOTALL)
    applicable_product = None
    if frontmatter:
        product_match = re.search(r'^applicable_product:\s*[\'\"]?([a-z][a-z0-9-]*)[\'\"]?\s*$', frontmatter[1], flags=re.MULTILINE)
        if product_match:
            applicable_product = product_match[1]

    # 3. 获取文件相对路径
    source_path = file_path.relative_to(BASE_DIR).as_posix()

    # 4. 获取文件名(有后缀&无后缀)
    document_id = path.stem
    document_name = path.name

    # 5. 获取该文件类型(是standards文档还是reports文档)
    if path.parent.name == "standards" or path.parent.name == "reports":
        document_type = path.parent.name
    else:
        raise ValueError(f"不支持的资料目录：{path.parent}")

    # 6. 通过正则表达查找来源
    if document_type == "reports":
        cited_ids = re.findall(
            r"\[来源：([^，,\]]+)",
            content,
        )
    else:
        cited_ids = []

    # 7. 获取文档的sha-256
    content_hash = calculate_content_hash(path)

    parsed_document = {
        "document_name": document_name,  # HX-QIM-PIPE-2025.md
        "document_id": document_id,    # HX-QIM-PIPE-2025
        "document_type": document_type,
        "source_path": source_path,
        "cited_ids": cited_ids,
        "content_hash": content_hash,
        "content": content,
        "applicable_product": applicable_product,
    }

    return parsed_document

def _is_markdown_table_line(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2


def _split_long_table_lines(table_lines: list[str], body_limit: int) -> list[str]:
    """将超长 Markdown 表格按行切分，并在每个新块顶部自动保留表头两行。"""
    if len(table_lines) <= 2:
        return ["\n".join(table_lines)]

    header = table_lines[:2]
    data_rows = table_lines[2:]
    parts: list[str] = []
    current_rows: list[str] = []

    for row in data_rows:
        candidate = "\n".join([*header, *current_rows, row])
        if len(candidate) > body_limit and current_rows:
            parts.append("\n".join([*header, *current_rows]))
            current_rows = [row]
        else:
            current_rows.append(row)

    if current_rows:
        parts.append("\n".join([*header, *current_rows]))
    elif not parts:
        parts.append("\n".join(header))

    return parts


def split_markdown(document: dict) -> list[dict]:
    """
    将 Markdown 文档切分为可检索的知识块。

    先按二级、三级标题划分章节；当一个知识块超过字符上限时：
    - 普通文本按固定长度切分，并在相邻块之间保留重叠正文；
    - Markdown 表格按行切分，并在每个新块顶部自动重拼表头。
    """
    max_chars = settings.RAG_CHUNK_MAX_CHARS
    overlap_chars = settings.RAG_CHUNK_OVERLAP_CHARS

    if max_chars <= 0:
        raise ValueError("RAG_CHUNK_MAX_CHARS 必须大于 0")

    if overlap_chars < 0:
        raise ValueError("RAG_CHUNK_OVERLAP_CHARS 不能小于 0")

    content = document["content"]
    lines = content.splitlines()
    chunks = []
    current_chapter = ""
    current_section = ""
    current_lines = []

    def append_chunk_part(prefix: str, separator: str, body_part: str) -> None:
        chunks.append(
            {
                "chunk_id": (
                    f'{document["document_id"]}:chunk:{len(chunks)}'
                ),
                "document_id": document["document_id"],
                "source_path": document["source_path"],
                "content": f"{prefix}{separator}{body_part}",
                "chapter_id": current_chapter,
                "section_id": current_section,
            }
        )

    def append_plain_text(prefix: str, separator: str, body_limit: int, text: str) -> None:
        start = 0
        while start < len(text):
            end = min(start + body_limit, len(text))
            append_chunk_part(prefix, separator, text[start:end])
            if end == len(text):
                break
            start = end - overlap_chars

    def append_current_chunk() -> None:
        """将当前章节正文切成一个或多个带上下文的知识块。"""
        body = "\n".join(current_lines).strip()

        if not body:
            return

        heading_lines = [current_chapter]
        if current_section:
            heading_lines.append(current_section)

        prefix = "\n".join(
            heading for heading in heading_lines if heading
        )
        separator = "\n\n" if prefix else ""
        body_limit = max_chars - len(prefix) - len(separator)

        if body_limit <= overlap_chars:
            raise ValueError(
                "RAG_CHUNK_MAX_CHARS 必须大于标题长度和 "
                "RAG_CHUNK_OVERLAP_CHARS 之和"
            )

        # 如果整个章节未超过上限，直接作为一个完整 chunk（保持原有行为）
        if len(body) <= body_limit:
            append_chunk_part(prefix, separator, body)
            return

        # 如果章节不含表格行，走原有滑窗切分逻辑
        has_table = any(_is_markdown_table_line(line) for line in current_lines)
        if not has_table:
            append_plain_text(prefix, separator, body_limit, body)
            return

        # 含表格且超长时：将章节拆为「普通文本段」与「表格段」，表格按行切分并重拼表头
        idx = 0
        while idx < len(current_lines):
            if _is_markdown_table_line(current_lines[idx]):
                table_lines = []
                while idx < len(current_lines) and _is_markdown_table_line(current_lines[idx]):
                    table_lines.append(current_lines[idx].strip())
                    idx += 1
                for table_part in _split_long_table_lines(table_lines, body_limit):
                    append_chunk_part(prefix, separator, table_part)
            else:
                text_lines = []
                while idx < len(current_lines) and not _is_markdown_table_line(current_lines[idx]):
                    text_lines.append(current_lines[idx])
                    idx += 1
                plain = "\n".join(text_lines).strip()
                if plain:
                    append_plain_text(prefix, separator, body_limit, plain)

    for line in lines:
        stripped_line = line.strip()

        if stripped_line.startswith("### "):
            # 新小节开始前，先写入上一个小节。
            append_current_chunk()
            current_section = stripped_line[4:]
            current_lines = []

        elif stripped_line.startswith("## "):
            # 新章节开始前，先写入上一个章节或小节。
            append_current_chunk()
            current_chapter = stripped_line[3:]
            current_section = ""
            current_lines = []

        elif stripped_line.startswith("# "):
            # 一级标题是整份文档标题，不作为独立知识块。
            continue

        else:
            # 仅记录已进入章节后的普通正文。
            if current_chapter:
                current_lines.append(line)

    # 最后一个章节或小节后没有新标题，因此循环结束后单独写入。
    append_current_chunk()

    return chunks

def get_manual_family(document: dict, catalog: dict) -> str | None:
    if document["document_type"] == "standards":
        manual_ids = {document["document_id"]}
    else:
        manual_ids = set(document["cited_ids"])

    families = {
        family
        for family, versions in catalog["manual_families"].items()
        if manual_ids.intersection(versions.values())
    }
    return next(iter(families)) if len(families) == 1 else None


def is_citation_eligible(document: dict, catalog: dict) -> bool:
    """
    判断document中的引用是否可行
    """
    current_manuals = catalog["current_manuals"]

    if document["document_type"] == "standards":
        return document["document_id"] in current_manuals

    if document["document_type"] == "reports":
        cited_ids = document["cited_ids"]

        if not cited_ids:
            return False

        for cited_id in cited_ids:
            if cited_id not in current_manuals:
                return False

        return True

    raise ValueError(
        f'不支持的文档类型：{document["document_type"]}'
    )

def get_version_status(
        document: dict,
        catalog: dict,
) -> str:
    """返回文档的版本状态。"""

    if document["document_type"] == "standards":
        current_manuals = catalog["current_manuals"]

        if document["document_id"] in current_manuals:
            return "current"

        return "archived"

    if document["document_type"] == "reports":
        return "not_applicable"

    raise ValueError(
        f'不支持的文档类型：{document["document_type"]}'
    )

async def build_change_plan(source_files: list[Path], manifest: dict, catalog: dict,) -> dict:
    """
    定义需要处理的文件
    """

    new_files = []
    changed_files = []
    unchanged_files = []
    eligibility_changed_files = []

    documents = manifest["documents"]
    current_source_paths = set()

    current_catalog_hash = calculate_content_hash(
        settings.CATALOG_PATH
    )

    catalog_changed = (
            manifest["catalog"]["content_sha256"] is not None
            and manifest["catalog"]["content_sha256"] != current_catalog_hash
    )

    for scope_path in source_files:
        source_path = scope_path.relative_to(BASE_DIR).as_posix()
        current_source_paths.add(source_path)

        current_hash = calculate_content_hash(scope_path)

        old_record = documents.get(source_path)

        if old_record is None:
            new_files.append(source_path)

        elif current_hash == old_record["content_sha256"]:
            # 文件正文没有变化；只有 catalog 变化时，才需要复核引用资格
            if catalog_changed:
                document = parse_document(scope_path)

                current_eligible = is_citation_eligible(
                    document,
                    catalog,
                )

                if get_manual_family(document, catalog) != old_record.get("manual_family"):
                    changed_files.append(source_path)
                elif current_eligible != old_record["citation_eligible"]:
                    eligibility_changed_files.append(source_path)
                else:
                    unchanged_files.append(source_path)

            else:
                unchanged_files.append(source_path)

        else:
            changed_files.append(source_path)

    deleted_files = []
    for source_path in documents:
        if source_path not in current_source_paths:
            deleted_files.append(source_path)

    current_embedding = get_embedding_config()
    has_existing_index = bool(
        manifest["documents"]
    )
    embedding_changed = (
            has_existing_index
            and manifest["embedding"] != current_embedding
    )


    return {
        "all_source_files": [
            path.relative_to(BASE_DIR).as_posix()
            for path in source_files
        ],
        "new_files": new_files,
        "changed_files": changed_files,
        "unchanged_files": unchanged_files,
        "deleted_files": deleted_files,
        "eligibility_changed_files": eligibility_changed_files,
        "catalog_changed": catalog_changed,
        "embedding_changed": embedding_changed,
        "requires_rebuild": embedding_changed or manifest.get("schema") != INDEX_SCHEMA,
    }

def save_manifest(manifest: dict) -> None:
    """将最新索引记录保存到本地 manifest.json。"""

    manifest_dir = settings.INDEX_MANIFEST_DIR
    manifest_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = manifest_dir / "manifest.json"

    with manifest_path.open("w", encoding="utf-8") as file:
        json.dump(
            manifest,
            file,
            ensure_ascii=False,
            indent=2,
        )

async def apply_change_plan(
        change_plan: dict,
        manifest: dict,
        catalog: dict,
) -> dict:
    """
    根据change_plan更新manifest与catalog，以及向量化并入库
    """

    if change_plan["requires_rebuild"]:
        collection = await asyncio.to_thread(
            reset_collection
        )

        # 旧 manifest 中的 chunk_ids 已经无效
        manifest = create_empty_manifest()

        files_to_index = change_plan["all_source_files"]

    else:
        collection = await asyncio.to_thread(
            get_or_create_collection
        )

        files_to_index = (
                change_plan["new_files"]
                + change_plan["changed_files"]
                + change_plan["eligibility_changed_files"]
        )

        files_to_remove = (
                change_plan["changed_files"]
                + change_plan["deleted_files"]
                + change_plan["eligibility_changed_files"]
        )
        chunk_ids_to_delete = [
            chunk_id
            for source_path in files_to_remove
            for chunk_id in manifest["documents"][source_path]["chunk_ids"]
        ]

        if chunk_ids_to_delete:
            await asyncio.to_thread(collection.delete, ids=chunk_ids_to_delete)

        # 源文件已经彻底删除，才从 manifest 中移除记录
        for source_path in change_plan["deleted_files"]:
            del manifest["documents"][source_path]

    for source_path in files_to_index:
        file_path = BASE_DIR / source_path

        document = parse_document(file_path)

        cit_eligible = is_citation_eligible(document, catalog)
        version_status = get_version_status(document, catalog)
        manual_family = get_manual_family(document, catalog)
        family_metadata = {"manual_family": manual_family} if manual_family else {}
        if document.get("applicable_product"):
            family_metadata["applicable_product"] = document["applicable_product"]

        manifest["documents"][source_path] = {
            "document_id": document["document_id"],
            "document_type": document["document_type"],
            "version_status": version_status,
            **family_metadata,
            "citation_eligible": cit_eligible,
            "content_sha256": document["content_hash"],
            "chunk_ids": [],
        }

        # Historical documents remain searchable in history mode. Preserve False
        # in metadata so current retrieval and report citation validation reject them.
        chunks = await asyncio.to_thread(
            split_markdown,
            document
        )

        texts = [chunk["content"] for chunk in chunks]
        embeddings = await asyncio.to_thread(
            create_embeddings,
            texts
        )
        chunk_ids = [
            chunk["chunk_id"]
            for chunk in chunks
        ]

        await asyncio.to_thread(
            collection.upsert,
            ids=chunk_ids,
            documents=texts,
            embeddings=embeddings,
            metadatas=[
                {
                    "document_id": chunk["document_id"],
                    "source_path": chunk["source_path"],
                    "chapter_id": chunk["chapter_id"],
                    "section_id": chunk["section_id"],
                    "version_status": version_status,
                    **family_metadata,
                    "citation_eligible": cit_eligible,
                }
                for chunk in chunks
            ],
        )

        manifest["documents"][source_path]["chunk_ids"] = chunk_ids


    manifest["embedding"] = get_embedding_config()
    manifest["catalog"]["content_sha256"] = calculate_content_hash(settings.CATALOG_PATH)
    return manifest

async def sync_knowledge_base(
        scope: str = "all",
        mode: str = "dry_run",
        *,
        force_rebuild: bool = False,
):
    # 获得知识库文件路径
    scope_files = await collect_source_files(scope)
    # 获得向量库清单
    manifest = load_manifest()
    catalog = load_catalog()

    change_plan = await build_change_plan(scope_files, manifest, catalog)

    if force_rebuild:
        change_plan["requires_rebuild"] = True
        rebuild_reason = "持久化向量库缺失，需要重新入库"
    elif manifest.get("schema") != INDEX_SCHEMA:
        rebuild_reason = "索引结构需要升级，补入产品适用范围元数据并保留历史正文及当前引用资格"
    elif change_plan["embedding_changed"]:
        rebuild_reason = "embedding 模型配置已变化"
    else:
        rebuild_reason = ""

    if mode == "dry_run":

        return {
            "success": True,
            "mode": "dry_run",
            **change_plan,
            "indexed_files": [],
            "rebuild_reason": rebuild_reason,
            "message": "变更预览完成，未写入向量库"
        }

    # if change_plan["changed_files"]:
    #     raise NotImplementedError(
    #         "当前版本暂未实现变更文件的重新入库。"
    #     )
    #
    # if change_plan["deleted_files"]:
    #     raise NotImplementedError(
    #         "当前版本暂未实现删除文件对应的向量。"
    #     )

    if change_plan["requires_rebuild"] and scope != "all":
        raise ValueError("索引需要重建，请使用 scope='all' 同步知识库")

    updated_manifest = await apply_change_plan(
        change_plan,
        manifest,
        catalog,
    )

    await asyncio.to_thread(rebuild_bm25_index)

    save_manifest(updated_manifest)

    return {
        "success": True,
        "mode": "apply",
        **change_plan,
        "indexed_files": change_plan["new_files"],
        "rebuild_reason": rebuild_reason,
        "message": "已完成向量库更新。",
    }

if __name__ == "__main__":
    # import asyncio
    #
    # asyncio.run(sync_knowledge_base())
    # asyncio.run(collect_source_files())

    pipe_document = parse_document(
        BASE_DIR / "data" / "standards" / "HX-QIM-PIPE-2025.md"
    )

    report_document = parse_document(
        BASE_DIR / "data" / "reports" / "HX-NDT-2025-041.md"
    )

    print(report_document["document_id"])
    print(report_document["document_type"])
    print(report_document["source_path"])
    print(report_document["cited_ids"])
    print(report_document["content_hash"])
