"""FastAPI application serving online search, MCP SSE, IAM auth, and /admin console."""

import asyncio
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
import shutil
from typing import Any, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from kb_common.app_config import get_server_config, get_system_config
from kb_common.config import get_settings
from kb_server.config_store import ConfigStateSnapshot, ConfigStore
from kb_common.gateway_auth import get_auth_mode
from kb_common.models import (
    AdminOverview,
    AliasSwitchRequest,
    DocumentSummary,
    IngestTriggerRequest,
    ReindexRequest,
    SearchRequest,
    SearchResponse,
    SystemTelemetry,
    TaskInfo,
)
from kb_common.qdrant_admin import QdrantAliasManager
from kb_server.tasks import TaskManager
from kb_server.telemetry import TelemetrySampler
from kb_ingest.engine import IngestEngine
from kb_ingest.parser import SUPPORTED_EXTENSIONS
from kb_server.auth import (
    AuthStorage,
    create_auth_router,
    require_admin,
    set_auth_storage,
)
from kb_server.config_router import ServerConfigRuntime, create_config_router
from kb_server.inference import InfinityClient
from kb_server.mcp_app import create_mcp_server
from kb_server.retrieval import HybridRetrieverService

logger = logging.getLogger("kb_server")

system_config = get_system_config()
server_config = get_server_config()
settings = get_settings()

alias_manager = QdrantAliasManager(
    url=settings.qdrant_url,
    alias_name=settings.qdrant_alias,
    embedding_dim=settings.embedding_dim,
    api_key=settings.qdrant_api_key,
    default_category=server_config.taxonomy.default_category,
)
infinity_client = InfinityClient(
    base_url=settings.infinity_url,
    embedding_model=settings.embedding_model,
    reranker_model=settings.reranker_model,
    query_instruction=settings.query_instruction,
    timeout=settings.request_timeout,
)
retriever = HybridRetrieverService(
    qdrant_client=alias_manager.client,
    infinity=infinity_client,
    settings=settings,
    server_config=server_config,
)
ingest_engine = IngestEngine(
    settings=settings,
    alias_manager=alias_manager,
    server_config=server_config,
)
task_manager = TaskManager()
_active_upload_files: set[str] = set()
telemetry_sampler = TelemetrySampler(max_points=30)
mcp_server = create_mcp_server(
    retriever=retriever,
    alias_manager=alias_manager,
    server_config=server_config,
)


def _apply_runtime_config(snap: ConfigStateSnapshot) -> None:
    """Propagate hot-reloaded configuration into live kb-server singletons."""
    new_srv = snap.config.to_server_config(server_config)
    retriever.server_config = new_srv
    ingest_engine.server_config = new_srv
    alias_manager.default_category = new_srv.taxonomy.default_category


config_runtime = ServerConfigRuntime(
    base_server_config=server_config,
    settings=settings,
    on_apply=_apply_runtime_config,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize Qdrant alias, dedicated AuthStorage (auth.db), ConfigStore, and telemetry sampler."""
    auth_storage = AuthStorage(settings.auth_db_path)
    await auth_storage.initialize()
    set_auth_storage(auth_storage)
    logger.info("Auth SQLite storage ready at %s", settings.auth_db_path)

    config_store = ConfigStore(settings.config_db_path)
    initial_snap = await config_store.initialize(
        settings=settings,
        llm_base_url=os.getenv("LLM_BASE_URL") or None,
        llm_model_name=os.getenv("LLM_MODEL_NAME") or None,
    )
    config_runtime.store = config_store
    config_runtime.apply_snapshot(initial_snap)
    logger.info(
        "Hot-reload ConfigStore ready at %s (v%d)",
        settings.config_db_path,
        initial_snap.version,
    )
    try:
        custom_fields = [t.field for t in config_runtime.server_config.taxonomy.custom_taggers]
        active = alias_manager.ensure_alias_initialized(
            settings.qdrant_initial_collection,
            custom_fields=custom_fields,
        )
        logger.info("Qdrant alias '%s' -> '%s' ready.", settings.qdrant_alias, active)
    except Exception as exc:
        logger.warning("Qdrant alias initialization deferred (%s).", exc)
    telemetry_sampler.start(interval_seconds=2.0)
    yield
    await telemetry_sampler.stop()
    await infinity_client.close()
    alias_manager.close()
    await config_store.close()
    config_runtime.store = None
    set_auth_storage(None)
    await auth_storage.close()


app = FastAPI(title=f"{system_config.name} Server", version="2.1.0", lifespan=lifespan)
app.include_router(create_auth_router())
app.include_router(create_config_router(config_runtime))
app.mount("/mcp", mcp_server.sse_app())


@app.get("/health")
async def health() -> dict[str, object]:
    """Check health of Qdrant, Infinity, and active alias."""
    qdrant_ok = alias_manager.health_check()
    infinity_ok = await infinity_client.health_check()
    active_col = alias_manager.get_active_collection() if qdrant_ok else None
    return {
        "status": "ok" if (qdrant_ok and infinity_ok) else "degraded",
        "instance_id": config_runtime.system_config.id,
        "config_version": config_runtime.version,
        "qdrant": qdrant_ok,
        "infinity": infinity_ok,
        "active_alias": settings.qdrant_alias,
        "active_collection": active_col,
        "embedding_model": settings.embedding_model,
        "reranker_model": settings.reranker_model,
    }


@app.get("/admin", include_in_schema=False)
async def admin_page() -> FileResponse:
    """Serve the /admin single-page management console."""
    html_path = STATIC_DIR / "admin.html"
    if not html_path.is_file():
        raise HTTPException(status_code=404, detail="Admin UI not found")
    return FileResponse(html_path)


@app.get("/api/v1/domain/schema")
async def api_domain_schema(collection_name: Optional[str] = None) -> dict[str, Any]:
    """Return real-time Qdrant payload_schema (SSOT), categories, and MCP search tool name."""
    qdrant_ok = alias_manager.health_check()
    active_col = (
        collection_name
        or (alias_manager.get_active_collection() if qdrant_ok else None)
    )
    payload_schema = (
        alias_manager.get_payload_schema(collection_name=active_col) if qdrant_ok else {}
    )
    custom_fields = (
        alias_manager.get_custom_filterable_fields(collection_name=active_col) if qdrant_ok else {}
    )
    live_sys = config_runtime.system_config
    live_srv = config_runtime.server_config
    return {
        "instance_id": live_sys.id,
        "active_alias": settings.qdrant_alias,
        "active_collection": active_col,
        "mcp_server_name": live_srv.mcp.server_name,
        "search_tool_name": live_srv.mcp.search_tool_name,
        "default_category": live_srv.taxonomy.default_category,
        "categories": live_srv.taxonomy.all_category_names(),
        "payload_schema": payload_schema,
        "custom_fields": custom_fields,
    }


@app.get("/api/v1/admin/ui-config")
async def api_admin_ui_config() -> dict[str, Any]:
    """Public (no-auth) UI branding & schema metadata for /admin login & console rendering."""
    qdrant_ok = alias_manager.health_check()
    payload_schema = alias_manager.get_payload_schema() if qdrant_ok else {}
    custom_fields = alias_manager.get_custom_filterable_fields() if qdrant_ok else {}
    live_sys = config_runtime.system_config
    live_srv = config_runtime.server_config
    sys_dict = live_sys.model_dump()
    if config_runtime.store is not None:
        sys_dict["icon_base64"] = await config_runtime.store.get_asset("site_icon")
    return {
        "auth_mode": get_auth_mode(),
        "config_version": config_runtime.version,
        "system": sys_dict,
        "admin_ui": live_srv.admin_ui.model_dump(),
        "default_category": live_srv.taxonomy.default_category,
        "categories": live_srv.taxonomy.all_category_names(),
        "payload_schema": payload_schema,
        "custom_fields": custom_fields,
        "mcp_server_name": live_srv.mcp.server_name,
        "search_tool_name": live_srv.mcp.search_tool_name,
    }


@app.post("/api/v1/search", response_model=SearchResponse)
async def api_search(req: SearchRequest) -> SearchResponse:
    """Execute hybrid Dense+Sparse search with parent-child merge and reranking."""
    return await retriever.search(req)


@app.get("/api/v1/documents", response_model=list[DocumentSummary])
async def api_list_documents() -> list[DocumentSummary]:
    """List all indexed documents in the active collection."""
    return alias_manager.list_documents()


@app.get("/api/v1/collections/public")
async def api_public_collections() -> dict[str, Any]:
    """Return available aliases and collection names."""
    qdrant_ok = alias_manager.health_check()
    raw_aliases = alias_manager.list_all_aliases() if qdrant_ok else {}
    aliases = [{"alias_name": k, "collection_name": v} for k, v in raw_aliases.items()]
    collections = [c.model_dump() for c in alias_manager.list_collections()] if qdrant_ok else []
    return {
        "active_alias": settings.qdrant_alias,
        "aliases": aliases,
        "collections": collections,
    }


@app.get("/api/v1/admin/overview", response_model=AdminOverview)
async def api_admin_overview(_admin: dict[str, Any] = Depends(require_admin)) -> AdminOverview:
    """Return full system overview for the admin dashboard."""
    qdrant_ok = alias_manager.health_check()
    infinity_ok = await infinity_client.health_check()
    aliases = alias_manager.list_all_aliases() if qdrant_ok else {}
    active_col = aliases.get(settings.qdrant_alias)
    docs, cat_stats = alias_manager.list_documents_and_categories() if qdrant_ok else ([], {})
    collections = alias_manager.list_collections() if qdrant_ok else []
    return AdminOverview(
        qdrant_healthy=qdrant_ok,
        infinity_healthy=infinity_ok,
        active_alias=settings.qdrant_alias,
        active_collection=active_col,
        aliases=aliases,
        embedding_model=settings.embedding_model,
        reranker_model=settings.reranker_model,
        total_documents=len(docs),
        total_chunks=sum(d.chunk_count for d in docs),
        category_stats=cat_stats,
        collections=collections,
    )


@app.get("/api/v1/admin/telemetry", response_model=SystemTelemetry)
async def api_admin_telemetry(_admin: dict[str, Any] = Depends(require_admin)) -> SystemTelemetry:
    """Return latest CPU, RAM, and GPU telemetry with 60s history."""
    return telemetry_sampler.get_latest()


@app.get("/api/v1/admin/events")
async def api_admin_events(
    request: Request,
    _admin: dict[str, Any] = Depends(require_admin),
) -> StreamingResponse:
    """Single multiplexed SSE channel pushing live task updates and telemetry snapshots."""
    import json
    import time

    async def _event_stream():
        token = task_manager.subscribe()
        _, sub_q = token
        try:
            # 1. Immediately emit full snapshot on connect/reconnect so client never misses state
            tasks_payload = json.dumps(
                [t.model_dump(mode="json") for t in task_manager.list_tasks()],
                ensure_ascii=False,
            )
            yield f"event: tasks\ndata: {tasks_payload}\n\n"

            tel_payload = telemetry_sampler.get_latest().model_dump_json()
            yield f"event: telemetry\ndata: {tel_payload}\n\n"

            last_tel = time.monotonic()
            last_ping = time.monotonic()

            while not await request.is_disconnected():
                task_updated = False
                try:
                    await asyncio.wait_for(sub_q.get(), timeout=3.0)
                    task_updated = True
                except asyncio.TimeoutError:
                    pass

                if await request.is_disconnected():
                    break

                if task_updated:
                    tasks_payload = json.dumps(
                        [t.model_dump(mode="json") for t in task_manager.list_tasks()],
                        ensure_ascii=False,
                    )
                    yield f"event: tasks\ndata: {tasks_payload}\n\n"

                now = time.monotonic()
                if now - last_tel >= 3.0:
                    last_tel = now
                    tel_payload = telemetry_sampler.get_latest().model_dump_json()
                    yield f"event: telemetry\ndata: {tel_payload}\n\n"

                if now - last_ping >= 25.0:
                    last_ping = now
                    yield ": ping\n\n"
        finally:
            task_manager.unsubscribe(token)

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.delete("/api/v1/admin/collections/{collection_name}")
async def api_admin_delete_collection(
    collection_name: str,
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, str]:
    """Delete an inactive physical collection."""
    try:
        alias_manager.delete_collection(collection_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "deleted", "collection": collection_name}


def _allocate_unique_path(directory: Path, filename: str) -> Path:
    """Return a non-colliding file path like 'name_2.pdf', 'name_3.pdf' when overwrite=False."""
    base = Path(filename)
    stem, suffix = base.stem, base.suffix
    idx = 2
    while True:
        candidate = directory / f"{stem}_{idx}{suffix}"
        if not candidate.exists():
            return candidate
        idx += 1


@app.get("/api/v1/admin/raw-docs")
async def api_admin_list_raw_docs(_admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    """Read-only scan of data/raw_docs/ cross-referenced with active Qdrant collection."""
    files = await asyncio.to_thread(ingest_engine.scan_supported_files)
    active_col = alias_manager.get_active_collection()
    ingested_map: dict[str, int] = {}
    if active_col:
        docs = await asyncio.to_thread(alias_manager.list_documents, active_col)
        for d in docs:
            fname = str(getattr(d, "file_name", "") or "")
            if fname:
                ingested_map[fname] = int(getattr(d, "chunk_count", 0) or 0)

    items = []
    for p in files:
        stat = p.stat()
        chunks = ingested_map.get(p.name, 0)
        items.append(
            {
                "file_name": p.name,
                "size_mb": round(stat.st_size / 1048576, 2),
                "ingested": chunks > 0,
                "chunks_count": chunks,
            }
        )
    return {
        "active_collection": active_col or settings.qdrant_initial_collection,
        "total": len(items),
        "items": items,
    }


@app.post("/api/v1/admin/upload", response_model=TaskInfo)
async def api_admin_upload(
    file: UploadFile = File(...),
    source_name: Optional[str] = Form(default=None),
    auto_ingest: bool = Form(default=True),
    overwrite: bool = Form(default=True),
    _admin: dict[str, Any] = Depends(require_admin),
) -> TaskInfo:
    """Save uploaded document atomically to raw_docs and optionally trigger async ingestion."""
    raw_filename = Path(file.filename or "uploaded_doc").name
    suffix = Path(raw_filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"不支持的文件格式: {suffix}")

    settings.raw_docs_dir.mkdir(parents=True, exist_ok=True)
    dest = settings.raw_docs_dir / raw_filename
    existed_before = dest.exists()
    renamed_from: Optional[str] = None

    if existed_before and not overwrite:
        dest = _allocate_unique_path(settings.raw_docs_dir, raw_filename)
        renamed_from = raw_filename
        should_recreate = False
    else:
        should_recreate = existed_before

    final_filename = dest.name
    if final_filename in _active_upload_files:
        raise HTTPException(
            status_code=409,
            detail=f"文档「{final_filename}」正在解析入库中，请等待当前任务完成后再试",
        )

    tmp_dest = settings.raw_docs_dir / f".{final_filename}.{os.urandom(4).hex()}.uploading.tmp"
    _active_upload_files.add(final_filename)
    try:
        with tmp_dest.open("wb") as out:
            shutil.copyfileobj(file.file, out)
        os.replace(tmp_dest, dest)
    except Exception:
        tmp_dest.unlink(missing_ok=True)
        _active_upload_files.discard(final_filename)
        raise

    if not auto_ingest:
        _active_upload_files.discard(final_filename)

        async def _noop(_tid: str) -> None:
            task_manager.update_task(_tid, message=f"已保存文件 {final_filename}（未触发入库）")

        return task_manager.submit("upload", None, _noop)

    target_col = alias_manager.get_active_collection() or settings.qdrant_initial_collection

    async def _run_ingest(task_id: str) -> None:
        try:
            if renamed_from:
                mode_label = f"保留原文件，已重命名为 {final_filename}"
            elif should_recreate:
                mode_label = "同名覆盖重刷"
            else:
                mode_label = "新增入库"

            def _on_stage(pct: int, msg: str) -> None:
                task_manager.update_task(task_id, progress=pct, message=msg)

            task_manager.update_task(
                task_id,
                progress=5,
                total_files=1,
                message=f"准备入库 ({mode_label} -> {target_col}): {final_filename}",
            )
            res = await asyncio.to_thread(
                ingest_engine.ingest_single_file,
                dest,
                target_col,
                source_name,
                should_recreate,
                _on_stage,
            )
            if res.get("status") == "empty" or int(res.get("total", 0)) == 0:
                raise RuntimeError(
                    f"未从「{final_filename}」提取到有效文本（可能为纯图片扫描版 PDF 或空文件）"
                )
            task_manager.update_task(
                task_id,
                processed_files=1,
                total_files=1,
                inserted_chunks=int(res["inserted"]),
                skipped_chunks=int(res["skipped"]),
                message=f"完成 {final_filename} -> [{target_col}]: 新增 {res['inserted']} 条，跳过 {res['skipped']} 条",
            )
        finally:
            _active_upload_files.discard(final_filename)

    return task_manager.submit("ingest", target_col, _run_ingest)


@app.post("/api/v1/admin/ingest", response_model=TaskInfo)
async def api_admin_ingest(
    req: IngestTriggerRequest,
    _admin: dict[str, Any] = Depends(require_admin),
) -> TaskInfo:
    """Trigger ingestion for selected raw_docs files (or full directory) with fine-grained progress."""
    target_col = alias_manager.get_active_collection() or settings.qdrant_initial_collection

    async def _run(task_id: str) -> None:
        selected: list[Path] = []
        if req.file_names:
            for name in req.file_names:
                p = settings.raw_docs_dir / Path(name).name
                if p.is_file():
                    selected.append(p)
            if not selected:
                raise FileNotFoundError("未找到所选文件，请重新扫描目录")
        elif req.file_name:
            p = settings.raw_docs_dir / Path(req.file_name).name
            if not p.is_file():
                raise FileNotFoundError(f"文件不存在: {p.name}")
            selected = [p]
        else:
            selected = await asyncio.to_thread(ingest_engine.scan_supported_files)
            if not selected:
                task_manager.update_task(task_id, message="raw_docs 目录暂无可入库文档")
                return

        total_files = len(selected)
        total_inserted = 0
        total_skipped = 0
        task_manager.update_task(
            task_id,
            progress=5,
            total_files=total_files,
            message=f"共选中 {total_files} 份文档，准备刷入 [{target_col}]...",
        )

        for idx, file_path in enumerate(selected, start=1):
            base_pct = int(((idx - 1) / total_files) * 90) + 5
            span_pct = max(1, int(90 / total_files))

            def _on_stage(file_pct: int, msg: str, _idx: int = idx, _bp: int = base_pct, _sp: int = span_pct) -> None:
                overall = min(98, _bp + int((file_pct / 100) * _sp))
                task_manager.update_task(
                    task_id,
                    progress=overall,
                    processed_files=_idx - 1,
                    total_files=total_files,
                    inserted_chunks=total_inserted,
                    skipped_chunks=total_skipped,
                    message=f"({_idx}/{total_files}) {msg}",
                )

            res = await asyncio.to_thread(
                ingest_engine.ingest_single_file,
                file_path,
                target_col,
                req.source_name if total_files == 1 else None,
                req.recreate,
                _on_stage,
            )
            total_inserted += int(res["inserted"])
            total_skipped += int(res["skipped"])
            task_manager.update_task(
                task_id,
                progress=min(98, int((idx / total_files) * 95)),
                processed_files=idx,
                total_files=total_files,
                inserted_chunks=total_inserted,
                skipped_chunks=total_skipped,
                message=f"已完成 ({idx}/{total_files}) {file_path.name}: 累计新增 {total_inserted} 条，跳过 {total_skipped} 条",
            )

        task_manager.update_task(
            task_id,
            processed_files=total_files,
            total_files=total_files,
            inserted_chunks=total_inserted,
            skipped_chunks=total_skipped,
            message=f"入库完成 -> [{target_col}]: 共 {total_files} 份文档，新增 {total_inserted} 条，跳过 {total_skipped} 条",
        )

    return task_manager.submit("ingest", target_col, _run)


@app.post("/api/v1/admin/replace/{doc_id}", response_model=TaskInfo)
async def api_admin_replace(
    doc_id: str,
    _admin: dict[str, Any] = Depends(require_admin),
) -> TaskInfo:
    """Delete old chunks for doc_id and re-ingest the matching file from raw_docs."""
    docs = {d.doc_id: d for d in alias_manager.list_documents()}
    doc = docs.get(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="未找到该文档记录")

    target = settings.raw_docs_dir / doc.file_name
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"原始文件不存在: {target}")

    async def _run(task_id: str) -> None:
        task_manager.update_task(task_id, total_files=1, progress=20, message=f"正在重新刷入: {doc.file_name}")
        res = await asyncio.to_thread(
            ingest_engine.ingest_single_file, target, None, doc.source, True
        )
        task_manager.update_task(
            task_id,
            processed_files=1,
            inserted_chunks=int(res["inserted"]),
            message=f"重新刷入完成: {doc.file_name} ({res['inserted']} 条)",
        )

    return task_manager.submit("replace", alias_manager.get_active_collection(), _run)


@app.delete("/api/v1/admin/documents/{doc_id}")
async def api_admin_delete_document(
    doc_id: str,
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, str]:
    """Delete all vectors belonging to doc_id from the active collection."""
    active = alias_manager.get_active_collection()
    if not active:
        raise HTTPException(status_code=404, detail="无活跃 Collection")
    alias_manager.delete_document(active, doc_id)
    return {"status": "deleted", "doc_id": doc_id}


@app.post("/api/v1/admin/reindex", response_model=TaskInfo)
async def api_admin_reindex(
    req: ReindexRequest,
    _admin: dict[str, Any] = Depends(require_admin),
) -> TaskInfo:
    """Trigger full reindex of all raw_docs into a new versioned collection."""
    async def _run(task_id: str) -> None:
        def _on_progress(done: int, total: int, ins: int, skip: int, fname: str) -> None:
            pct = int(10 + 85 * (done / max(total, 1)))
            task_manager.update_task(
                task_id,
                progress=pct,
                processed_files=done,
                total_files=total,
                inserted_chunks=ins,
                skipped_chunks=skip,
                message=f"重刷 ({done}/{total}): {fname}",
            )

        summary = await asyncio.to_thread(
            ingest_engine.reindex_all,
            req.target_collection,
            req.auto_switch_alias,
            _on_progress,
        )
        task_manager.update_task(
            task_id,
            processed_files=int(summary["processed_files"]),
            total_files=int(summary["processed_files"]),
            inserted_chunks=int(summary["inserted_chunks"]),
            message=f"全量重刷完成 -> {req.target_collection} (别名切换: {req.auto_switch_alias})",
        )

    return task_manager.submit("reindex", req.target_collection, _run)


@app.post("/api/v1/admin/alias/switch")
async def api_admin_switch_alias(
    req: AliasSwitchRequest,
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, object]:
    """Atomically switch the active alias to target_collection."""
    old_col = alias_manager.get_active_collection()
    try:
        alias_manager.switch_alias(req.target_collection)
        if req.delete_old and old_col and old_col != req.target_collection:
            alias_manager.delete_collection(old_col)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "switched",
        "alias": settings.qdrant_alias,
        "previous_collection": old_col,
        "active_collection": req.target_collection,
    }


@app.get("/api/v1/admin/tasks", response_model=list[TaskInfo])
async def api_admin_tasks(_admin: dict[str, Any] = Depends(require_admin)) -> list[TaskInfo]:
    """List background ingestion and reindex tasks."""
    return task_manager.list_tasks()
