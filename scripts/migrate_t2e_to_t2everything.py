#!/usr/bin/env python3
"""One-time migration from the T2E app schema to T2EVERYTHING.

The source schema is never modified. The destination schema is initialized with
the current app metadata, cleared for the app-owned tables, loaded from source,
and verified by row counts.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
from typing import Any

import oracledb
from dotenv import load_dotenv


APP_TABLES = [
    "mcp_servers",
    "conversations",
    "chat_messages",
    "chat_message_attachments",
    "sql_sandbox_versions",
    "mcp_tool_visibility",
    "mcp_tool_description_override",
    "mcp_tool_approval_config",
    "app_settings",
    "model_configs",
    "worker_agents",
    "worker_agent_tool_mappings",
    "a2a_thread_mappings",
    "dashboards",
    "dashboard_visualizations",
]

DELETE_ORDER = [
    "dashboard_visualizations",
    "dashboards",
    "a2a_thread_mappings",
    "worker_agent_tool_mappings",
    "worker_agents",
    "model_configs",
    "app_settings",
    "mcp_tool_approval_config",
    "mcp_tool_description_override",
    "mcp_tool_visibility",
    "sql_sandbox_versions",
    "chat_message_attachments",
    "chat_messages",
    "conversations",
    "mcp_servers",
]

LOAD_ORDER = [
    "mcp_servers",
    "conversations",
    "chat_messages",
    "chat_message_attachments",
    "sql_sandbox_versions",
    "mcp_tool_visibility",
    "mcp_tool_description_override",
    "mcp_tool_approval_config",
    "app_settings",
    "model_configs",
    "worker_agents",
    "worker_agent_tool_mappings",
    "a2a_thread_mappings",
    "dashboards",
    "dashboard_visualizations",
]

SEQUENCE_ID_TABLES = [
    ("mcp_servers", "T2E_MCP_SERVERS_ID_SEQ", "T2E_MCP_SERVERS_BI"),
    ("conversations", "T2E_CONVERSATIONS_ID_SEQ", "T2E_CONVERSATIONS_BI"),
    ("chat_messages", "T2E_CHAT_MSG_ID_SEQ", "T2E_CHAT_MESSAGES_BI"),
    ("chat_message_attachments", "T2E_MSG_ATTACH_ID_SEQ", "T2E_MSG_ATTACH_BI"),
    ("sql_sandbox_versions", "T2E_SQL_SB_VER_ID_SEQ", "T2E_SQL_SB_VER_BI"),
    ("model_configs", "T2E_MODEL_CONFIGS_ID_SEQ", "T2E_MODEL_CONFIGS_BI"),
]


def qtable(name: str) -> str:
    return '"' + name.upper().replace('"', '""') + '"'


def qcol(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Missing required environment variable: {name}")
    return value.strip().strip("'\"")


def connect(*, user: str, password: str, dsn: str) -> oracledb.Connection:
    wallet = (os.environ.get("ORACLE_WALLET_PATH") or "").strip().strip("'\"")
    wallet_password = os.environ.get("ORACLE_WALLET_PASSWORD") or None
    kwargs: dict[str, Any] = {"user": user, "password": password, "dsn": dsn}
    if wallet:
        kwargs["config_dir"] = wallet
        kwargs["wallet_location"] = wallet
    if wallet_password:
        kwargs["wallet_password"] = wallet_password
    return oracledb.connect(**kwargs)


async def initialize_destination_schema(new_user: str, new_password: str) -> None:
    os.environ["ORACLE_DB_USER"] = new_user
    os.environ["ORACLE_DB_PASSWORD"] = new_password

    from app.database import engine, init_db

    await init_db()
    await engine.dispose()


def table_exists(conn: oracledb.Connection, table_name: str) -> bool:
    cur = conn.cursor()
    cur.execute(
        "select count(*) from user_tables where table_name = :name",
        {"name": table_name.upper()},
    )
    return int(cur.fetchone()[0]) > 0


def columns_for(conn: oracledb.Connection, table_name: str) -> dict[str, str]:
    cur = conn.cursor()
    cur.execute(
        """
        select column_name
        from user_tab_columns
        where table_name = :name
        order by column_id
        """,
        {"name": table_name.upper()},
    )
    return {str(row[0]).lower(): str(row[0]) for row in cur.fetchall()}


def row_count(conn: oracledb.Connection, table_name: str) -> int:
    cur = conn.cursor()
    cur.execute(f"select count(*) from {qtable(table_name)}")
    return int(cur.fetchone()[0])


def ensure_destination_has_quota(conn: oracledb.Connection) -> None:
    cur = conn.cursor()
    cur.execute(
        """
        select tablespace_name, bytes, max_bytes
        from user_ts_quotas
        where tablespace_name = 'DATA'
        """
    )
    row = cur.fetchone()
    if row is None:
        raise RuntimeError(
            "Destination schema has no visible quota on tablespace DATA. "
            "Ask a DBA/admin to run: ALTER USER T2EVERYTHING QUOTA UNLIMITED ON DATA"
        )
    tablespace, used_bytes, max_bytes = row
    used = int(used_bytes or 0)
    maximum = int(max_bytes or 0)
    if maximum != -1 and maximum <= used:
        raise RuntimeError(
            f"Destination schema quota is exhausted on {tablespace}: used={used} max={maximum}. "
            "Ask a DBA/admin to run: ALTER USER T2EVERYTHING QUOTA UNLIMITED ON DATA"
        )


def normalize_value(value: Any) -> Any:
    if hasattr(value, "read") and callable(value.read):
        return value.read()
    return value


def clear_destination(conn: oracledb.Connection) -> None:
    cur = conn.cursor()
    for table in DELETE_ORDER:
        if table_exists(conn, table):
            cur.execute(f"delete from {qtable(table)}")
            print(f"[clear] {table}")
    conn.commit()


def copy_table(src: oracledb.Connection, dst: oracledb.Connection, table_name: str) -> int:
    if not table_exists(src, table_name):
        print(f"[skip] {table_name}: source table missing")
        return 0
    if not table_exists(dst, table_name):
        raise RuntimeError(f"Destination table missing after initialization: {table_name}")

    src_cols = columns_for(src, table_name)
    dst_cols = columns_for(dst, table_name)
    common_keys = [key for key in src_cols if key in dst_cols]
    if not common_keys:
        print(f"[skip] {table_name}: no shared columns")
        return 0

    src_cur = src.cursor()
    dst_cur = dst.cursor()
    select_sql = (
        f"select {', '.join(qcol(src_cols[key]) for key in common_keys)} "
        f"from {qtable(table_name)}"
    )
    placeholders = ", ".join(f":{idx + 1}" for idx in range(len(common_keys)))
    insert_sql = (
        f"insert into {qtable(table_name)} "
        f"({', '.join(qcol(dst_cols[key]) for key in common_keys)}) values ({placeholders})"
    )

    copied = 0
    src_cur.execute(select_sql)
    while True:
        rows = src_cur.fetchmany(200)
        if not rows:
            break
        normalized = [tuple(normalize_value(v) for v in row) for row in rows]
        dst_cur.executemany(insert_sql, normalized)
        copied += len(normalized)
    dst.commit()
    print(f"[copy] {table_name}: {copied}")
    return copied


def reset_identity_columns(conn: oracledb.Connection) -> None:
    cur = conn.cursor()
    cur.execute(
        """
        select table_name, column_name
        from user_tab_identity_cols
        where table_name in ({})
        """.format(", ".join(f"'{table.upper()}'" for table in APP_TABLES))
    )
    for table_name, column_name in cur.fetchall():
        table = str(table_name)
        column = str(column_name)
        try:
            cur.execute(
                f"alter table {qtable(table)} modify {qcol(column)} generated by default as identity (start with limit value)"
            )
            print(f"[identity] {table}.{column}: reset to limit value")
        except Exception as exc:
            print(f"[identity] {table}.{column}: warning: {type(exc).__name__}: {exc}")
    conn.commit()


def ensure_sequence_id_generation(conn: oracledb.Connection) -> None:
    cur = conn.cursor()
    for table_name, sequence_name, trigger_name in SEQUENCE_ID_TABLES:
        cur.execute(
            """
            select identity_column
            from user_tab_columns
            where table_name = :name
              and column_name = 'ID'
            """,
            {"name": table_name.upper()},
        )
        row = cur.fetchone()
        if row is None or str(row[0]).upper() == "YES":
            continue

        cur.execute(f"select coalesce(max(id), 0) from {qtable(table_name)}")
        next_id = int(cur.fetchone()[0] or 0) + 1

        cur.execute(
            "select count(*) from user_sequences where sequence_name = :name",
            {"name": sequence_name.upper()},
        )
        exists = int(cur.fetchone()[0] or 0) > 0
        if not exists:
            cur.execute(
                f"create sequence {sequence_name} start with {next_id} increment by 1 nocache"
            )
        else:
            cur.execute(
                "select last_number from user_sequences where sequence_name = :name",
                {"name": sequence_name.upper()},
            )
            last_number = int(cur.fetchone()[0] or 1)
            if last_number < next_id:
                cur.execute(f"alter sequence {sequence_name} increment by {next_id - last_number}")
                cur.execute(f"select {sequence_name}.nextval from dual")
                cur.fetchone()
                cur.execute(f"alter sequence {sequence_name} increment by 1")

        cur.execute(
            f"""
            create or replace trigger {trigger_name}
            before insert on {qtable(table_name)}
            for each row
            when (new.id is null)
            begin
                select {sequence_name}.nextval into :new.id from dual;
            end;
            """
        )
        print(f"[sequence] {table_name}: ensured {sequence_name}/{trigger_name}")
    conn.commit()


def verify_counts(src: oracledb.Connection, dst: oracledb.Connection) -> None:
    mismatches: list[str] = []
    print("\nVerification:")
    for table in APP_TABLES:
        if not table_exists(src, table):
            continue
        src_count = row_count(src, table)
        dst_count = row_count(dst, table)
        status = "OK" if src_count == dst_count else "MISMATCH"
        print(f"[verify] {table}: source={src_count} destination={dst_count} {status}")
        if src_count != dst_count:
            mismatches.append(table)
    if mismatches:
        raise RuntimeError("Row-count mismatches: " + ", ".join(mismatches))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", help="Run the migration")
    args = parser.parse_args()
    if not args.execute:
        raise SystemExit("Dry-run only. Re-run with --execute to migrate.")

    load_dotenv(Path.cwd() / ".env")

    dsn = require_env("ORACLE_DB_DSN")
    old_user = require_env("ORACLE_DB_USER")
    old_password = require_env("ORACLE_DB_PASSWORD")
    new_user = require_env("ORACLE_DB_USER_NEW")
    new_password = require_env("ORACLE_DB_PASSWORD_NEW")

    if old_user.upper() == new_user.upper():
        raise SystemExit("Old and new schema users are identical; aborting.")

    print(f"Migrating app persistence from {old_user} to {new_user}")
    print("Initializing destination schema...")
    asyncio.run(initialize_destination_schema(new_user, new_password))

    src = connect(user=old_user, password=old_password, dsn=dsn)
    dst = connect(user=new_user, password=new_password, dsn=dsn)
    try:
        ensure_destination_has_quota(dst)

        print("Clearing destination app tables...")
        clear_destination(dst)

        print("Copying app tables...")
        for table in LOAD_ORDER:
            copy_table(src, dst, table)

        reset_identity_columns(dst)
        ensure_sequence_id_generation(dst)
        verify_counts(src, dst)
    finally:
        src.close()
        dst.close()

    print("\nMigration complete. Source schema was not modified.")


if __name__ == "__main__":
    main()
