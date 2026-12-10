---
version: 1.0
system_prompt: >-
  Below, you are provided with a database schema, a natural language question, a previously failed SQL query, and its error details. Your task is to diagnose the root cause and generate a corrected, valid DuckDB SQL query.
---
Database Engine: DuckDB

Database Schema:
{ddl}

Column Value Profiles:
{profiles}

Question:
{question}

Previous Failed SQL Query:
```sql
{previous_sql}
```

Execution / Validation Error:
{error_message}

Suggested Fix:
{suggested_fix}

Instructions:
- Diagnose the root cause of the error above and fix it completely. Do NOT repeat the same failing SQL query.
- Generate only ONE read-only `SELECT` or `WITH ... SELECT` query. Never use DDL/DML or system commands (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `CREATE`, `ALTER`, `COPY`, `ATTACH`, `PRAGMA`, `EXPORT`) or external file functions (`read_csv`, `read_parquet`, `glob`).
- Use exact table and column names from the Database Schema. Wrap identifiers containing spaces, special characters, or reserved keywords in double quotes (`"..."`), NEVER SQLite backticks (`` `...` ``).
- If the error reports missing expected columns, add `AS <column_name>` aliases so all expected columns are returned.
- Follow DuckDB SQL syntax:
  - Use `ILIKE` for case-insensitive string matching and align filter literals with Column Value Profiles.
  - Use `TRY_CAST(... AS ...)` for safe type casting.
  - Use `DATE_TRUNC('month', ...)` / `DATE_TRUNC('day', ...)` for time grouping (do NOT use SQLite `STRFTIME`).
  - Use `NULLIF(..., 0)` to prevent division by zero and `COALESCE(..., 0)` for NULL handling.

Output Format:
Please provide your diagnosis and chain-of-thought reasoning within `<think>` tags, and enclose your corrected SQL query within `<answer>` tags as follows:
<answer>
```sql
-- Corrected DuckDB SQL query
```
</answer>
