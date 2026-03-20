#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable

import oracledb
from dotenv import load_dotenv


EMPLOYEE_TABLE = "AI_HR_EMPLOYEE_V"
PARENT_COMP_TABLE = "AI_HR_COMPENSATION"
COMP_TABLE = "AI_HR_MONTHLY_COMPENSATION_V"
TWOPLACES = Decimal("0.01")


@dataclass
class Employee:
    employee_id: str
    hire_date: date
    termination_date: date | None
    employment_status: str
    employee_type: str
    department: str | None
    business_unit: str | None
    country: str | None
    region: str | None
    currency: str
    annual_salary: Decimal
    fte: Decimal


def q(value: Decimal | float | int | str) -> Decimal:
    if isinstance(value, Decimal):
        return value.quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    return Decimal(str(value)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def load_env() -> None:
    load_dotenv(Path.cwd() / ".env.nl2sql")


def get_connection() -> oracledb.Connection:
    load_env()
    wallet = os.path.expanduser((os.environ.get("ORACLE_NL2SQL_WALLET_PATH") or "").strip("'\""))
    return oracledb.connect(
        user=os.environ["ORACLE_NL2SQL_USER"],
        password=os.environ["ORACLE_NL2SQL_PASSWORD"],
        dsn=os.environ["ORACLE_NL2SQL_DSN"],
        config_dir=wallet,
        wallet_location=wallet,
        wallet_password=os.environ.get("ORACLE_NL2SQL_WALLET_PASSWORD") or None,
    )


def month_sequence(start_year: int, start_month: int, end_year: int, end_month: int) -> Iterable[tuple[int, int]]:
    year, month = start_year, start_month
    while (year, month) <= (end_year, end_month):
        yield year, month
        month += 1
        if month == 13:
            year += 1
            month = 1


def month_end_date(year: int, month: int) -> date:
    if month == 12:
        return date(year, month, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def fetch_employees(cur: oracledb.Cursor) -> list[Employee]:
    cur.execute(
        f"""
        SELECT employee_id, hire_date, termination_date, employment_status, employee_type,
               department, business_unit, country, region, salary_currency,
               annual_salary, fte
        FROM {EMPLOYEE_TABLE}
        WHERE annual_salary IS NOT NULL AND annual_salary > 0
        ORDER BY employee_id
        """
    )
    employees: list[Employee] = []
    for row in cur.fetchall():
        employees.append(
            Employee(
                employee_id=row[0],
                hire_date=row[1].date() if hasattr(row[1], "date") else row[1],
                termination_date=row[2].date() if row[2] and hasattr(row[2], "date") else row[2],
                employment_status=row[3],
                employee_type=row[4],
                department=row[5],
                business_unit=row[6],
                country=row[7],
                region=row[8],
                currency=row[9] or "USD",
                annual_salary=q(row[10]),
                fte=q(row[11]),
            )
        )
    return employees


def next_monthly_comp_id(cur: oracledb.Cursor) -> int:
    cur.execute(f"SELECT NVL(MAX(monthly_comp_id), 0) FROM {COMP_TABLE}")
    return int(cur.fetchone()[0] or 0)


def next_parent_comp_id(cur: oracledb.Cursor) -> int:
    cur.execute(f"SELECT NVL(MAX(comp_id), 0) FROM {PARENT_COMP_TABLE}")
    return int(cur.fetchone()[0] or 0)


def existing_grains(cur: oracledb.Cursor, table_name: str, start_year: int, end_year: int) -> set[tuple[str, int, int]]:
    cur.execute(
        f"""
        SELECT employee_id, payroll_year, payroll_month
        FROM {table_name}
        WHERE payroll_year BETWEEN :start_year AND :end_year
        """,
        start_year=start_year,
        end_year=end_year,
    )
    return {(row[0], int(row[1]), int(row[2])) for row in cur.fetchall()}


def writable_columns(cur: oracledb.Cursor, table_name: str) -> list[str]:
    cur.execute(
        """
        SELECT column_name
        FROM user_tab_cols
        WHERE table_name = :table_name AND virtual_column = 'NO'
        ORDER BY column_id
        """,
        table_name=table_name,
    )
    return [row[0] for row in cur.fetchall()]


def leave_months_for_employee(employee: Employee, months: list[tuple[int, int]], rnd: random.Random) -> set[tuple[int, int]]:
    if employee.employment_status != "ON_LEAVE":
        return set()
    eligible = [ym for ym in months if ym[0] == 2025]
    if not eligible:
        eligible = months
    if not eligible:
        return set()
    sample_size = min(len(eligible), rnd.randint(2, 4))
    return set(rnd.sample(eligible, sample_size))


def overtime_multiplier(employee: Employee, rnd: random.Random) -> Decimal:
    dept = (employee.department or "").lower()
    if any(key in dept for key in ("warehouse", "quality", "operations")):
        return q(rnd.uniform(0.01, 0.10))
    if employee.employee_type == "CONTRACTOR":
        return q(rnd.uniform(0.00, 0.05))
    return q(rnd.uniform(0.00, 0.03))


def bonus_multiplier(employee: Employee, year: int, month: int, rnd: random.Random) -> Decimal:
    dept = (employee.department or "").lower()
    business_unit = (employee.business_unit or "").lower()
    is_bonus_cycle = month in (3, 6, 9, 12)
    if not is_bonus_cycle and rnd.random() > 0.08:
        return q(0)
    if "sales" in business_unit or "marketing" in dept:
        return q(rnd.uniform(0.05, 0.30 if month == 12 else 0.18))
    if "finance" in dept or "product" in dept or "engineering" in dept:
        return q(rnd.uniform(0.03, 0.18 if month == 12 else 0.12))
    return q(rnd.uniform(0.00, 0.10 if month == 12 else 0.05))


def allowance_multiplier(employee: Employee, rnd: random.Random) -> Decimal:
    region = (employee.region or "").upper()
    if region in ("APAC", "EMEA", "MEA"):
        return q(rnd.uniform(0.01, 0.05))
    return q(rnd.uniform(0.01, 0.04))


def tax_rate(employee: Employee, rnd: random.Random) -> Decimal:
    country = (employee.country or "").upper()
    if country in ("UK", "GERMANY", "CANADA"):
        return q(rnd.uniform(0.17, 0.26))
    if country in ("JAPAN", "SINGAPORE", "UAE", "INDIA"):
        return q(rnd.uniform(0.10, 0.22))
    return q(rnd.uniform(0.14, 0.24))


def benefit_rate(employee: Employee, rnd: random.Random) -> Decimal:
    if employee.employee_type == "CONTRACTOR":
        return q(rnd.uniform(0.00, 0.02))
    if employee.employee_type == "INTERN":
        return q(rnd.uniform(0.01, 0.03))
    return q(rnd.uniform(0.025, 0.055))


def other_ded_rate(employee: Employee, rnd: random.Random) -> Decimal:
    if employee.employee_type == "PART_TIME":
        return q(rnd.uniform(0.002, 0.01))
    return q(rnd.uniform(0.003, 0.018))


def employer_tax_rate(employee: Employee, rnd: random.Random) -> Decimal:
    if employee.employee_type == "CONTRACTOR":
        return q(rnd.uniform(0.00, 0.03))
    return q(rnd.uniform(0.05, 0.11))


def employer_ben_rate(employee: Employee, rnd: random.Random) -> Decimal:
    if employee.employee_type == "CONTRACTOR":
        return q(rnd.uniform(0.00, 0.01))
    return q(rnd.uniform(0.02, 0.07))


def months_for_employee(employee: Employee, start_year: int, end_year: int) -> list[tuple[int, int]]:
    start = max((employee.hire_date.year, employee.hire_date.month), (start_year, 1))
    if employee.termination_date:
        end = min((employee.termination_date.year, employee.termination_date.month), (end_year, 12))
    else:
        end = (end_year, 12)
    if start > end:
        return []
    return list(month_sequence(start[0], start[1], end[0], end[1]))


def generate_rows(
    employees: list[Employee],
    start_year: int,
    end_year: int,
    seed: int,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    created_at = datetime.utcnow()

    for employee in employees:
        rnd = random.Random(f"{seed}:{employee.employee_id}")
        employment_months = months_for_employee(employee, start_year, end_year)
        leave_months = leave_months_for_employee(employee, employment_months, rnd)
        monthly_base = q(employee.annual_salary / Decimal("12"))

        for year, month in employment_months:
            pay_factor = Decimal("1.00")
            if (year, month) in leave_months:
                pay_factor = q(rnd.uniform(0.55, 0.80))
            elif employee.termination_date and (year, month) == (employee.termination_date.year, employee.termination_date.month):
                pay_factor = q(rnd.uniform(0.35, 0.85))
            elif employee.hire_date and (year, month) == (employee.hire_date.year, employee.hire_date.month):
                pay_factor = q(rnd.uniform(0.55, 1.00))

            base_pay = q(monthly_base * pay_factor)
            overtime_pay = q(monthly_base * overtime_multiplier(employee, rnd) * (Decimal("0.0") if (year, month) in leave_months else Decimal("1.0")))
            bonus_pay = q(monthly_base * bonus_multiplier(employee, year, month, rnd) * (Decimal("0.4") if (year, month) in leave_months else Decimal("1.0")))
            allowances = q(monthly_base * allowance_multiplier(employee, rnd))

            gross_pay = q(base_pay + overtime_pay + bonus_pay + allowances)
            tax_total = q(gross_pay * tax_rate(employee, rnd))
            benefits_total = q(gross_pay * benefit_rate(employee, rnd))
            other_ded = q(gross_pay * other_ded_rate(employee, rnd))
            deductions_total = q(tax_total + benefits_total + other_ded)
            net_pay = q(gross_pay - deductions_total)
            employer_tax = q(gross_pay * employer_tax_rate(employee, rnd))
            employer_ben = q(gross_pay * employer_ben_rate(employee, rnd))
            period_start = date(year, month, 1)
            period_end = month_end_date(year, month)
            pay_date = period_end + timedelta(days=5)
            rows.append(
                {
                    "EMPLOYEE_ID": employee.employee_id,
                    "PAYROLL_YEAR": year,
                    "PAYROLL_MONTH": month,
                    "PERIOD_NAME": f"{year:04d}-{month:02d}",
                    "PAY_PERIOD_START": period_start,
                    "PAY_PERIOD_END": period_end,
                    "PAY_DATE": pay_date,
                    "PAYROLL_COUNTRY": employee.country,
                    "PAY_CURRENCY": employee.currency,
                    "BUSINESS_UNIT": employee.business_unit,
                    "COUNTRY": employee.country,
                    "REGION": employee.region,
                    "BASE_PAY_TOTAL": base_pay,
                    "OVERTIME_PAY_TOTAL": overtime_pay,
                    "BONUS_PAY_TOTAL": bonus_pay,
                    "ALLOWANCES_TOTAL": allowances,
                    "TAX_TOTAL": tax_total,
                    "BENEFITS_TOTAL": benefits_total,
                    "OTHER_DED_TOTAL": other_ded,
                    "EMPLOYER_TAX_TOTAL": employer_tax,
                    "EMPLOYER_BEN_TOTAL": employer_ben,
                    "GROSS_PAY_TOTAL": gross_pay,
                    "DEDUCTIONS_TOTAL": deductions_total,
                    "NET_PAY_TOTAL": net_pay,
                    "PAY_STATUS": "PAID",
                    "SOURCE_SYSTEM": "PAYROLL_SYNTH",
                    "CREATED_AT": created_at,
                    "UPDATED_AT": created_at,
                }
            )
    return rows


def build_parent_rows(
    rows: list[dict[str, object]],
    parent_existing: set[tuple[str, int, int]],
    next_parent_id: int,
) -> list[dict[str, object]]:
    parent_rows: list[dict[str, object]] = []
    for row in rows:
        grain = (str(row["EMPLOYEE_ID"]), int(row["PAYROLL_YEAR"]), int(row["PAYROLL_MONTH"]))
        if grain in parent_existing:
            continue
        next_parent_id += 1
        parent_rows.append(
            {
                "COMP_ID": next_parent_id,
                "EMPLOYEE_ID": row["EMPLOYEE_ID"],
                "PAYROLL_YEAR": row["PAYROLL_YEAR"],
                "PAYROLL_MONTH": row["PAYROLL_MONTH"],
                "PAY_PERIOD_START": row["PAY_PERIOD_START"],
                "PAY_PERIOD_END": row["PAY_PERIOD_END"],
                "PAY_DATE": row["PAY_DATE"],
                "PAYROLL_COUNTRY": row["PAYROLL_COUNTRY"],
                "BUSINESS_UNIT": row["BUSINESS_UNIT"],
                "PAY_CURRENCY": row["PAY_CURRENCY"],
                "BASE_PAY": row["BASE_PAY_TOTAL"],
                "OVERTIME_PAY": row["OVERTIME_PAY_TOTAL"],
                "BONUS_PAY": row["BONUS_PAY_TOTAL"],
                "ALLOWANCES_PAY": row["ALLOWANCES_TOTAL"],
                "TAX_DEDUCTION": row["TAX_TOTAL"],
                "BENEFITS_DEDUCTION": row["BENEFITS_TOTAL"],
                "OTHER_DEDUCTION": row["OTHER_DED_TOTAL"],
                "EMPLOYER_TAX": row["EMPLOYER_TAX_TOTAL"],
                "EMPLOYER_BENEFITS": row["EMPLOYER_BEN_TOTAL"],
                "GROSS_PAY": row["GROSS_PAY_TOTAL"],
                "TOTAL_DEDUCTIONS": row["DEDUCTIONS_TOTAL"],
                "NET_PAY": row["NET_PAY_TOTAL"],
                "PAY_STATUS": row["PAY_STATUS"],
                "CREATED_AT": row["CREATED_AT"],
                "UPDATED_AT": row["UPDATED_AT"],
            }
        )
    return parent_rows


def build_detail_rows(
    rows: list[dict[str, object]],
    detail_existing: set[tuple[str, int, int]],
    next_detail_id: int,
) -> list[dict[str, object]]:
    detail_rows: list[dict[str, object]] = []
    for row in rows:
        grain = (str(row["EMPLOYEE_ID"]), int(row["PAYROLL_YEAR"]), int(row["PAYROLL_MONTH"]))
        if grain in detail_existing:
            continue
        next_detail_id += 1
        detail_rows.append({"MONTHLY_COMP_ID": next_detail_id, **row})
    return detail_rows


def insert_rows(parent_rows: list[dict[str, object]], detail_rows: list[dict[str, object]], commit: bool) -> None:
    if not parent_rows and not detail_rows:
        print("NO_ROWS_TO_INSERT")
        return
    conn = get_connection()
    try:
        cur = conn.cursor()
        if parent_rows:
            parent_columns = writable_columns(cur, PARENT_COMP_TABLE)
            parent_bind_names = ", ".join(f":{idx + 1}" for idx in range(len(parent_columns)))
            parent_sql = f"INSERT INTO {PARENT_COMP_TABLE} ({', '.join(parent_columns)}) VALUES ({parent_bind_names})"
            parent_data = [tuple(row.get(col) for col in parent_columns) for row in parent_rows]
            cur.executemany(parent_sql, parent_data)

        if detail_rows:
            detail_columns = writable_columns(cur, COMP_TABLE)
            detail_bind_names = ", ".join(f":{idx + 1}" for idx in range(len(detail_columns)))
            detail_sql = f"INSERT INTO {COMP_TABLE} ({', '.join(detail_columns)}) VALUES ({detail_bind_names})"
            detail_data = [tuple(row.get(col) for col in detail_columns) for row in detail_rows]
            cur.executemany(detail_sql, detail_data)

        if commit:
            conn.commit()
        else:
            conn.rollback()

        for table_name, label in ((PARENT_COMP_TABLE, "PARENT_YEAR_COUNTS"), (COMP_TABLE, "DETAIL_YEAR_COUNTS")):
            cur.execute(
                f"""
                SELECT payroll_year, COUNT(*)
                FROM {table_name}
                WHERE payroll_year IN (2024, 2025)
                GROUP BY payroll_year
                ORDER BY payroll_year
                """
            )
            print(label)
            for year, count in cur.fetchall():
                print(f"{year}\t{count}")
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed monthly payroll rows into AI_HR_MONTHLY_COMPENSATION_V.")
    parser.add_argument("--start-year", type=int, default=2024)
    parser.add_argument("--end-year", type=int, default=2025)
    parser.add_argument("--seed", type=int, default=20260319)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    conn = get_connection()
    try:
        cur = conn.cursor()
        employees = fetch_employees(cur)
        parent_existing = existing_grains(cur, PARENT_COMP_TABLE, args.start_year, args.end_year)
        detail_existing = existing_grains(cur, COMP_TABLE, args.start_year, args.end_year)
        next_parent_id = next_parent_comp_id(cur)
        next_detail_id = next_monthly_comp_id(cur)
    finally:
        conn.close()

    rows = generate_rows(employees, args.start_year, args.end_year, args.seed)
    parent_rows = build_parent_rows(rows, parent_existing, next_parent_id)
    detail_rows = build_detail_rows(rows, detail_existing, next_detail_id)
    print(f"EMPLOYEE_COUNT\t{len(employees)}")
    print(f"GENERATED_PARENT_ROWS\t{len(parent_rows)}")
    print(f"GENERATED_DETAIL_ROWS\t{len(detail_rows)}")
    print("PREVIEW")
    for row in detail_rows[:5]:
        print(
            "\t".join(
                str(row[key]) if row[key] is not None else ""
                for key in (
                    "MONTHLY_COMP_ID",
                    "EMPLOYEE_ID",
                    "PERIOD_NAME",
                    "PAY_CURRENCY",
                    "BASE_PAY_TOTAL",
                    "BONUS_PAY_TOTAL",
                    "GROSS_PAY_TOTAL",
                    "NET_PAY_TOTAL",
                )
            )
        )
    insert_rows(parent_rows, detail_rows, commit=not args.dry_run)
    print("COMMITTED" if not args.dry_run else "ROLLED_BACK")


if __name__ == "__main__":
    main()
