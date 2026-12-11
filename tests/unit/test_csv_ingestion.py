"""Unit tests for CSV ingestion and DatasetRegistry."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from ask2insight.exceptions import CSVUploadError, DatasetNotFoundError
from ask2insight.ingestion.csv_loader import sanitize_identifier
from ask2insight.ingestion.dataset_registry import DatasetRegistry


def test_sanitize_identifier() -> None:
    vn = sanitize_identifier("Báo cáo Marketing 2026.csv")
    vn_no_accent = sanitize_identifier("Bao cao Marketing 2026.csv")
    assert vn.startswith("bao_cao_marketing_2026_")
    assert vn != vn_no_accent

    assert sanitize_identifier("2026_sales.csv").startswith("t_2026_sales_")
    assert sanitize_identifier("select.csv").startswith("t_select_")
    assert sanitize_identifier("---.csv").startswith("table_")

    long_a = sanitize_identifier("x" * 100 + "_a.csv")
    long_b = sanitize_identifier("x" * 100 + "_b.csv")
    assert len(long_a) <= 57
    assert long_a != long_b


def test_create_dataset_with_two_csv_files(tmp_path: Path) -> None:
    registry = DatasetRegistry(tmp_path)
    orders_csv = b"order_id,customer_id,amount\n1,10,100.5\n2,20,200.0\n"
    customers_csv = b"customer_id,name\n10,An\n20,Binh\n30,Chi\n"

    meta = registry.create_dataset(
        name="Ecommerce",
        csv_files=[("orders.csv", orders_csv), ("customers.csv", customers_csv)],
    )

    assert len(meta.tables) == 2
    counts = {t.table_name: t.row_count for t in meta.tables}
    orders_table = next(t.table_name for t in meta.tables if t.original_filename == "orders.csv")
    customers_table = next(
        t.table_name for t in meta.tables if t.original_filename == "customers.csv"
    )
    assert counts[orders_table] == 2
    assert counts[customers_table] == 3

    db_path = registry.get_db_path(meta.dataset_id)
    with duckdb.connect(str(db_path), read_only=True) as con:
        assert con.execute(f'SELECT COUNT(*) FROM "{orders_table}"').fetchone()[0] == 2
        assert con.execute(f'SELECT COUNT(*) FROM "{customers_table}"').fetchone()[0] == 3


def test_get_table_preview(tmp_path: Path) -> None:
    registry = DatasetRegistry(tmp_path)
    csv_bytes = b"id,city,revenue\n1,Hanoi,500\n2,HCM,800\n"
    meta = registry.create_dataset("Cities", [("cities.csv", csv_bytes)])
    table_name = meta.tables[0].table_name

    preview = registry.get_table_preview(meta.dataset_id, table_name, limit=10)
    assert len(preview) == 2
    assert list(preview[0].keys()) == ["id", "city", "revenue"]
    assert preview[0]["city"] == "Hanoi"
    assert preview[1]["revenue"] == 800


def test_get_table_preview_pagination_and_sorting(tmp_path: Path) -> None:
    registry = DatasetRegistry(tmp_path)
    csv_bytes = b"id,name,score\n1,charlie,20\n2,Alpha,100\n3,bravo,5\n"
    meta = registry.create_dataset("SortTest", [("scores.csv", csv_bytes)])
    table_name = meta.tables[0].table_name

    # Numeric descending: row with score=100 comes first and keeps id=2, name="Alpha"
    num_desc = registry.get_table_preview(
        meta.dataset_id, table_name, limit=2, offset=0, sort_by="score", sort_dir="desc"
    )
    assert [r["score"] for r in num_desc] == [100, 20]
    assert [r["name"] for r in num_desc] == ["Alpha", "charlie"]

    # Pagination offset=2 continues from the sorted order
    num_desc_page2 = registry.get_table_preview(
        meta.dataset_id, table_name, limit=2, offset=2, sort_by="score", sort_dir="desc"
    )
    assert len(num_desc_page2) == 1
    assert num_desc_page2[0]["name"] == "bravo"
    assert num_desc_page2[0]["score"] == 5

    # Text ascending (alphabetical, case-insensitive): Alpha, bravo, charlie
    txt_asc = registry.get_table_preview(
        meta.dataset_id, table_name, limit=10, offset=0, sort_by="name", sort_dir="asc"
    )
    assert [r["name"] for r in txt_asc] == ["Alpha", "bravo", "charlie"]
    assert [r["id"] for r in txt_asc] == [2, 3, 1]


def test_get_column_stats_numeric_and_categorical(tmp_path: Path) -> None:
    registry = DatasetRegistry(tmp_path)
    csv_bytes = (
        b"city,amount\n"
        b"Hanoi,10\n"
        b"HCM,20\n"
        b"Hanoi,30\n"
        b"Danang,40\n"
        b"Hanoi,\n"
    )
    meta = registry.create_dataset("StatsTest", [("stats.csv", csv_bytes)])
    table_name = meta.tables[0].table_name

    num_stats = registry.get_column_stats(meta.dataset_id, table_name, "amount")
    assert num_stats["kind"] == "numeric"
    assert num_stats["total_rows"] == 5
    assert num_stats["non_null_count"] == 4
    assert num_stats["null_count"] == 1
    assert num_stats["numeric_stats"] is not None
    assert num_stats["numeric_stats"]["mean"] == 25.0
    assert num_stats["numeric_stats"]["min"] == 10.0
    assert num_stats["numeric_stats"]["q1"] == 17.5
    assert num_stats["numeric_stats"]["median"] == 25.0
    assert num_stats["numeric_stats"]["q3"] == 32.5
    assert num_stats["numeric_stats"]["max"] == 40.0

    cat_stats = registry.get_column_stats(meta.dataset_id, table_name, "city")
    assert cat_stats["kind"] == "categorical"
    assert cat_stats["non_null_count"] == 5
    assert cat_stats["distinct_count"] == 3
    assert cat_stats["value_counts"] == [
        {"value": "Hanoi", "count": 3},
        {"value": "Danang", "count": 1},
        {"value": "HCM", "count": 1},
    ]

    # Verify column_catalog.json was persisted on ingestion and survives new registry instance
    catalog_path = tmp_path / meta.dataset_id / "column_catalog.json"
    assert catalog_path.exists()

    registry.save_column_meaning(meta.dataset_id, table_name, "amount", "Mô tả số tiền giao dịch.")
    reloaded = DatasetRegistry(tmp_path)
    reloaded_stats = reloaded.get_column_stats(meta.dataset_id, table_name, "amount")
    assert reloaded_stats["meaning"] == "Mô tả số tiền giao dịch."
    assert reloaded_stats["numeric_stats"]["median"] == 25.0


def test_empty_or_invalid_csv_raises_error(tmp_path: Path) -> None:
    registry = DatasetRegistry(tmp_path)

    with pytest.raises(CSVUploadError, match="rỗng"):
        registry.create_dataset("Empty", [("empty.csv", b"")])

    malformed_csv = b"\x00\xff\xfe\x80\x81\x82\n\x00\x99\xaa"
    with pytest.raises(CSVUploadError):
        registry.create_dataset("Broken", [("broken.csv", malformed_csv)])


def test_delete_table_and_delete_dataset(tmp_path: Path) -> None:
    registry = DatasetRegistry(tmp_path)
    meta = registry.create_dataset(
        "Cleanup",
        [("a.csv", b"id\n1\n"), ("b.csv", b"id\n2\n")],
    )
    table_a = next(t.table_name for t in meta.tables if t.original_filename == "a.csv")

    updated = registry.delete_table(meta.dataset_id, table_a)
    assert len(updated.tables) == 1
    assert all(t.table_name != table_a for t in updated.tables)

    registry.delete_dataset(meta.dataset_id)
    assert not (tmp_path / meta.dataset_id).exists()
    with pytest.raises(DatasetNotFoundError):
        registry.get_dataset(meta.dataset_id)
