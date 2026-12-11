"""Dataset registry managing DuckDB databases and metadata.json per dataset."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import duckdb
from pydantic import BaseModel, Field

from ask2insight.exceptions import CSVUploadError, DatasetNotFoundError
from ask2insight.ingestion.csv_loader import ingest_csv_to_duckdb
from ask2insight.state import ColumnInfo


class TableMetadata(BaseModel):
    """Metadata for a single table inside a dataset."""

    table_name: str
    original_filename: str
    row_count: int
    columns: list[ColumnInfo] = Field(default_factory=list)


class DatasetMetadata(BaseModel):
    """Persisted metadata.json schema for a dataset."""

    dataset_id: str
    name: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    tables: list[TableMetadata] = Field(default_factory=list)
    schema_hash: str = ""


def _compute_schema_hash(tables: list[TableMetadata]) -> str:
    """Compute a deterministic hash representing the dataset's table schemas."""
    payload = [
        {
            "table_name": t.table_name,
            "columns": [(c.name, c.dtype) for c in t.columns],
        }
        for t in sorted(tables, key=lambda item: item.table_name)
    ]
    encoded = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


class DatasetRegistry:
    """Manages dataset directories, DuckDB files, and metadata persistence."""

    def __init__(self, datasets_dir: Path | str = "data/datasets") -> None:
        self.datasets_dir = Path(datasets_dir)
        self.datasets_dir.mkdir(parents=True, exist_ok=True)

    def _dataset_dir(self, dataset_id: str) -> Path:
        return self.datasets_dir / dataset_id

    def _metadata_path(self, dataset_id: str) -> Path:
        return self._dataset_dir(dataset_id) / "metadata.json"

    def _save_metadata(self, metadata: DatasetMetadata) -> None:
        meta_path = self._metadata_path(metadata.dataset_id)
        meta_path.write_text(metadata.model_dump_json(indent=2), encoding="utf-8")

    def create_dataset(
        self,
        name: str,
        csv_files: list[tuple[str, bytes]],
    ) -> DatasetMetadata:
        """Create a new dataset, ingest all provided CSV files, and persist metadata."""
        if not csv_files:
            raise CSVUploadError("Cần ít nhất 1 file CSV để tạo dataset.")

        dataset_id = uuid4().hex[:12]
        dataset_dir = self._dataset_dir(dataset_id)
        dataset_dir.mkdir(parents=True, exist_ok=True)
        db_path = dataset_dir / "database.duckdb"
        tmp_dir = dataset_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)

        tables_by_name: dict[str, TableMetadata] = {}
        try:
            for filename, content in csv_files:
                safe_filename = Path(filename).name or "upload.csv"
                tmp_path = tmp_dir / safe_filename
                tmp_path.write_bytes(content)
                try:
                    result = ingest_csv_to_duckdb(db_path, tmp_path)
                finally:
                    tmp_path.unlink(missing_ok=True)

                tables_by_name[result.table_name] = TableMetadata(
                    table_name=result.table_name,
                    original_filename=safe_filename,
                    row_count=result.row_count,
                    columns=result.columns,
                )
        except Exception:
            shutil.rmtree(dataset_dir, ignore_errors=True)
            raise
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        tables = list(tables_by_name.values())
        now = datetime.now(UTC)
        metadata = DatasetMetadata(
            dataset_id=dataset_id,
            name=name,
            created_at=now,
            updated_at=now,
            tables=tables,
            schema_hash=_compute_schema_hash(tables),
        )
        self._save_metadata(metadata)
        return metadata

    def add_csv_to_dataset(
        self,
        dataset_id: str,
        filename: str,
        content: bytes,
        table_name: str | None = None,
    ) -> DatasetMetadata:
        """Ingest an additional CSV file into an existing dataset."""
        metadata = self.get_dataset(dataset_id)
        dataset_dir = self._dataset_dir(dataset_id)
        db_path = dataset_dir / "database.duckdb"
        tmp_dir = dataset_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)

        safe_filename = Path(filename).name or "upload.csv"
        tmp_path = tmp_dir / safe_filename
        try:
            tmp_path.write_bytes(content)
            result = ingest_csv_to_duckdb(db_path, tmp_path, table_name=table_name)
        finally:
            tmp_path.unlink(missing_ok=True)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        new_table = TableMetadata(
            table_name=result.table_name,
            original_filename=safe_filename,
            row_count=result.row_count,
            columns=result.columns,
        )
        updated_tables = [t for t in metadata.tables if t.table_name != result.table_name]
        updated_tables.append(new_table)

        metadata.tables = updated_tables
        metadata.updated_at = datetime.now(UTC)
        metadata.schema_hash = _compute_schema_hash(updated_tables)
        self._save_metadata(metadata)
        return metadata

    def list_datasets(self) -> list[DatasetMetadata]:
        """List all registered datasets sorted by creation time descending."""
        datasets: list[DatasetMetadata] = []
        for entry in self.datasets_dir.iterdir():
            meta_path = entry / "metadata.json"
            if entry.is_dir() and meta_path.exists():
                datasets.append(
                    DatasetMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))
                )
        datasets.sort(key=lambda d: d.created_at, reverse=True)
        return datasets

    def get_dataset(self, dataset_id: str) -> DatasetMetadata:
        """Return metadata for a dataset or raise DatasetNotFoundError."""
        meta_path = self._metadata_path(dataset_id)
        if not meta_path.exists():
            raise DatasetNotFoundError(f"Không tìm thấy dataset: {dataset_id}")
        return DatasetMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))

    def get_db_path(self, dataset_id: str) -> Path:
        """Return the DuckDB file path for an existing dataset."""
        self.get_dataset(dataset_id)
        db_path = self._dataset_dir(dataset_id) / "database.duckdb"
        if not db_path.exists():
            raise DatasetNotFoundError(f"Không tìm thấy database cho dataset: {dataset_id}")
        return db_path

    def get_table_preview(
        self,
        dataset_id: str,
        table_name: str,
        limit: int = 20,
        offset: int = 0,
        sort_by: str | None = None,
        sort_dir: Literal["asc", "desc"] = "asc",
    ) -> list[dict[str, Any]]:
        """Return paginated and optionally sorted preview rows from a validated table."""
        metadata = self.get_dataset(dataset_id)
        table_meta = next((t for t in metadata.tables if t.table_name == table_name), None)
        if table_meta is None:
            raise DatasetNotFoundError(
                f"Không tìm thấy bảng '{table_name}' trong dataset '{dataset_id}'"
            )

        safe_limit = max(1, min(int(limit), 500))
        safe_offset = max(0, int(offset))

        order_clause = ""
        if sort_by:
            col_meta = next((c for c in table_meta.columns if c.name == sort_by), None)
            if col_meta is None:
                raise DatasetNotFoundError(
                    f"Không tìm thấy cột '{sort_by}' trong bảng '{table_name}'"
                )
            direction = "DESC" if str(sort_dir).lower() == "desc" else "ASC"
            quoted_col = '"' + col_meta.name.replace('"', '""') + '"'
            dtype_upper = col_meta.dtype.upper()
            is_text = any(tok in dtype_upper for tok in ("CHAR", "TEXT", "STRING", "VARCHAR"))
            if is_text:
                order_clause = (
                    f" ORDER BY LOWER({quoted_col}) {direction} NULLS LAST, "
                    f"{quoted_col} {direction} NULLS LAST"
                )
            else:
                order_clause = f" ORDER BY {quoted_col} {direction} NULLS LAST"

        db_path = self.get_db_path(dataset_id)
        with duckdb.connect(str(db_path), read_only=True) as con:
            cursor = con.execute(
                f'SELECT * FROM "{table_name}"{order_clause} LIMIT ? OFFSET ?',
                [safe_limit, safe_offset],
            )
            col_names = [desc[0] for desc in (cursor.description or [])]
            return [dict(zip(col_names, row, strict=True)) for row in cursor.fetchall()]

    def delete_table(self, dataset_id: str, table_name: str) -> DatasetMetadata:
        """Drop a table from the dataset's DuckDB file and update metadata.json."""
        metadata = self.get_dataset(dataset_id)
        valid_tables = {t.table_name for t in metadata.tables}
        if table_name not in valid_tables:
            raise DatasetNotFoundError(
                f"Không tìm thấy bảng '{table_name}' trong dataset '{dataset_id}'"
            )

        db_path = self.get_db_path(dataset_id)
        with duckdb.connect(str(db_path), read_only=False) as con:
            con.execute(f'DROP TABLE IF EXISTS "{table_name}"')

        updated_tables = [t for t in metadata.tables if t.table_name != table_name]
        metadata.tables = updated_tables
        metadata.updated_at = datetime.now(UTC)
        metadata.schema_hash = _compute_schema_hash(updated_tables)
        self._save_metadata(metadata)
        return metadata

    def delete_dataset(self, dataset_id: str) -> None:
        """Delete an entire dataset directory and all its files."""
        dataset_dir = self._dataset_dir(dataset_id)
        if not dataset_dir.exists():
            raise DatasetNotFoundError(f"Không tìm thấy dataset: {dataset_id}")
        shutil.rmtree(dataset_dir)
