from __future__ import annotations

import argparse
import os
from pathlib import Path

import oracledb
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SQL_PATH = ROOT / "scripts" / "adb_nl2sql_mcp_tools.sql"


def load_nl2sql_env() -> None:
    load_dotenv(ROOT / ".env", override=False)
    load_dotenv(ROOT / ".env.nl2sql", override=False)


def connect() -> oracledb.Connection:
    wallet = os.path.expanduser((os.environ.get("ORACLE_NL2SQL_WALLET_PATH") or "").strip("'\""))
    kwargs = {
        "user": os.environ["ORACLE_NL2SQL_USER"],
        "password": os.environ["ORACLE_NL2SQL_PASSWORD"],
        "dsn": os.environ["ORACLE_NL2SQL_DSN"],
    }
    if wallet:
        kwargs.update(
            {
                "config_dir": wallet,
                "wallet_location": wallet,
                "wallet_password": os.environ.get("ORACLE_NL2SQL_WALLET_PASSWORD") or None,
            }
        )
    return oracledb.connect(**kwargs)


def split_oracle_script(script_text: str) -> list[str]:
    statements: list[str] = []
    current: list[str] = []
    for line in script_text.splitlines():
        if line.strip() == "/":
            statement = "\n".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(line)
    tail = "\n".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def execute_script(conn: oracledb.Connection, sql_path: Path) -> None:
    script_text = sql_path.read_text(encoding="utf-8")
    statements = split_oracle_script(script_text)
    cur = conn.cursor()
    for index, statement in enumerate(statements, start=1):
        first_line = statement.splitlines()[0].strip()
        print(f"[{index}/{len(statements)}] {first_line[:90]}")
        cur.execute(statement)
    conn.commit()
    cur.close()


def print_validation(conn: oracledb.Connection) -> None:
    cur = conn.cursor()

    cur.execute(
        """
        SELECT name, type, line, position, text
          FROM user_errors
         WHERE name IN (
           'NL2SQL_ADB_MCP_PKG',
           'LIST_SUBJECT_AREAS',
           'DETERMINE_SUBJECT_AREA',
           'SEARCH_SCHEMA_OBJECTS',
           'GET_TABLE_METADATA',
           'GET_SAMPLE_DATA',
           'EXECUTE_READ_ONLY_SQL'
         )
         ORDER BY name, sequence
        """
    )
    errors = cur.fetchall()
    if errors:
        print("\nCompilation errors:")
        for name, obj_type, line, position, text in errors:
            print(f"- {name} {obj_type} line {line}, pos {position}: {text}")
    else:
        print("\nCompilation check: no user_errors for deployed objects.")

    print("\nRegistered ADB MCP tools:")
    try:
        cur.execute(
            """
            SELECT tool_name
              FROM user_ai_agent_tools
             WHERE LOWER(tool_name) IN (
               'list_subject_areas',
               'determine_subject_area',
               'search_schema_objects',
               'get_table_metadata',
               'get_sample_data',
               'execute_read_only_sql'
             )
             ORDER BY tool_name
            """
        )
        rows = cur.fetchall()
        if rows:
            for (tool_name,) in rows:
                print(f"- {tool_name}")
        else:
            print("- No matching rows found in USER_AI_AGENT_TOOLS.")
    except oracledb.DatabaseError as exc:
        print(f"- Could not query USER_AI_AGENT_TOOLS: {exc}")

    cur.close()


def smoke_test(conn: oracledb.Connection) -> None:
    cur = conn.cursor()
    checks = [
        ("list_subject_areas", "SELECT list_subject_areas() FROM dual"),
        ("determine_subject_area", "SELECT determine_subject_area('show employee attrition by department') FROM dual"),
        ("search_schema_objects", "SELECT search_schema_objects('Human Resources') FROM dual"),
        ("get_sample_data", "SELECT get_sample_data('NL2_HR_EMPLOYEE', 1) FROM dual"),
        ("execute_read_only_sql", "SELECT execute_read_only_sql('SELECT 1 AS VALUE FROM dual') FROM dual"),
    ]
    print("\nSmoke tests:")
    for name, sql in checks:
        try:
            cur.execute(sql)
            value = cur.fetchone()[0]
            if hasattr(value, "read"):
                value = value.read()
            preview = str(value).replace("\n", " ")[:180]
            print(f"- {name}: ok - {preview}")
        except Exception as exc:
            print(f"- {name}: failed - {exc}")
    cur.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy NL2SQL ADB MCP PL/SQL tools and register them.")
    parser.add_argument("--sql", type=Path, default=DEFAULT_SQL_PATH, help="Path to SQL deployment script.")
    parser.add_argument("--no-smoke-test", action="store_true", help="Skip post-deploy function smoke tests.")
    args = parser.parse_args()

    load_nl2sql_env()
    with connect() as conn:
        execute_script(conn, args.sql)
        print_validation(conn)
        if not args.no_smoke_test:
            smoke_test(conn)


if __name__ == "__main__":
    main()
