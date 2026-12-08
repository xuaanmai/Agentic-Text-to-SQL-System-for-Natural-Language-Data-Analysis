"""Shared pytest fixtures for Ask2Insight tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from ask2insight.ingestion.csv_loader import ingest_csv_to_duckdb


@pytest.fixture
def temp_duckdb_path(tmp_path: Path) -> Path:
    """Create a temporary CSV (12 rows) and ingest it into a DuckDB file."""
    csv_content = (
        "order_id,city,category,amount,quantity\n"
        "1,Hồ Chí Minh,Electronics,1500.0,2\n"
        "2,HCM,Clothing,450.5,3\n"
        "3,TP.HCM,Electronics,2200.0,1\n"
        "4,Hà Nội,Home,800.0,4\n"
        "5,Ha Noi,Electronics,1250.0,2\n"
        "6,Đà Nẵng,Clothing,320.0,1\n"
        "7,Hồ Chí Minh,Home,950.0,3\n"
        "8,HCM,Electronics,1800.0,2\n"
        "9,Hà Nội,Clothing,600.0,2\n"
        "10,Ha Noi,Home,410.0,1\n"
        "11,Đà Nẵng,Electronics,2100.0,3\n"
        "12,TP.HCM,Clothing,520.0,2\n"
    )
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text(csv_content, encoding="utf-8")

    db_path = tmp_path / "test.duckdb"
    ingest_csv_to_duckdb(db_path=db_path, csv_path=csv_path, table_name="sales")
    return db_path
