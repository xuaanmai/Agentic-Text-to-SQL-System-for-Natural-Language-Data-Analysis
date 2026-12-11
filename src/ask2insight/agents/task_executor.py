"""Stage 3 SQL Task Executor with parallel DAG execution and inner self-repair loop."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pandas as pd

from ask2insight.agents.result_evaluator import ResultEvaluator
from ask2insight.budget import BudgetController
from ask2insight.config import AppConfig
from ask2insight.guardrails.prompt_safety import wrap_untrusted_data
from ask2insight.llm.base import LLMClient
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.prompts.loader import load_prompt, render_prompt
from ask2insight.state import AgentState, SchemaContext, Task
from ask2insight.tools.profile import profile_column
from ask2insight.tools.sql_exec import execute_sql
from ask2insight.tools.sql_generate import _format_profiles, generate_sql
from ask2insight.tools.sql_validate import validate_sql


def _reground_columns(
    db_path: str,
    schema_ctx: SchemaContext,
    target_columns: list[str],
    schema_lock: threading.Lock,
) -> None:
    """Profile missing or target columns and merge them into `schema_ctx.profiles`."""
    with schema_lock:
        existing_cols = {(p.table.lower(), p.column.lower()) for p in schema_ctx.profiles}
        targets_lower = {c.lower() for c in target_columns}

        candidates: list[tuple[str, str]] = []
        for table in schema_ctx.tables:
            for col in table.columns:
                if targets_lower:
                    if col.name.lower() in targets_lower:
                        candidates.append((table.name, col.name))
                elif (table.name.lower(), col.name.lower()) not in existing_cols:
                    candidates.append((table.name, col.name))

        for table_name, col_name in candidates[:5]:
            new_prof = profile_column(
                db_path=db_path,
                schema=schema_ctx,
                table=table_name,
                column=col_name,
                top_n=20,
            )
            schema_ctx.profiles = [
                p
                for p in schema_ctx.profiles
                if not (
                    p.table.lower() == table_name.lower()
                    and p.column.lower() == col_name.lower()
                )
            ]
            schema_ctx.profiles.append(new_prof)


def _generate_repair_sql(
    arctic: ArcticClient,
    question: str,
    previous_sql: str,
    error_message: str,
    suggested_fix: str,
    schema_ctx: SchemaContext,
) -> tuple[bool, str]:
    ddl = "\n".join(t.ddl for t in schema_ctx.tables) or "None"
    profiles = wrap_untrusted_data(
        "column_profiles",
        _format_profiles(
            schema_ctx,
            question=question,
            max_chars=arctic.config.max_profile_chars,
        ),
    )
    meta, _ = load_prompt("repair")
    system_prompt = meta.get("system_prompt")
    prompt = render_prompt(
        "repair",
        question=question,
        previous_sql=previous_sql,
        error_message=error_message,
        suggested_fix=suggested_fix or "Kiểm tra lại tên bảng, cột và cú pháp DuckDB.",
        ddl=ddl,
        profiles=profiles,
    )
    try:
        clean_sql, _ = arctic.generate(
            prompt,
            system_prompt=str(system_prompt) if system_prompt else None,
        )
        return True, clean_sql
    except (httpx.HTTPError, ValueError, RuntimeError, KeyError) as exc:
        return False, str(exc)


def _execute_single_sql_task(
    task: Task,
    state: AgentState,
    arctic: ArcticClient,
    evaluator: ResultEvaluator,
    budget: BudgetController,
    config: AppConfig,
    schema_lock: threading.Lock,
) -> tuple[pd.DataFrame | None, bool]:
    """Run the inner self-repair loop (up to `max_sql_attempts_per_task`) for one SQL task."""
    assert state.schema_ctx is not None
    task.status = "running"

    max_attempts = max(1, config.limits.max_sql_attempts_per_task)
    route = state.route_decision.route if state.route_decision else "analysis"
    complexity = state.route_decision.complexity if state.route_decision else 2

    mode = "initial"
    expected_hint = (
        f"\n(Suggested output column aliases: {', '.join(task.expected_columns)})"
        if task.expected_columns
        else ""
    )
    active_question = f"{task.question}{expected_hint}"
    last_error = ""
    last_suggested_fix = ""
    target_columns: list[str] = []
    regrounded = False

    for attempt in range(max_attempts):
        if budget.check() is not None:
            task.status = "failed"
            task.errors.append("Hết ngân sách thực thi.")
            return None, False

        task.attempts = attempt + 1

        if mode == "re_ground":
            _reground_columns(
                db_path=state.db_path,
                schema_ctx=state.schema_ctx,
                target_columns=target_columns,
                schema_lock=schema_lock,
            )
            regrounded = True
        elif mode == "re_prompt":
            expected_hint = (
                f" Các cột bắt buộc trả về: {task.expected_columns}."
                if task.expected_columns
                else ""
            )
            active_question = (
                f"{task.question} (Hãy viết lại truy vấn khác với cách cũ; "
                f"lỗi trước: {last_error}.{expected_hint})"
            )

        if mode == "repair_sql" and task.sql:
            gen_ok, gen_payload = _generate_repair_sql(
                arctic=arctic,
                question=active_question,
                previous_sql=task.sql,
                error_message=last_error,
                suggested_fix=last_suggested_fix,
                schema_ctx=state.schema_ctx,
            )
            if not gen_ok:
                task.errors.append(gen_payload)
                last_error = gen_payload
                continue
            sql = gen_payload
        else:
            gen_res = generate_sql(
                arctic=arctic,
                question=active_question,
                schema_ctx=state.schema_ctx,
                previous_errors=task.errors or None,
                previous_sql=task.sql,
            )
            if not gen_res.ok:
                err_msg = gen_res.error.message if gen_res.error else "Lỗi sinh SQL."
                task.errors.append(err_msg)
                last_error = err_msg
                continue
            sql = str(gen_res.data["sql"])

        sql_hash = budget.hash_sql(sql)
        if sql_hash in task.sql_hashes:
            dup_msg = "Phát hiện SQL trùng lặp với lần thử trước."
            task.errors.append(dup_msg)
            last_error = dup_msg
            mode = "re_prompt" if regrounded else "re_ground"
            continue

        task.sql_hashes.append(sql_hash)
        task.sql = sql

        val_res = validate_sql(
            sql=sql,
            schema_ctx=state.schema_ctx,
            max_result_rows=config.limits.max_result_rows,
        )
        if not val_res.ok:
            exec_res = val_res
        else:
            validated_sql = str(val_res.data)
            task.sql = validated_sql
            exec_res = execute_sql(
                db_path=state.db_path,
                sql=validated_sql,
                timeout_s=float(config.limits.query_timeout_seconds),
                max_result_rows=config.limits.max_result_rows,
            )

        decision = evaluator.evaluate(
            task=task,
            exec_result=exec_res,
            schema_ctx=state.schema_ctx,
            sql=task.sql or sql,
            route=route,
            complexity=complexity,
        )

        if decision.action == "accept":
            task.status = "done"
            df: pd.DataFrame = exec_res.data["df"]
            return df, False

        if decision.action == "replan":
            task.status = "failed"
            task.errors.append(decision.reason)
            return None, True

        if decision.action == "give_up_task":
            task.status = "failed"
            task.errors.append(decision.reason)
            return None, False

        last_error = decision.reason
        last_suggested_fix = decision.suggested_fix or ""
        target_columns = decision.target_columns
        task.errors.append(decision.reason)
        mode = decision.action

    task.status = "failed"
    return None, False


def run_task_executor(
    state: AgentState,
    llm: LLMClient | None,
    arctic: ArcticClient,
    budget: BudgetController,
    config: AppConfig,
) -> tuple[AgentState, bool]:
    """Execute ready SQL tasks in parallel DAG waves, returning `(state, needs_replan)`."""
    if state.plan is None or not state.tasks:
        return state, False

    evaluator = ResultEvaluator(llm=llm, budget=budget)
    schema_lock = threading.Lock()

    while True:
        stop_reason = budget.check()
        if stop_reason is not None:
            state.stop_reason = stop_reason
            break

        done_ids = {t.id for t in state.tasks if t.status == "done"}
        ready_sql_tasks = [
            t
            for t in state.tasks
            if t.status == "pending"
            and t.type == "sql"
            and all(dep in done_ids for dep in t.depends_on)
        ]
        if not ready_sql_tasks:
            break

        needs_replan = False
        max_workers = min(3, len(ready_sql_tasks))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(
                    _execute_single_sql_task,
                    task,
                    state,
                    arctic,
                    evaluator,
                    budget,
                    config,
                    schema_lock,
                ): task
                for task in ready_sql_tasks
            }
            for future, task in futures.items():
                df, task_replan = future.result()
                if df is not None:
                    state._raw_results[task.id] = df
                if task_replan:
                    needs_replan = True

        if needs_replan:
            return state, True

    return state, False
