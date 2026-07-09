# Answer Explanation

The Answer Explanation feature adds a collapsed, business-friendly account of
how an assistant answer was produced. It describes observable execution steps
and evidence; it does not expose model chain-of-thought, prompts, raw tool
output, SQL, schema names, or tool arguments.

## Rollback

The feature is controlled by **Settings → Application → Feature Toggles →
Answer Explanation**. It is enabled by default.

Disabling the toggle restores the previous chat presentation immediately. The
NL2SQL right panel is controlled independently by **Settings → Application →
Feature Toggles → NL2SQL Analysis Panel** and is disabled by default.

## Stored contract

Completed traces are stored as `answer_trace` inside the assistant message's
existing `execution_metadata` JSON. The contract is versioned and contains:

- run status and execution mode,
- the answer kind (`query`, `tool_assisted`, `supervised`, `delegated`, or
  `model_only`),
- a short business summary,
- business-visible execution steps,
- assumptions and caveats,
- public source labels,
- suggested follow-up questions.

NL2SQL traces can also include a versioned `query_semantics` object. This is a
business-safe representation of the executed query rather than raw SQL:

- `measure`: business label, metadata definition, aggregation, and formula,
- `dimensions`: grouping fields and supporting identifiers,
- `filters`: safe reporting-period filters,
- `grain`: the level represented by each result row,
- `joins`: count and business purpose without physical table names,
- `safeguards`: detected null or divide-by-zero handling,
- `validation`: metadata usage, source count, and result-row count.

The older `sql_reasoning` artifact remains populated as a compatibility alias
so the feature flag can still restore the prior presentation and historical
conversations continue to render.

Technical execution metadata remains available separately through the existing
execution-details endpoint and UI.

## Execution coverage

- Standard ReAct chat derives the trace from captured tool calls and artifacts.
- Supervisor mode summarizes worker outcomes rather than delegation internals.
- Agents Center MCP runs use the same trace builder and suggestion finalizer.
- Agents Center A2A runs show the connected agent as a public source.
- Approval and clarification resumes finalize the resumed run's trace.
- SQL Sandbox reanalysis records execution and result-limit information.
- Answers without tools show a two-step context/response explanation when a
  captured model response exists; a completely empty execution record still
  omits the disclosure.

During streaming, the frontend maps the existing phase and tool events to a
temporary business-friendly progress card. After the assistant message is
persisted, the card is replaced with the completed collapsed disclosure.

## Metadata-backed SQL explanation

For NL2SQL answers, the completed trace derives a structured business summary
from the executed query, returned result fields, and metadata inspection state.
When confidently detected, it explains:

- the business measure used,
- whether it was summed, averaged, counted, minimized, or maximized,
- the grouping dimensions,
- the reporting year or period,
- whether the selected fields were verified against metadata,
- whether multiple business data sources were combined,
- the number of result rows returned.

Labels prefer business glossary annotations (`BUSINESS_LABEL`, display labels,
or equivalent structured keys), then column comments/definitions, and only
fall back to humanized identifiers. Redundant technical identifiers such as an
entity code do not become part of the displayed result grain.

Raw SQL, table names, column identifiers, tool arguments, and unsafe predicate
values remain in Technical Details. The expanded disclosure may show the
business formula, result grain, reporting-period filter, data-combination
purpose, and calculation safeguards from `query_semantics`.
