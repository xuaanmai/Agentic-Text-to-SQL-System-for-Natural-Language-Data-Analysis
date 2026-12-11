"""FastAPI REST API for Ask2Insight dataset management, querying, and trace inspection."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from ask2insight.config import AppConfig, load_config
from ask2insight.exceptions import Ask2InsightError, CSVUploadError, DatasetNotFoundError
from ask2insight.graph import Ask2InsightGraph
from ask2insight.ingestion.dataset_registry import DatasetMetadata, DatasetRegistry
from ask2insight.llm.anthropic_client import AnthropicClient
from ask2insight.llm.base import LLMClient, LLMMessage
from ask2insight.llm.openai_client import OpenAIClient
from ask2insight.memory.session import SessionStore
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.state import FinalResponse


class QueryRequest(BaseModel):
    """Request payload for `POST /api/v1/query`."""

    dataset_id: str
    question: str
    session_id: str | None = None


class ClarifyRequest(BaseModel):
    """Request payload for `POST /api/v1/clarify`."""

    session_id: str
    answer: str
    dataset_id: str | None = None


def _build_default_llm(
    cfg: AppConfig,
    api_key_override: str | None = None,
) -> LLMClient | None:
    provider = cfg.llm.provider.lower().strip()
    if provider == "anthropic":
        api_key = api_key_override or os.getenv("ANTHROPIC_API_KEY")
        if api_key or cfg.llm.base_url:
            return AnthropicClient(
                model=cfg.llm.model,
                api_key=api_key,
                base_url=cfg.llm.base_url,
                temperature=cfg.llm.temperature,
                max_tokens=cfg.llm.max_tokens,
            )
    if provider in ("openai", "ollama", "vllm", "openai_compatible"):
        api_key = api_key_override or os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY")
        if api_key or cfg.llm.base_url:
            return OpenAIClient(
                model=cfg.llm.model,
                api_key=api_key or "local",
                base_url=cfg.llm.base_url,
                temperature=cfg.llm.temperature,
                max_tokens=cfg.llm.max_tokens,
            )
    return None


def create_app(
    config: AppConfig | None = None,
    registry: DatasetRegistry | None = None,
    session_store: SessionStore | None = None,
    graph: Ask2InsightGraph | None = None,
) -> FastAPI:
    """Create and wire the FastAPI application with injected dependencies."""
    cfg = config or load_config("configs/default.yaml")
    active_registry = registry or DatasetRegistry(cfg.ingestion.datasets_dir)
    active_sessions = session_store or SessionStore(Path(cfg.data_dir) / "memory" / "sessions")
    active_graph = graph or Ask2InsightGraph(
        config=cfg,
        llm_client=_build_default_llm(cfg),
        arctic_client=ArcticClient(config=cfg.arctic),
    )

    api = FastAPI(title="Ask2Insight API", version="0.1.0")
    api.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    api.state.config = cfg
    api.state.registry = active_registry
    api.state.session_store = active_sessions
    api.state.graph = active_graph

    @api.post("/api/v1/datasets/upload", response_model=DatasetMetadata)
    async def upload_dataset(
        name: Annotated[str, Form(...)],
        files: Annotated[list[UploadFile], File(...)],
    ) -> DatasetMetadata:
        csv_files: list[tuple[str, bytes]] = []
        for upload in files:
            content = await upload.read()
            csv_files.append((upload.filename or "upload.csv", content))
        try:
            return active_registry.create_dataset(name=name, csv_files=csv_files)
        except CSVUploadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/v1/datasets/{dataset_id}/tables", response_model=DatasetMetadata)
    async def add_table_to_dataset(
        dataset_id: str,
        file: Annotated[UploadFile, File(...)],
        table_name: Annotated[str | None, Form()] = None,
    ) -> DatasetMetadata:
        content = await file.read()
        try:
            return active_registry.add_csv_to_dataset(
                dataset_id=dataset_id,
                filename=file.filename or "upload.csv",
                content=content,
                table_name=table_name,
            )
        except DatasetNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except CSVUploadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/v1/datasets", response_model=list[DatasetMetadata])
    def list_datasets() -> list[DatasetMetadata]:
        return active_registry.list_datasets()

    @api.get("/api/v1/datasets/{dataset_id}/tables/{table_name}/preview")
    def preview_table(
        dataset_id: str,
        table_name: str,
        limit: int = 20,
        offset: int = 0,
        sort_by: str | None = None,
        sort_dir: Literal["asc", "desc"] = "asc",
    ) -> dict[str, Any]:
        try:
            meta = active_registry.get_dataset(dataset_id)
            table_meta = next((t for t in meta.tables if t.table_name == table_name), None)
            if table_meta is None:
                raise DatasetNotFoundError(
                    f"Không tìm thấy bảng '{table_name}' trong dataset '{dataset_id}'"
                )
            rows = active_registry.get_table_preview(
                dataset_id,
                table_name,
                limit=limit,
                offset=offset,
                sort_by=sort_by,
                sort_dir=sort_dir,
            )
            return {
                "dataset_id": dataset_id,
                "table_name": table_name,
                "row_count": table_meta.row_count,
                "offset": offset,
                "limit": limit,
                "sort_by": sort_by,
                "sort_dir": sort_dir if sort_by else None,
                "columns": [c.model_dump() for c in table_meta.columns],
                "preview_rows": rows,
            }
        except DatasetNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/v1/datasets/{dataset_id}/tables/{table_name}/columns/{column_name}/stats")
    def column_stats(
        dataset_id: str,
        table_name: str,
        column_name: str,
        include_meaning: bool = True,
    ) -> dict[str, Any]:
        try:
            stats = active_registry.get_column_stats(
                dataset_id=dataset_id,
                table_name=table_name,
                column_name=column_name,
            )
        except DatasetNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        meaning = stats.get("meaning")
        if not meaning and include_meaning:
            llm_client = active_graph.llm_client
            if llm_client is not None:
                try:
                    prompt = (
                        "Hãy giải thích ngắn gọn trong 1 câu tiếng Việt (không dùng markdown) "
                        f"ý nghĩa của cột `{column_name}` (kiểu `{stats['dtype']}`) trong ngữ cảnh "
                        f"bảng `{table_name}`.\n"
                        "Yêu cầu định dạng: Bắt đầu trực tiếp bằng cụm \"Mô tả ...\" "
                        "(ví dụ: \"Mô tả mức độ thu nhập hoặc hoàn cảnh gia đình của sinh viên.\"). "
                        "Tuyệt đối KHÔNG lặp lại tên cột hay tên bảng/bộ dữ liệu trong câu trả lời.\n"
                        f"Các cột liên quan trong bảng: {', '.join(stats.get('all_columns', []))}\n"
                        f"Một số giá trị mẫu: {stats.get('sample_values', [])}"
                    )
                    resp = llm_client.complete(
                        [LLMMessage(role="user", content=prompt)],
                        temperature=0.1,
                        max_tokens=160,
                    )
                    text = resp.content.strip()
                    if text:
                        meaning = text
                        active_registry.save_column_meaning(
                            dataset_id=dataset_id,
                            table_name=table_name,
                            column_name=column_name,
                            meaning=meaning,
                        )
                except (Ask2InsightError, ValueError, RuntimeError, OSError):
                    meaning = None

        if not meaning:
            samples = ", ".join(stats.get("sample_values", [])[:3])
            kind_label = "dữ liệu số" if stats["kind"] == "numeric" else "dữ liệu phân loại/chữ"
            meaning = (
                f"Mô tả {kind_label} (kiểu {stats['dtype']})"
                + (f", ví dụ giá trị: {samples}." if samples else ".")
            )

        stats.pop("all_columns", None)
        stats["meaning"] = meaning
        return stats

    @api.delete("/api/v1/datasets/{dataset_id}")
    def delete_dataset(dataset_id: str) -> dict[str, str]:
        try:
            active_registry.delete_dataset(dataset_id)
            return {"deleted": dataset_id}
        except DatasetNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.delete("/api/v1/datasets/{dataset_id}/tables/{table_name}", response_model=DatasetMetadata)
    def delete_table(dataset_id: str, table_name: str) -> DatasetMetadata:
        try:
            return active_registry.delete_table(dataset_id, table_name)
        except DatasetNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/v1/query", response_model=FinalResponse)
    def run_query(req: QueryRequest) -> FinalResponse:
        try:
            db_path = active_registry.get_db_path(req.dataset_id)
        except DatasetNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        session_id = req.session_id or uuid4().hex[:12]
        state = active_sessions.build_agent_state(
            session_id=session_id,
            dataset_id=req.dataset_id,
            db_path=str(db_path),
            question=req.question,
            is_clarify_reply=False,
        )
        try:
            out_state = active_graph.run(state)
        except Ask2InsightError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        active_sessions.save_turn(session_id=session_id, state=out_state)
        if out_state.final_response is None:
            raise HTTPException(status_code=500, detail="Không tạo được FinalResponse.")
        return out_state.final_response

    @api.post("/api/v1/clarify", response_model=FinalResponse)
    def answer_clarify(req: ClarifyRequest) -> FinalResponse:
        record = active_sessions.get(req.session_id)
        if record is None:
            raise HTTPException(
                status_code=404,
                detail=f"Không tìm thấy phiên làm việc: {req.session_id}",
            )

        dataset_id = req.dataset_id or record.dataset_id
        try:
            db_path = active_registry.get_db_path(dataset_id)
        except DatasetNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        state = active_sessions.build_agent_state(
            session_id=req.session_id,
            dataset_id=dataset_id,
            db_path=str(db_path),
            question=req.answer,
            is_clarify_reply=True,
        )
        out_state = active_graph.run(state)
        active_sessions.save_turn(session_id=req.session_id, state=out_state)
        if out_state.final_response is None:
            raise HTTPException(status_code=500, detail="Không tạo được FinalResponse.")
        return out_state.final_response

    @api.get("/api/v1/traces/{session_id}")
    def get_session_traces(session_id: str) -> dict[str, Any]:
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in session_id)
        trace_path = Path(cfg.data_dir) / "traces" / f"{safe_id}.jsonl"
        if not trace_path.exists():
            raise HTTPException(
                status_code=404,
                detail=f"Không tìm thấy trace cho session '{session_id}'.",
            )
        events = [
            json.loads(line)
            for line in trace_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        return {"session_id": session_id, "events": events}

    return api


app = create_app()
