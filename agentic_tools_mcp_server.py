"""
MCP server exposing standard and essential tools for any agentic solution:
context (get_current_time), logic (calculate_math_expression), reader (fetch_url_content).
Demo/chaining tools (add, echo, get_weather, banking) are commented out.
"""
from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from fastmcp import FastMCP

# Load .env.agentic_tools for independent service configuration.
_env_filename = ".env.agentic_tools"
_custom_path = os.environ.get("AGENTIC_TOOLS_CONFIG_PATH")

if _custom_path:
    _env_path = Path(_custom_path)
else:
    # Try current directory first (deployment standard)
    _cwd_env = Path.cwd() / _env_filename
    if _cwd_env.exists():
        _env_path = _cwd_env
    else:
        # Fallback to script directory (local dev convenience)
        _env_path = Path(__file__).resolve().parent / _env_filename

if _env_path.exists():
    print(f"Loading configuration from {_env_path}")
    load_dotenv(_env_path)
else:
    print(f"Configuration file {_env_filename} not found. Relying on existing environment variables.")

# Truncation limit for URL content to avoid blowing LLM context
FETCH_URL_MAX_CHARS = 8000

mcp = FastMCP("Agentic Tools")

# --- ORIGINAL TOOLS (commented out) ---
#
# @mcp.tool()
# def add(a: int, b: int) -> int:
#     """Add two numbers"""
#     return a + b
#
#
# @mcp.tool()
# def echo(message: str) -> str:
#     """Echo a message back"""
#     return f"Echo: {message}"
#
#
# @mcp.tool()
# def get_weather(city: str, date: str) -> str:
#     """Get the weather for a specific city on a specific date."""
#     city_lower = city.lower()
#     if "london" in city_lower:
#         return f"Weather in {city} on {date}: Rainy, 15°C"
#     elif "francisco" in city_lower:
#         return f"Weather in {city} on {date}: Foggy, 18°C"
#     elif "mumbai" in city_lower:
#         return f"Weather in {city} on {date}: Sunny, 32°C"
#     else:
#         return f"Weather in {city} on {date}: Partly Cloudy, 25°C"
#
#
# --- CHAINING TEST TOOLS (BANKING SCENARIO) (commented out) ---
#
#
# @mcp.tool()
# def get_customer_id(name: str) -> str:
#     """
#     Look up the unique Customer ID for a given name.
#     ALWAYS use this before checking balances or transferring funds.
#     """
#     name_map = {
#         "alice": "CUST-001",
#         "bob": "CUST-002",
#         "charlie": "CUST-003"
#     }
#     return name_map.get(name.lower(), "UNKNOWN_CUSTOMER")
#
#
# @mcp.tool()
# def get_account_balance(customer_id: str) -> str:
#     """
#     Get the account balance. Requires a valid Customer ID (starts with CUST-).
#     """
#     if not customer_id.startswith("CUST-"):
#         return "Error: Invalid Customer ID format. Please look up the ID first."
#
#     balances = {
#         "CUST-001": "$5,000",  # Alice
#         "CUST-002": "$150",    # Bob
#         "CUST-003": "$0"       # Charlie
#     }
#     return balances.get(customer_id, "Error: Account not found.")
#
#
# @mcp.tool()
# def get_last_transaction(customer_id: str) -> str:
#     """
#     Get the last transaction details. Requires a valid Customer ID.
#     """
#     if customer_id == "CUST-001":
#         return "2024-02-20: Deposit +$1000"
#     elif customer_id == "CUST-002":
#         return "2024-02-19: Withdrawal -$50"
#     return "No recent transactions"
#
#
# @mcp.tool()
# def transfer_funds(source_id: str, destination_id: str, amount: int) -> str:
#     """
#     Transfer money between two accounts.
#     Requires Valid Customer IDs for both source and destination.
#     """
#     if not source_id.startswith("CUST-") or not destination_id.startswith("CUST-"):
#         return "Error: Invalid ID. You must look up both customer IDs first."
#
#     return f"Success: Transferred ${amount} from {source_id} to {destination_id}."


# --- STANDARD AGENTIC TOOLS ---


@mcp.tool()
def get_current_time(timezone: str = "UTC") -> dict:
    """
    Returns the current date, time, day of the week, and timezone.
    Use when the user asks about 'now', 'today', market hours, or days left in a period.
    """
    try:
        tz = ZoneInfo(timezone)
    except Exception:
        tz = ZoneInfo("UTC")
    now = datetime.now(tz)
    # Cross-platform 12-hour time: avoid %-I (not on Windows)
    hour = now.hour % 12 or 12
    minute = now.minute
    am_pm = "AM" if now.hour < 12 else "PM"
    time_str = f"{hour}:{minute:02d} {am_pm}"
    human_readable = f"{now.strftime('%A, %B %d, %Y')}, {time_str}"
    return {
        "iso_timestamp": now.isoformat(),
        "human_readable": human_readable,
        "day_of_week": now.strftime("%A"),
        "timezone": timezone,
    }


def _is_safe_math_expression(expression: str) -> bool:
    """Allow only digits, +, -, *, /, (, ), ., comma, spaces, and the identifiers pow and sqrt."""
    allowed_chars = set("0123456789+-*/()., ")
    for c in expression:
        if c not in allowed_chars and not c.isalpha():
            return False
    # Tokenize: split on non-alphanumeric, keep only identifiers
    tokens = re.findall(r"[a-zA-Z_]+|[0-9.]+|[+\-*/()]+", expression)
    allowed_ids = {"pow", "sqrt"}
    for t in tokens:
        if t.isalpha() or "_" in t:
            if t not in allowed_ids:
                return False
    return True


@mcp.tool()
def calculate_math_expression(expression: str):
    """
    Safely evaluates a mathematical string (e.g. 12.5 * 4500 / 100).
    Use for arithmetic, percentages, or currency conversions to avoid LLM number errors.
    """
    expression = expression.strip()
    if not expression:
        return "Error: empty expression"
    if not _is_safe_math_expression(expression):
        return "Error: expression contains disallowed characters or identifiers (only digits, +, -, *, /, (, ), ., pow, sqrt are allowed)"
    safe_dict = {"sqrt": math.sqrt, "pow": pow}
    try:
        result = eval(expression, {"__builtins__": {}}, safe_dict)
    except Exception as e:
        return f"Error evaluating expression: {e}"
    if not isinstance(result, (int, float)):
        return "Error: result is not a number"
    return result


@mcp.tool()
def fetch_url_content(url: str) -> str:
    """
    Fetches and returns the main text content from a single URL (e.g. docs or article).
    Use when the user provides a specific link and wants a summary or instructions.
    """
    if not url.strip().startswith(("http://", "https://")):
        return "Error: URL must start with http:// or https://"
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "MCP-AgenticTools/1.0"},
            timeout=15,
        )
        resp.raise_for_status()
    except requests.RequestException as e:
        return f"Error fetching URL: {e}"
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup.find_all(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    text = soup.get_text(separator=" ", strip=True)
    text = " ".join(text.split())
    if len(text) > FETCH_URL_MAX_CHARS:
        text = text[:FETCH_URL_MAX_CHARS] + "\n[... truncated]"
    return text


# --- NL2SQL post-processing tools ---


def _build_data_briefing(df: pd.DataFrame, numeric_cols: list[str], date_cols: list[str]) -> str:
    """Build the Markdown Data Briefing from a prepared DataFrame and column lists."""
    lines = ["### AUTOMATED DATA ANALYSIS REPORT", ""]
    n_rows, _ = df.shape
    lines.append("**1. Overview:**")
    lines.append(f"- {n_rows} records analyzed.")
    lines.append(f"- Columns: {', '.join(df.columns.tolist())}.")
    lines.append("")

    lines.append("**2. Key Statistics:**")
    if not numeric_cols:
        lines.append("No numeric columns for statistics.")
    else:
        desc = df[numeric_cols].describe()
        header = "| Column | Count | Mean | Std Dev | Min | 25% | 50% | 75% | Max |"
        sep = "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |"
        lines.append(header)
        lines.append(sep)
        for col in numeric_cols:
            r = desc[col]
            count = int(r.get("count", 0))
            mean = r.get("mean", np.nan)
            std = r.get("std", np.nan)
            mn = r.get("min", np.nan)
            p25 = r.get("25%", np.nan)
            p50 = r.get("50%", np.nan)
            p75 = r.get("75%", np.nan)
            mx = r.get("max", np.nan)

            def _fmt(x: float) -> str:
                if np.isnan(x):
                    return "—"
                if abs(x) >= 1e4 or (abs(x) < 0.01 and x != 0):
                    return f"{x:.2e}"
                return f"{x:.2f}"

            lines.append(
                f"| {col} | {count} | {_fmt(mean)} | {_fmt(std)} | {_fmt(mn)} | {_fmt(p25)} | {_fmt(p50)} | {_fmt(p75)} | {_fmt(mx)} |"
            )
    lines.append("")

    lines.append("**3. Anomalies Detected (Z-Score > 3):**")
    per_col_outliers: dict[str, tuple[int, list[tuple[int, float, float, str]]]] = {}
    for col in numeric_cols:
        s = df[col]
        mean, std = s.mean(), s.std()
        if std == 0 or np.isnan(std):
            continue
        z = (s - mean) / std
        mask = np.abs(z) > 3
        indices = np.where(mask)[0]
        total = len(indices)
        examples: list[tuple[int, float, float, str]] = []
        for idx in indices[:5]:
            row_id = int(idx)
            val = float(s.iloc[idx])
            z_val = float(z.iloc[idx])
            context_parts = [
                f"{c}={df[c].iloc[idx]}"
                for c in df.columns
                if c != col and df[c].iloc[idx] is not None and pd.notna(df[c].iloc[idx])
            ][:5]
            context = ", ".join(str(p) for p in context_parts) if context_parts else "—"
            examples.append((row_id, val, z_val, context))
        if total > 0:
            per_col_outliers[col] = (total, examples)
    if not per_col_outliers:
        lines.append("No significant anomalies detected (Z-Score > 3).")
    else:
        for col, (total, examples) in per_col_outliers.items():
            lines.append(f"- **{col}:** {total} outlier(s) found.")
            for row_id, val, z_val, context in examples:
                lines.append(f"  - Row {row_id}: Value = {val:.2f} (Z-Score: {z_val:.2f}). Context: {context}.")
    lines.append("")

    lines.append("**4. Time Series Analysis:**")
    if not date_cols or not numeric_cols:
        lines.append("No date column or no numeric column available for trend analysis.")
    else:
        date_col = date_cols[0]
        value_col = numeric_cols[0]
        s_date = pd.to_datetime(df[date_col], errors="coerce")
        valid = s_date.notna()
        if valid.sum() < 2:
            lines.append("Insufficient valid dates for trend analysis.")
        else:
            d = df.loc[valid].copy()
            d = d.sort_values(date_col)
            d["_period"] = d[date_col].dt.to_period("M")
            period_means = d.groupby("_period", observed=True)[value_col].mean()
            if len(period_means) < 2:
                lines.append("Insufficient periods for trend.")
            else:
                x = np.arange(len(period_means))
                y = period_means.values.astype(float)
                slope = float(np.polyfit(x, y, 1)[0])
                start_d = d[date_col].min()
                end_d = d[date_col].max()
                lines.append(f"- Date Range: {start_d} to {end_d}.")
                if slope > 1e-6:
                    lines.append(f"- **{value_col}:** Strong Positive Trend.")
                elif slope < -1e-6:
                    lines.append(f"- **{value_col}:** Strong Negative Trend.")
                else:
                    lines.append(f"- **{value_col}:** Flat trend.")
                d["_q"] = d[date_col].dt.quarter
                q_means = d.groupby("_q", observed=True)[value_col].mean()
                if len(q_means) >= 2:
                    peak_q = int(q_means.idxmax())
                    lines.append(f"- **Seasonality:** Peak values observed in Q{peak_q}.")
    lines.append("")

    lines.append("**5. Key Correlations:**")
    if len(numeric_cols) < 2:
        lines.append("Need at least two numeric columns for correlation.")
    else:
        corr = df[numeric_cols].corr()
        strong: list[tuple[str, str, float]] = []
        for i, a in enumerate(numeric_cols):
            for b in numeric_cols[i + 1 :]:
                r = corr.loc[a, b]
                if np.isnan(r):
                    continue
                if abs(r) > 0.8:
                    strong.append((a, b, float(r)))
        if not strong:
            lines.append("No strong correlations (|r| > 0.8) found.")
        else:
            for a, b, r in strong:
                direction = "positive" if r > 0 else "negative"
                lines.append(f"- Strong {direction} correlation ({r:.2f}) between '{a}' and '{b}'.")
    return "\n".join(lines)


@mcp.tool()
def analyze_data_insights(data_rows: list[dict[str, Any]] | str, user_question: str) -> str:
    """
    Performs statistical analysis (describe, correlations, Z-score outliers,
    time-series trend) on SQL result rows and returns a Markdown 'Data Briefing'
    for the LLM to use when writing its final response.
    Accepts data_rows as a list of dicts or a JSON string of that list.
    """
    if isinstance(data_rows, str):
        try:
            rows = json.loads(data_rows)
        except (json.JSONDecodeError, TypeError):
            return "### AUTOMATED DATA ANALYSIS REPORT\n\nInvalid data_rows: expected a list or JSON array string."
        if not isinstance(rows, list):
            return "### AUTOMATED DATA ANALYSIS REPORT\n\nInvalid data_rows: expected a list or JSON array string."
    else:
        rows = data_rows if isinstance(data_rows, list) else []
    if len(rows) == 0:
        return "### AUTOMATED DATA ANALYSIS REPORT\n\nNo data provided for analysis."

    try:
        df = pd.DataFrame(rows)
        if df.empty:
            return "### AUTOMATED DATA ANALYSIS REPORT\n\nNo data provided for analysis."

        numeric_cols: list[str] = []
        for col in df.columns:
            ser = pd.to_numeric(df[col], errors="coerce")
            if ser.notna().any():
                df[col] = ser
                numeric_cols.append(col)
            else:
                as_dt = pd.to_datetime(df[col], errors="coerce")
                if as_dt.notna().any():
                    df[col] = as_dt

        date_cols = [
            c
            for c in df.columns
            if pd.api.types.is_datetime64_any_dtype(df[c])
        ]
        numeric_cols = [
            c
            for c in df.columns
            if c not in date_cols and pd.api.types.is_numeric_dtype(df[c])
        ]

        return _build_data_briefing(df, numeric_cols, date_cols)
    except Exception as e:
        return f"### AUTOMATED DATA ANALYSIS REPORT\n\n**Error:** Analysis failed: {e!s}"


_VEGA_SCHEMA = "https://vega.github.io/schema/vega-lite/v5.json"
_MAX_VEGA_ROWS = 2000
_VEGA_CATEGORICAL_SCHEME = "tableau10"
_VEGA_MULTI_METRIC_COLORS = ["#2563eb", "#dc2626", "#059669", "#d97706", "#7c3aed"]
_VEGA_NON_MEASURE_FIELD_PATTERN = re.compile(
    r"(^id$|_id$|^run_id$|^row_?num$|^rank$|code$|zip|postal|phone|latitude|longitude)",
    re.IGNORECASE,
)


def _vega_is_numeric_value(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return math.isfinite(float(value))
    if not isinstance(value, str):
        return False
    normalized = value.strip().replace(",", "").replace("$", "").replace("%", "")
    if not normalized:
        return False
    try:
        return math.isfinite(float(normalized))
    except ValueError:
        return False


def _vega_infer_numeric_fields(values: list[dict[str, Any]]) -> list[str]:
    if not values:
        return []
    fields = [str(field) for field in values[0].keys()]
    numeric_fields: list[str] = []
    for field in fields:
        if _VEGA_NON_MEASURE_FIELD_PATTERN.search(field):
            continue
        non_empty_values = [
            row.get(field)
            for row in values[:100]
            if row.get(field) is not None and str(row.get(field)).strip() != ""
        ]
        if not non_empty_values:
            continue
        numeric_count = sum(1 for value in non_empty_values if _vega_is_numeric_value(value))
        if numeric_count >= max(1, math.ceil(len(non_empty_values) * 0.7)):
            numeric_fields.append(field)
    return numeric_fields


def _vega_parse_metric_fields(metric_fields: str | None) -> list[str]:
    if not metric_fields:
        return []
    return [field.strip() for field in metric_fields.split(",") if field.strip()]


def _vega_unique_fields(fields: list[str | None]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for field in fields:
        field_name = (field or "").strip()
        if not field_name:
            continue
        lookup = field_name.lower()
        if lookup in seen:
            continue
        seen.add(lookup)
        out.append(field_name)
    return out


def _vega_metric_label(field_name: str) -> str:
    return field_name.replace("_", " ").strip().title() or field_name


def _vega_x_type(chart_type: str, values: list[dict[str, Any]], x_field: str) -> str:
    if chart_type in ("bar", "pie", "stacked_bar", "grouped_bar", "combo"):
        return "nominal"
    sample_values = [
        row.get(x_field)
        for row in values[:100]
        if row.get(x_field) is not None and str(row.get(x_field)).strip() != ""
    ]
    if re.search(r"(date|time|month|quarter|week|year|day)", x_field or "", re.IGNORECASE):
        return "temporal"
    if sample_values and sum(1 for value in sample_values if _vega_is_numeric_value(value)) >= len(sample_values) * 0.7:
        return "quantitative"
    return "ordinal"


def _vega_resolve_metric_fields(
    values: list[dict[str, Any]],
    chart_type: str,
    x_field: str,
    y_field: str,
    category_field: str | None,
    secondary_y_field: str | None,
    metric_fields: str | None,
) -> list[str]:
    explicit_fields = _vega_parse_metric_fields(metric_fields)
    fields = _vega_unique_fields([y_field, secondary_y_field, *explicit_fields])
    if len(fields) > 1 or chart_type not in ("bar", "line", "combo"):
        return fields[: len(_VEGA_MULTI_METRIC_COLORS)]
    if category_field:
        return fields

    excluded = {field.lower() for field in (x_field, category_field or "") if field}
    inferred_fields = [
        field
        for field in _vega_infer_numeric_fields(values)
        if field.lower() not in excluded and field.lower() != y_field.lower()
    ]
    return _vega_unique_fields([y_field, *inferred_fields])[: len(_VEGA_MULTI_METRIC_COLORS)]


def _vega_tooltip_fields(
    chart_type: str,
    x_field: str,
    y_field: str,
    category_field: str | None = None,
    secondary_y_field: str | None = None,
) -> list[dict[str, Any]]:
    x_type = "nominal" if chart_type in ("bar", "pie", "stacked_bar", "grouped_bar") else "ordinal"
    tooltip: list[dict[str, Any]] = [
        {"field": x_field, "type": x_type},
        {"field": y_field, "type": "quantitative"},
    ]
    if category_field:
        tooltip.append({"field": category_field, "type": "nominal"})
    if secondary_y_field:
        tooltip.append({"field": secondary_y_field, "type": "quantitative"})
    return tooltip


def _vega_multi_metric_tooltip_fields(
    chart_type: str,
    x_field: str,
    metric_fields: list[str],
    category_field: str | None = None,
) -> list[dict[str, Any]]:
    x_type = _vega_x_type(chart_type, [], x_field)
    tooltip: list[dict[str, Any]] = [{"field": x_field, "type": x_type}]
    if category_field:
        tooltip.append({"field": category_field, "type": "nominal"})
    tooltip.extend({"field": field, "type": "quantitative"} for field in metric_fields)
    return tooltip


def _vega_nominal_color_encoding(field_name: str) -> dict[str, Any]:
    return {
        "field": field_name,
        "type": "nominal",
        "legend": None,
        "scale": {"scheme": _VEGA_CATEGORICAL_SCHEME},
    }


def _vega_multi_metric_layers(
    chart_type: str,
    values: list[dict[str, Any]],
    x_field: str,
    metric_fields: list[str],
    category_field: str | None = None,
) -> list[dict[str, Any]]:
    x_type = _vega_x_type(chart_type, values, x_field)
    tooltip = _vega_multi_metric_tooltip_fields(chart_type, x_field, metric_fields, category_field)
    layers: list[dict[str, Any]] = []
    for index, metric_field in enumerate(metric_fields):
        use_bar = chart_type != "line" and index == 0
        mark: Any = {"type": "bar", "opacity": 0.74} if use_bar else {"type": "line", "point": True, "strokeWidth": 2.5}
        y_axis: dict[str, Any] = {"title": _vega_metric_label(metric_field)}
        if index == 1:
            y_axis["orient"] = "right"
        layers.append(
            {
                "mark": mark,
                "encoding": {
                    "x": {"field": x_field, "type": x_type},
                    "y": {
                        "field": metric_field,
                        "type": "quantitative",
                        "axis": y_axis,
                    },
                    "color": {
                        "datum": _vega_metric_label(metric_field),
                        "type": "nominal",
                        "scale": {"range": _VEGA_MULTI_METRIC_COLORS[: len(metric_fields)]},
                        "legend": {"title": "Measures"},
                    },
                    "tooltip": tooltip,
                },
            }
        )
    return layers


@mcp.tool()
def generate_vega_spec(
    data: list[dict[str, Any]] | str,
    chart_type: Literal["bar", "line", "pie", "scatter", "stacked_bar", "grouped_bar", "combo"],
    x_field: str,
    y_field: str,
    title: str | None = "Data Visualization",
    category_field: str | None = None,
    secondary_y_field: str | None = None,
    metric_fields: str | None = None,
) -> str:
    """
    Generates a complete, self-contained Vega-Lite v5 JSON specification for common chart types.
    Returns a JSON string that the web app can parse and render. Use when the user asks for a chart.
    For SQL/NL2SQL result sets with multiple relevant numeric measure columns, prefer chart_type="combo"
    and include the measures via y_field plus secondary_y_field, or a comma-separated metric_fields value
    such as "open_po_count,total_units". If metric_fields is omitted, bar/line/combo charts infer and include
    other numeric measure columns when the data shape clearly supports it. For complex visualizations
    (e.g. Sankey, geospatial, unusual multi-axis layouts), the LLM should skip this tool and generate
    Vega-Lite JSON directly in the response.
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (json.JSONDecodeError, TypeError):
            data = []
    if not isinstance(data, list):
        data = []
    values = data[: _MAX_VEGA_ROWS]
    truncated = len(data) > _MAX_VEGA_ROWS
    spec: dict[str, Any] = {
        "$schema": _VEGA_SCHEMA,
        "title": title or "Data Visualization",
        "data": {"values": values},
    }
    if truncated:
        spec["meta"] = {"truncated": True, "total_rows": len(data), "displayed_rows": _MAX_VEGA_ROWS}
    spec["width"] = "container"
    spec["height"] = 400

    metric_field_list = _vega_resolve_metric_fields(
        values,
        chart_type,
        x_field,
        y_field,
        category_field,
        secondary_y_field,
        metric_fields,
    )

    if chart_type in ("bar", "line", "combo") and len(metric_field_list) > 1:
        spec["layer"] = _vega_multi_metric_layers(chart_type, values, x_field, metric_field_list, category_field)
        spec["resolve"] = {"scale": {"y": "independent"}}
        spec["selection"] = {"grid": {"type": "interval", "bind": "scales"}}
        return json.dumps(spec)

    tooltip = _vega_tooltip_fields(chart_type, x_field, y_field, category_field, secondary_y_field)

    if chart_type == "pie":
        spec["mark"] = {"type": "arc", "tooltip": True}
        spec["encoding"] = {
            "theta": {"field": y_field, "type": "quantitative"},
            "color": {"field": x_field, "type": "nominal"},
            "order": {"field": y_field, "sort": "descending"},
            "tooltip": _vega_tooltip_fields("pie", x_field, y_field, category_field),
        }
        return json.dumps(spec)

    if chart_type == "combo":
        if not secondary_y_field:
            spec["description"] = "Combo chart requires secondary_y_field."
            spec["mark"] = "bar"
            spec["encoding"] = {
                "x": {"field": x_field, "type": "nominal"},
                "y": {"field": y_field, "type": "quantitative"},
                "color": _vega_nominal_color_encoding(x_field),
            }
            return json.dumps(spec)
        spec["layer"] = [
            {
                "mark": "bar",
                "encoding": {
                    "x": {"field": x_field, "type": "nominal"},
                    "y": {"field": y_field, "type": "quantitative"},
                    "color": _vega_nominal_color_encoding(x_field),
                    "tooltip": tooltip,
                },
            },
            {
                "mark": {"type": "line", "point": True},
                "encoding": {
                    "x": {"field": x_field, "type": "nominal"},
                    "y": {"field": secondary_y_field, "type": "quantitative"},
                    "color": {"value": "#e74c3c"},
                    "tooltip": _vega_tooltip_fields("combo", x_field, secondary_y_field, category_field),
                },
            },
        ]
        spec["resolve"] = {"scale": {"y": "independent"}}
        spec["selection"] = {"grid": {"type": "interval", "bind": "scales"}}
        return json.dumps(spec)

    mark = "bar"
    if chart_type == "line":
        mark = "line"
    elif chart_type == "scatter":
        mark = "point"

    encoding: dict[str, Any] = {
        "x": {"field": x_field, "type": "nominal"},
        "y": {"field": y_field, "type": "quantitative"},
        "tooltip": tooltip,
    }
    if category_field:
        encoding["color"] = {
            "field": category_field,
            "type": "nominal",
            "scale": {"scheme": _VEGA_CATEGORICAL_SCHEME},
        }
        if chart_type == "stacked_bar":
            encoding["x"] = {"field": x_field, "type": "nominal"}
            encoding["y"] = {"field": y_field, "type": "quantitative"}
        elif chart_type == "grouped_bar":
            encoding["xOffset"] = {"field": category_field}
    elif chart_type == "bar":
        encoding["color"] = _vega_nominal_color_encoding(x_field)

    spec["mark"] = mark
    spec["encoding"] = encoding
    spec["selection"] = {"grid": {"type": "interval", "bind": "scales"}}
    return json.dumps(spec)


if __name__ == "__main__":
    # Stateless HTTP avoids Docket-backed session storage, which is unnecessary
    # for this local SSE deployment and can fail when transitive redis shims drift.
    host = os.environ["AGENTIC_MCP_HOST"]
    port = int(os.environ["AGENTIC_MCP_PORT"])
    mcp.run(transport="sse", host=host, port=port, stateless_http=True)
