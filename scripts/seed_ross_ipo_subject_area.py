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
    ("IPO_PLANNER_SCENARIO_RUNS", "Planner-led scenario run history and scenario comparisons"),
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
    "planner-led scenario runs",
    "planner led scenario runs",
    "user-initiated scenarios",
    "user initiated scenario runs",
    "execution history",
    "scenario run history",
    "compare scenarios",
    "snapshot name",
    "POs selected by scenario",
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
    "Can you show me a summary of the scenarios I have created and highlight the changes across the scenarios?",
    "Which planner-led scenario runs have I created?",
    "Compare the planner-led scenario runs by PO count, changes, cost, and status.",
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
    "IPO_PLANNER_SCENARIO_RUNS": [
        "planner-led scenario runs",
        "user-initiated scenario execution history",
        "scenario name snapshot name month BU creator creation date POS status",
        "compare scenarios by PO count changes cost status",
    ],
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
    "IPO_PLANNER_SCENARIO_RUNS": (
        "Business-facing planner scenario run history for NL2SQL. Use for user-created scenarios, planner-led runs, "
        "execution history, compare scenarios, snapshot names, PO counts, changes, costs, and status."
    ),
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
    ("IPO_PLANNER_SCENARIO_RUNS", "RUN_ID"): "Migration run identifier; filter to the latest run for current Ross IPO planner scenario history.",
    ("IPO_PLANNER_SCENARIO_RUNS", "SCENARIO_RUN_ID"): "Unique identifier for the planner scenario run or scenario definition row.",
    ("IPO_PLANNER_SCENARIO_RUNS", "SCENARIO_ID"): "Scenario definition identifier when the run maps to IPO_DEMO_SCENARIOS; null for scheduled or simulation-only runs.",
    ("IPO_PLANNER_SCENARIO_RUNS", "SCENARIO_NAME"): "Business-facing scenario name shown in the planner execution history UI.",
    ("IPO_PLANNER_SCENARIO_RUNS", "SNAPSHOT_NAME"): "Snapshot label shown in the planner-led scenario run table.",
    ("IPO_PLANNER_SCENARIO_RUNS", "MONTH_LABEL"): "Planning month label for the scenario run, such as Jun 2026.",
    ("IPO_PLANNER_SCENARIO_RUNS", "BU_NAME"): "Business unit or chain represented by the scenario run; All means the run spans multiple or all BUs.",
    ("IPO_PLANNER_SCENARIO_RUNS", "CREATED_BY"): "Planner, user, scheduler, or service account that created or executed the scenario run.",
    ("IPO_PLANNER_SCENARIO_RUNS", "CREATION_DATE"): "Creation or execution timestamp for the planner scenario run, stored as display text from the source data.",
    ("IPO_PLANNER_SCENARIO_RUNS", "PO_COUNT"): "Number of purchase orders in the run. This maps to the POS column in the scenario run UI.",
    ("IPO_PLANNER_SCENARIO_RUNS", "STATUS"): "Scenario run status such as completed, running, failed, approved, published, adjusted, or draft.",
    ("IPO_PLANNER_SCENARIO_RUNS", "RUN_TYPE"): "Run classification: Planner Created, User-Initiated, or System Scheduled.",
    ("IPO_PLANNER_SCENARIO_RUNS", "SOURCE_TABLE"): "Underlying normalized source used for this row.",
    ("IPO_PLANNER_SCENARIO_RUNS", "SCHEDULE_NAME"): "Recurring schedule name when the row came from scheduled execution history.",
    ("IPO_PLANNER_SCENARIO_RUNS", "SCHEDULE_ID"): "Recurring schedule identifier when available.",
    ("IPO_PLANNER_SCENARIO_RUNS", "NET_COST"): "Scenario net cost from simulation output when available.",
    ("IPO_PLANNER_SCENARIO_RUNS", "CHANGE_COUNT"): "Number of PO assignment changes or impacted POs reported by the scenario run when available.",
    ("IPO_PLANNER_SCENARIO_RUNS", "TOTAL_TRANSPORT_COST"): "Total transport cost aggregated from scenario assignments when available.",
    ("IPO_PLANNER_SCENARIO_RUNS", "TOTAL_PRODUCTION_COST"): "Total production cost aggregated from scenario assignments when available.",
    ("IPO_PLANNER_SCENARIO_RUNS", "TOP_BREACH"): "Top constraint or validation breach reported by simulation output when available.",
    ("IPO_PLANNER_SCENARIO_RUNS", "TOP_COST_DRIVER"): "Largest cost driver reported by simulation output when available.",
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


PLANNER_SCENARIO_RUN_VIEW_SQL = """
CREATE OR REPLACE VIEW IPO_PLANNER_SCENARIO_RUNS AS
WITH assignment_metrics AS (
    SELECT
        sa.run_id,
        sa.scenario_id,
        COUNT(DISTINCT sa.po_id) AS po_count,
        ROUND(SUM(sa.transport_cost), 2) AS total_transport_cost,
        ROUND(SUM(sa.production_cost_estimate), 2) AS total_production_cost,
        COUNT(DISTINCT po.chain) AS bu_count,
        MIN(po.chain) AS min_bu,
        MAX(po.chain) AS max_bu
    FROM ipo_demo_scenario_assignments sa
    LEFT JOIN ipo_demo_purchase_orders po
      ON po.run_id = sa.run_id
     AND po.id = sa.po_id
    GROUP BY sa.run_id, sa.scenario_id
),
latest_audit_user AS (
    SELECT scenario, src_user
    FROM (
        SELECT
            scenario,
            src_user,
            ROW_NUMBER() OVER (PARTITION BY scenario ORDER BY at DESC NULLS LAST, row_num DESC) AS rn
        FROM ipo_audit_timeline
        WHERE scenario IS NOT NULL
          AND src_user IS NOT NULL
    )
    WHERE rn = 1
)
SELECT
    e.run_id,
    CAST(e.id AS VARCHAR2(128)) AS scenario_run_id,
    CAST(NULL AS VARCHAR2(128)) AS scenario_id,
    CAST(e.scenario_name AS VARCHAR2(256)) AS scenario_name,
    CAST(e.snapshot_name AS VARCHAR2(256)) AS snapshot_name,
    CAST(e.month_label AS VARCHAR2(64)) AS month_label,
    CAST('All' AS VARCHAR2(64)) AS bu_name,
    CAST(e.executed_by AS VARCHAR2(256)) AS created_by,
    CAST(e.executed_at AS VARCHAR2(64)) AS creation_date,
    e.po_count,
    CAST(e.status AS VARCHAR2(64)) AS status,
    CAST(CASE WHEN LOWER(e.executed_by) = 'system.scheduler' THEN 'System Scheduled' ELSE 'User-Initiated' END AS VARCHAR2(64)) AS run_type,
    CAST('IPO_SCHEDULED_RUN_EXECUTIONS' AS VARCHAR2(64)) AS source_table,
    CAST(e.schedule_name AS VARCHAR2(256)) AS schedule_name,
    CAST(e.schedule_id AS VARCHAR2(128)) AS schedule_id,
    CAST(NULL AS NUMBER) AS net_cost,
    CAST(NULL AS NUMBER) AS change_count,
    CAST(NULL AS NUMBER) AS total_transport_cost,
    CAST(NULL AS NUMBER) AS total_production_cost,
    CAST(NULL AS VARCHAR2(512)) AS top_breach,
    CAST(NULL AS VARCHAR2(512)) AS top_cost_driver
FROM ipo_scheduled_run_executions e
UNION ALL
SELECT
    s.run_id,
    CAST(s.id AS VARCHAR2(128)) AS scenario_run_id,
    CAST(s.id AS VARCHAR2(128)) AS scenario_id,
    CAST(s.name AS VARCHAR2(256)) AS scenario_name,
    CAST('Scenario Definition' AS VARCHAR2(256)) AS snapshot_name,
    CAST(
        CASE
            WHEN REGEXP_LIKE(s.month, '^\\d{4}-\\d{2}$')
                THEN TO_CHAR(TO_DATE(s.month, 'YYYY-MM'), 'Mon YYYY', 'NLS_DATE_LANGUAGE=English')
            ELSE s.month
        END AS VARCHAR2(64)
    ) AS month_label,
    CAST(
        CASE
            WHEN am.po_count IS NULL THEN 'Unknown'
            WHEN am.bu_count = 1 THEN am.min_bu
            ELSE 'All'
        END AS VARCHAR2(64)
    ) AS bu_name,
    CAST(s.created_by AS VARCHAR2(256)) AS created_by,
    CAST(s.created_at AS VARCHAR2(64)) AS creation_date,
    NVL(am.po_count, 0) AS po_count,
    CAST(s.status AS VARCHAR2(64)) AS status,
    CAST('Planner Created' AS VARCHAR2(64)) AS run_type,
    CAST('IPO_DEMO_SCENARIOS' AS VARCHAR2(64)) AS source_table,
    CAST(NULL AS VARCHAR2(256)) AS schedule_name,
    CAST(NULL AS VARCHAR2(128)) AS schedule_id,
    CAST(NULL AS NUMBER) AS net_cost,
    CAST(NULL AS NUMBER) AS change_count,
    am.total_transport_cost,
    am.total_production_cost,
    CAST(NULL AS VARCHAR2(512)) AS top_breach,
    CAST(NULL AS VARCHAR2(512)) AS top_cost_driver
FROM ipo_demo_scenarios s
LEFT JOIN assignment_metrics am
  ON am.run_id = s.run_id
 AND am.scenario_id = s.id
UNION ALL
SELECT
    sr.run_id,
    CAST(sr.id AS VARCHAR2(128)) AS scenario_run_id,
    CAST(NULL AS VARCHAR2(128)) AS scenario_id,
    CAST(sr.scenario AS VARCHAR2(256)) AS scenario_name,
    CAST(sr.time AS VARCHAR2(256)) AS snapshot_name,
    CAST(
        CASE
            WHEN REGEXP_LIKE(sr.time, '^\\d{4}-\\d{2}-\\d{2}')
                THEN TO_CHAR(TO_DATE(SUBSTR(sr.time, 1, 10), 'YYYY-MM-DD'), 'Mon YYYY', 'NLS_DATE_LANGUAGE=English')
            ELSE NULL
        END AS VARCHAR2(64)
    ) AS month_label,
    CAST('All' AS VARCHAR2(64)) AS bu_name,
    CAST(NVL(au.src_user, 'planner.ops') AS VARCHAR2(256)) AS created_by,
    CAST(sr.time AS VARCHAR2(64)) AS creation_date,
    sr.changes AS po_count,
    CAST(sr.status AS VARCHAR2(64)) AS status,
    CAST('User-Initiated' AS VARCHAR2(64)) AS run_type,
    CAST('IPO_SIMULATION_RUNS' AS VARCHAR2(64)) AS source_table,
    CAST(NULL AS VARCHAR2(256)) AS schedule_name,
    CAST(NULL AS VARCHAR2(128)) AS schedule_id,
    sr.net_cost,
    sr.changes AS change_count,
    CAST(NULL AS NUMBER) AS total_transport_cost,
    CAST(NULL AS NUMBER) AS total_production_cost,
    CAST(sr.top_breach AS VARCHAR2(512)) AS top_breach,
    CAST(sr.top_cost_driver AS VARCHAR2(512)) AS top_cost_driver
FROM ipo_simulation_runs sr
LEFT JOIN latest_audit_user au
  ON au.scenario = sr.scenario
"""


PLANNER_SCENARIO_RUN_OBJECT = {
    "TABLE_NAME": "IPO_PLANNER_SCENARIO_RUNS",
    "DATASET_NAME": "planner_scenario_runs",
    "BUSINESS_NAME": "Planner-Led Scenario Runs",
    "SUBJECT_AREA": "Scenario Planning",
    "GRAIN": "One row per planner-created scenario, user-initiated simulation run, or scheduled optimization execution.",
    "DESCRIPTION": (
        "Business-facing scenario run history used by the Ross IPO execution-history experience. "
        "Use this view for planner-led scenarios, scenarios I created, user-initiated runs, scheduled executions, "
        "snapshot names, planning month, BU, creator, PO count, status, changes, costs, and scenario comparisons."
    ),
    "PRIMARY_KEY_FIELD": "SCENARIO_RUN_ID",
    "SOURCE_KIND": "view",
    "SOURCE_PATH": None,
    "SYNONYMS": json.dumps([
        "Planner-Led Scenario Runs",
        "planner scenarios",
        "scenarios I created",
        "user-initiated scenario runs",
        "execution history",
        "compare scenarios",
        "scenario summary",
    ]),
    "COMMON_QUESTIONS": json.dumps([
        "Can you show me a summary of the scenarios I have created and highlight the changes across the scenarios?",
        "Which planner-led scenario runs have I created?",
        "Compare the planner-led scenario runs by PO count, changes, cost, and status.",
        "Show execution history by scenario name, snapshot, month, BU, creator, POS, and status.",
    ]),
    "JOIN_HINTS": json.dumps([
        {
            "relationship": (
                "Use IPO_PLANNER_SCENARIO_RUNS directly for scenario run summaries. Join to IPO_DEMO_SCENARIO_ASSIGNMENTS "
                "only when the user asks for PO-level assignment details within a scenario."
            )
        }
    ]),
    "ANNOTATIONS": json.dumps({
        "preferred_for": [
            "planner-led scenario run summary",
            "scenarios I created",
            "execution history",
            "compare scenarios",
            "snapshot name",
            "POS / PO count by scenario",
        ],
        "avoid_tables_for_this_intent": [
            "IPO_DEMO_SCENARIOS alone",
            "IPO_DEMO_SCENARIO_ASSIGNMENTS alone",
        ],
    }),
    "NL2SQL_PROMPT": (
        "For questions about scenarios I created, planner-led scenarios, user-initiated runs, execution history, "
        "compare scenarios, snapshot names, POS counts, changes, costs, or scenario run status, use "
        "IPO_PLANNER_SCENARIO_RUNS as the primary table. Do not use IPO_DEMO_SCENARIOS unless the user asks for "
        "scenario definitions/configuration, and do not use IPO_DEMO_SCENARIO_ASSIGNMENTS unless PO-level assignment "
        "details are requested. Filter RUN_ID to (SELECT MAX(run_id) FROM IPO_MIGRATION_RUNS) for current data."
    ),
}


PLANNER_SCENARIO_RUN_COLUMNS: list[dict[str, Any]] = [
    {"COLUMN_NAME": "RUN_ID", "BUSINESS_NAME": "Run ID", "DESCRIPTION": "Migration run identifier; filter to the latest run for current data.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "lineage", "IS_IDENTIFIER": 1},
    {"COLUMN_NAME": "SCENARIO_RUN_ID", "BUSINESS_NAME": "Scenario Run ID", "DESCRIPTION": "Unique identifier for the scenario run row.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "identifier", "IS_IDENTIFIER": 1},
    {"COLUMN_NAME": "SCENARIO_ID", "BUSINESS_NAME": "Scenario ID", "DESCRIPTION": "Scenario definition identifier when available.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "identifier", "IS_IDENTIFIER": 1},
    {"COLUMN_NAME": "SCENARIO_NAME", "BUSINESS_NAME": "Scenario Name", "DESCRIPTION": "Business-facing scenario name shown in planner execution history.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "category", "IS_DIMENSION": 1, "SYNONYMS": ["scenario", "scenario created", "planner scenario"]},
    {"COLUMN_NAME": "SNAPSHOT_NAME", "BUSINESS_NAME": "Snapshot Name", "DESCRIPTION": "Snapshot label shown in the scenario run table.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "category", "IS_DIMENSION": 1, "SYNONYMS": ["snapshot", "data snapshot"]},
    {"COLUMN_NAME": "MONTH_LABEL", "BUSINESS_NAME": "Month", "DESCRIPTION": "Planning month label for the scenario run.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "period", "IS_TIME": 1, "IS_DIMENSION": 1, "SYNONYMS": ["month", "planning month"]},
    {"COLUMN_NAME": "BU_NAME", "BUSINESS_NAME": "BU Name", "DESCRIPTION": "Business unit or chain represented by the scenario run; All means multiple or all BUs.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "category", "IS_DIMENSION": 1, "SYNONYMS": ["BU", "business unit", "chain"]},
    {"COLUMN_NAME": "CREATED_BY", "BUSINESS_NAME": "Created By", "DESCRIPTION": "Planner, user, scheduler, or service account that created or executed the run.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "person", "IS_DIMENSION": 1, "SYNONYMS": ["creator", "created by", "executed by"]},
    {"COLUMN_NAME": "CREATION_DATE", "BUSINESS_NAME": "Creation Date", "DESCRIPTION": "Creation or execution timestamp for the scenario run.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "datetime", "IS_TIME": 1, "SYNONYMS": ["created date", "execution date", "run time"]},
    {"COLUMN_NAME": "PO_COUNT", "BUSINESS_NAME": "POs", "DESCRIPTION": "Number of purchase orders in the scenario run. This corresponds to the POS column in the UI.", "ORACLE_DATA_TYPE": "NUMBER", "SEMANTIC_TYPE": "measure", "IS_MEASURE": 1, "DEFAULT_AGGREGATION": "SUM", "UNIT": "purchase orders", "SYNONYMS": ["POS", "POs", "purchase orders", "orders selected"]},
    {"COLUMN_NAME": "STATUS", "BUSINESS_NAME": "Status", "DESCRIPTION": "Scenario run status.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "status", "IS_DIMENSION": 1, "SYNONYMS": ["run status", "scenario status"]},
    {"COLUMN_NAME": "RUN_TYPE", "BUSINESS_NAME": "Run Type", "DESCRIPTION": "Run classification such as Planner Created, User-Initiated, or System Scheduled.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "category", "IS_DIMENSION": 1, "SYNONYMS": ["planner-led", "user-initiated", "system scheduled"]},
    {"COLUMN_NAME": "SOURCE_TABLE", "BUSINESS_NAME": "Source Table", "DESCRIPTION": "Underlying source table used for the view row.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "lineage", "IS_DIMENSION": 1},
    {"COLUMN_NAME": "SCHEDULE_NAME", "BUSINESS_NAME": "Schedule Name", "DESCRIPTION": "Recurring schedule name for scheduled execution rows.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "category", "IS_DIMENSION": 1},
    {"COLUMN_NAME": "SCHEDULE_ID", "BUSINESS_NAME": "Schedule ID", "DESCRIPTION": "Recurring schedule identifier when available.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "identifier", "IS_IDENTIFIER": 1},
    {"COLUMN_NAME": "NET_COST", "BUSINESS_NAME": "Net Cost", "DESCRIPTION": "Scenario net cost from simulation output when available.", "ORACLE_DATA_TYPE": "NUMBER", "SEMANTIC_TYPE": "measure", "IS_MEASURE": 1, "DEFAULT_AGGREGATION": "SUM", "UNIT": "USD", "SYNONYMS": ["cost", "net cost"]},
    {"COLUMN_NAME": "CHANGE_COUNT", "BUSINESS_NAME": "Changes", "DESCRIPTION": "Number of PO assignment changes or impacted POs reported by the scenario run.", "ORACLE_DATA_TYPE": "NUMBER", "SEMANTIC_TYPE": "measure", "IS_MEASURE": 1, "DEFAULT_AGGREGATION": "SUM", "UNIT": "changes", "SYNONYMS": ["changes", "PO changes", "impacted POs"]},
    {"COLUMN_NAME": "TOTAL_TRANSPORT_COST", "BUSINESS_NAME": "Total Transport Cost", "DESCRIPTION": "Total transport cost aggregated from scenario assignments when available.", "ORACLE_DATA_TYPE": "NUMBER", "SEMANTIC_TYPE": "measure", "IS_MEASURE": 1, "DEFAULT_AGGREGATION": "SUM", "UNIT": "USD"},
    {"COLUMN_NAME": "TOTAL_PRODUCTION_COST", "BUSINESS_NAME": "Total Production Cost", "DESCRIPTION": "Total production cost aggregated from scenario assignments when available.", "ORACLE_DATA_TYPE": "NUMBER", "SEMANTIC_TYPE": "measure", "IS_MEASURE": 1, "DEFAULT_AGGREGATION": "SUM", "UNIT": "USD"},
    {"COLUMN_NAME": "TOP_BREACH", "BUSINESS_NAME": "Top Breach", "DESCRIPTION": "Top constraint or validation breach reported by simulation output.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "category", "IS_DIMENSION": 1},
    {"COLUMN_NAME": "TOP_COST_DRIVER", "BUSINESS_NAME": "Top Cost Driver", "DESCRIPTION": "Largest cost driver reported by simulation output.", "ORACLE_DATA_TYPE": "VARCHAR2", "SEMANTIC_TYPE": "category", "IS_DIMENSION": 1},
]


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


def ensure_planner_scenario_runs_view(cur: oracledb.Cursor) -> None:
    cur.execute(PLANNER_SCENARIO_RUN_VIEW_SQL)


def _fetch_latest_run_id(cur: oracledb.Cursor) -> str | None:
    cur.execute("SELECT MAX(run_id) FROM IPO_MIGRATION_RUNS")
    row = cur.fetchone()
    return str(row[0]) if row and row[0] else None


def ensure_planner_scenario_runs_metadata(cur: oracledb.Cursor, run_id: str) -> None:
    cur.execute(
        """
        SELECT COUNT(*)
        FROM IPO_PLANNER_SCENARIO_RUNS
        WHERE run_id = :run_id
        """,
        run_id=run_id,
    )
    row_count = int(cur.fetchone()[0] or 0)

    object_values = dict(PLANNER_SCENARIO_RUN_OBJECT)
    object_values["RUN_ID"] = run_id
    object_values["ROW_COUNT"] = row_count

    cur.execute(
        """
        MERGE INTO IPO_NL2SQL_OBJECTS target
        USING (
            SELECT
                :RUN_ID AS run_id,
                :TABLE_NAME AS table_name,
                :DATASET_NAME AS dataset_name,
                :BUSINESS_NAME AS business_name,
                :SUBJECT_AREA AS subject_area,
                :GRAIN AS grain,
                :DESCRIPTION AS description,
                :PRIMARY_KEY_FIELD AS primary_key_field,
                :ROW_COUNT AS row_count,
                :SOURCE_KIND AS source_kind,
                :SOURCE_PATH AS source_path,
                :SYNONYMS AS synonyms,
                :COMMON_QUESTIONS AS common_questions,
                :JOIN_HINTS AS join_hints,
                :ANNOTATIONS AS annotations,
                :NL2SQL_PROMPT AS nl2sql_prompt
            FROM dual
        ) src
        ON (target.run_id = src.run_id AND target.table_name = src.table_name)
        WHEN MATCHED THEN UPDATE SET
            target.dataset_name = src.dataset_name,
            target.business_name = src.business_name,
            target.subject_area = src.subject_area,
            target.grain = src.grain,
            target.description = src.description,
            target.primary_key_field = src.primary_key_field,
            target.row_count = src.row_count,
            target.source_kind = src.source_kind,
            target.source_path = src.source_path,
            target.synonyms = src.synonyms,
            target.common_questions = src.common_questions,
            target.join_hints = src.join_hints,
            target.annotations = src.annotations,
            target.nl2sql_prompt = src.nl2sql_prompt
        WHEN NOT MATCHED THEN INSERT (
            run_id,
            table_name,
            dataset_name,
            business_name,
            subject_area,
            grain,
            description,
            primary_key_field,
            row_count,
            source_kind,
            source_path,
            synonyms,
            common_questions,
            join_hints,
            annotations,
            nl2sql_prompt
        ) VALUES (
            src.run_id,
            src.table_name,
            src.dataset_name,
            src.business_name,
            src.subject_area,
            src.grain,
            src.description,
            src.primary_key_field,
            src.row_count,
            src.source_kind,
            src.source_path,
            src.synonyms,
            src.common_questions,
            src.join_hints,
            src.annotations,
            src.nl2sql_prompt
        )
        """,
        object_values,
    )

    cur.execute(
        """
        DELETE FROM IPO_NL2SQL_COLUMNS
        WHERE run_id = :run_id
          AND table_name = :table_name
        """,
        run_id=run_id,
        table_name=PLANNER_SCENARIO_RUN_OBJECT["TABLE_NAME"],
    )
    column_rows = []
    for column in PLANNER_SCENARIO_RUN_COLUMNS:
        synonyms = column.get("SYNONYMS")
        examples = column.get("EXAMPLES")
        column_rows.append(
            {
                "RUN_ID": run_id,
                "TABLE_NAME": PLANNER_SCENARIO_RUN_OBJECT["TABLE_NAME"],
                "COLUMN_NAME": column["COLUMN_NAME"],
                "DATASET_NAME": PLANNER_SCENARIO_RUN_OBJECT["DATASET_NAME"],
                "JSON_PATH": None,
                "BUSINESS_NAME": column.get("BUSINESS_NAME"),
                "DESCRIPTION": column.get("DESCRIPTION"),
                "ORACLE_DATA_TYPE": column.get("ORACLE_DATA_TYPE"),
                "SEMANTIC_TYPE": column.get("SEMANTIC_TYPE"),
                "IS_MEASURE": int(column.get("IS_MEASURE", 0)),
                "IS_DIMENSION": int(column.get("IS_DIMENSION", 0)),
                "IS_IDENTIFIER": int(column.get("IS_IDENTIFIER", 0)),
                "IS_TIME": int(column.get("IS_TIME", 0)),
                "DEFAULT_AGGREGATION": column.get("DEFAULT_AGGREGATION"),
                "UNIT": column.get("UNIT"),
                "SYNONYMS": json.dumps(synonyms) if isinstance(synonyms, list) else synonyms,
                "EXAMPLES": json.dumps(examples) if isinstance(examples, list) else examples,
                "ANNOTATIONS": column.get("ANNOTATIONS"),
            }
        )
    cur.executemany(
        """
        INSERT INTO IPO_NL2SQL_COLUMNS (
            run_id,
            table_name,
            column_name,
            dataset_name,
            json_path,
            business_name,
            description,
            oracle_data_type,
            semantic_type,
            is_measure,
            is_dimension,
            is_identifier,
            is_time,
            default_aggregation,
            unit,
            synonyms,
            examples,
            annotations
        ) VALUES (
            :RUN_ID,
            :TABLE_NAME,
            :COLUMN_NAME,
            :DATASET_NAME,
            :JSON_PATH,
            :BUSINESS_NAME,
            :DESCRIPTION,
            :ORACLE_DATA_TYPE,
            :SEMANTIC_TYPE,
            :IS_MEASURE,
            :IS_DIMENSION,
            :IS_IDENTIFIER,
            :IS_TIME,
            :DEFAULT_AGGREGATION,
            :UNIT,
            :SYNONYMS,
            :EXAMPLES,
            :ANNOTATIONS
        )
        """,
        column_rows,
    )


def apply_semantic_catalog_patches(cur: oracledb.Cursor, include_planner_view_metadata: bool = True) -> None:
    run_id = _fetch_latest_run_id(cur)
    if not run_id:
        print("WARNING no IPO_MIGRATION_RUNS rows found; skipped semantic catalog patches")
        return

    if include_planner_view_metadata:
        ensure_planner_scenario_runs_metadata(cur, run_id)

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
        if not dry_run:
            ensure_planner_scenario_runs_view(cur)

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

        apply_semantic_catalog_patches(cur, include_planner_view_metadata=not dry_run)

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
