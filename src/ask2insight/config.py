"""Configuration models and loader for Ask2Insight."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field


class LLMConfig(BaseModel):
    """Configuration for the primary reasoning LLM."""

    provider: str = "openai"
    model: str = "gpt-4o-mini"
    base_url: str | None = None
    temperature: float = 0.0
    max_tokens: int = 4096


class ArcticConfig(BaseModel):
    """Configuration for the Arctic Text-to-SQL backend."""

    backend: str = "vllm"
    base_url: str = "http://localhost:8000/v1"
    model: str = "Snowflake/Arctic-Text2SQL-R1-7B"
    api_key: str | None = None
    timeout_seconds: int = 60
    num_candidates: int = 5
    temperature: float = 0.7
    max_profile_chars: int = 6000


class LimitsConfig(BaseModel):
    """Execution budgets and query safety limits."""

    max_tasks: int = 8
    max_sql_attempts_per_task: int = 3
    max_replans: int = 2
    max_outer_loops: int = 2
    max_llm_calls: int = 40
    max_tokens: int = 150000
    max_elapsed_seconds: int = 120
    query_timeout_seconds: int = 30
    max_rows_to_llm: int = 50
    max_result_rows: int = 10000
    sql_only_preview_rows: int = 5
    markdown_preview_rows: int = 5
    sql_dialect: str = "duckdb"


class IngestionConfig(BaseModel):
    """Configuration for CSV/tabular dataset ingestion."""

    max_file_size_mb: int = 200
    datasets_dir: str = "data/datasets"


class GuardrailsConfig(BaseModel):
    """Configuration for PII masking and Python sandbox guardrails."""

    enable_pii_masking: bool = True
    pii_column_patterns: list[str] = Field(
        default_factory=lambda: ["email", "phone", "sdt", "cccd", "cmnd", "address"]
    )
    python_timeout_seconds: int = 15
    python_memory_mb: int = 512


class AppConfig(BaseModel):
    """Root application configuration."""

    data_dir: str = "data"
    llm: LLMConfig = Field(default_factory=LLMConfig)
    arctic: ArcticConfig = Field(default_factory=ArcticConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    ingestion: IngestionConfig = Field(default_factory=IngestionConfig)
    guardrails: GuardrailsConfig = Field(default_factory=GuardrailsConfig)


def load_config(yaml_path: str | Path = "configs/default.yaml") -> AppConfig:
    """Load configuration from YAML and override with environment variables."""
    load_dotenv()

    path = Path(yaml_path)
    with path.open("r", encoding="utf-8") as f:
        raw: dict = yaml.safe_load(f) or {}

    llm_section = raw.setdefault("llm", {})
    arctic_section = raw.setdefault("arctic", {})
    ingestion_section = raw.setdefault("ingestion", {})

    if llm_provider := os.getenv("LLM_PROVIDER"):
        llm_section["provider"] = llm_provider
    if llm_model := os.getenv("LLM_MODEL"):
        llm_section["model"] = llm_model
    if llm_base_url := os.getenv("LLM_BASE_URL"):
        llm_section["base_url"] = llm_base_url
    if arctic_backend := (os.getenv("SQL_GENERATE_MODEL_BACKEND") or os.getenv("ARCTIC_BACKEND")):
        arctic_section["backend"] = arctic_backend
    if arctic_base_url := (
        os.getenv("SQL_GENERATE_MODEL_BASE_URL") or os.getenv("ARCTIC_BASE_URL")
    ):
        arctic_section["base_url"] = arctic_base_url
    if arctic_model := (os.getenv("SQL_GENERATE_MODEL") or os.getenv("ARCTIC_MODEL")):
        arctic_section["model"] = arctic_model
    if arctic_api_key := (
        os.getenv("SQL_GENERATE_MODEL_API_KEY") or os.getenv("ARCTIC_API_KEY")
    ):
        arctic_section["api_key"] = arctic_api_key
    if data_dir := os.getenv("DATA_DIR"):
        raw["data_dir"] = data_dir
        ingestion_section["datasets_dir"] = str(Path(data_dir) / "datasets")

    return AppConfig.model_validate(raw)
