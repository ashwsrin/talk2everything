# NL2SQL Evaluation Data Model

This evaluation pack adds a realistic, comment-rich Oracle schema for two subject areas in the existing `NL2SQL` schema:

- Human Resources
- Supply Chain

The goal is to stress NL2SQL behaviors that usually break first in real deployments:

- table selection across multiple domains
- multi-hop joins
- date filters and period rollups
- ratio calculations
- self-joins and manager hierarchies
- inventory and supplier-performance logic
- recruiting and payroll analytics

## Objects Created

The seeder creates only new `NL2_*` objects so it does not interfere with the existing demo tables.

### Subject Area Routing

| Table | Grain | Purpose |
|---|---|---|
| `NL2_SUBJECT_AREA_TABLE_MAP` | one row per subject area and table mapping | maps business subject areas such as Finance, Human Resources, and Supply Chain Management to the relevant tables or views |
| `NL2_SUBJECT_AREA_SIGNAL_LIB` | one row per weighted routing signal | stores KPI names, metric synonyms, keywords, business terms, and natural-language question examples used to classify a user question into the right subject area |

### Human Resources

| Table | Grain | Purpose |
|---|---|---|
| `NL2_HR_LOCATION` | one row per office/worksite | location, region, country, currency context |
| `NL2_HR_DEPARTMENT` | one row per department | business unit, cost center, budget, home location |
| `NL2_HR_EMPLOYEE` | one row per employee | demographics, org assignment, manager hierarchy, salary, risk |
| `NL2_HR_PAYROLL_MONTHLY` | one row per employee per month | payroll, bonus, overtime, leave, deductions |
| `NL2_HR_REQUISITION` | one row per job requisition | hiring demand, pipeline, time-to-fill, priority |

### Supply Chain

| Table | Grain | Purpose |
|---|---|---|
| `NL2_SC_SUPPLIER` | one row per supplier | quality, lead time, terms, risk, preferred status |
| `NL2_SC_WAREHOUSE` | one row per warehouse | regional fulfillment and service-level context |
| `NL2_SC_PRODUCT` | one row per product/SKU | sourcing, cost, reorder policy, lifecycle, criticality |
| `NL2_SC_PURCHASE_ORDER_LINE` | one row per PO line | spend, receipts, delays, expedite behavior |
| `NL2_SC_INVENTORY_DAILY` | one row per product per warehouse per day | on-hand, on-order, demand, backorders, stockouts |

## Real-World Scenarios Represented

- Employees span multiple countries, currencies, departments, and worker types.
- Employee hierarchy is queryable through `MANAGER_EMPLOYEE_ID`.
- Payroll has seasonal bonuses, overtime-heavy operational functions, leave spikes, and deductions.
- Requisitions include backfill vs growth demand, multiple priority levels, and open vs filled vs held vs cancelled cases.
- Suppliers vary in risk, quality, payment terms, and lead times.
- Purchase orders include on-time, late, partial, open, cancelled, and expedited behavior.
- Inventory is daily, warehouse-specific, and tied to inbound receipts, demand, damaged stock, and stockout conditions.

## Comments for NL2SQL

Every table and column created by the pack is populated with Oracle comments using `COMMENT ON TABLE` and `COMMENT ON COLUMN`.

That matters because the current `nl2sql_mcp_server.py` already uses:

- `USER_TAB_COMMENTS`
- `USER_COL_COMMENTS`

as part of schema discovery and metadata retrieval.

## Seeder

Runner:

```bash
python3 scripts/setup_nl2sql_eval_schema.py
```

Useful options:

```bash
python3 scripts/setup_nl2sql_eval_schema.py --seed 20260417
python3 scripts/setup_nl2sql_eval_schema.py --employee-count 220 --requisition-count 90
python3 scripts/setup_nl2sql_eval_schema.py --product-count 80 --po-line-count 1200
python3 scripts/setup_nl2sql_eval_schema.py --dry-run
```

Default synthetic scale:

- `180` employees
- `72` requisitions
- `60` products
- `900` purchase order lines
- daily inventory snapshots from `2025-01-01` through `2026-03-31`

The script prints `TABLE_ROW_COUNTS` before loading so you can verify the generated size profile quickly.

## Important Oracle Note

Oracle auto-commits DDL. In this script, `--dry-run` rolls back the inserted data rows, but the `NL2_*` tables will still be recreated because table DDL is committed by Oracle automatically.

## Golden Dataset

The paired evaluation questions and reference SQL live in:

- [NL2SQL_GOLDEN_DATASET.json](/Users/ashwins/talk2everything-app/docs/NL2SQL_GOLDEN_DATASET.json)

That file is structured for easy reuse in manual testing, benchmark harnesses, or future automated regression checks.
