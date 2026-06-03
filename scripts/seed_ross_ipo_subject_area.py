from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

import oracledb


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SUBJECT_AREA_NAME = "Ross IPO Inbound Planning & Optimization"


TABLE_MAPPINGS: list[tuple[str, str]] = [
    ("IPO_DEMO_PURCHASE_ORDERS", "PO fact for inbound volume, DCs, vendors, flags, and cost"),
    ("IPO_DEMO_DCS", "Distribution center dimension for routing and capacity"),
    ("IPO_DEMO_VENDORS", "Vendor dimension for supplier and keep-vendor-whole analysis"),
    ("IPO_DC_HEALTH", "DC capacity health by month with min, target, and max"),
    ("IPO_CONTROL_CENTER_DERI_7E034A", "Control tower for current and projected DC utilization"),
    ("IPO_DEMO_SCENARIOS", "Scenario header with status, month, owner, and notes"),
    ("IPO_DEMO_SCENARIO_ASSIGNMENTS", "Scenario PO assignment recommendations and transport cost"),
    ("IPO_CONSTRAINT_POLICIES", "Optimization hard and soft constraints with target ranges"),
    ("IPO_PUBLISH_READINESS", "Publish readiness gate with savings and hard breaches"),
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "Weather PO rows; use detail SHIP_DATE, not INBOUND_WINDOW"),
    ("IPO_WEATHER_INCIDENT_PO_18FE58", "Weather PO details with product group and SHIP_DATE"),
    ("IPO_WEATHER_INCIDENT_AS_53FD9B", "Weather incident reroute recommendations and reasons"),
    ("IPO_NL2SQL_OBJECTS", "Semantic table catalog with grain, prompts, and join hints"),
    ("IPO_NL2SQL_COLUMNS", "Semantic column catalog with measures and aggregations"),
]


KEYWORD_SIGNALS = [
    "Ross IPO",
    "Ross Stores IPO",
    "inbound planning",
    "inbound optimization",
    "IPO portal",
    "IPO control center",
    "network status",
    "control tower",
    "purchase order",
    "purchase orders",
    "PO selection",
    "open POs",
    "inbound volume",
    "inbound units",
    "distribution center",
    "distribution centers",
    "DC health",
    "DC capacity",
    "current DC",
    "assigned DC",
    "optimized DC",
    "vendor volume",
    "supplier volume",
    "commodity",
    "chain",
    "import PO",
    "POE",
    "domestic PO",
    "locked PO",
    "flow packaway",
    "flow versus packaway",
    "pre-ticket",
    "preticket",
    "current utilization",
    "projected utilization",
    "capacity exception",
    "over capacity",
    "under capacity",
    "healthy DC",
    "scenario planning",
    "Balanced Network",
    "scenario assignment",
    "recommended assignment",
    "manual override",
    "transport cost",
    "estimated savings",
    "optimization value",
    "constraint policies",
    "hard constraints",
    "soft constraints",
    "publish readiness",
    "publish safe",
    "publish blockers",
    "post-publish breaches",
    "weather incident",
    "weather recovery",
    "short horizon PO window",
    "Daily Short Horizon PO window",
    "May 30, 2026 through June 13, 2026",
    "May 30 June 13",
    "ship date window",
    "SHIP_DATE date filter",
    "TO_DATE ship_date MM/DD/YYYY",
    "INBOUND_WINDOW bucket not date",
    "join PO rows to PO details",
    "CVDC",
    "AZDC",
    "ECDC",
    "HTDC",
    "NL2SQL objects",
    "semantic catalog",
    "NL2SQL columns",
    "join hints",
]


BUSINESS_TERM_SIGNALS = [
    "Purchase Order Selection",
    "PO Window",
    "Distribution Center Health",
    "Distribution Center Capacity",
    "PO Flow and Packaway",
    "PO Risk and Locks",
    "Scenario Planning",
    "Scenario Assignment",
    "Constraint Management",
    "Optimization Value",
    "Weather Incident Recovery",
    "Capacity Recovery Narrative",
    "Planner Action List",
    "Publish Readiness",
    "Publish Gate",
    "Narrative Readiness",
    "NL2SQL Metadata",
]


QUESTION_SIGNALS = [
    "How many open purchase orders and units are currently assigned to each distribution center?",
    "Which vendors have the highest inbound unit volume?",
    "Which POs fall in the Daily Short Horizon PO window from May 30, 2026 through June 13, 2026?",
    "Which distribution centers are over capacity, under capacity, or healthy by month?",
    "What scenarios are available and what is their status?",
    "Which scenarios are safe to publish and what savings are expected?",
    "Which NL2SQL objects should I use for purchase order analytics?",
    "Which DCs have projected capacity exceptions in the control tower?",
    "Which DCs have the biggest projected change from current units?",
    "What is the flow versus packaway mix by current DC?",
    "How much PO volume is locked, import, POE, or domestic?",
    "For the Balanced Network scenario, where are POs assigned and what is the transport cost?",
    "Which weather incident POs are flagged for movement and why?",
    "Which hard scenario constraints are active by month?",
    "Which purchase order columns are measures and how should they be aggregated?",
    "Which scenario assignments appear to reduce transport cost versus the current PO estimate?",
    "For the weather incident, what volume moves away from CVDC and where does it land?",
    "Which DCs should planners focus on when projected over-capacity intersects with high inbound PO volume?",
    "Which scenarios have publish blockers, hard breaches, and expected savings?",
    "What are the strongest business metrics to narrate from the IPO portal data?",
    "Show the recommended join hints for the key Ross IPO NL2SQL objects.",
]


TABLE_SIGNAL_HINTS: dict[str, list[str]] = {
    "IPO_DEMO_PURCHASE_ORDERS": ["purchase order units", "vendor inbound volume", "current assigned DC", "optimized assigned DC", "transport cost estimate", "locked import POE domestic"],
    "IPO_DEMO_DCS": ["distribution center code", "DC business name", "DC state region geography"],
    "IPO_DEMO_VENDORS": ["vendor master", "supplier summaries", "keep vendor whole"],
    "IPO_DC_HEALTH": ["capacity health", "over capacity under capacity healthy", "min target max units"],
    "IPO_CONTROL_CENTER_DERI_7E034A": ["control center", "projected utilization", "pre-ticket flow packaway status"],
    "IPO_DEMO_SCENARIOS": ["scenario status", "scenario month", "scenario owner notes"],
    "IPO_DEMO_SCENARIO_ASSIGNMENTS": ["PO assignment recommendation", "assigned DC transport cost", "final score reason code"],
    "IPO_CONSTRAINT_POLICIES": ["hard constraint", "soft constraint", "target range alert enabled"],
    "IPO_PUBLISH_READINESS": ["publish safe", "assignments to update", "expected savings hard breaches"],
    "IPO_WEATHER_INCIDENT_PO_ROWS": [
        "weather incident PO rows",
        "Daily Short Horizon PO window",
        "short horizon PO list May 30 June 13",
        "join to IPO_WEATHER_INCIDENT_PO_18FE58 on ID and RUN_ID",
        "INBOUND_WINDOW is a bucket value not a date",
    ],
    "IPO_WEATHER_INCIDENT_PO_18FE58": [
        "weather incident product group",
        "weather incident SHIP_DATE",
        "filter Daily Short Horizon PO window with TO_DATE(SHIP_DATE, 'MM/DD/YYYY')",
        "ship date between DATE '2026-05-30' and DATE '2026-06-13'",
    ],
    "IPO_WEATHER_INCIDENT_AS_53FD9B": ["weather incident reroute", "CVDC to AZDC", "flagged POs reason"],
    "IPO_NL2SQL_OBJECTS": ["semantic catalog", "table grain synonyms join hints", "NL2SQL prompt"],
    "IPO_NL2SQL_COLUMNS": ["semantic columns", "measure default aggregation", "column examples unit semantic type"],
}


PO_WINDOW_JOIN_HINT = (
    "For Daily Short Horizon PO window questions, join IPO_WEATHER_INCIDENT_PO_ROWS po "
    "to IPO_WEATHER_INCIDENT_PO_18FE58 details on details.id = po.id and details.run_id = po.run_id. "
    "Filter po.run_id to the latest run and filter dates with TO_DATE(details.ship_date, 'MM/DD/YYYY'); "
    "do not use IPO_WEATHER_INCIDENT_PO_ROWS.INBOUND_WINDOW for date BETWEEN predicates because it stores bucket labels."
)


TABLE_COMMENT_PATCHES: dict[str, str] = {
    "IPO_WEATHER_INCIDENT_PO_ROWS": (
        "Weather incident daily short-horizon purchase order rows. Use with "
        "IPO_WEATHER_INCIDENT_PO_18FE58 for date-window questions; INBOUND_WINDOW is a bucket label, not a calendar date."
    ),
    "IPO_WEATHER_INCIDENT_PO_18FE58": (
        "Weather incident purchase order detail table containing PRODUCT_GROUP and SHIP_DATE. "
        "SHIP_DATE is stored as MM/DD/YYYY text and should be converted with TO_DATE for filtering and ordering."
    ),
}


COLUMN_COMMENT_PATCHES: dict[tuple[str, str], str] = {
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "ID"): "Purchase order row identifier used to join to IPO_WEATHER_INCIDENT_PO_18FE58.ID.",
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "RUN_ID"): "Migration run identifier; filter to the latest run for current Ross IPO demo data.",
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "INBOUND_WINDOW"): (
        "Short-horizon bucket label with values such as 1, 2, or 3. This is not a date; do not compare it to date literals."
    ),
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "PO_NUMBER"): "Purchase order number to display for short-horizon PO window answers.",
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "CURRENT_DC"): "Current distribution center code for the purchase order.",
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "UNITS"): "Purchase order units; aggregate with SUM only when the question asks for totals.",
    ("IPO_WEATHER_INCIDENT_PO_18FE58", "ID"): "Purchase order row identifier used to join to IPO_WEATHER_INCIDENT_PO_ROWS.ID.",
    ("IPO_WEATHER_INCIDENT_PO_18FE58", "RUN_ID"): "Migration run identifier; join and filter together with IPO_WEATHER_INCIDENT_PO_ROWS.RUN_ID.",
    ("IPO_WEATHER_INCIDENT_PO_18FE58", "SHIP_DATE"): (
        "Ship date stored as MM/DD/YYYY text. Use TO_DATE(SHIP_DATE, 'MM/DD/YYYY') for date filters such as "
        "DATE '2026-05-30' through DATE '2026-06-13'."
    ),
    ("IPO_WEATHER_INCIDENT_PO_18FE58", "PRODUCT_GROUP"): "Product group detail to display with each short-horizon purchase order.",
}


SEMANTIC_OBJECT_PATCHES: dict[str, dict[str, str]] = {
    "IPO_WEATHER_INCIDENT_PO_ROWS": {
        "BUSINESS_NAME": "Weather Incident Daily Short Horizon PO Rows",
        "SUBJECT_AREA": "Purchase Orders",
        "GRAIN": "One row per weather incident short-horizon purchase order per migration run.",
        "DESCRIPTION": (
            "Purchase order rows for the Ross IPO weather incident daily short-horizon window. "
            "Use this table for PO number, vendor, current DC, SKU release type, and units. "
            "Date-window filters must come from the joined IPO_WEATHER_INCIDENT_PO_18FE58.SHIP_DATE field."
        ),
        "SYNONYMS": json.dumps([
            "Daily Short Horizon PO window",
            "short horizon PO list",
            "weather incident purchase orders",
            "PO window May 30 June 13",
        ]),
        "COMMON_QUESTIONS": json.dumps([
            "Which POs fall in the Daily Short Horizon PO window from May 30, 2026 through June 13, 2026?",
        ]),
        "JOIN_HINTS": json.dumps([PO_WINDOW_JOIN_HINT]),
        "NL2SQL_PROMPT": (
            "For Daily Short Horizon PO window questions, select PO_NUMBER, VENDOR, CURRENT_DC, and UNITS from "
            "IPO_WEATHER_INCIDENT_PO_ROWS and join IPO_WEATHER_INCIDENT_PO_18FE58 for PRODUCT_GROUP and SHIP_DATE. "
            "Use TO_DATE(details.ship_date, 'MM/DD/YYYY') BETWEEN DATE '2026-05-30' AND DATE '2026-06-13'. "
            "Never use INBOUND_WINDOW as the calendar date filter."
        ),
    },
    "IPO_WEATHER_INCIDENT_PO_18FE58": {
        "BUSINESS_NAME": "Weather Incident PO Ship Date Details",
        "SUBJECT_AREA": "Purchase Orders",
        "GRAIN": "One detail row per weather incident purchase order id and migration run.",
        "DESCRIPTION": (
            "Detail companion table for weather incident purchase orders. Contains PRODUCT_GROUP and SHIP_DATE, "
            "the authoritative field for Daily Short Horizon PO date-window filters."
        ),
        "SYNONYMS": json.dumps([
            "weather incident PO details",
            "ship date details",
            "product group details",
            "Daily Short Horizon date filter",
        ]),
        "COMMON_QUESTIONS": json.dumps([
            "Which POs fall in the Daily Short Horizon PO window from May 30, 2026 through June 13, 2026?",
        ]),
        "JOIN_HINTS": json.dumps([PO_WINDOW_JOIN_HINT]),
        "NL2SQL_PROMPT": (
            "Join to IPO_WEATHER_INCIDENT_PO_ROWS on ID and RUN_ID when answering short-horizon PO window questions. "
            "Convert SHIP_DATE using TO_DATE(SHIP_DATE, 'MM/DD/YYYY') before comparing with ANSI DATE literals."
        ),
    },
}


SEMANTIC_COLUMN_PATCHES: dict[tuple[str, str], dict[str, Any]] = {
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "INBOUND_WINDOW"): {
        "BUSINESS_NAME": "Inbound Window Bucket",
        "DESCRIPTION": (
            "Categorical short-horizon bucket label such as 1, 2, or 3. It is not a calendar date and must not be used "
            "with date BETWEEN predicates. For Daily Short Horizon PO window dates, use details.SHIP_DATE from "
            "IPO_WEATHER_INCIDENT_PO_18FE58."
        ),
        "SEMANTIC_TYPE": "category",
        "IS_TIME": 0,
        "SYNONYMS": json.dumps(["Inbound Window Bucket", "bucket", "window bucket"]),
        "EXAMPLES": json.dumps(["1", "2", "3"]),
    },
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "ID"): {
        "DESCRIPTION": "Join key to IPO_WEATHER_INCIDENT_PO_18FE58.ID for weather incident PO detail rows.",
        "SEMANTIC_TYPE": "identifier",
        "IS_IDENTIFIER": 1,
    },
    ("IPO_WEATHER_INCIDENT_PO_ROWS", "RUN_ID"): {
        "DESCRIPTION": "Migration run key. Filter to (SELECT MAX(run_id) FROM IPO_MIGRATION_RUNS) for current data and join on RUN_ID.",
        "SEMANTIC_TYPE": "lineage",
    },
    ("IPO_WEATHER_INCIDENT_PO_18FE58", "ID"): {
        "DESCRIPTION": "Join key to IPO_WEATHER_INCIDENT_PO_ROWS.ID for weather incident PO rows.",
        "SEMANTIC_TYPE": "identifier",
        "IS_IDENTIFIER": 1,
    },
    ("IPO_WEATHER_INCIDENT_PO_18FE58", "RUN_ID"): {
        "DESCRIPTION": "Migration run key. Join to IPO_WEATHER_INCIDENT_PO_ROWS.RUN_ID and filter to the latest run.",
        "SEMANTIC_TYPE": "lineage",
    },
    ("IPO_WEATHER_INCIDENT_PO_18FE58", "SHIP_DATE"): {
        "BUSINESS_NAME": "Ship Date",
        "DESCRIPTION": (
            "Authoritative date field for Daily Short Horizon PO window filtering. Stored as MM/DD/YYYY text; use "
            "TO_DATE(SHIP_DATE, 'MM/DD/YYYY') BETWEEN DATE '2026-05-30' AND DATE '2026-06-13' for the golden window."
        ),
        "SEMANTIC_TYPE": "datetime",
        "IS_TIME": 1,
        "SYNONYMS": json.dumps(["Ship Date", "short horizon date", "Daily Short Horizon PO window date"]),
        "EXAMPLES": json.dumps(["05/30/2026", "05/31/2026", "06/13/2026"]),
    },
}


def load_environment() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    load_dotenv(PROJECT_ROOT / ".env.nl2sql", override=True)


def get_connection() -> oracledb.Connection:
    load_environment()
    wallet_path = os.path.expanduser((os.environ.get("ORACLE_NL2SQL_WALLET_PATH") or "").strip("'\""))
    dsn = (os.environ.get("ORACLE_NL2SQL_DSN") or "").strip()
    user = (os.environ.get("ORACLE_NL2SQL_USER") or "").strip()
    password = (os.environ.get("ORACLE_NL2SQL_PASSWORD") or "").strip()
    wallet_password = (os.environ.get("ORACLE_NL2SQL_WALLET_PASSWORD") or "").strip() or None

    missing = [
        name
        for name, value in {
            "ORACLE_NL2SQL_DSN": dsn,
            "ORACLE_NL2SQL_USER": user,
            "ORACLE_NL2SQL_PASSWORD": password,
            "ORACLE_NL2SQL_WALLET_PATH": wallet_path,
        }.items()
        if not value
    ]
    if missing:
        raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")

    return oracledb.connect(
        user=user,
        password=password,
        dsn=dsn,
        config_dir=wallet_path,
        wallet_location=wallet_path,
        wallet_password=wallet_password,
    )


def _sql_identifier(name: str) -> str:
    normalized = name.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", normalized):
        raise ValueError(f"Unsafe Oracle identifier: {name}")
    return normalized


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def build_signals() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    sequence = 1
    seen: set[tuple[str, str, str]] = set()

    def add(signal_type: str, signal_text: str, weight: str, source_table_name: str | None = None) -> None:
        nonlocal sequence
        normalized = signal_text.strip()
        key = (signal_type, normalized.lower(), source_table_name or "")
        if not normalized or key in seen:
            return
        seen.add(key)
        rows.append(
            {
                "SUBJECT_AREA_NAME": SUBJECT_AREA_NAME,
                "SIGNAL_TYPE": signal_type,
                "SIGNAL_TEXT": normalized,
                "SIGNAL_WEIGHT": weight,
                "SOURCE_TABLE_NAME": source_table_name,
                "DISPLAY_SEQUENCE": sequence,
            }
        )
        sequence += 1

    for signal_text in KEYWORD_SIGNALS:
        add("KEYWORD", signal_text, "4.50")
    for signal_text in BUSINESS_TERM_SIGNALS:
        add("BUSINESS_TERM", signal_text, "5.00")
    for signal_text in QUESTION_SIGNALS:
        add("QUESTION_EXAMPLE", signal_text, "6.00")
    for table_name, hints in TABLE_SIGNAL_HINTS.items():
        for hint in hints:
            add("METRIC", hint, "5.50", table_name)

    return rows


def apply_schema_comment_patches(cur: oracledb.Cursor) -> None:
    for table_name, comment in TABLE_COMMENT_PATCHES.items():
        cur.execute(f"COMMENT ON TABLE {_sql_identifier(table_name)} IS {_sql_literal(comment)}")

    for (table_name, column_name), comment in COLUMN_COMMENT_PATCHES.items():
        cur.execute(
            f"COMMENT ON COLUMN {_sql_identifier(table_name)}.{_sql_identifier(column_name)} IS {_sql_literal(comment)}"
        )


def _fetch_latest_run_id(cur: oracledb.Cursor) -> str | None:
    cur.execute("SELECT MAX(run_id) FROM IPO_MIGRATION_RUNS")
    row = cur.fetchone()
    return str(row[0]) if row and row[0] else None


def apply_semantic_catalog_patches(cur: oracledb.Cursor) -> None:
    run_id = _fetch_latest_run_id(cur)
    if not run_id:
        print("WARNING no IPO_MIGRATION_RUNS rows found; skipped semantic catalog patches")
        return

    for table_name, fields in SEMANTIC_OBJECT_PATCHES.items():
        bind_values: dict[str, Any] = {"run_id": run_id, "table_name": table_name}
        assignments: list[str] = []
        for column_name, value in fields.items():
            bind_name = column_name.lower()
            assignments.append(f"{_sql_identifier(column_name)} = :{bind_name}")
            bind_values[bind_name] = value
        cur.execute(
            f"""
            UPDATE IPO_NL2SQL_OBJECTS
               SET {", ".join(assignments)}
             WHERE run_id = :run_id
               AND table_name = :table_name
            """,
            bind_values,
        )

    for (table_name, column_name), fields in SEMANTIC_COLUMN_PATCHES.items():
        bind_values = {"run_id": run_id, "table_name": table_name, "column_name": column_name}
        assignments = []
        for field_name, value in fields.items():
            bind_name = field_name.lower()
            assignments.append(f"{_sql_identifier(field_name)} = :{bind_name}")
            bind_values[bind_name] = value
        cur.execute(
            f"""
            UPDATE IPO_NL2SQL_COLUMNS
               SET {", ".join(assignments)}
             WHERE run_id = :run_id
               AND table_name = :table_name
               AND column_name = :column_name
            """,
            bind_values,
        )


def seed_subject_area(conn: oracledb.Connection, dry_run: bool) -> None:
    created_at = datetime.utcnow()
    signals = build_signals()

    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM NL2_SUBJECT_AREA_SIGNAL_LIB WHERE SUBJECT_AREA_NAME = :subject_area_name",
            subject_area_name=SUBJECT_AREA_NAME,
        )
        cur.execute(
            "DELETE FROM NL2_SUBJECT_AREA_TABLE_MAP WHERE SUBJECT_AREA_NAME = :subject_area_name",
            subject_area_name=SUBJECT_AREA_NAME,
        )

        table_rows = [
            {
                "SUBJECT_AREA_NAME": SUBJECT_AREA_NAME,
                "TABLE_NAME": table_name,
                "TABLE_ROLE": table_role,
                "DISPLAY_SEQUENCE": sequence,
                "IS_ACTIVE_FLAG": "Y",
                "CREATED_AT": created_at,
            }
            for sequence, (table_name, table_role) in enumerate(TABLE_MAPPINGS, start=1)
        ]
        cur.executemany(
            """
            INSERT INTO NL2_SUBJECT_AREA_TABLE_MAP (
                SUBJECT_AREA_NAME,
                TABLE_NAME,
                TABLE_ROLE,
                DISPLAY_SEQUENCE,
                IS_ACTIVE_FLAG,
                CREATED_AT
            ) VALUES (
                :SUBJECT_AREA_NAME,
                :TABLE_NAME,
                :TABLE_ROLE,
                :DISPLAY_SEQUENCE,
                :IS_ACTIVE_FLAG,
                :CREATED_AT
            )
            """,
            table_rows,
        )

        cur.execute("SELECT NVL(MAX(SIGNAL_ID), 0) FROM NL2_SUBJECT_AREA_SIGNAL_LIB")
        next_signal_id = int(cur.fetchone()[0] or 0) + 1
        signal_rows = [
            {
                "SIGNAL_ID": next_signal_id + index,
                "SUBJECT_AREA_NAME": signal["SUBJECT_AREA_NAME"],
                "SIGNAL_TYPE": signal["SIGNAL_TYPE"],
                "SIGNAL_TEXT": signal["SIGNAL_TEXT"],
                "SIGNAL_WEIGHT": signal["SIGNAL_WEIGHT"],
                "SOURCE_TABLE_NAME": signal["SOURCE_TABLE_NAME"],
                "DISPLAY_SEQUENCE": signal["DISPLAY_SEQUENCE"],
                "IS_ACTIVE_FLAG": "Y",
                "CREATED_AT": created_at,
            }
            for index, signal in enumerate(signals)
        ]
        cur.executemany(
            """
            INSERT INTO NL2_SUBJECT_AREA_SIGNAL_LIB (
                SIGNAL_ID,
                SUBJECT_AREA_NAME,
                SIGNAL_TYPE,
                SIGNAL_TEXT,
                SIGNAL_WEIGHT,
                SOURCE_TABLE_NAME,
                DISPLAY_SEQUENCE,
                IS_ACTIVE_FLAG,
                CREATED_AT
            ) VALUES (
                :SIGNAL_ID,
                :SUBJECT_AREA_NAME,
                :SIGNAL_TYPE,
                :SIGNAL_TEXT,
                :SIGNAL_WEIGHT,
                :SOURCE_TABLE_NAME,
                :DISPLAY_SEQUENCE,
                :IS_ACTIVE_FLAG,
                :CREATED_AT
            )
            """,
            signal_rows,
        )

        apply_semantic_catalog_patches(cur)

        cur.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM NL2_SUBJECT_AREA_TABLE_MAP WHERE SUBJECT_AREA_NAME = :subject_area_name),
                (SELECT COUNT(*) FROM NL2_SUBJECT_AREA_SIGNAL_LIB WHERE SUBJECT_AREA_NAME = :subject_area_name)
            FROM DUAL
            """,
            subject_area_name=SUBJECT_AREA_NAME,
        )
        table_count, signal_count = cur.fetchone()

    if dry_run:
        conn.rollback()
        print("DRY_RUN skipped Oracle COMMENT patches because DDL auto-commits")
        print(f"ROLLED_BACK {SUBJECT_AREA_NAME}: {table_count} table mappings, {signal_count} signals")
    else:
        conn.commit()
        with conn.cursor() as cur:
            apply_schema_comment_patches(cur)
        print(f"COMMITTED {SUBJECT_AREA_NAME}: {table_count} table mappings, {signal_count} signals")


def verify_subject_area(conn: oracledb.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT TABLE_NAME, TABLE_ROLE
            FROM NL2_SUBJECT_AREA_TABLE_MAP
            WHERE SUBJECT_AREA_NAME = :subject_area_name
              AND IS_ACTIVE_FLAG = 'Y'
            ORDER BY DISPLAY_SEQUENCE, TABLE_NAME
            """,
            subject_area_name=SUBJECT_AREA_NAME,
        )
        table_rows = cur.fetchall()

        cur.execute(
            """
            SELECT SIGNAL_TYPE, COUNT(*)
            FROM NL2_SUBJECT_AREA_SIGNAL_LIB
            WHERE SUBJECT_AREA_NAME = :subject_area_name
              AND IS_ACTIVE_FLAG = 'Y'
            GROUP BY SIGNAL_TYPE
            ORDER BY SIGNAL_TYPE
            """,
            subject_area_name=SUBJECT_AREA_NAME,
        )
        signal_rows = cur.fetchall()

    print(f"VERIFY {SUBJECT_AREA_NAME}")
    print(f"TABLE_MAPPINGS {len(table_rows)}")
    for table_name, table_role in table_rows:
        print(f"  {table_name}: {table_role}")
    print("SIGNALS")
    for signal_type, count in signal_rows:
        print(f"  {signal_type}: {count}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Ross IPO NL2SQL subject-area metadata.")
    parser.add_argument("--dry-run", action="store_true", help="Load metadata and rollback instead of committing.")
    parser.add_argument("--verify", action="store_true", help="Verify the active Ross IPO subject-area metadata after seeding.")
    args = parser.parse_args()

    conn = get_connection()
    try:
        seed_subject_area(conn, dry_run=args.dry_run)
        if args.verify:
            verify_subject_area(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
