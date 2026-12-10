"""Unit tests for AST-validated isolated Python sandbox (`run_python`)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from ask2insight.tools.python_sandbox import run_python


def test_python_sandbox_pandas_numpy_passes(tmp_path: Path) -> None:
    pq = tmp_path / "e1.parquet"
    pd.DataFrame({"city": ["HCM", "HN", "DN"], "amount": [100.0, 200.0, 300.0]}).to_parquet(
        pq, index=False
    )

    code = (
        "import numpy as np\n"
        "df = dfs['e1']\n"
        "result = {\n"
        "    'total': float(np.sum(df['amount'])),\n"
        "    'mean': float(df['amount'].mean()),\n"
        "}\n"
    )
    res = run_python(code=code, evidence_paths={"e1": pq}, timeout_s=15)

    assert res.ok
    assert res.data["result"]["total"] == 600.0
    assert res.data["result"]["mean"] == 200.0


@pytest.mark.parametrize(
    "unsafe_code",
    [
        "import os\nresult = os.listdir('.')",
        "import subprocess\nresult = subprocess.run(['echo', 'hi'])",
        "import urllib.request\nresult = urllib.request.urlopen('http://example.com')",
        "f = open('x', 'w')\nresult = 1",
        "result = ().__class__.__bases__[0].__subclasses__()",
    ],
)
def test_python_sandbox_blocks_dangerous_code(tmp_path: Path, unsafe_code: str) -> None:
    pq = tmp_path / "e1.parquet"
    pd.DataFrame({"a": [1]}).to_parquet(pq, index=False)

    res = run_python(code=unsafe_code, evidence_paths={"e1": pq}, timeout_s=5)

    assert not res.ok
    assert res.error is not None
    assert res.error.code == "SANDBOX_SECURITY_ERROR"


def test_python_sandbox_timeout_on_infinite_loop(tmp_path: Path) -> None:
    pq = tmp_path / "e1.parquet"
    pd.DataFrame({"a": [1]}).to_parquet(pq, index=False)

    res = run_python(code="while True: pass", evidence_paths={"e1": pq}, timeout_s=1)

    assert not res.ok
    assert res.error is not None
    assert res.error.code == "SANDBOX_TIMEOUT"
