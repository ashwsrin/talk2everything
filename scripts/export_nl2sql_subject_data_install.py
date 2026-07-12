#!/usr/bin/env python3
"""Export registered NL2SQL subject-area objects and data as an install SQL file.

The exporter reads NL2_SUBJECT_AREA_TABLE_MAP, follows required FK/view
dependencies, and writes a clean-install SQL snapshot. Framework objects are
not exported; install_nl2sql_schema.sql must be run first.
"""

from __future__ import annotations

import argparse
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, TextIO

import oracledb
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "scripts" / "install_nl2sql_subject_data.sql"
FRAMEWORK_TABLES = {
    "NL2_SUBJECT_AREA_TABLE_MAP",
    "NL2_SUBJECT_AREA_SIGNAL_LIB",
}


def load_environment() -> None:
    load_dotenv(ROOT / ".env.nl2sql")


def connect() -> oracledb.Connection:
    load_environment()
    wallet = os.path.expanduser(
        (os.environ.get("ORACLE_NL2SQL_WALLET_PATH") or "").strip("'\"")
    )
    kwargs: dict[str, Any] = {
        "user": os.environ["ORACLE_NL2SQL_USER"],
        "password": os.environ["ORACLE_NL2SQL_PASSWORD"],
        "dsn": os.environ["ORACLE_NL2SQL_DSN"],
    }
    if wallet:
        kwargs.update(config_dir=wallet, wallet_location=wallet)
    wallet_password = os.environ.get("ORACLE_NL2SQL_WALLET_PASSWORD") or None
    if wallet_password:
        kwargs["wallet_password"] = wallet_password
    return oracledb.connect(**kwargs)


def qident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def sql_literal(text: str) -> str:
    """Return one VARCHAR2 expression, keeping physical SQL lines short."""
    if not text:
        return "''"

    pieces: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            pieces.append("'" + "".join(buffer).replace("'", "''") + "'")
            buffer.clear()

    for char in text:
        code = ord(char)
        if char == "\n":
            flush()
            pieces.append("CHR(10)")
        elif char == "\r":
            flush()
            pieces.append("CHR(13)")
        elif char == "\t":
            flush()
            pieces.append("CHR(9)")
        elif code < 32:
            flush()
            pieces.append(f"CHR({code})")
        else:
            buffer.append(char)
    flush()
    return " ||\n        ".join(pieces) if pieces else "''"


def utf8_chunks(text: str, max_bytes: int = 1800) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_bytes = 0
    for char in text:
        char_bytes = len(char.encode("utf-8"))
        if current and current_bytes + char_bytes > max_bytes:
            chunks.append("".join(current))
            current = []
            current_bytes = 0
        current.append(char)
        current_bytes += char_bytes
    if current:
        chunks.append("".join(current))
    return chunks


def text_expression(text: str, *, clob: bool) -> str:
    if clob and text == "":
        return "EMPTY_CLOB()"
    chunks = utf8_chunks(text)
    expressions = [sql_literal(chunk) for chunk in chunks]
    if clob:
        expressions = [f"TO_CLOB({expr})" for expr in expressions]
    return " ||\n        ".join(expressions) if expressions else "NULL"


def sql_value(value: Any, data_type: str) -> str:
    if value is None:
        return "NULL"
    if hasattr(value, "read") and callable(value.read):
        value = value.read()
    if isinstance(value, bytes):
        return f"HEXTORAW('{value.hex().upper()}')"
    if isinstance(value, datetime):
        if data_type.startswith("TIMESTAMP"):
            rendered = value.strftime("%Y-%m-%d %H:%M:%S.%f")
            return f"TO_TIMESTAMP('{rendered}', 'YYYY-MM-DD HH24:MI:SS.FF6')"
        rendered = value.strftime("%Y-%m-%d %H:%M:%S")
        return f"TO_DATE('{rendered}', 'YYYY-MM-DD HH24:MI:SS')"
    if isinstance(value, date):
        return f"DATE '{value.isoformat()}'"
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    return text_expression(str(value), clob=data_type in {"CLOB", "NCLOB"})


def configure_metadata(cur: oracledb.Cursor) -> None:
    cur.execute(
        """
        BEGIN
          DBMS_METADATA.SET_TRANSFORM_PARAM(
            DBMS_METADATA.SESSION_TRANSFORM, 'SEGMENT_ATTRIBUTES', FALSE
          );
          DBMS_METADATA.SET_TRANSFORM_PARAM(
            DBMS_METADATA.SESSION_TRANSFORM, 'STORAGE', FALSE
          );
          DBMS_METADATA.SET_TRANSFORM_PARAM(
            DBMS_METADATA.SESSION_TRANSFORM, 'TABLESPACE', FALSE
          );
          DBMS_METADATA.SET_TRANSFORM_PARAM(
            DBMS_METADATA.SESSION_TRANSFORM, 'SQLTERMINATOR', TRUE
          );
          DBMS_METADATA.SET_TRANSFORM_PARAM(
            DBMS_METADATA.SESSION_TRANSFORM, 'PRETTY', TRUE
          );
          DBMS_METADATA.SET_TRANSFORM_PARAM(
            DBMS_METADATA.SESSION_TRANSFORM, 'EMIT_SCHEMA', FALSE
          );
        END;
        """
    )


def get_ddl(cur: oracledb.Cursor, object_type: str, object_name: str) -> str:
    cur.execute(
        "SELECT DBMS_METADATA.GET_DDL(:object_type, :object_name) FROM dual",
        {"object_type": object_type, "object_name": object_name},
    )
    value = cur.fetchone()[0]
    if hasattr(value, "read"):
        value = value.read()
    ddl = str(value).strip()
    return ddl if ddl.endswith(";") else ddl + ";"


def mapped_objects(cur: oracledb.Cursor) -> set[str]:
    cur.execute(
        """
        SELECT DISTINCT table_name
          FROM nl2_subject_area_table_map
         WHERE is_active_flag = 'Y'
        """
    )
    return {str(row[0]) for row in cur.fetchall()}


def object_kind(cur: oracledb.Cursor, name: str) -> str:
    cur.execute(
        """
        SELECT object_type
          FROM user_objects
         WHERE object_name = :name
           AND object_type IN ('TABLE', 'VIEW')
         ORDER BY DECODE(object_type, 'VIEW', 1, 'TABLE', 2)
        """,
        {"name": name},
    )
    row = cur.fetchone()
    if row is None:
        raise RuntimeError(f"Mapped/dependent object is missing: {name}")
    return str(row[0])


def dependency_closure(
    cur: oracledb.Cursor, initial: set[str]
) -> tuple[set[str], dict[str, set[str]]]:
    selected = set(initial)
    dependencies: dict[str, set[str]] = {name: set() for name in initial}
    frontier = set(initial)
    while frontier:
        discovered: set[str] = set()
        for name in sorted(frontier):
            kind = object_kind(cur, name)
            dependencies.setdefault(name, set())
            if kind == "TABLE":
                cur.execute(
                    """
                    SELECT DISTINCT parent.table_name
                      FROM user_constraints child
                      JOIN user_constraints parent
                        ON parent.owner = child.r_owner
                       AND parent.constraint_name = child.r_constraint_name
                     WHERE child.table_name = :name
                       AND child.constraint_type = 'R'
                    """,
                    {"name": name},
                )
            else:
                cur.execute(
                    """
                    SELECT DISTINCT referenced_name
                      FROM user_dependencies
                     WHERE name = :name
                       AND type = 'VIEW'
                       AND referenced_owner = SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA')
                       AND referenced_type IN ('TABLE', 'VIEW')
                    """,
                    {"name": name},
                )
            for (parent,) in cur.fetchall():
                parent_name = str(parent)
                dependencies[name].add(parent_name)
                dependencies.setdefault(parent_name, set())
                if parent_name not in selected:
                    discovered.add(parent_name)
        selected.update(discovered)
        frontier = discovered
    return selected, dependencies


def topological_order(
    names: Iterable[str], dependencies: dict[str, set[str]]
) -> list[str]:
    remaining = set(names)
    ordered: list[str] = []
    while remaining:
        ready = sorted(
            name
            for name in remaining
            if not ((dependencies.get(name, set()) - {name}) & remaining)
        )
        if not ready:
            raise RuntimeError(
                "Unresolved dependency cycle: " + ", ".join(sorted(remaining))
            )
        ordered.extend(ready)
        remaining.difference_update(ready)
    return ordered


def table_columns(
    cur: oracledb.Cursor, table_name: str
) -> list[tuple[str, str]]:
    cur.execute(
        """
        SELECT column_name, data_type
          FROM user_tab_columns
         WHERE table_name = :table_name
         ORDER BY column_id
        """,
        {"table_name": table_name},
    )
    return [(str(name), str(data_type)) for name, data_type in cur.fetchall()]


def primary_key_columns(cur: oracledb.Cursor, table_name: str) -> list[str]:
    cur.execute(
        """
        SELECT cols.column_name
          FROM user_constraints cons
          JOIN user_cons_columns cols
            ON cols.owner = cons.owner
           AND cols.constraint_name = cons.constraint_name
         WHERE cons.table_name = :table_name
           AND cons.constraint_type = 'P'
         ORDER BY cols.position
        """,
        {"table_name": table_name},
    )
    return [str(row[0]) for row in cur.fetchall()]


def row_count(cur: oracledb.Cursor, table_name: str) -> int:
    cur.execute(f"SELECT COUNT(*) FROM {qident(table_name)}")
    return int(cur.fetchone()[0])


def independent_indexes(cur: oracledb.Cursor, tables: list[str]) -> list[str]:
    if not tables:
        return []
    binds = ", ".join(f":t{i}" for i in range(len(tables)))
    params = {f"t{i}": name for i, name in enumerate(tables)}
    cur.execute(
        f"""
        SELECT idx.index_name
          FROM user_indexes idx
         WHERE idx.table_name IN ({binds})
           AND idx.index_type NOT IN ('LOB')
           AND NOT EXISTS (
                 SELECT 1
                   FROM user_constraints cons
                  WHERE cons.index_name = idx.index_name
               )
         ORDER BY idx.index_name
        """,
        params,
    )
    return [str(row[0]) for row in cur.fetchall()]


def write_header(
    out: TextIO,
    *,
    source_schema: str,
    source_database: str,
    mapped: set[str],
    tables: list[str],
    views: list[str],
    counts: dict[str, int],
) -> None:
    total_rows = sum(counts.values())
    out.write(
        f"""-- =============================================================================
-- Talk2Everything NL2SQL registered subject-area data - clean installation
-- =============================================================================
-- Source schema   : {source_schema}
-- Source database : {source_database}
-- Snapshot date   : {datetime.now().astimezone().isoformat(timespec='seconds')}
--
-- Prerequisite:
--   Run install_nl2sql_schema.sql first. It creates the empty framework routing
--   tables and MCP/export stored code used by this data installation.
--
-- Scope:
--   * {len(mapped)} objects registered as active in NL2_SUBJECT_AREA_TABLE_MAP
--   * {len(tables)} selected/mapped or required tables
--   * {len(views)} mapped/required views
--   * {len(set(tables) - mapped)} additional tables required by mapped views/FKs
--   * {total_rows:,} business rows
--   * framework routing map and signal-library rows
--
-- This file is a complete data snapshot. It intentionally excludes every
-- unrelated object owned by the shared NL2SQL source schema. It contains no
-- framework package/function DDL and no export-job history.
--
-- The file is generated by export_nl2sql_subject_data_install.py. Regenerate it
-- after changing registered subjects or source data rather than hand-editing
-- thousands of INSERT statements.
-- =============================================================================

WHENEVER SQLERROR EXIT SQL.SQLCODE ROLLBACK
SET DEFINE OFF
SET ECHO OFF
SET FEEDBACK OFF
SET VERIFY OFF
SET SQLBLANKLINES ON
SET SERVEROUTPUT ON

PROMPT Validating framework prerequisite and clean target state...

DECLARE
    l_framework_tables PLS_INTEGER;
    l_config_rows       PLS_INTEGER;
    l_existing_objects  PLS_INTEGER;
BEGIN
    SELECT COUNT(*)
      INTO l_framework_tables
      FROM user_tables
     WHERE table_name IN (
               'NL2_SUBJECT_AREA_TABLE_MAP',
               'NL2_SUBJECT_AREA_SIGNAL_LIB'
           );

    IF l_framework_tables <> 2 THEN
        raise_application_error(
            -20001,
            'Run install_nl2sql_schema.sql before installing subject data.'
        );
    END IF;

    SELECT
        (SELECT COUNT(*) FROM nl2_subject_area_table_map) +
        (SELECT COUNT(*) FROM nl2_subject_area_signal_lib)
      INTO l_config_rows
      FROM dual;

    IF l_config_rows <> 0 THEN
        raise_application_error(
            -20002,
            'Subject routing tables must be empty for this clean data install.'
        );
    END IF;

    SELECT COUNT(*)
      INTO l_existing_objects
      FROM user_objects
     WHERE object_name IN (
"""
    )
    all_objects = tables + views
    for index, name in enumerate(all_objects):
        suffix = "," if index < len(all_objects) - 1 else ""
        out.write(f"               '{name}'{suffix}\n")
    out.write(
        """           )
       AND object_type IN ('TABLE', 'VIEW');

    IF l_existing_objects <> 0 THEN
        raise_application_error(
            -20003,
            'Registered subject data objects already exist; use an empty target.'
        );
    END IF;
END;
/

"""
    )


def write_comments(cur: oracledb.Cursor, out: TextIO, object_name: str) -> None:
    cur.execute(
        "SELECT comments FROM user_tab_comments WHERE table_name = :name",
        {"name": object_name},
    )
    row = cur.fetchone()
    if row and row[0]:
        comment = str(row[0]).replace("\r", " ").replace("\n", " ")
        out.write(
            f"COMMENT ON TABLE {qident(object_name)} IS {sql_literal(comment)};\n"
        )
    cur.execute(
        """
        SELECT column_name, comments
          FROM user_col_comments
         WHERE table_name = :name
           AND comments IS NOT NULL
         ORDER BY column_name
        """,
        {"name": object_name},
    )
    for column_name, value in cur.fetchall():
        comment = str(value).replace("\r", " ").replace("\n", " ")
        out.write(
            f"COMMENT ON COLUMN {qident(object_name)}.{qident(str(column_name))} "
            f"IS {sql_literal(comment)};\n"
        )
    out.write("\n")


def write_table_rows(
    cur: oracledb.Cursor,
    out: TextIO,
    table_name: str,
    expected_count: int,
) -> None:
    columns = table_columns(cur, table_name)
    pk_columns = primary_key_columns(cur, table_name)
    select_columns = ", ".join(qident(name) for name, _ in columns)
    order_clause = (
        ", ".join(qident(name) for name in pk_columns) if pk_columns else "ROWID"
    )
    cur.execute(
        f"SELECT {select_columns} FROM {qident(table_name)} ORDER BY {order_clause}"
    )

    out.write(f"PROMPT Loading {table_name} ({expected_count:,} rows)...\n")
    if table_name == "NL2_HR_EMPLOYEE":
        out.write(
            "ALTER TABLE nl2_hr_employee "
            "DISABLE CONSTRAINT nl2_hr_emp_mgr_fk;\n"
        )

    written = 0
    while True:
        rows = cur.fetchmany(500)
        if not rows:
            break
        for row in rows:
            values = [
                sql_value(value, columns[index][1])
                for index, value in enumerate(row)
            ]
            out.write(f"INSERT INTO {qident(table_name)} (\n")
            for index, (column_name, _) in enumerate(columns):
                comma = "," if index < len(columns) - 1 else ""
                out.write(f"    {qident(column_name)}{comma}\n")
            out.write(") VALUES (\n")
            for index, expression in enumerate(values):
                comma = "," if index < len(values) - 1 else ""
                indented = expression.replace("\n", "\n    ")
                out.write(f"    {indented}{comma}\n")
            out.write(");\n")
            written += 1
        out.write("\n")

    if table_name == "NL2_HR_EMPLOYEE":
        out.write(
            "ALTER TABLE nl2_hr_employee "
            "ENABLE VALIDATE CONSTRAINT nl2_hr_emp_mgr_fk;\n"
        )
    out.write("COMMIT;\n\n")
    if written != expected_count:
        raise RuntimeError(
            f"Row count changed while exporting {table_name}: "
            f"expected {expected_count}, wrote {written}"
        )


def write_verification(
    out: TextIO,
    tables: list[str],
    views: list[str],
    counts: dict[str, int],
    config_counts: dict[str, int],
) -> None:
    manifest = [(name, counts[name]) for name in tables]
    manifest.extend((name, config_counts[name]) for name in sorted(config_counts))
    out.write(
        """-- =============================================================================
-- Installation verification
-- =============================================================================

SET FEEDBACK ON
PROMPT Comparing installed table counts with the source snapshot...

SELECT expected.table_name,
       expected.expected_rows,
       expected.actual_rows,
       CASE
         WHEN expected.expected_rows = expected.actual_rows THEN 'OK'
         ELSE 'MISMATCH'
       END AS verification_status
  FROM (
"""
    )
    for index, (name, count) in enumerate(manifest):
        prefix = "        " if index == 0 else "        UNION ALL "
        out.write(
            f"{prefix}SELECT '{name}' AS table_name, {count} AS expected_rows, "
            f"(SELECT COUNT(*) FROM {qident(name)}) AS actual_rows FROM dual\n"
        )
    out.write(
        """       ) expected
 ORDER BY expected.table_name;

PROMPT Checking installed view row counts...

"""
    )
    for name in views:
        out.write(f"SELECT '{name}' AS view_name, COUNT(*) AS row_count FROM {qident(name)};\n")
    out.write(
        """

PROMPT Checking installed object validity...

SELECT object_type, object_name, status
  FROM user_objects
 WHERE object_name IN (
"""
    )
    objects = tables + views
    for index, name in enumerate(objects):
        suffix = "," if index < len(objects) - 1 else ""
        out.write(f"           '{name}'{suffix}\n")
    out.write(
        """       )
   AND status <> 'VALID'
 ORDER BY object_type, object_name;

PROMPT NL2SQL registered subject-area data installation completed successfully.
"""
    )


def export(output_path: Path) -> None:
    with connect() as conn:
        cur = conn.cursor()
        configure_metadata(cur)
        mapped = mapped_objects(cur)
        selected, dependencies = dependency_closure(cur, mapped)
        kinds = {name: object_kind(cur, name) for name in selected}
        tables = topological_order(
            [name for name, kind in kinds.items() if kind == "TABLE"], dependencies
        )
        views = topological_order(
            [name for name, kind in kinds.items() if kind == "VIEW"], dependencies
        )
        counts = {name: row_count(cur, name) for name in tables}
        config_counts = {
            name: row_count(cur, name) for name in sorted(FRAMEWORK_TABLES)
        }

        cur.execute(
            """
            SELECT SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA'),
                   SYS_CONTEXT('USERENV', 'DB_NAME')
              FROM dual
            """
        )
        source_schema, source_database = (str(v) for v in cur.fetchone())
        indexes = independent_indexes(cur, tables)

        temp_path = output_path.with_suffix(output_path.suffix + ".tmp")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with temp_path.open("w", encoding="utf-8", newline="\n") as out:
                write_header(
                    out,
                    source_schema=source_schema,
                    source_database=source_database,
                    mapped=mapped,
                    tables=tables,
                    views=views,
                    counts=counts,
                )

                out.write(
                    "-- =============================================================================\n"
                    "-- Subject-area and required dependency tables\n"
                    "-- =============================================================================\n\n"
                )
                for name in tables:
                    out.write(f"PROMPT Creating {name}...\n")
                    out.write(get_ddl(cur, "TABLE", name) + "\n\n")

                out.write(
                    "-- =============================================================================\n"
                    "-- Table and column comments\n"
                    "-- =============================================================================\n\n"
                )
                for name in tables:
                    write_comments(cur, out, name)

                out.write(
                    "-- =============================================================================\n"
                    "-- Business data, loaded parent before child\n"
                    "-- =============================================================================\n\n"
                )
                for name in tables:
                    write_table_rows(cur, out, name, counts[name])

                out.write(
                    "-- =============================================================================\n"
                    "-- Independent indexes (PK/unique backing indexes were created with tables)\n"
                    "-- =============================================================================\n\n"
                )
                for name in indexes:
                    out.write(get_ddl(cur, "INDEX", name) + "\n\n")

                out.write(
                    "-- =============================================================================\n"
                    "-- Mapped/required views, after all base tables and data\n"
                    "-- =============================================================================\n\n"
                )
                for name in views:
                    out.write(f"PROMPT Creating {name}...\n")
                    out.write(get_ddl(cur, "VIEW", name) + "\n\n")
                    write_comments(cur, out, name)

                out.write(
                    "-- =============================================================================\n"
                    "-- Subject routing configuration, loaded after target objects exist\n"
                    "-- =============================================================================\n\n"
                )
                for name in (
                    "NL2_SUBJECT_AREA_TABLE_MAP",
                    "NL2_SUBJECT_AREA_SIGNAL_LIB",
                ):
                    write_table_rows(cur, out, name, config_counts[name])

                write_verification(out, tables, views, counts, config_counts)

            temp_path.replace(output_path)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
        finally:
            cur.close()

    print(f"Created {output_path}")
    print(f"Mapped objects: {len(mapped)}")
    print(f"Dependency closure: {len(tables)} tables, {len(views)} views")
    print(f"Business rows: {sum(counts.values())}")
    print(f"Routing rows: {sum(config_counts.values())}")
    print(f"Independent indexes: {len(indexes)}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export the registered NL2SQL subject data installation SQL."
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    export(args.output.resolve())


if __name__ == "__main__":
    main()
