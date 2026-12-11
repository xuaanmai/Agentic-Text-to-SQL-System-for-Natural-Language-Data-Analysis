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

    def _catalog_path(self, dataset_id: str) -> Path:
        return self._dataset_dir(dataset_id) / "column_catalog.json"

    def _save_metadata(self, metadata: DatasetMetadata) -> None:
        meta_path = self._metadata_path(metadata.dataset_id)
        meta_path.write_text(metadata.model_dump_json(indent=2), encoding="utf-8")

    def load_catalog(self, dataset_id: str) -> dict[str, dict[str, Any]]:
        """Load persisted column statistics & meanings from `column_catalog.json`."""
        path = self._catalog_path(dataset_id)
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_catalog(self, dataset_id: str, catalog: dict[str, dict[str, Any]]) -> None:
        path = self._catalog_path(dataset_id)
        path.write_text(
            json.dumps(catalog, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _compute_column_stats_from_db(
        self,
        con: duckdb.DuckDBPyConnection,
        dataset_id: str,
        table_meta: TableMetadata,
        col_meta: ColumnInfo,
        max_categories: int = 200,
    ) -> dict[str, Any]:
        quoted_table = '"' + table_meta.table_name.replace('"', '""') + '"'
        quoted_col = '"' + col_meta.name.replace('"', '""') + '"'
        dtype_upper = col_meta.dtype.upper()
        is_numeric = any(
            tok in dtype_upper
            for tok in ("INT", "DOUBLE", "FLOAT", "DECIMAL", "NUMERIC", "REAL")
        )

        counts_row = con.execute(
            f"SELECT COUNT(*), COUNT({quoted_col}), COUNT(DISTINCT {quoted_col}) "
            f"FROM {quoted_table}"
        ).fetchone()
        total_rows = int(counts_row[0]) if counts_row else 0
        non_null_count = int(counts_row[1]) if counts_row else 0
        distinct_count = int(counts_row[2]) if counts_row else 0

        sample_rows = con.execute(
            f"SELECT DISTINCT CAST({quoted_col} AS VARCHAR) FROM {quoted_table} "
            f"WHERE {quoted_col} IS NOT NULL LIMIT 5"
        ).fetchall()
        sample_values = [str(r[0]) for r in sample_rows]

        numeric_stats: dict[str, float | None] | None = None
        value_counts: list[dict[str, Any]] = []

        if is_numeric:
            num_row = con.execute(
                f"SELECT AVG(CAST({quoted_col} AS DOUBLE)), "
                f"MIN(CAST({quoted_col} AS DOUBLE)), "
                f"QUANTILE_CONT(CAST({quoted_col} AS DOUBLE), 0.25), "
                f"QUANTILE_CONT(CAST({quoted_col} AS DOUBLE), 0.50), "
                f"QUANTILE_CONT(CAST({quoted_col} AS DOUBLE), 0.75), "
                f"MAX(CAST({quoted_col} AS DOUBLE)) "
                f"FROM {quoted_table} WHERE {quoted_col} IS NOT NULL"
            ).fetchone()
            if num_row is not None:
                numeric_stats = {
                    "mean": round(float(num_row[0]), 4) if num_row[0] is not None else None,
                    "min": round(float(num_row[1]), 4) if num_row[1] is not None else None,
                    "q1": round(float(num_row[2]), 4) if num_row[2] is not None else None,
                    "median": round(float(num_row[3]), 4) if num_row[3] is not None else None,
                    "q3": round(float(num_row[4]), 4) if num_row[4] is not None else None,
                    "max": round(float(num_row[5]), 4) if num_row[5] is not None else None,
                }
        else:
            cat_rows = con.execute(
                f"SELECT CAST({quoted_col} AS VARCHAR) AS val, COUNT(*) AS cnt "
                f"FROM {quoted_table} WHERE {quoted_col} IS NOT NULL "
                f"GROUP BY 1 ORDER BY cnt DESC, val ASC LIMIT ?",
                [max(1, int(max_categories))],
            ).fetchall()
            value_counts = [{"value": str(r[0]), "count": int(r[1])} for r in cat_rows]

        return {
            "dataset_id": dataset_id,
            "table_name": table_meta.table_name,
            "column_name": col_meta.name,
            "dtype": col_meta.dtype,
            "kind": "numeric" if is_numeric else "categorical",
            "total_rows": total_rows,
            "non_null_count": non_null_count,
            "null_count": max(0, total_rows - non_null_count),
            "distinct_count": distinct_count,
            "numeric_stats": numeric_stats,
            "value_counts": value_counts,
            "sample_values": sample_values,
        }

    def _populate_catalog_for_tables(
        self,
        dataset_id: str,
        tables: list[TableMetadata],
    ) -> None:
        db_path = self.get_db_path(dataset_id)
        catalog = self.load_catalog(dataset_id)
        with duckdb.connect(str(db_path), read_only=True) as con:
            for table_meta in tables:
                existing_tbl = catalog.get(table_meta.table_name, {})
                tbl_catalog: dict[str, Any] = {}
                for col_meta in table_meta.columns:
                    stats = self._compute_column_stats_from_db(
                        con=con,
                        dataset_id=dataset_id,
                        table_meta=table_meta,
                        col_meta=col_meta,
                    )
                    prev_col = existing_tbl.get(col_meta.name)
                    if isinstance(prev_col, dict) and prev_col.get("meaning"):
                        stats["meaning"] = prev_col["meaning"]
                    tbl_catalog[col_meta.name] = stats
                catalog[table_meta.table_name] = tbl_catalog
        self._save_catalog(dataset_id, catalog)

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
        self._populate_catalog_for_tables(dataset_id, tables)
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
        self._populate_catalog_for_tables(dataset_id, [new_table])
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

    def get_column_stats(
        self,
        dataset_id: str,
        table_name: str,
        column_name: str,
        max_categories: int = 200,
    ) -> dict[str, Any]:
        """Return persisted column stats (computing and caching on first access if absent)."""
        metadata = self.get_dataset(dataset_id)
        table_meta = next((t for t in metadata.tables if t.table_name == table_name), None)
        if table_meta is None:
            raise DatasetNotFoundError(
                f"Không tìm thấy bảng '{table_name}' trong dataset '{dataset_id}'"
            )

        col_meta = next((c for c in table_meta.columns if c.name == column_name), None)
        if col_meta is None:
            raise DatasetNotFoundError(
                f"Không tìm thấy cột '{column_name}' trong bảng '{table_name}'"
            )

        catalog = self.load_catalog(dataset_id)
        cached = catalog.get(table_name, {}).get(column_name)
        if isinstance(cached, dict) and "non_null_count" in cached:
            result = dict(cached)
            result["all_columns"] = [c.name for c in table_meta.columns]
            return result

        db_path = self.get_db_path(dataset_id)
        with duckdb.connect(str(db_path), read_only=True) as con:
            stats = self._compute_column_stats_from_db(
                con=con,
                dataset_id=dataset_id,
                table_meta=table_meta,
                col_meta=col_meta,
                max_categories=max_categories,
            )

        catalog.setdefault(table_name, {})[column_name] = stats
        self._save_catalog(dataset_id, catalog)

        result = dict(stats)
        result["all_columns"] = [c.name for c in table_meta.columns]
        return result

    def save_column_meaning(
        self,
        dataset_id: str,
        table_name: str,
        column_name: str,
        meaning: str,
    ) -> None:
        """Persist a column's natural-language meaning into `column_catalog.json`."""
        catalog = self.load_catalog(dataset_id)
        tbl = catalog.setdefault(table_name, {})
        entry = tbl.setdefault(column_name, {})
        entry["meaning"] = meaning
        self._save_catalog(dataset_id, catalog)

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

        catalog = self.load_catalog(dataset_id)
        if table_name in catalog:
            catalog.pop(table_name, None)
            self._save_catalog(dataset_id, catalog)
        return metadata

    def delete_dataset(self, dataset_id: str) -> None:
        """Delete an entire dataset directory and all its files."""
        dataset_dir = self._dataset_dir(dataset_id)
        if not dataset_dir.exists():
            raise DatasetNotFoundError(f"Không tìm thấy dataset: {dataset_id}")
        shutil.rmtree(dataset_dir)
