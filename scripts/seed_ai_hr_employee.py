#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import oracledb
from dotenv import load_dotenv


TABLE_NAME = "AI_HR_EMPLOYEE_V"


@dataclass(frozen=True)
class Office:
    location_code: str
    location_name: str
    city: str
    state: str
    country: str
    region: str
    currency: str


@dataclass(frozen=True)
class Manager:
    employee_id: str
    name: str
    department: str
    business_unit: str
    cost_center: str
    office: Office


OFFICES = [
    Office("AUS-HQ", "Austin Headquarters", "Austin", "Texas", "USA", "North America", "USD"),
    Office("SJC-ENG", "San Jose Engineering Hub", "San Jose", "California", "USA", "North America", "USD"),
    Office("PHX-MFG", "Phoenix Manufacturing Campus", "Phoenix", "Arizona", "USA", "North America", "USD"),
    Office("LON-HR", "London People Center", "London", "England", "UK", "EMEA", "GBP"),
    Office("DXB-SLS", "Dubai Commercial Office", "Dubai", "Dubai", "UAE", "MEA", "AED"),
    Office("TKY-MKT", "Tokyo Growth Studio", "Tokyo", "Tokyo", "Japan", "APAC", "JPY"),
    Office("BLR-OPS", "Bengaluru Operations Center", "Bengaluru", "Karnataka", "India", "APAC", "INR"),
    Office("SGP-ANL", "Singapore Analytics Hub", "Singapore", "Singapore", "Singapore", "APAC", "SGD"),
    Office("TOR-FIN", "Toronto Finance Center", "Toronto", "Ontario", "Canada", "North America", "CAD"),
    Office("BER-PRD", "Berlin Product Lab", "Berlin", "Berlin", "Germany", "EMEA", "EUR"),
]


MANAGERS = [
    Manager("E21001", "Ravi Mehta", "Engineering", "IT", "CC-IT-100", OFFICES[1]),
    Manager("E21002", "Sofia Lopez", "Quality", "Manufacturing", "CC-MFG-220", OFFICES[2]),
    Manager("E21003", "Kiran Patel", "Finance", "Finance", "CC-FIN-310", OFFICES[8]),
    Manager("E21004", "Emma Brown", "HR", "HR", "CC-HR-410", OFFICES[3]),
    Manager("E21005", "Liam OConnor", "Sales", "Sales", "CC-SLS-510", OFFICES[4]),
    Manager("E21006", "Haruto Sato", "Marketing", "Marketing", "CC-MKT-610", OFFICES[5]),
    Manager("E21007", "Daniel Chen", "Operations Analytics", "Operations", "CC-OPS-710", OFFICES[7]),
    Manager("E21008", "Asha Kumar", "Warehouse", "Operations", "CC-OPS-720", OFFICES[6]),
    Manager("E21009", "Marta Novak", "Product", "IT", "CC-IT-120", OFFICES[9]),
]


FIRST_NAMES = [
    "Aarav", "Aditi", "Amara", "Anika", "Arjun", "Camila", "Daniel", "Diego", "Elena", "Ethan",
    "Fatima", "Hana", "Ishaan", "Jia", "Kavya", "Keiko", "Laila", "Luca", "Maya", "Mina",
    "Noah", "Nora", "Omar", "Priya", "Rina", "Sanjay", "Sara", "Tariq", "Yuki", "Zara",
    "Mei", "Luis", "Neha", "Oliver", "Sofia", "Rahul", "Leah", "Kenji", "Amina", "Mateo",
]

LAST_NAMES = [
    "Brown", "Chen", "Das", "Fernandes", "Garcia", "Gomez", "Gupta", "Hassan", "Iyer", "Johnson",
    "Khan", "Kim", "Kumar", "Lopez", "Martinez", "Mehta", "Nguyen", "Novak", "Patel", "Quinn",
    "Rodriguez", "Sato", "Singh", "Tanaka", "Thomas", "Williams", "Wong", "Yamada", "Zhang", "Ali",
]

GENDERS = ["Female", "Male", "Non-Binary"]

JOB_FAMILIES = [
    ("ENG", "Software Engineer", "Engineering", "IT", "CC-IT-100"),
    ("ENG", "Senior Software Engineer", "Engineering", "IT", "CC-IT-100"),
    ("PRD", "Product Manager", "Product", "IT", "CC-IT-120"),
    ("ANA", "Analytics Engineer", "Operations Analytics", "Operations", "CC-OPS-710"),
    ("OPS", "Operations Analyst", "Operations Analytics", "Operations", "CC-OPS-710"),
    ("WHS", "Warehouse Supervisor", "Warehouse", "Operations", "CC-OPS-720"),
    ("FIN", "Financial Analyst", "Finance", "Finance", "CC-FIN-310"),
    ("ACC", "Senior Accountant", "Finance", "Finance", "CC-FIN-320"),
    ("HR", "HR Business Partner", "HR", "HR", "CC-HR-410"),
    ("MKT", "Marketing Strategist", "Marketing", "Marketing", "CC-MKT-610"),
    ("SLS", "Account Executive", "Sales", "Sales", "CC-SLS-510"),
    ("QTY", "Quality Engineer", "Quality", "Manufacturing", "CC-MFG-220"),
]

GRADES = ["IC1", "IC2", "IC3", "IC4", "M1"]
WORKER_LEVELS = ["Entry", "Intermediate", "Advanced", "Lead"]
EMPLOYEE_TYPES = ["FULL_TIME", "PART_TIME", "CONTRACTOR", "INTERN"]
STATUS_WEIGHTS = [("ACTIVE", 0.72), ("ON_LEAVE", 0.08), ("INACTIVE", 0.14), ("TERMINATED", 0.06)]


def weighted_choice(items: list[tuple[str, float]], rnd: random.Random) -> str:
    total = sum(weight for _, weight in items)
    pick = rnd.uniform(0, total)
    upto = 0.0
    for value, weight in items:
        upto += weight
        if upto >= pick:
            return value
    return items[-1][0]


def load_env() -> None:
    env_path = Path.cwd() / ".env.nl2sql"
    load_dotenv(env_path)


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


def next_identifiers(cur: oracledb.Cursor) -> tuple[int, int]:
    cur.execute(
        """
        SELECT
          NVL(MAX(TO_NUMBER(REGEXP_SUBSTR(employee_id, '\\d+'))), 10000),
          NVL(MAX(TO_NUMBER(REGEXP_SUBSTR(person_number, '\\d+'))), 0)
        FROM AI_HR_EMPLOYEE_V
        """
    )
    emp_num, person_num = cur.fetchone()
    return int(emp_num), int(person_num)


def writable_columns(cur: oracledb.Cursor) -> list[str]:
    cur.execute(
        """
        SELECT column_name
        FROM user_tab_cols
        WHERE table_name = :table_name AND virtual_column = 'NO'
        ORDER BY column_id
        """,
        table_name=TABLE_NAME,
    )
    return [row[0] for row in cur.fetchall()]


def pick_manager(job_department: str, job_business_unit: str, rnd: random.Random) -> Manager:
    exact = [m for m in MANAGERS if m.department == job_department or m.business_unit == job_business_unit]
    if exact:
        return rnd.choice(exact)
    return rnd.choice(MANAGERS)


def salary_for(job_title: str, employee_type: str, currency: str, rnd: random.Random) -> Decimal:
    usd_ranges = {
        "Software Engineer": (95000, 135000),
        "Senior Software Engineer": (135000, 190000),
        "Product Manager": (120000, 170000),
        "Analytics Engineer": (100000, 145000),
        "Operations Analyst": (70000, 98000),
        "Warehouse Supervisor": (65000, 92000),
        "Financial Analyst": (85000, 125000),
        "Senior Accountant": (90000, 128000),
        "HR Business Partner": (88000, 122000),
        "Marketing Strategist": (82000, 118000),
        "Account Executive": (95000, 180000),
        "Quality Engineer": (90000, 132000),
    }
    fx = {
        "USD": 1.0,
        "GBP": 0.79,
        "AED": 3.67,
        "JPY": 149.0,
        "INR": 83.0,
        "SGD": 1.35,
        "CAD": 1.34,
        "EUR": 0.92,
    }
    low, high = usd_ranges[job_title]
    base = rnd.randint(low, high)
    if employee_type == "PART_TIME":
        base = int(base * rnd.uniform(0.45, 0.7))
    elif employee_type == "INTERN":
        base = int(base * rnd.uniform(0.35, 0.5))
    elif employee_type == "CONTRACTOR":
        base = int(base * rnd.uniform(0.8, 1.25))
    amount = Decimal(str(round(base * fx[currency], 2)))
    return amount


def generate_rows(count: int, seed: int) -> list[dict[str, object]]:
    rnd = random.Random(seed)
    today = date.today()
    now = datetime.utcnow()
    rows: list[dict[str, object]] = []

    conn = get_connection()
    try:
        cur = conn.cursor()
        last_emp_num, last_person_num = next_identifiers(cur)
        cur.close()
    finally:
        conn.close()

    used_names: set[str] = set()
    for _ in range(count):
        while True:
            first = rnd.choice(FIRST_NAMES)
            last = rnd.choice(LAST_NAMES)
            display_name = f"{first} {last}"
            if display_name not in used_names:
                used_names.add(display_name)
                break

        job_code_prefix, job_title, department, business_unit, cost_center = rnd.choice(JOB_FAMILIES)
        office = rnd.choice(OFFICES)
        manager = pick_manager(department, business_unit, rnd)
        employee_type = rnd.choices(EMPLOYEE_TYPES, weights=[0.68, 0.12, 0.12, 0.08], k=1)[0]
        employment_status = weighted_choice(STATUS_WEIGHTS, rnd)

        last_emp_num += 1
        last_person_num += 1
        employee_id = f"E{last_emp_num:05d}"
        person_number = f"P-{last_person_num:04d}"

        age_years = rnd.randint(21, 61)
        dob = today - timedelta(days=365 * age_years + rnd.randint(0, 364))

        hire_start = date(2015, 1, 1)
        hire_delta = (today - hire_start).days - 90
        hire_date = hire_start + timedelta(days=rnd.randint(0, max(hire_delta, 1)))

        termination_date = None
        if employment_status in ("TERMINATED", "INACTIVE"):
            end_window = max((today - hire_date).days - 30, 30)
            termination_date = hire_date + timedelta(days=rnd.randint(30, end_window))
        elif employment_status == "ON_LEAVE" and rnd.random() < 0.15:
            employment_status = "ACTIVE"

        if employee_type == "PART_TIME":
            fte = Decimal(str(rnd.choice([0.50, 0.60, 0.75, 0.80])))
        elif employee_type == "INTERN":
            fte = Decimal(str(rnd.choice([0.50, 0.75, 1.00])))
        elif employee_type == "CONTRACTOR":
            fte = Decimal(str(rnd.choice([1.00, 1.20])))
        else:
            fte = Decimal("1.00")

        annual_salary = salary_for(job_title, employee_type, office.currency, rnd)
        grade = rnd.choice(GRADES if employee_type != "INTERN" else ["IC1", "IC2"])
        worker_level = rnd.choice(WORKER_LEVELS if grade != "M1" else ["Lead"])
        gender = rnd.choice(GENDERS)
        email = f"{first.lower()}.{last.lower()}.{employee_id.lower()}@synthetic.example.com"
        phone = f"+1-555-{rnd.randint(100, 999):03d}-{rnd.randint(1000, 9999):04d}"
        job_code = f"{job_code_prefix}-{rnd.randint(100, 999)}"

        rows.append(
            {
                "EMPLOYEE_ID": employee_id,
                "PERSON_NUMBER": person_number,
                "FIRST_NAME": first,
                "LAST_NAME": last,
                "DISPLAY_NAME": display_name,
                "EMAIL": email,
                "PHONE": phone,
                "GENDER": gender,
                "DATE_OF_BIRTH": dob,
                "HIRE_DATE": hire_date,
                "TERMINATION_DATE": termination_date,
                "EMPLOYMENT_STATUS": employment_status,
                "EMPLOYEE_TYPE": employee_type,
                "JOB_CODE": job_code,
                "JOB_TITLE": job_title,
                "GRADE": grade,
                "WORKER_LEVEL": worker_level,
                "MANAGER_ID": manager.employee_id,
                "MANAGER_NAME": manager.name,
                "DEPARTMENT": department,
                "COST_CENTER": cost_center,
                "BUSINESS_UNIT": business_unit,
                "LOCATION_CODE": office.location_code,
                "LOCATION_NAME": office.location_name,
                "CITY": office.city,
                "STATE": office.state,
                "COUNTRY": office.country,
                "REGION": office.region,
                "FTE": fte,
                "SALARY_CURRENCY": office.currency,
                "ANNUAL_SALARY": annual_salary,
                "CREATED_AT": now,
                "UPDATED_AT": now,
            }
        )
    return rows


def insert_rows(rows: list[dict[str, object]], commit: bool) -> None:
    conn = get_connection()
    try:
        cur = conn.cursor()
        columns = writable_columns(cur)
        bind_names = ", ".join(f":{idx + 1}" for idx in range(len(columns)))
        sql = f"INSERT INTO {TABLE_NAME} ({', '.join(columns)}) VALUES ({bind_names})"
        data = [tuple(row[col] for col in columns) for row in rows]
        cur.executemany(sql, data)
        if commit:
            conn.commit()
        else:
            conn.rollback()
        cur.execute(
            """
            SELECT employment_status, COUNT(*)
            FROM AI_HR_EMPLOYEE_V
            GROUP BY employment_status
            ORDER BY employment_status
            """
        )
        print("STATUS_COUNTS")
        for status, count in cur.fetchall():
            print(f"{status}\t{count}")
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed synthetic employees into AI_HR_EMPLOYEE_V.")
    parser.add_argument("--count", type=int, default=48, help="How many synthetic rows to append.")
    parser.add_argument("--seed", type=int, default=20260319, help="Random seed for reproducibility.")
    parser.add_argument("--dry-run", action="store_true", help="Generate and validate rows without committing.")
    args = parser.parse_args()

    rows = generate_rows(args.count, args.seed)
    print(f"GENERATED_ROWS\t{len(rows)}")
    print("PREVIEW")
    for row in rows[:5]:
        print(
            "\t".join(
                str(row[key]) if row[key] is not None else ""
                for key in ("EMPLOYEE_ID", "DISPLAY_NAME", "EMPLOYMENT_STATUS", "EMPLOYEE_TYPE", "DEPARTMENT", "COUNTRY", "FTE", "ANNUAL_SALARY")
            )
        )
    insert_rows(rows, commit=not args.dry_run)
    print("COMMITTED" if not args.dry_run else "ROLLED_BACK")


if __name__ == "__main__":
    main()
