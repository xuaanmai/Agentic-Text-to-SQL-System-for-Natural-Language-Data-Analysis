"""AST-checked isolated subprocess Python sandbox for Analyst computations."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from ask2insight.exceptions import SandboxSecurityError
from ask2insight.tools.base import BaseTool, ToolResult

ALLOWED_MODULES = frozenset(
    {
        "pandas",
        "numpy",
        "scipy",
        "plotly",
        "math",
        "statistics",
        "datetime",
        "json",
    }
)

FORBIDDEN_BUILTINS = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "input",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "breakpoint",
    }
)


def _check_ast_safety(code: str) -> None:
    """Validate Python code AST against module allowlist and forbidden builtins/dunders."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise SandboxSecurityError(f"Lỗi cú pháp Python: {exc}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in ALLOWED_MODULES:
                    raise SandboxSecurityError(
                        f"Module '{root}' không nằm trong danh sách được phép."
                    )
        elif isinstance(node, ast.ImportFrom):
            if not node.module:
                raise SandboxSecurityError("Không cho phép relative import trong sandbox.")
            root = node.module.split(".")[0]
            if root not in ALLOWED_MODULES:
                raise SandboxSecurityError(
                    f"Module '{root}' không nằm trong danh sách được phép."
                )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_BUILTINS:
                raise SandboxSecurityError(
                    f"Hàm '{node.func.id}' bị cấm trong Python sandbox."
                )
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise SandboxSecurityError(
                f"Không cho phép truy cập thuộc tính '{node.attr}' trong sandbox."
            )


def _build_runner_script(paths_json_name: str, output_json_name: str, user_code: str) -> str:
    return f"""import json
import socket
import pandas as pd

with open({paths_json_name!r}, "r", encoding="utf-8") as _f:
    _evidence_map = json.load(_f)

dfs = {{eid: pd.read_parquet(path) for eid, path in _evidence_map.items()}}


class _BlockedSocket:
    def __init__(self, *args, **kwargs):
        raise RuntimeError("Network access is disabled inside Python sandbox.")


socket.socket = _BlockedSocket
result = None

# --- USER ANALYST CODE START ---
{user_code}
# --- USER ANALYST CODE END ---


def _serialize_result(val):
    if isinstance(val, pd.DataFrame):
        return {{"type": "dataframe", "records": val.to_dict(orient="records")}}
    if isinstance(val, pd.Series):
        return {{"type": "series", "data": val.to_dict()}}
    if hasattr(val, "tolist"):
        return val.tolist()
    if hasattr(val, "item"):
        return val.item()
    return val


with open({output_json_name!r}, "w", encoding="utf-8") as _out:
    json.dump(_serialize_result(result), _out, ensure_ascii=False, default=str)
"""


def run_python(
    code: str,
    evidence_paths: dict[str, Path | str],
    timeout_s: int = 15,
) -> ToolResult:
    """Execute AST-validated Python code in an isolated subprocess with network disabled."""
    try:
        _check_ast_safety(code)
    except SandboxSecurityError as exc:
        return ToolResult.fail(
            code="SANDBOX_SECURITY_ERROR",
            message=str(exc),
            suggested_fix="Chỉ dùng các module toán/phân tích được phép (pandas, numpy, scipy, math, ...).",
        )

    resolved_paths = {
        str(eid): str(Path(p).resolve())
        for eid, p in evidence_paths.items()
    }

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        paths_file = tmp_path / "evidence_paths.json"
        output_file = tmp_path / "output.json"
        runner_file = tmp_path / "runner.py"

        paths_file.write_text(json.dumps(resolved_paths), encoding="utf-8")
        runner_file.write_text(
            _build_runner_script(paths_file.name, output_file.name, code),
            encoding="utf-8",
        )

        env = {"PATH": os.environ.get("PATH", "")}
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(runner_file)],
                check=False,
                timeout=timeout_s,
                capture_output=True,
                text=True,
                cwd=tmpdir,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return ToolResult.fail(
                code="SANDBOX_TIMEOUT",
                message=f"Mã Python vượt quá giới hạn thời gian {timeout_s}s.",
                suggested_fix="Tối ưu lại phép tính hoặc tránh vòng lặp vô hạn.",
            )

        if proc.returncode != 0:
            err_text = (proc.stderr or proc.stdout or "Unknown error").strip()
            return ToolResult.fail(
                code="SANDBOX_EXECUTION_ERROR",
                message=err_text,
                suggested_fix="Kiểm tra lại logic và tên cột trong DataFrame `dfs`.",
            )

        parsed_result: Any = None
        if output_file.exists():
            parsed_result = json.loads(output_file.read_text(encoding="utf-8"))

        return ToolResult.success(
            data={
                "result": parsed_result,
                "stdout": proc.stdout,
            }
        )


class PythonSandboxTool(BaseTool):
    """Tool wrapper around `run_python`."""

    name = "run_python"
    description = "Thực thi mã Python phân tích dữ liệu trên Evidence Parquet trong sandbox cách ly."

    def run(
        self,
        code: str,
        evidence_paths: dict[str, Path | str],
        timeout_s: int = 15,
        **_: Any,
    ) -> ToolResult:
        """Run Python code in isolated sandbox and return ToolResult."""
        return run_python(code=code, evidence_paths=evidence_paths, timeout_s=timeout_s)
