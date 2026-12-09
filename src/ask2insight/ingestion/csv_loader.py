"""CSV ingestion and identifier sanitization for DuckDB."""

from __future__ import annotations

import hashlib
import re
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

import duckdb
from pydantic import BaseModel, Field

from ask2insight.exceptions import CSVUploadError
from ask2insight.state import ColumnInfo

_MAX_SLUG_LEN = 48

_SQL_RESERVED_KEYWORDS = frozenset(
    {
        "all", "alter", "and", "as", "attach", "begin", "between", "by", "case",
        "cast", "check", "column", "commit", "copy", "create", "cross", "database",
        "date", "day", "default", "delete", "describe", "detach", "distinct", "drop",
        "else", "end", "except", "exists", "explain", "export", "false", "for",
        "foreign", "from", "full", "group", "having", "if", "ilike", "import", "in",
        "index", "inner", "insert", "intersect", "interval", "into", "is", "join",
        "key", "left", "like", "limit", "month", "natural", "not", "null", "offset",
        "on", "or", "order", "outer", "over", "partition", "pragma", "primary",
        "rank", "references", "returning", "right", "rollback", "row", "rows",
        "schema", "select", "set", "show", "similar", "table", "then", "time",
        "timestamp", "to", "transaction", "true", "union", "unique", "update",
        "use", "user", "using", "values", "view", "when", "where", "window",
        "with", "year",
    }
)


_MAX_SLUG_LEN = 48

_SQL_RESERVED_KEYWORDS = frozenset(
    {
        "all", "alter", "and", "as", "attach", "begin", "between", "by", "case",
        "cast", "check", "column", "commit", "copy", "create", "cross", "database",
        "date", "day", "default", "delete", "describe", "detach", "distinct", "drop",
        "else", "end", "except", "exists", "explain", "export", "false", "for",
        "foreign", "from", "full", "group", "having", "if", "ilike", "import", "in",
        "index", "inner", "insert", "intersect", "interval", "into", "is", "join",
        "key", "left", "like", "limit", "month", "natural", "not", "null", "offset",
        "on", "or", "order", "outer", "over", "partition", "pragma", "primary",
        "rank", "references", "returning", "right", "rollback", "row", "rows",
        "schema", "select", "set", "show", "similar", "table", "then", "time",
        "timestamp", "to", "transaction", "true", "union", "unique", "update",
        "use", "user", "using", "values", "view", "when", "where", "window",
        "with", "year",
    }
)


class TableIngestResult(BaseModel):
    """Result returned after ingesting a CSV file into a DuckDB table."""

    table_name: str
    row_count: int
    columns: list[ColumnInfo] = Field(default_factory=list)
    preview_rows: list[dict[str, Any]] = Field(default_factory=list)


def sanitize_identifier(raw_name: str) -> str:
    """Normalize a raw filename or table name into a unique, safe DuckDB identifier."""
    stem = Path(raw_name).stem or raw_name
    digest = hashlib.sha256(stem.encode("utf-8")).hexdigest()[:8]

    s = stem.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")

    if not s:
        return f"table_{digest}"
    if s[0].isdigit() or s in _SQL_RESERVED_KEYWORDS:
        s = f"t_{s}"
    s = s[:_MAX_SLUG_LEN].rstrip("_")
    return f"{s}_{digest}" if s else f"table_{digest}"


def detect_encoding(file_path: Path) -> str:
    """Detect the character encoding of a CSV file from its first 64KB."""
    with file_path.open("rb") as f:
        sample = f.read(65536)

    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"

    for encoding in ("utf-8-sig", "utf-8", "cp1258", "latin1"):
        try:
            sample.decode(encoding)
            return encoding
        except UnicodeDecodeError:
            continue

    return "latin1"


def _validate_text_csv(file_path: Path, encoding: str) -> None:
    if encoding == "utf-16":
        return
    with file_path.open("rb") as f:
        sample = f.read(65536)
    if b"\x00" in sample:
        raise CSVUploadError(
            f"File '{file_path.name}' không phải CSV văn bản hợp lệ (chứa byte null)."
        )


def ingest_csv_to_duckdb(
    db_path: Path,
    csv_path: Path,
    table_name: str | None = None,
    max_file_size_mb: int = 200,
) -> TableIngestResult:
    """Validate and load a CSV file into a DuckDB table."""
    if not csv_path.exists():
        raise CSVUploadError(f"Không tìm thấy file CSV: {csv_path}")

    file_size = csv_path.stat().st_size
    if file_size == 0:
        raise CSVUploadError(f"File CSV rỗng (0 bytes): {csv_path.name}")

    max_bytes = max_file_size_mb * 1024 * 1024
    if file_size > max_bytes:
        raise CSVUploadError(
            f"File CSV vượt quá giới hạn {max_file_size_mb} MB: {csv_path.name} với dung lượng {file_size/1024/1024}"
        )

    safe_name = sanitize_identifier(table_name or csv_path.name)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    encoding = detect_encoding(csv_path)
    _validate_text_csv(csv_path, encoding)

    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            source_path = csv_path
            if encoding not in ("utf-8", "utf-8-sig"):
                utf8_path = Path(tmp_dir) / f"{safe_name}.utf8.csv"
                utf8_path.write_text(
                    csv_path.read_text(encoding=encoding),
                    encoding="utf-8",
                )
                source_path = utf8_path

            with duckdb.connect(str(db_path), read_only=False) as con:
                try:
                    con.execute(
                        f'CREATE OR REPLACE TABLE "{safe_name}" '
                        "AS SELECT * FROM read_csv_auto(?, header=true)",
                        [str(source_path)],
                    )
                except duckdb.Error:
                    con.execute(
                        f'CREATE OR REPLACE TABLE "{safe_name}" '
                        "AS SELECT * FROM read_csv_auto(?, header=true, "
                        "strict_mode=false, null_padding=true)",
                        [str(source_path)],
                    )
                row_count_row = con.execute(f'SELECT COUNT(*) FROM "{safe_name}"').fetchone()
                row_count = int(row_count_row[0]) if row_count_row else 0

                # Lấy thông tin cấu trúc bảng
                desc_rows = con.execute(f'DESCRIBE "{safe_name}"').fetchall()
                # Chuyển metadata thành các Pydantic model ColumnInfo đã định nghĩa trong state.py
                columns = [
                    ColumnInfo(
                        name=str(row[0]),
                        dtype=str(row[1]),
                        nullable=(str(row[2]).upper() == "YES") if len(row) > 2 else True,
                    )
                    for row in desc_rows
                ]

                # Lấy 10 dòng dữ liệu để làm preview cho LLM hiễu dữ liệu thực tế
                preview_cursor = con.execute(f'SELECT * FROM "{safe_name}" LIMIT 5')
                col_names = [desc[0] for desc in (preview_cursor.description or [])]
                # chuyển thành dictionary
                preview_rows = [
                    dict(zip(col_names, row, strict=True))
                    for row in preview_cursor.fetchall()
                ]
    except duckdb.Error as exc:
        raise CSVUploadError(
            f"Không thể nạp file CSV '{csv_path.name}' vào bảng '{safe_name}': {exc}"
        ) from exc

    return TableIngestResult(
        table_name=safe_name,
        row_count=row_count,
        columns=columns,
        preview_rows=preview_rows,
    )
