# Ross IPO NL2SQL Narrative Tables

Use these as the primary business-facing tables for a compelling NL2SQL demo. They align to the IPO portal workflow: select POs, understand DC risk, define scenarios, optimize assignments, and decide whether to publish.

## NL2SQL Subject Area

Use `Ross IPO Inbound Planning & Optimization` as the business-facing subject area name for these tables. The NL2SQL MCP subject-area metadata is seeded by `scripts/seed_ross_ipo_subject_area.py`.

## Core Story Tables

| Table | Role in the story | Why it matters |
| --- | --- | --- |
| `IPO_DEMO_PURCHASE_ORDERS` | PO selection and inbound volume | Shows orders, vendors, units, chains, commodities, current DCs, optimized DCs, cost estimate, locks, import/POE/domestic flags. |
| `IPO_DEMO_DCS` | DC master | Gives business names, codes, states, regions, and geography for routing and capacity questions. |
| `IPO_DEMO_VENDORS` | Vendor master | Supports supplier-level summaries and keep-vendor-whole narratives. |
| `IPO_DC_HEALTH` | Capacity health | Direct table for over/under capacity questions by DC and month. |
| `IPO_CONTROL_CENTER_DERI_7E034A` | Control tower | Best table for current versus projected utilization, pre-ticket health, and flow/packaway status. |
| `IPO_PLANNER_SCENARIO_RUNS` | Planner scenario run history | Preferred table for scenarios I created, planner-led runs, execution history, compare scenarios, snapshot names, POS/PO counts, changes, costs, and status. |
| `IPO_DEMO_SCENARIOS` | Scenario header | Scenario names, statuses, months, notes, and ownership. |
| `IPO_DEMO_SCENARIO_ASSIGNMENTS` | Scenario recommendations | PO-to-DC assignments, transport cost, final score, reason code, and manual override indicator. |
| `IPO_CONSTRAINT_POLICIES` | Optimization guardrails | Hard/soft constraints, target ranges, month, context, and alerting. |
| `IPO_PUBLISH_READINESS` | Executive decision gate | Publish-safe flag, assignments to update, expected savings, and post-publish hard breaches. |
| `IPO_WEATHER_INCIDENT_PO_ROWS` | Short-horizon incident POs | Concrete PO list for the May 30-June 13 window in the portal. |
| `IPO_WEATHER_INCIDENT_PO_18FE58` | PO ship dates/product groups | Adds product group and ship-date context to the short-horizon PO rows. |
| `IPO_WEATHER_INCIDENT_AS_53FD9B` | Incident move recommendations | Shows the flagged CVDC-to-AZDC reroute and reason narrative. |
| `IPO_NL2SQL_OBJECTS` | Semantic catalog | Table-level NL2SQL descriptions, grain, synonyms, prompts, and join hints. |
| `IPO_NL2SQL_COLUMNS` | Semantic columns | Column-level descriptions, examples, measure/dimension flags, default aggregation, units, and semantic type. |

## Recommended Demo Arc

1. Start with PO volume: "How many open POs and units are assigned to each DC?"
2. Diagnose pressure: "Which DCs are projected over capacity?"
3. Explain the driver: "Which vendors or product groups contribute the most units?"
4. Introduce scenario logic: "Can you show me a summary of the scenarios I have created and highlight the changes across the scenarios?"
5. Show optimization value: "Which assignments reduce transport cost?"
6. Land the incident story: "For the weather incident, what volume moves away from CVDC and where does it land?"
7. Close with governance: "Is this scenario safe to publish, and what savings are expected?"

The validated golden questions for this arc are in `docs/ROSS_IPO_NL2SQL_GOLDEN_DATASET.json`.
