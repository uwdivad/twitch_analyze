"""The table definitions exist in three places; these tests fail when they differ.

- ``sql/init-clickhouse.sql`` runs once, on a fresh ClickHouse volume.
- ``app/storage/clickhouse_schema.py`` repeats some tables so existing volumes get them at startup.
- ``k8s/local/clickhouse-init-configmap.yaml`` embeds the init script for the local cluster.
"""

import re
import textwrap
from pathlib import Path

import pytest

from app.storage import clickhouse_schema

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT_SQL = REPO_ROOT / "sql" / "init-clickhouse.sql"
K8S_CONFIGMAP = REPO_ROOT / "k8s" / "local" / "clickhouse-init-configmap.yaml"


def _normalize(statement: str) -> str:
    """One statement without comments, the database prefix or layout differences."""
    without_comments = re.sub(r"--[^\n]*", "", statement)
    without_database = without_comments.replace("twitch_analyze.", "")
    return " ".join(without_database.split()).rstrip(";").strip()


def _init_statements() -> dict[str, str]:
    """``CREATE TABLE`` statements of the init script, by table name."""
    statements: dict[str, str] = {}
    # Comments go first: some contain a semicolon.
    script = re.sub(r"--[^\n]*", "", INIT_SQL.read_text(encoding="utf-8"))
    for raw in script.split(";"):
        statement = _normalize(raw)
        match = re.match(r"CREATE TABLE IF NOT EXISTS (\w+)", statement)
        if match:
            statements[match.group(1)] = statement
    return statements


def _column_names(statement: str) -> list[str]:
    """Column names of a normalized ``CREATE TABLE`` statement, in order."""
    body = statement[statement.index("(") + 1 : statement.index(") ENGINE")]
    # Split on the commas between columns, not the ones inside a type such as DateTime64(3, 'UTC').
    columns = re.split(r",\s*(?![^()]*\))", body)
    return [column.split()[0] for column in columns]


@pytest.mark.parametrize(
    ("table", "runtime_ddl"),
    [
        ("stream_transcript_segments", clickhouse_schema.TRANSCRIPT_SEGMENTS_DDL),
        ("stream_ocr_readings", clickhouse_schema.OCR_READINGS_DDL),
        ("vod_analyses", clickhouse_schema.VOD_ANALYSES_DDL),
    ],
)
def test_runtime_ddl_matches_the_init_script(table: str, runtime_ddl: str) -> None:
    assert _normalize(runtime_ddl) == _init_statements()[table]


def test_chat_messages_ttl_matches_the_init_script() -> None:
    assert _init_statements()["chat_messages"].endswith(f"TTL {clickhouse_schema.CHAT_MESSAGES_TTL_EXPRESSION}")


@pytest.mark.parametrize(
    ("table", "columns"),
    [
        ("chat_messages", clickhouse_schema.CHAT_MESSAGE_COLUMNS),
        ("chat_summaries", clickhouse_schema.CHAT_SUMMARY_COLUMNS),
        ("stream_transcript_segments", clickhouse_schema.TRANSCRIPT_SEGMENT_COLUMNS),
        ("stream_ocr_readings", clickhouse_schema.OCR_READING_COLUMNS),
        ("vod_analyses", clickhouse_schema.VOD_ANALYSIS_COLUMNS),
    ],
)
def test_column_tuples_name_the_table_columns_in_order(table: str, columns: tuple[str, ...]) -> None:
    table_columns = _column_names(_init_statements()[table])

    # A table may have extra columns filled by a DEFAULT (chat_messages.inserted_at).
    assert [column for column in table_columns if column in columns] == list(columns)


def test_k8s_configmap_embeds_the_init_script() -> None:
    manifest = K8S_CONFIGMAP.read_text(encoding="utf-8").replace("\r\n", "\n")

    # The script is the block scalar under this key, and the last thing in the file.
    _, _, block = manifest.partition("  init-clickhouse.sql: |\n")
    embedded = textwrap.dedent(block)

    assert embedded.strip() == INIT_SQL.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
