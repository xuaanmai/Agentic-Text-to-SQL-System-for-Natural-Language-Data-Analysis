"""Typer CLI entrypoint for Ask2Insight (`ask2insight upload | ask | replay`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import typer

from ask2insight.api import _build_default_llm
from ask2insight.config import load_config
from ask2insight.exceptions import Ask2InsightError
from ask2insight.graph import Ask2InsightGraph
from ask2insight.ingestion.dataset_registry import DatasetRegistry
from ask2insight.memory.session import SessionStore
from ask2insight.models.sql_generation import ArcticClient

app = typer.Typer(
    name="ask2insight",
    help="Ask2Insight CLI: nạp CSV, đặt câu hỏi phân tích dữ liệu và phát lại trace.",
    no_args_is_help=True,
)


@app.command()
def upload(
    csv_files: Annotated[
        list[Path],
        typer.Argument(help="Danh sách một hoặc nhiều đường dẫn file CSV cần nạp."),
    ],
    name: Annotated[
        str,
        typer.Option("--name", "-n", help="Tên dataset mới."),
    ],
    config_path: Annotated[
        Path,
        typer.Option("--config", "-c", help="Đường dẫn file cấu hình YAML."),
    ] = Path("configs/default.yaml"),
) -> None:
    """Nạp một hoặc nhiều file CSV vào một dataset DuckDB mới."""
    cfg = load_config(config_path)
    registry = DatasetRegistry(cfg.ingestion.datasets_dir)

    payload: list[tuple[str, bytes]] = []
    for path in csv_files:
        if not path.exists():
            typer.secho(f"Lỗi: Không tìm thấy file '{path}'", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        payload.append((path.name, path.read_bytes()))

    try:
        meta = registry.create_dataset(name=name, csv_files=payload)
    except Ask2InsightError as exc:
        typer.secho(f"Lỗi nạp CSV: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.secho(
        f"Đã tạo dataset '{meta.name}' (dataset_id={meta.dataset_id}):",
        fg=typer.colors.GREEN,
    )
    for tbl in meta.tables:
        cols = ", ".join(f"{c.name}:{c.dtype}" for c in tbl.columns)
        typer.echo(f"  - {tbl.table_name} ({tbl.row_count} dòng) [{cols}]")


@app.command()
def ask(
    dataset_id: Annotated[str, typer.Argument(help="ID của dataset đã nạp.")],
    question: Annotated[str, typer.Argument(help="Câu hỏi bằng ngôn ngữ tự nhiên.")],
    session_id: Annotated[
        str | None,
        typer.Option("--session-id", "-s", help="ID phiên hội thoại để hỏi nối tiếp."),
    ] = None,
    config_path: Annotated[
        Path,
        typer.Option("--config", "-c", help="Đường dẫn file cấu hình YAML."),
    ] = Path("configs/default.yaml"),
) -> None:
    """Đặt câu hỏi phân tích dữ liệu trên một dataset và in kết quả Markdown."""
    cfg = load_config(config_path)
    registry = DatasetRegistry(cfg.ingestion.datasets_dir)
    sessions = SessionStore(Path(cfg.data_dir) / "memory" / "sessions")

    try:
        db_path = registry.get_db_path(dataset_id)
    except Ask2InsightError as exc:
        typer.secho(f"Lỗi: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    sid = session_id or uuid4().hex[:12]
    state = sessions.build_agent_state(
        session_id=sid,
        dataset_id=dataset_id,
        db_path=str(db_path),
        question=question,
    )
    graph = Ask2InsightGraph(
        config=cfg,
        llm_client=_build_default_llm(cfg),
        arctic_client=ArcticClient(config=cfg.arctic),
    )

    try:
        out_state = graph.run(state)
    except Ask2InsightError as exc:
        typer.secho(f"Lỗi thực thi: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    sessions.save_turn(sid, out_state)
    if out_state.final_response is not None:
        typer.echo(out_state.final_response.answer_markdown)
    else:
        typer.echo(out_state.stop_reason or "Không có phản hồi.")

    trace_path = Path(cfg.data_dir) / "traces" / f"{sid}.jsonl"
    typer.secho(f"\n[session_id={sid} | trace={trace_path}]", fg=typer.colors.CYAN)


@app.command()
def replay(
    trace_path: Annotated[Path, typer.Argument(help="Đường dẫn tới file trace .jsonl.")],
) -> None:
    """Phát lại timeline và thống kê tổng hợp từ file trace JSONL."""
    if not trace_path.exists():
        typer.secho(f"Lỗi: Không tìm thấy file trace '{trace_path}'", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    events = [
        json.loads(line)
        for line in trace_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    total_tokens = 0
    total_latency_ms = 0.0
    repairs = 0
    replans = 0
    outer_loops = 0

    typer.secho(f"=== Replay Session: {trace_path.name} ({len(events)} bước) ===", bold=True)
    for idx, ev in enumerate(events, start=1):
        node = str(ev.get("node", ""))
        route = ev.get("route") or "-"
        attempt = int(ev.get("attempt", 1))
        tokens = int(ev.get("tokens", 0))
        latency_ms = float(ev.get("latency_ms", 0.0))
        reason = str(ev.get("decision_reason", ""))

        total_tokens += tokens
        total_latency_ms += latency_ms
        if attempt > 1 or "repair" in node.lower() or "repair" in reason.lower():
            repairs += 1
        if "replan" in node.lower() or "replan" in reason.lower():
            replans += 1
        if "outer_loop" in node.lower() or "outer_loop" in reason.lower():
            outer_loops += 1

        typer.echo(
            f"[{idx:02d}] {ev.get('timestamp', '')} | node={node} | route={route} "
            f"| attempt={attempt} | tokens={tokens} | {latency_ms:.1f}ms | {reason}"
        )

    typer.echo("--- Tổng hợp ---")
    typer.echo(f"Tổng số bước   : {len(events)}")
    typer.echo(f"Tổng token     : {total_tokens}")
    typer.echo(f"Tổng thời gian : {total_latency_ms:.1f} ms")
    typer.echo(f"Số lần repair  : {repairs}")
    typer.echo(f"Số lần replan  : {replans}")
    typer.echo(f"Số outer_loop  : {outer_loops}")


if __name__ == "__main__":
    app()
