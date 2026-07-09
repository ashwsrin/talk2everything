"""Derive a business-safe semantic explanation of an executed SQL query.

``query_semantics`` is an inspectable summary of observable query behaviour. It
is not a chain-of-thought transcript and intentionally excludes SQL text, table
names, raw identifiers, and sensitive predicate values.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional


QUERY_SEMANTICS_VERSION = 1

_DISPLAY_OVERRIDES = {
    "entity": "entity",
    "entity_name": "entity",
    "legal_entity": "legal entity",
    "legal_entity_name": "legal entity",
    "month": "month",
    "month_name": "month",
    "accounting_month": "accounting month",
    "fiscal_month": "fiscal month",
    "year": "year",
    "fiscal_year": "fiscal year",
    "quarter": "quarter",
    "fiscal_quarter": "fiscal quarter",
    "priority_level": "priority",
    "location_name": "location",
    "department_name": "department",
}

_DIMENSION_TOKENS = (
    "entity", "month", "quarter", "year", "period", "date", "location",
    "department", "priority", "status", "category", "region", "country",
    "business_unit", "name", "code",
)
_IDENTIFIER_SUFFIXES = ("_id", "_code", "_key", "_sk", "_number", "_no")
_LABEL_KEYS = (
    "business_label", "business_name", "display_label", "display_name",
    "glossary_label", "semantic_label", "label",
)
_DEFINITION_KEYS = (
    "business_definition", "glossary_definition", "definition", "description",
    "comment", "comments",
)


def _clean_identifier(value: Any) -> str:
    raw = str(value or "").strip().strip('"')
    if "." in raw:
        raw = raw.split(".")[-1]
    return raw


def _safe_business_text(value: Any, *, limit: int = 240) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip(" -|\t\r\n")
    if not text or text.lower() in {"-", "n/a", "none", "(no description)"}:
        return ""
    text = re.sub(r"https?://\S+", "", text).strip()
    return text[:limit].rstrip()


def humanize_identifier(value: Any) -> str:
    raw = _clean_identifier(value)
    key = raw.lower()
    if not key:
        return ""
    if key in _DISPLAY_OVERRIDES:
        return _DISPLAY_OVERRIDES[key]

    words: List[str] = []
    for part in re.split(r"[_\s]+", key):
        if not part:
            continue
        if part in {"ebit", "ebitda", "kpi", "mtd", "qtd", "ytd"}:
            words.append(part.upper())
        elif re.fullmatch(r"fy\d{2,4}", part):
            words.append(part.upper())
        else:
            words.append(part)
    return " ".join(words)


def _annotation_values(value: Any) -> Dict[str, str]:
    if isinstance(value, dict):
        return {str(key).strip().lower(): _safe_business_text(item) for key, item in value.items()}
    text = _safe_business_text(value, limit=500)
    values: Dict[str, str] = {}
    for key, item in re.findall(r"([A-Za-z][A-Za-z0-9_. -]{1,40})\s*=\s*([^,;]+)", text):
        values[key.strip().lower().replace(" ", "_")] = _safe_business_text(item)
    return values


def _metadata_catalog(metadata_columns: Any) -> Dict[str, Dict[str, str]]:
    catalog: Dict[str, Dict[str, str]] = {}
    if not isinstance(metadata_columns, list):
        return catalog
    for item in metadata_columns:
        if not isinstance(item, dict):
            continue
        name = _clean_identifier(item.get("name") or item.get("column_name"))
        if not name:
            continue
        annotations = _annotation_values(item.get("annotations"))
        label = ""
        for key in _LABEL_KEYS:
            label = _safe_business_text(item.get(key) or annotations.get(key))
            if label:
                break
        definition = ""
        for key in _DEFINITION_KEYS:
            definition = _safe_business_text(item.get(key) or annotations.get(key))
            if definition:
                break
        # Support comments such as "Business label: Net profit; ..." without
        # treating the entire definition as a label.
        if not label and definition:
            match = re.search(
                r"(?:business|display|glossary|semantic)\s+label\s*[:=]\s*([^;,.]+)",
                definition,
                flags=re.IGNORECASE,
            )
            if match:
                label = _safe_business_text(match.group(1), limit=80)
        catalog[name.lower()] = {
            "label": label or humanize_identifier(name),
            "definition": definition,
        }
    return catalog


def _field_semantics(value: Any, catalog: Dict[str, Dict[str, str]]) -> Dict[str, str]:
    key = _clean_identifier(value).lower()
    item = catalog.get(key, {})
    result = {"label": _safe_business_text(item.get("label"), limit=100) or humanize_identifier(value)}
    definition = _safe_business_text(item.get("definition"))
    if definition:
        result["definition"] = definition
    return result


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return True
    try:
        float(str(value).replace(",", "").strip())
        return True
    except (TypeError, ValueError):
        return False


def _looks_like_dimension(field: str, rows: List[Dict[str, Any]]) -> bool:
    key = _clean_identifier(field).lower()
    if any(token in key for token in _DIMENSION_TOKENS):
        return True
    values = [row.get(field) for row in rows[:12] if row.get(field) is not None]
    return bool(values) and not all(_is_number(value) for value in values)


def _is_identifier_dimension(field: Any) -> bool:
    key = _clean_identifier(field).lower()
    return key in {"id", "code", "key"} or key.endswith(_IDENTIFIER_SUFFIXES)


def _base_dimension(value: Any) -> str:
    key = _clean_identifier(value).lower()
    for suffix in _IDENTIFIER_SUFFIXES:
        if key.endswith(suffix):
            return key[: -len(suffix)]
    return key


def _detect_aggregation(sql: str, value_field: Optional[str]) -> Optional[str]:
    preferred_alias = _clean_identifier(value_field).lower()
    aggregate_aliases = re.findall(
        r"\b(sum|avg|average|count|min|max)\s*\([^)]*\)\s+(?:as\s+)?\"?([a-zA-Z0-9_$#]+)\"?",
        sql,
        flags=re.IGNORECASE,
    )
    if preferred_alias:
        for operation, alias in aggregate_aliases:
            if alias.lower() == preferred_alias:
                return operation.lower()
    match = re.search(r"\b(sum|avg|average|count|min|max)\s*\(", sql, flags=re.IGNORECASE)
    return match.group(1).lower() if match else None


def _detect_timeframe(sql: str) -> Optional[str]:
    bounded_year = re.search(
        r">=\s*(?:date\s*)?'(20\d{2})-01-01'.{0,240}?<\s*(?:date\s*)?'(20\d{2})-01-01'",
        sql,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if bounded_year:
        start_year = int(bounded_year.group(1))
        end_year = int(bounded_year.group(2))
        if end_year == start_year + 1:
            return str(start_year)
    years: List[str] = []
    for year in re.findall(r"\b(20\d{2})\b", sql):
        if year not in years:
            years.append(year)
    if not years:
        return None
    if len(years) == 1:
        return years[0]
    if len(years) == 2:
        return f"{years[0]} to {years[1]}"
    return ", ".join(years[:3])


def _source_counts(sql: str, working_tables: Any) -> tuple[int, int]:
    join_count = len(re.findall(r"\bjoin\s+", sql, flags=re.IGNORECASE))
    source_count = join_count + (1 if re.search(r"\bfrom\s+", sql, flags=re.IGNORECASE) else 0)
    if isinstance(working_tables, list):
        used = [item for item in working_tables if isinstance(item, dict) and item.get("sql_used") is True]
        if used:
            source_count = len(used)
    return source_count, join_count


def _split_select_expressions(sql: str) -> List[str]:
    match = re.search(r"\bselect\b(.*?)\bfrom\b", sql, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return []
    expressions: List[str] = []
    start = 0
    depth = 0
    quote: Optional[str] = None
    text = match.group(1)
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = None
            continue
        if char in {"'", '"'}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            expressions.append(text[start:index].strip())
            start = index + 1
    tail = text[start:].strip()
    if tail:
        expressions.append(tail)
    return expressions


def _measure_expression(sql: str, value_field: Optional[str]) -> str:
    alias_key = _clean_identifier(value_field).lower()
    if not alias_key:
        return ""
    for expression in _split_select_expressions(sql):
        alias_match = re.search(r"(?:\bas\s+|\s+)\"?([A-Za-z][A-Za-z0-9_$#]*)\"?\s*$", expression, re.IGNORECASE)
        if alias_match and alias_match.group(1).lower() == alias_key:
            return expression[: alias_match.start()].strip()
        if _clean_identifier(expression).lower() == alias_key:
            return expression
    return ""


def _formula_summary(expression: str, catalog: Dict[str, Dict[str, str]], aggregation: Optional[str]) -> str:
    if not expression:
        return ""
    # Literal-bearing expressions can contain business-sensitive values. Keep
    # those in Technical Details instead of attempting to paraphrase them.
    if "'" in expression:
        return ""
    value = re.sub(r"\b(sum|avg|average|min|max|count)\s*\((.*)\)\s*$", r"\2", expression.strip(), flags=re.IGNORECASE | re.DOTALL)
    value = re.sub(r"\bnullif\s*\(([^,()]+),\s*0\s*\)", r"\1", value, flags=re.IGNORECASE)
    value = re.sub(r"\b(coalesce|nvl)\s*\(([^,()]+),\s*0\s*\)", r"\2", value, flags=re.IGNORECASE)
    identifiers = re.findall(r"(?<!['\"])(?:[A-Za-z][A-Za-z0-9_$#]*\.)?([A-Za-z][A-Za-z0-9_$#]*)", value)
    reserved = {"sum", "avg", "average", "min", "max", "count", "nullif", "nvl", "coalesce", "case", "when", "then", "else", "end", "distinct"}
    labels: Dict[str, str] = {}
    for identifier in identifiers:
        if identifier.lower() not in reserved:
            labels[identifier.lower()] = _field_semantics(identifier, catalog)["label"]
    readable = value
    for identifier in sorted(labels, key=len, reverse=True):
        readable = re.sub(rf"(?<![A-Za-z0-9_$#])(?:[A-Za-z][A-Za-z0-9_$#]*\.)?{re.escape(identifier)}(?![A-Za-z0-9_$#])", labels[identifier], readable, flags=re.IGNORECASE)
    readable = readable.replace("/", " divided by ").replace("*", " multiplied by ").replace("+", " plus ").replace("-", " minus ")
    readable = re.sub(r"[()]+", " ", readable)
    readable = re.sub(r"\s+", " ", readable).strip()
    if not readable or re.search(r"\b(select|from|where|join)\b", readable, flags=re.IGNORECASE):
        return ""
    prefix = {
        "sum": "Sum of ", "avg": "Average of ", "average": "Average of ",
        "min": "Minimum of ", "max": "Maximum of ", "count": "Count of ",
    }.get(str(aggregation or "").lower(), "")
    return _safe_business_text(prefix + readable, limit=220)


def _dimension_semantics(fields: Iterable[Any], catalog: Dict[str, Dict[str, str]]) -> List[Dict[str, str]]:
    raw_fields: List[str] = []
    seen_fields: set[str] = set()
    for field in fields:
        key = _clean_identifier(field).lower()
        if not key or key in seen_fields:
            continue
        seen_fields.add(key)
        raw_fields.append(str(field))

    business_bases = {_base_dimension(field) for field in raw_fields if not _is_identifier_dimension(field)}
    result: List[Dict[str, str]] = []
    seen_labels: set[tuple[str, str]] = set()
    for field in raw_fields:
        role = "identifier" if _is_identifier_dimension(field) else "grouping"
        # Keep technical join keys in the structured contract, but do not let a
        # redundant "entity code" become part of the public grouping grain.
        if role == "identifier" and _base_dimension(field) in business_bases:
            role = "supporting_identifier"
        item = _field_semantics(field, catalog)
        item["role"] = role
        key = (item["label"].lower(), role)
        if key in seen_labels:
            continue
        seen_labels.add(key)
        result.append(item)
    return result[:8]


def _join_labels(values: List[str]) -> str:
    labels = [str(value or "").strip() for value in values if str(value or "").strip()]
    if not labels:
        return ""
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} and {labels[1]}"
    return f"{', '.join(labels[:-1])}, and {labels[-1]}"


def build_query_semantics(
    *,
    sql: str,
    rows: Any,
    value_field: Optional[str] = None,
    entity_field: Optional[str] = None,
    secondary_dimension_field: Optional[str] = None,
    dimension_fields: Any = None,
    metadata_columns: Any = None,
    working_tables: Any = None,
) -> Optional[Dict[str, Any]]:
    query = str(sql or "").strip()
    result_rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if not query:
        return None

    catalog = _metadata_catalog(metadata_columns)
    row_fields = list(result_rows[0].keys()) if result_rows else []
    dimension_candidates: List[str] = []
    for field in [entity_field, secondary_dimension_field]:
        if field:
            dimension_candidates.append(str(field))
    if isinstance(dimension_fields, list):
        dimension_candidates.extend(str(field) for field in dimension_fields if field)
    for field in row_fields:
        if value_field and _clean_identifier(field).lower() == _clean_identifier(value_field).lower():
            continue
        if _looks_like_dimension(field, result_rows):
            dimension_candidates.append(field)

    dimensions = _dimension_semantics(dimension_candidates, catalog)
    grouping_labels = [item["label"] for item in dimensions if item.get("role") == "grouping"]
    source_count, join_count = _source_counts(query, working_tables)
    metadata_used = bool(catalog)
    if isinstance(working_tables, list):
        metadata_used = metadata_used or any(
            isinstance(item, dict) and item.get("metadata_loaded") is True for item in working_tables
        )

    aggregation = _detect_aggregation(query, value_field)
    measure = _field_semantics(value_field, catalog) if value_field else {"label": "result"}
    measure["aggregation"] = aggregation or "select"
    expression = _measure_expression(query, value_field)
    formula = _formula_summary(expression, catalog, aggregation)
    if formula and formula.lower() != measure["label"].lower():
        measure["formula"] = formula

    timeframe = _detect_timeframe(query)
    filters: List[Dict[str, str]] = []
    if timeframe:
        filters.append({"label": "reporting period", "operator": "within", "value": timeframe})

    safeguards: List[str] = []
    if re.search(r"\bnullif\s*\([^,]+,\s*0\s*\)", query, flags=re.IGNORECASE):
        safeguards.append("Protected ratio calculations from division by zero.")
    if re.search(r"\b(coalesce|nvl)\s*\(", query, flags=re.IGNORECASE):
        safeguards.append("Applied an explicit fallback for missing values.")

    joins: List[Dict[str, Any]] = []
    if join_count:
        joins.append({
            "count": join_count,
            "purpose": "Combined related business records using validated relationships.",
        })

    return {
        "version": QUERY_SEMANTICS_VERSION,
        "kind": "relational_query",
        "measure": measure,
        "dimensions": dimensions,
        "filters": filters,
        "grain": f"one result per {_join_labels(grouping_labels)}" if grouping_labels else "one result for the requested scope",
        "joins": joins,
        "safeguards": safeguards,
        "validation": {
            "metadata_used": metadata_used,
            "source_count": source_count,
            "result_row_count": len(result_rows),
        },
    }


def query_semantics_to_legacy_reasoning(semantics: Any) -> Optional[Dict[str, Any]]:
    """Return the v1 compatibility shape used by existing saved traces."""
    if not isinstance(semantics, dict):
        return None
    measure = semantics.get("measure") if isinstance(semantics.get("measure"), dict) else {}
    dimensions = semantics.get("dimensions") if isinstance(semantics.get("dimensions"), list) else []
    filters = semantics.get("filters") if isinstance(semantics.get("filters"), list) else []
    validation = semantics.get("validation") if isinstance(semantics.get("validation"), dict) else {}
    joins = semantics.get("joins") if isinstance(semantics.get("joins"), list) else []
    timeframe = next((str(item.get("value")) for item in filters if isinstance(item, dict) and item.get("label") == "reporting period"), None)
    return {
        "measure": _safe_business_text(measure.get("label")),
        "aggregation": _safe_business_text(measure.get("aggregation")),
        "dimensions": [
            _safe_business_text(item.get("label")) for item in dimensions
            if isinstance(item, dict) and item.get("role") == "grouping" and _safe_business_text(item.get("label"))
        ],
        "timeframe": timeframe,
        "metadata_validated": validation.get("metadata_used") is True,
        "source_count": validation.get("source_count"),
        "join_count": sum(int(item.get("count") or 0) for item in joins if isinstance(item, dict)),
        "result_row_count": validation.get("result_row_count"),
    }


def build_sql_business_reasoning(**kwargs: Any) -> Optional[Dict[str, Any]]:
    """Backward-compatible builder for callers that still read ``sql_reasoning``."""
    return query_semantics_to_legacy_reasoning(build_query_semantics(**kwargs))


def describe_query_semantics(semantics: Any, *, fallback_row_count: Any = None) -> Optional[str]:
    if not isinstance(semantics, dict):
        return None
    measure = semantics.get("measure") if isinstance(semantics.get("measure"), dict) else {}
    dimensions = semantics.get("dimensions") if isinstance(semantics.get("dimensions"), list) else []
    filters = semantics.get("filters") if isinstance(semantics.get("filters"), list) else []
    validation = semantics.get("validation") if isinstance(semantics.get("validation"), dict) else {}
    labels = [str(item.get("label")) for item in dimensions if isinstance(item, dict) and item.get("role") == "grouping"]
    timeframe = next((str(item.get("value")) for item in filters if isinstance(item, dict) and item.get("label") == "reporting period"), "")
    aggregation = str(measure.get("aggregation") or "").lower()
    verb = {"sum": "Summed", "avg": "Averaged", "average": "Averaged", "count": "Counted", "min": "Found the minimum for", "max": "Found the maximum for"}.get(aggregation, "Selected")
    label = _safe_business_text(measure.get("label"))
    sentence = f"{verb} {label}" if label else "Constructed the calculation"
    if labels:
        sentence += f" by {_join_labels(labels)}"
    if timeframe:
        sentence += f" for {timeframe}"
    sentences = [sentence + "."]
    formula = _safe_business_text(measure.get("formula"))
    definition = _safe_business_text(measure.get("definition"))
    if formula:
        sentences.append(f"Business formula: {formula}.")
    elif definition:
        sentences.append(f"Metadata definition: {definition.rstrip('.')}.")
    if validation.get("metadata_used") is True:
        sentences.append(
            "Used metadata-validated fields when constructing the query."
            if semantics.get("version") in {None, 0}
            else "Used metadata labels and definitions to validate the fields."
        )
    joins = semantics.get("joins") if isinstance(semantics.get("joins"), list) else []
    if joins:
        purpose = _safe_business_text(joins[0].get("purpose")) if isinstance(joins[0], dict) else ""
        if purpose:
            sentences.append(purpose)
    for safeguard in semantics.get("safeguards") if isinstance(semantics.get("safeguards"), list) else []:
        safe = _safe_business_text(safeguard)
        if safe:
            sentences.append(safe)
    row_count = validation.get("result_row_count")
    if not isinstance(row_count, int) and isinstance(fallback_row_count, int):
        row_count = fallback_row_count
    if isinstance(row_count, int):
        sentences.append(f"The query returned {row_count} result row{'s' if row_count != 1 else ''}.")
    return " ".join(sentences)


def describe_sql_business_reasoning(reasoning: Any, *, fallback_row_count: Any = None) -> Optional[str]:
    """Describe either the structured or legacy reasoning shape."""
    if isinstance(reasoning, dict) and isinstance(reasoning.get("measure"), dict):
        return describe_query_semantics(reasoning, fallback_row_count=fallback_row_count)
    if not isinstance(reasoning, dict):
        return None
    semantics = {
        "version": 0,
        "measure": {"label": reasoning.get("measure"), "aggregation": reasoning.get("aggregation")},
        "dimensions": [{"label": item, "role": "grouping"} for item in reasoning.get("dimensions", []) if item],
        "filters": [{"label": "reporting period", "value": reasoning.get("timeframe")} ] if reasoning.get("timeframe") else [],
        "joins": [{"count": reasoning.get("join_count"), "purpose": f"Combined {reasoning.get('source_count')} relevant business data sources."}] if isinstance(reasoning.get("source_count"), int) and reasoning.get("source_count") > 1 else [],
        "validation": {
            "metadata_used": reasoning.get("metadata_validated") is True,
            "source_count": reasoning.get("source_count"),
            "result_row_count": reasoning.get("result_row_count"),
        },
    }
    return describe_query_semantics(semantics, fallback_row_count=fallback_row_count)
