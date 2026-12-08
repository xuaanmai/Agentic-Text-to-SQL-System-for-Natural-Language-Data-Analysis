"""Custom exception hierarchy for Ask2Insight."""


class Ask2InsightError(Exception):
    """Base exception for all Ask2Insight errors."""


class CSVUploadError(Ask2InsightError):
    """Raised when uploading or ingesting a CSV/tabular file fails."""


class DatasetNotFoundError(Ask2InsightError):
    """Raised when a requested dataset or table cannot be found."""


class SQLValidationError(Ask2InsightError):
    """Raised when a generated SQL query fails validation or safety checks."""


class SQLExecutionError(Ask2InsightError):
    """Raised when executing a SQL query against the database engine fails."""


class SQLTimeoutError(Ask2InsightError):
    """Raised when a SQL query exceeds the configured execution timeout."""


class BudgetExceededError(Ask2InsightError):
    """Raised when an execution budget (LLM calls, tokens, or elapsed time) is exceeded."""


class SandboxSecurityError(Ask2InsightError):
    """Raised when Python execution violates sandbox security constraints."""


class ChartSpecError(Ask2InsightError):
    """Raised when a chart specification is invalid or cannot be rendered."""
