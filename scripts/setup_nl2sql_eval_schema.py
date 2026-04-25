#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import oracledb
from dotenv import load_dotenv


TWOPLACES = Decimal("0.01")
SEED = 20260417
PAYROLL_START = date(2024, 1, 1)
PAYROLL_END = date(2026, 3, 31)
INVENTORY_START = date(2025, 1, 1)
INVENTORY_END = date(2026, 3, 31)


def q(value: Decimal | float | int | str) -> Decimal:
    if isinstance(value, Decimal):
        return value.quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    return Decimal(str(value)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def daterange(start: date, end: date) -> list[date]:
    current = start
    values: list[date] = []
    while current <= end:
        values.append(current)
        current += timedelta(days=1)
    return values


def month_starts(start: date, end: date) -> list[date]:
    current = date(start.year, start.month, 1)
    values: list[date] = []
    while current <= end:
        values.append(current)
        if current.month == 12:
            current = date(current.year + 1, 1, 1)
        else:
            current = date(current.year, current.month + 1, 1)
    return values


def month_end(value: date) -> date:
    if value.month == 12:
        return date(value.year, 12, 31)
    return date(value.year, value.month + 1, 1) - timedelta(days=1)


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


@dataclass(frozen=True)
class LocationSpec:
    location_id: int
    location_code: str
    location_name: str
    city: str
    state_province: str
    country_code: str
    country_name: str
    region_name: str
    timezone_name: str
    employment_market: str
    currency_code: str
    is_hub_flag: str


@dataclass(frozen=True)
class DepartmentSpec:
    department_id: int
    department_code: str
    department_name: str
    business_unit: str
    function_group: str
    cost_center: str
    executive_name: str
    home_location_code: str
    annual_budget_usd: Decimal
    workforce_weight: int


@dataclass(frozen=True)
class SupplierSpec:
    supplier_id: int
    supplier_code: str
    supplier_name: str
    supplier_category: str
    supplier_tier: str
    supplier_status: str
    country_name: str
    region_name: str
    preferred_flag: str
    risk_level: str
    category_manager: str
    payment_terms_days: int
    lead_time_days: int
    quality_rating: Decimal


@dataclass(frozen=True)
class WarehouseSpec:
    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    city: str
    state_province: str
    country_name: str
    region_name: str
    warehouse_type: str
    service_level_target_pct: Decimal
    storage_capacity_units: int
    temperature_control_flag: str


LOCATION_SPECS = [
    LocationSpec(1, "AUS-HQ", "Austin Headquarters", "Austin", "Texas", "US", "United States", "North America", "America/Chicago", "Primary Market", "USD", "Y"),
    LocationSpec(2, "SJC-ENG", "San Jose Product Campus", "San Jose", "California", "US", "United States", "North America", "America/Los_Angeles", "Primary Market", "USD", "Y"),
    LocationSpec(3, "BER-SLS", "Berlin Commercial Center", "Berlin", "Berlin", "DE", "Germany", "EMEA", "Europe/Berlin", "Growth Market", "EUR", "N"),
    LocationSpec(4, "LON-CORP", "London Corporate Office", "London", "England", "GB", "United Kingdom", "EMEA", "Europe/London", "Primary Market", "GBP", "N"),
    LocationSpec(5, "BLR-OPS", "Bengaluru Operations Hub", "Bengaluru", "Karnataka", "IN", "India", "APAC", "Asia/Kolkata", "Growth Market", "INR", "Y"),
    LocationSpec(6, "SGP-SCM", "Singapore Supply Chain Hub", "Singapore", "Singapore", "SG", "Singapore", "APAC", "Asia/Singapore", "Regional Hub", "SGD", "Y"),
    LocationSpec(7, "MEX-PLT", "Monterrey Manufacturing Plant", "Monterrey", "Nuevo Leon", "MX", "Mexico", "Latin America", "America/Monterrey", "Regional Hub", "MXN", "Y"),
    LocationSpec(8, "TOR-FIN", "Toronto Shared Services Center", "Toronto", "Ontario", "CA", "Canada", "North America", "America/Toronto", "Primary Market", "CAD", "N"),
]


DEPARTMENT_SPECS = [
    DepartmentSpec(10, "ENG", "Engineering", "Product and Technology", "Product Delivery", "CC-100", "Alicia Stone", "SJC-ENG", q("22000000"), 22),
    DepartmentSpec(20, "PRD", "Product Management", "Product and Technology", "Product Delivery", "CC-110", "Alicia Stone", "SJC-ENG", q("9500000"), 10),
    DepartmentSpec(30, "FIN", "Finance", "Corporate Services", "Corporate Functions", "CC-200", "Marcus Lee", "TOR-FIN", q("6800000"), 9),
    DepartmentSpec(40, "HR", "Human Resources", "Corporate Services", "Corporate Functions", "CC-210", "Marcus Lee", "LON-CORP", q("5200000"), 9),
    DepartmentSpec(50, "SAL", "Sales", "Commercial", "Revenue Operations", "CC-300", "Nina Alvarez", "BER-SLS", q("14000000"), 18),
    DepartmentSpec(60, "CSS", "Customer Success", "Commercial", "Revenue Operations", "CC-320", "Nina Alvarez", "AUS-HQ", q("7400000"), 12),
    DepartmentSpec(70, "PRC", "Procurement", "Supply Chain", "Operations", "CC-400", "Jonah Patel", "SGP-SCM", q("5600000"), 10),
    DepartmentSpec(80, "MFG", "Manufacturing Operations", "Supply Chain", "Operations", "CC-410", "Jonah Patel", "MEX-PLT", q("13200000"), 18),
    DepartmentSpec(90, "LOG", "Logistics", "Supply Chain", "Operations", "CC-420", "Jonah Patel", "SGP-SCM", q("8600000"), 14),
    DepartmentSpec(100, "QTY", "Quality Assurance", "Supply Chain", "Operations", "CC-430", "Jonah Patel", "MEX-PLT", q("6100000"), 12),
]


WAREHOUSE_SPECS = [
    WarehouseSpec(1, "AUS-DC", "Austin Distribution Center", "Austin", "Texas", "United States", "North America", "Distribution Center", q("98.50"), 180000, "N"),
    WarehouseSpec(2, "TOR-RET", "Toronto Regional Warehouse", "Toronto", "Ontario", "Canada", "North America", "Distribution Center", q("97.80"), 120000, "N"),
    WarehouseSpec(3, "BER-EMEA", "Berlin EMEA Hub", "Berlin", "Berlin", "Germany", "EMEA", "Distribution Center", q("97.20"), 110000, "N"),
    WarehouseSpec(4, "SGP-APAC", "Singapore APAC Hub", "Singapore", "Singapore", "Singapore", "APAC", "Regional Hub", q("98.90"), 140000, "Y"),
    WarehouseSpec(5, "MEX-PLT", "Monterrey Plant Warehouse", "Monterrey", "Nuevo Leon", "Mexico", "Latin America", "Plant Warehouse", q("96.40"), 210000, "N"),
    WarehouseSpec(6, "BLR-3PL", "Bengaluru 3PL Fulfillment Center", "Bengaluru", "Karnataka", "India", "APAC", "3PL", q("95.80"), 90000, "N"),
]


SUPPLIER_SPECS = [
    SupplierSpec(1, "SUP-1001", "Apex Motion Components", "Mechanical Components", "Tier 1", "ACTIVE", "Germany", "EMEA", "Y", "LOW", "Olivia Hart", 45, 28, q("4.70")),
    SupplierSpec(2, "SUP-1002", "BlueWave Circuit Works", "Electronics", "Tier 1", "ACTIVE", "Taiwan", "APAC", "Y", "LOW", "Olivia Hart", 60, 32, q("4.82")),
    SupplierSpec(3, "SUP-1003", "Crown Packaging Global", "Packaging", "Tier 2", "ACTIVE", "United States", "North America", "Y", "LOW", "Mason Reed", 30, 14, q("4.55")),
    SupplierSpec(4, "SUP-1004", "Delta Sensors Pte", "Electronics", "Tier 1", "ACTIVE", "Singapore", "APAC", "Y", "LOW", "Olivia Hart", 45, 18, q("4.76")),
    SupplierSpec(5, "SUP-1005", "EverPeak Industrial Plastics", "Packaging", "Tier 2", "ACTIVE", "Mexico", "Latin America", "N", "MEDIUM", "Mason Reed", 30, 21, q("4.18")),
    SupplierSpec(6, "SUP-1006", "Frontier Alloy Systems", "Mechanical Components", "Tier 1", "ACTIVE", "United States", "North America", "Y", "LOW", "Olivia Hart", 45, 20, q("4.62")),
    SupplierSpec(7, "SUP-1007", "GreenRoute Logistics", "Freight Services", "Tier 1", "ACTIVE", "Netherlands", "EMEA", "Y", "LOW", "Tessa Morgan", 30, 10, q("4.43")),
    SupplierSpec(8, "SUP-1008", "HarborChem Materials", "Chemicals", "Tier 2", "ACTIVE", "Japan", "APAC", "N", "MEDIUM", "Mason Reed", 60, 34, q("4.22")),
    SupplierSpec(9, "SUP-1009", "Ion Battery Technologies", "Energy Storage", "Tier 1", "ACTIVE", "South Korea", "APAC", "Y", "MEDIUM", "Olivia Hart", 45, 36, q("4.58")),
    SupplierSpec(10, "SUP-1010", "Jade Precision Metals", "Mechanical Components", "Tier 2", "ACTIVE", "China", "APAC", "N", "MEDIUM", "Olivia Hart", 60, 42, q("4.05")),
    SupplierSpec(11, "SUP-1011", "Keystone Fasteners", "Mechanical Components", "Tier 2", "ACTIVE", "Canada", "North America", "N", "LOW", "Mason Reed", 45, 16, q("4.31")),
    SupplierSpec(12, "SUP-1012", "Luma Optics GmbH", "Electronics", "Tier 1", "ACTIVE", "Germany", "EMEA", "Y", "LOW", "Olivia Hart", 45, 26, q("4.81")),
    SupplierSpec(13, "SUP-1013", "Meridian Corrugate", "Packaging", "Tier 2", "ACTIVE", "India", "APAC", "N", "MEDIUM", "Mason Reed", 30, 19, q("4.12")),
    SupplierSpec(14, "SUP-1014", "NorthRiver Process Valves", "Mechanical Components", "Tier 1", "ACTIVE", "United Kingdom", "EMEA", "Y", "LOW", "Olivia Hart", 45, 24, q("4.64")),
    SupplierSpec(15, "SUP-1015", "Orchid Semiconductor Labs", "Electronics", "Tier 1", "ACTIVE", "Malaysia", "APAC", "Y", "MEDIUM", "Olivia Hart", 60, 39, q("4.39")),
    SupplierSpec(16, "SUP-1016", "Pioneer Cooling Solutions", "Energy Storage", "Tier 2", "ACTIVE", "United States", "North America", "N", "LOW", "Tessa Morgan", 45, 22, q("4.28")),
    SupplierSpec(17, "SUP-1017", "Quantum Drives Mexico", "Mechanical Components", "Tier 1", "ACTIVE", "Mexico", "Latin America", "Y", "LOW", "Olivia Hart", 45, 18, q("4.57")),
    SupplierSpec(18, "SUP-1018", "Redwood Specialty Resins", "Chemicals", "Tier 2", "ACTIVE", "Canada", "North America", "N", "MEDIUM", "Mason Reed", 60, 27, q("4.09")),
    SupplierSpec(19, "SUP-1019", "Summit Global Freight", "Freight Services", "Tier 1", "ACTIVE", "Singapore", "APAC", "Y", "LOW", "Tessa Morgan", 30, 8, q("4.47")),
    SupplierSpec(20, "SUP-1020", "Trident Wire Harness", "Electronics", "Tier 2", "ACTIVE", "Thailand", "APAC", "N", "HIGH", "Olivia Hart", 60, 44, q("3.88")),
    SupplierSpec(21, "SUP-1021", "Unity Medical Polymers", "Packaging", "Tier 2", "ACTIVE", "Ireland", "EMEA", "N", "LOW", "Mason Reed", 45, 23, q("4.33")),
    SupplierSpec(22, "SUP-1022", "Vertex Servo Systems", "Mechanical Components", "Tier 1", "ACTIVE", "Japan", "APAC", "Y", "LOW", "Olivia Hart", 45, 29, q("4.71")),
    SupplierSpec(23, "SUP-1023", "WestBridge Paper Supply", "Packaging", "Tier 2", "ACTIVE", "United States", "North America", "N", "LOW", "Mason Reed", 30, 12, q("4.24")),
    SupplierSpec(24, "SUP-1024", "Zenith Power Cells", "Energy Storage", "Tier 1", "PROBATION", "China", "APAC", "N", "HIGH", "Olivia Hart", 60, 48, q("3.74")),
]


FX_TO_LOCAL = {
    "USD": Decimal("1.00"),
    "EUR": Decimal("0.92"),
    "GBP": Decimal("0.79"),
    "INR": Decimal("83.00"),
    "SGD": Decimal("1.35"),
    "CAD": Decimal("1.34"),
    "MXN": Decimal("16.80"),
}


FIRST_NAMES = [
    "Aarav", "Aditi", "Aisha", "Alex", "Amelia", "Anika", "Arjun", "Brandon", "Camila", "Chloe",
    "Daniel", "Diego", "Ethan", "Fatima", "Grace", "Hana", "Haruto", "Ivy", "Jia", "Jonah",
    "Kavya", "Lena", "Luca", "Maya", "Mateo", "Mina", "Neha", "Noah", "Nora", "Omar",
    "Priya", "Rafael", "Rina", "Sanjay", "Sara", "Tariq", "Uma", "Victor", "Yuki", "Zara",
]

LAST_NAMES = [
    "Alvarez", "Brown", "Chen", "Das", "Fernandes", "Garcia", "Gupta", "Hart", "Iyer", "Khan",
    "Kim", "Kumar", "Lee", "Lopez", "Mehta", "Miller", "Morgan", "Nguyen", "Novak", "Patel",
    "Quinn", "Reed", "Sato", "Singh", "Stone", "Tanaka", "Taylor", "Thomas", "Wong", "Zhang",
]


DEPARTMENT_ROLE_CATALOG: dict[str, dict[str, Any]] = {
    "ENG": {
        "head": ("Director of Engineering", "Engineering Leadership", "Director", 185000, 230000),
        "manager_roles": [
            ("Engineering Manager", "Engineering", "Manager", 145000, 185000),
            ("QA Manager", "Quality Engineering", "Manager", 138000, 172000),
        ],
        "individual_roles": [
            ("Software Engineer", "Engineering", "IC2", 98000, 132000),
            ("Senior Software Engineer", "Engineering", "IC3", 128000, 168000),
            ("Data Engineer", "Data Platform", "IC3", 118000, 156000),
            ("QA Engineer", "Quality Engineering", "IC2", 90000, 124000),
            ("Site Reliability Engineer", "Cloud Operations", "IC3", 125000, 166000),
        ],
    },
    "PRD": {
        "head": ("Director of Product Management", "Product Leadership", "Director", 175000, 220000),
        "manager_roles": [
            ("Group Product Manager", "Product Management", "Manager", 150000, 185000),
        ],
        "individual_roles": [
            ("Product Manager", "Product Management", "IC3", 125000, 160000),
            ("Senior Product Manager", "Product Management", "IC4", 148000, 182000),
            ("Product Analyst", "Product Operations", "IC2", 95000, 122000),
            ("UX Researcher", "User Research", "IC3", 104000, 136000),
        ],
    },
    "FIN": {
        "head": ("Director of Finance", "Finance Leadership", "Director", 165000, 205000),
        "manager_roles": [
            ("Finance Manager", "FP&A", "Manager", 126000, 158000),
            ("Accounting Manager", "Accounting", "Manager", 124000, 156000),
        ],
        "individual_roles": [
            ("Financial Analyst", "FP&A", "IC2", 86000, 110000),
            ("Senior Financial Analyst", "FP&A", "IC3", 98000, 126000),
            ("Senior Accountant", "Accounting", "IC3", 92000, 118000),
            ("Treasury Analyst", "Treasury", "IC2", 88000, 112000),
        ],
    },
    "HR": {
        "head": ("Director of Human Resources", "HR Leadership", "Director", 152000, 192000),
        "manager_roles": [
            ("HR Manager", "HR Business Partner", "Manager", 118000, 148000),
            ("Talent Acquisition Manager", "Talent Acquisition", "Manager", 120000, 150000),
        ],
        "individual_roles": [
            ("HR Business Partner", "HR Business Partner", "IC3", 98000, 128000),
            ("Recruiter", "Talent Acquisition", "IC2", 76000, 102000),
            ("Compensation Analyst", "Total Rewards", "IC2", 85000, 112000),
            ("People Operations Specialist", "People Operations", "IC2", 72000, 96000),
        ],
    },
    "SAL": {
        "head": ("Regional Sales Director", "Sales Leadership", "Director", 175000, 230000),
        "manager_roles": [
            ("Sales Manager", "Field Sales", "Manager", 135000, 175000),
        ],
        "individual_roles": [
            ("Account Executive", "Field Sales", "IC3", 105000, 175000),
            ("Solutions Consultant", "Pre-Sales", "IC3", 110000, 152000),
            ("Sales Operations Analyst", "Sales Operations", "IC2", 86000, 112000),
            ("Channel Manager", "Channel Sales", "IC4", 118000, 164000),
        ],
    },
    "CSS": {
        "head": ("Director of Customer Success", "Customer Success Leadership", "Director", 150000, 188000),
        "manager_roles": [
            ("Customer Success Manager", "Customer Success", "Manager", 118000, 148000),
        ],
        "individual_roles": [
            ("Implementation Consultant", "Professional Services", "IC3", 92000, 128000),
            ("Customer Success Specialist", "Customer Success", "IC2", 72000, 98000),
            ("Technical Support Engineer", "Support", "IC2", 78000, 108000),
            ("Renewals Analyst", "Revenue Retention", "IC2", 74000, 98000),
        ],
    },
    "PRC": {
        "head": ("Director of Procurement", "Procurement Leadership", "Director", 155000, 194000),
        "manager_roles": [
            ("Procurement Manager", "Procurement", "Manager", 118000, 152000),
            ("Category Manager", "Strategic Sourcing", "Manager", 122000, 158000),
        ],
        "individual_roles": [
            ("Procurement Analyst", "Procurement", "IC2", 76000, 101000),
            ("Buyer", "Purchasing", "IC2", 72000, 98000),
            ("Strategic Sourcing Analyst", "Strategic Sourcing", "IC3", 90000, 120000),
            ("Supplier Performance Analyst", "Supplier Management", "IC3", 88000, 116000),
        ],
    },
    "MFG": {
        "head": ("Plant Operations Director", "Manufacturing Leadership", "Director", 160000, 205000),
        "manager_roles": [
            ("Production Manager", "Manufacturing", "Manager", 110000, 142000),
            ("Plant Supervisor", "Manufacturing", "Manager", 98000, 128000),
        ],
        "individual_roles": [
            ("Manufacturing Planner", "Production Planning", "IC2", 76000, 104000),
            ("Process Engineer", "Manufacturing Engineering", "IC3", 92000, 125000),
            ("Production Scheduler", "Production Planning", "IC2", 70000, 96000),
            ("Maintenance Engineer", "Maintenance", "IC2", 78000, 108000),
        ],
    },
    "LOG": {
        "head": ("Director of Logistics", "Logistics Leadership", "Director", 152000, 190000),
        "manager_roles": [
            ("Logistics Manager", "Transportation", "Manager", 112000, 145000),
            ("Warehouse Operations Manager", "Warehousing", "Manager", 106000, 138000),
        ],
        "individual_roles": [
            ("Logistics Analyst", "Transportation", "IC2", 72000, 98000),
            ("Transportation Planner", "Transportation", "IC2", 76000, 102000),
            ("Warehouse Supervisor", "Warehousing", "IC3", 82000, 112000),
            ("Inventory Planner", "Inventory Planning", "IC3", 88000, 118000),
        ],
    },
    "QTY": {
        "head": ("Director of Quality Assurance", "Quality Leadership", "Director", 150000, 188000),
        "manager_roles": [
            ("Quality Manager", "Quality Assurance", "Manager", 112000, 144000),
            ("Supplier Quality Manager", "Supplier Quality", "Manager", 118000, 148000),
        ],
        "individual_roles": [
            ("Quality Engineer", "Quality Assurance", "IC2", 82000, 110000),
            ("Supplier Quality Engineer", "Supplier Quality", "IC3", 90000, 120000),
            ("Compliance Analyst", "Compliance", "IC2", 76000, 102000),
            ("Validation Specialist", "Quality Systems", "IC2", 78000, 106000),
        ],
    },
}


TABLES: dict[str, dict[str, Any]] = {
    "NL2_SUBJECT_AREA_TABLE_MAP": {
        "ddl": """
            CREATE TABLE NL2_SUBJECT_AREA_TABLE_MAP (
                SUBJECT_AREA_NAME VARCHAR2(100) NOT NULL,
                TABLE_NAME VARCHAR2(128) NOT NULL,
                TABLE_ROLE VARCHAR2(60) NOT NULL,
                DISPLAY_SEQUENCE NUMBER(4) NOT NULL,
                IS_ACTIVE_FLAG CHAR(1) DEFAULT 'Y' NOT NULL CHECK (IS_ACTIVE_FLAG IN ('Y', 'N')),
                CREATED_AT TIMESTAMP NOT NULL,
                CONSTRAINT NL2_SUBJ_AREA_TABLE_MAP_PK PRIMARY KEY (SUBJECT_AREA_NAME, TABLE_NAME)
            )
        """,
        "comment": "Subject area to schema object mapping table for NL2SQL routing. One row per subject area and table or view pairing.",
        "column_comments": {
            "SUBJECT_AREA_NAME": "Business-facing subject area name such as Finance, Human Resources, or Supply Chain Management.",
            "TABLE_NAME": "Table or view name that belongs to the subject area.",
            "TABLE_ROLE": "Short explanation of how the table is used within the subject area, for example fact, dimension, or metric view.",
            "DISPLAY_SEQUENCE": "Suggested ordering of tables within the subject area when shown to the model or UI.",
            "IS_ACTIVE_FLAG": "Y when the mapping is active and should be used by NL2SQL discovery.",
            "CREATED_AT": "Timestamp when the mapping row was created.",
        },
    },
    "NL2_SUBJECT_AREA_SIGNAL_LIB": {
        "ddl": """
            CREATE TABLE NL2_SUBJECT_AREA_SIGNAL_LIB (
                SIGNAL_ID NUMBER PRIMARY KEY,
                SUBJECT_AREA_NAME VARCHAR2(100) NOT NULL,
                SIGNAL_TYPE VARCHAR2(30) NOT NULL,
                SIGNAL_TEXT VARCHAR2(400) NOT NULL,
                SIGNAL_WEIGHT NUMBER(8,2) NOT NULL,
                SOURCE_TABLE_NAME VARCHAR2(128),
                DISPLAY_SEQUENCE NUMBER(6) NOT NULL,
                IS_ACTIVE_FLAG CHAR(1) DEFAULT 'Y' NOT NULL CHECK (IS_ACTIVE_FLAG IN ('Y', 'N')),
                CREATED_AT TIMESTAMP NOT NULL
            )
        """,
        "comment": "Weighted library of subject-area keywords, KPI names, metric synonyms, and natural-language question examples used to classify NL2SQL questions.",
        "column_comments": {
            "SIGNAL_ID": "Surrogate primary key for the subject-area signal row.",
            "SUBJECT_AREA_NAME": "Business-facing subject area name such as Finance, Human Resources, or Supply Chain Management.",
            "SIGNAL_TYPE": "Signal category such as KEYWORD, METRIC, KPI, BUSINESS_TERM, or QUESTION_EXAMPLE.",
            "SIGNAL_TEXT": "Natural-language phrase, keyword, KPI name, synonym, or example question used for subject-area matching.",
            "SIGNAL_WEIGHT": "Relative importance of the signal during subject-area classification. Higher values indicate stronger routing evidence.",
            "SOURCE_TABLE_NAME": "Optional source table or view where the metric or concept originates.",
            "DISPLAY_SEQUENCE": "Suggested ordering of the signal within the subject area library.",
            "IS_ACTIVE_FLAG": "Y when the signal is active and should be used by NL2SQL discovery.",
            "CREATED_AT": "Timestamp when the signal row was created.",
        },
    },
    "NL2_HR_LOCATION": {
        "ddl": """
            CREATE TABLE NL2_HR_LOCATION (
                LOCATION_ID NUMBER PRIMARY KEY,
                LOCATION_CODE VARCHAR2(20) NOT NULL UNIQUE,
                LOCATION_NAME VARCHAR2(100) NOT NULL,
                CITY VARCHAR2(80) NOT NULL,
                STATE_PROVINCE VARCHAR2(80),
                COUNTRY_CODE VARCHAR2(3) NOT NULL,
                COUNTRY_NAME VARCHAR2(80) NOT NULL,
                REGION_NAME VARCHAR2(40) NOT NULL,
                TIMEZONE_NAME VARCHAR2(64) NOT NULL,
                EMPLOYMENT_MARKET VARCHAR2(30) NOT NULL,
                CURRENCY_CODE VARCHAR2(3) NOT NULL,
                IS_HUB_FLAG CHAR(1) DEFAULT 'N' NOT NULL CHECK (IS_HUB_FLAG IN ('Y', 'N')),
                CREATED_AT TIMESTAMP NOT NULL
            )
        """,
        "comment": "Human resources location dimension. One row per office or worksite used for employee assignment, recruiting, and workforce rollups.",
        "column_comments": {
            "LOCATION_ID": "Surrogate primary key for the HR location.",
            "LOCATION_CODE": "Short business-friendly location code used in HR and recruiting reports.",
            "LOCATION_NAME": "Display name of the office, campus, or worksite.",
            "CITY": "City where the location sits.",
            "STATE_PROVINCE": "State, province, or administrative region for the location.",
            "COUNTRY_CODE": "Two or three letter country code for the location.",
            "COUNTRY_NAME": "Country name for the location.",
            "REGION_NAME": "Corporate reporting region such as North America, EMEA, APAC, or Latin America.",
            "TIMEZONE_NAME": "IANA timezone name for the location.",
            "EMPLOYMENT_MARKET": "Labor market classification such as Primary Market, Growth Market, or Regional Hub.",
            "CURRENCY_CODE": "Local payroll currency normally used for employees in the location.",
            "IS_HUB_FLAG": "Y when the site is a major regional or corporate hub.",
            "CREATED_AT": "Timestamp when the synthetic location row was created.",
        },
    },
    "NL2_HR_DEPARTMENT": {
        "ddl": """
            CREATE TABLE NL2_HR_DEPARTMENT (
                DEPARTMENT_ID NUMBER PRIMARY KEY,
                DEPARTMENT_CODE VARCHAR2(10) NOT NULL UNIQUE,
                DEPARTMENT_NAME VARCHAR2(100) NOT NULL,
                BUSINESS_UNIT VARCHAR2(100) NOT NULL,
                FUNCTION_GROUP VARCHAR2(100) NOT NULL,
                COST_CENTER VARCHAR2(20) NOT NULL UNIQUE,
                EXECUTIVE_NAME VARCHAR2(100) NOT NULL,
                HOME_LOCATION_ID NUMBER NOT NULL,
                ANNUAL_BUDGET_USD NUMBER(14,2) NOT NULL,
                CREATED_AT TIMESTAMP NOT NULL,
                CONSTRAINT NL2_HR_DEPT_LOC_FK FOREIGN KEY (HOME_LOCATION_ID)
                    REFERENCES NL2_HR_LOCATION (LOCATION_ID)
            )
        """,
        "comment": "Human resources department dimension. One row per department or cost center used for headcount, recruiting, and payroll rollups.",
        "column_comments": {
            "DEPARTMENT_ID": "Surrogate primary key for the department.",
            "DEPARTMENT_CODE": "Short code used in HR and finance reporting for the department.",
            "DEPARTMENT_NAME": "Business-facing department name.",
            "BUSINESS_UNIT": "Broader business unit used for executive reporting.",
            "FUNCTION_GROUP": "Higher-level function grouping for the department.",
            "COST_CENTER": "Finance cost center tied to the department.",
            "EXECUTIVE_NAME": "Executive leader accountable for the department budget.",
            "HOME_LOCATION_ID": "Default or anchor location for the department.",
            "ANNUAL_BUDGET_USD": "Annual department budget translated to USD for cross-region comparison.",
            "CREATED_AT": "Timestamp when the synthetic department row was created.",
        },
    },
    "NL2_HR_EMPLOYEE": {
        "ddl": """
            CREATE TABLE NL2_HR_EMPLOYEE (
                EMPLOYEE_ID VARCHAR2(12) PRIMARY KEY,
                PERSON_NUMBER VARCHAR2(20) NOT NULL UNIQUE,
                FIRST_NAME VARCHAR2(60) NOT NULL,
                LAST_NAME VARCHAR2(60) NOT NULL,
                DISPLAY_NAME VARCHAR2(130) NOT NULL,
                EMAIL_ADDRESS VARCHAR2(160) NOT NULL UNIQUE,
                GENDER VARCHAR2(30) NOT NULL,
                BIRTH_DATE DATE NOT NULL,
                HIRE_DATE DATE NOT NULL,
                TERMINATION_DATE DATE,
                EMPLOYMENT_STATUS VARCHAR2(20) NOT NULL CHECK (EMPLOYMENT_STATUS IN ('ACTIVE', 'ON_LEAVE', 'TERMINATED')),
                WORKER_TYPE VARCHAR2(20) NOT NULL CHECK (WORKER_TYPE IN ('FULL_TIME', 'PART_TIME', 'CONTRACTOR', 'INTERN')),
                JOB_TITLE VARCHAR2(120) NOT NULL,
                JOB_FAMILY VARCHAR2(80) NOT NULL,
                JOB_LEVEL VARCHAR2(30) NOT NULL,
                DEPARTMENT_ID NUMBER NOT NULL,
                LOCATION_ID NUMBER NOT NULL,
                MANAGER_EMPLOYEE_ID VARCHAR2(12),
                BASE_SALARY_LOCAL NUMBER(14,2) NOT NULL,
                SALARY_CURRENCY VARCHAR2(3) NOT NULL,
                FULL_TIME_EQUIVALENT NUMBER(4,2) NOT NULL,
                REMOTE_WORK_PCT NUMBER(5,2) NOT NULL,
                PERFORMANCE_RATING NUMBER(2,1) NOT NULL,
                ATTRITION_RISK_BAND VARCHAR2(20) NOT NULL CHECK (ATTRITION_RISK_BAND IN ('LOW', 'MEDIUM', 'HIGH')),
                CREATED_AT TIMESTAMP NOT NULL,
                UPDATED_AT TIMESTAMP NOT NULL,
                CONSTRAINT NL2_HR_EMP_DEPT_FK FOREIGN KEY (DEPARTMENT_ID)
                    REFERENCES NL2_HR_DEPARTMENT (DEPARTMENT_ID),
                CONSTRAINT NL2_HR_EMP_LOC_FK FOREIGN KEY (LOCATION_ID)
                    REFERENCES NL2_HR_LOCATION (LOCATION_ID),
                CONSTRAINT NL2_HR_EMP_MGR_FK FOREIGN KEY (MANAGER_EMPLOYEE_ID)
                    REFERENCES NL2_HR_EMPLOYEE (EMPLOYEE_ID)
            )
        """,
        "comment": "Human resources employee dimension. One row per employee or contractor and contains workforce demographics, hierarchy, organization, and current HR status.",
        "column_comments": {
            "EMPLOYEE_ID": "Primary employee identifier used across HR and payroll tables.",
            "PERSON_NUMBER": "Alternative worker identifier commonly used by HR systems.",
            "FIRST_NAME": "Employee first name.",
            "LAST_NAME": "Employee last name.",
            "DISPLAY_NAME": "Preferred full display name.",
            "EMAIL_ADDRESS": "Company email address for the worker.",
            "GENDER": "Self-reported or administratively recorded gender category.",
            "BIRTH_DATE": "Date of birth for workforce age analysis.",
            "HIRE_DATE": "Original hire date for tenure calculations.",
            "TERMINATION_DATE": "Termination date when the worker has left the company.",
            "EMPLOYMENT_STATUS": "Current worker status such as ACTIVE, ON_LEAVE, or TERMINATED.",
            "WORKER_TYPE": "Employment relationship such as FULL_TIME, PART_TIME, CONTRACTOR, or INTERN.",
            "JOB_TITLE": "Current job title held by the employee.",
            "JOB_FAMILY": "Standardized job family used to group similar roles.",
            "JOB_LEVEL": "Career or management level such as IC2, IC3, Manager, or Director.",
            "DEPARTMENT_ID": "Department assignment for the employee.",
            "LOCATION_ID": "Primary work location for the employee.",
            "MANAGER_EMPLOYEE_ID": "Direct manager employee identifier. Self join to NL2_HR_EMPLOYEE for hierarchy queries.",
            "BASE_SALARY_LOCAL": "Annual base salary in the local salary currency.",
            "SALARY_CURRENCY": "Local currency for base salary and payroll values.",
            "FULL_TIME_EQUIVALENT": "FTE ratio where 1.0 represents a full-time schedule.",
            "REMOTE_WORK_PCT": "Percent of work time that is remote rather than on-site.",
            "PERFORMANCE_RATING": "Latest performance rating on a 1.0 to 5.0 scale.",
            "ATTRITION_RISK_BAND": "HR planning risk band indicating likelihood of voluntary attrition.",
            "CREATED_AT": "Timestamp when the synthetic employee row was created.",
            "UPDATED_AT": "Timestamp when the synthetic employee row was last refreshed.",
        },
    },
    "NL2_HR_PAYROLL_MONTHLY": {
        "ddl": """
            CREATE TABLE NL2_HR_PAYROLL_MONTHLY (
                PAYROLL_ID NUMBER PRIMARY KEY,
                EMPLOYEE_ID VARCHAR2(12) NOT NULL,
                PAYROLL_YEAR NUMBER(4) NOT NULL,
                PAYROLL_MONTH NUMBER(2) NOT NULL,
                PERIOD_START_DATE DATE NOT NULL,
                PERIOD_END_DATE DATE NOT NULL,
                PAY_DATE DATE NOT NULL,
                BASE_PAY_AMOUNT NUMBER(14,2) NOT NULL,
                BONUS_AMOUNT NUMBER(14,2) NOT NULL,
                OVERTIME_AMOUNT NUMBER(14,2) NOT NULL,
                ALLOWANCE_AMOUNT NUMBER(14,2) NOT NULL,
                GROSS_PAY_AMOUNT NUMBER(14,2) NOT NULL,
                TAX_AMOUNT NUMBER(14,2) NOT NULL,
                BENEFIT_COST_AMOUNT NUMBER(14,2) NOT NULL,
                DEDUCTIONS_AMOUNT NUMBER(14,2) NOT NULL,
                NET_PAY_AMOUNT NUMBER(14,2) NOT NULL,
                LEAVE_DAYS NUMBER(5,2) NOT NULL,
                OVERTIME_HOURS NUMBER(8,2) NOT NULL,
                PAY_STATUS VARCHAR2(20) NOT NULL CHECK (PAY_STATUS IN ('PAID', 'VOID', 'PENDING')),
                CREATED_AT TIMESTAMP NOT NULL,
                CONSTRAINT NL2_HR_PAYROLL_EMP_FK FOREIGN KEY (EMPLOYEE_ID)
                    REFERENCES NL2_HR_EMPLOYEE (EMPLOYEE_ID),
                CONSTRAINT NL2_HR_PAYROLL_UQ UNIQUE (EMPLOYEE_ID, PAYROLL_YEAR, PAYROLL_MONTH)
            )
        """,
        "comment": "Human resources payroll fact table. One row per employee per payroll month and contains compensation, deductions, overtime, and leave metrics.",
        "column_comments": {
            "PAYROLL_ID": "Surrogate primary key for the monthly payroll record.",
            "EMPLOYEE_ID": "Employee identifier for the payroll row.",
            "PAYROLL_YEAR": "Calendar year of the payroll period.",
            "PAYROLL_MONTH": "Calendar month of the payroll period using numbers 1 to 12.",
            "PERIOD_START_DATE": "Start date of the payroll period.",
            "PERIOD_END_DATE": "End date of the payroll period.",
            "PAY_DATE": "Date payroll was paid to the employee.",
            "BASE_PAY_AMOUNT": "Base salary paid in the payroll month in the employee local currency.",
            "BONUS_AMOUNT": "Bonus or incentive compensation paid in the payroll month.",
            "OVERTIME_AMOUNT": "Overtime pay for the payroll month.",
            "ALLOWANCE_AMOUNT": "Allowance, shift premium, or locality payment for the payroll month.",
            "GROSS_PAY_AMOUNT": "Total gross pay before deductions in the payroll month.",
            "TAX_AMOUNT": "Employee payroll tax withheld in the payroll month.",
            "BENEFIT_COST_AMOUNT": "Employee benefit deductions in the payroll month.",
            "DEDUCTIONS_AMOUNT": "Total deductions including tax, benefits, and other deductions.",
            "NET_PAY_AMOUNT": "Net pay after deductions in the payroll month.",
            "LEAVE_DAYS": "Paid or unpaid leave days recorded in the payroll month.",
            "OVERTIME_HOURS": "Overtime hours paid in the payroll month.",
            "PAY_STATUS": "Payroll processing status for the row.",
            "CREATED_AT": "Timestamp when the synthetic payroll row was created.",
        },
    },
    "NL2_HR_REQUISITION": {
        "ddl": """
            CREATE TABLE NL2_HR_REQUISITION (
                REQUISITION_ID NUMBER PRIMARY KEY,
                REQUISITION_CODE VARCHAR2(20) NOT NULL UNIQUE,
                DEPARTMENT_ID NUMBER NOT NULL,
                HIRING_MANAGER_ID VARCHAR2(12) NOT NULL,
                LOCATION_ID NUMBER NOT NULL,
                JOB_TITLE VARCHAR2(120) NOT NULL,
                EMPLOYMENT_TYPE VARCHAR2(20) NOT NULL CHECK (EMPLOYMENT_TYPE IN ('FULL_TIME', 'PART_TIME', 'CONTRACTOR', 'INTERN')),
                REQUISITION_REASON VARCHAR2(30) NOT NULL CHECK (REQUISITION_REASON IN ('BACKFILL', 'GROWTH', 'INTERNAL_MOVE', 'NEW_PRODUCT')),
                PRIORITY_LEVEL VARCHAR2(20) NOT NULL CHECK (PRIORITY_LEVEL IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')),
                OPENINGS_COUNT NUMBER(4) NOT NULL,
                OPEN_DATE DATE NOT NULL,
                TARGET_FILL_DATE DATE,
                FILLED_DATE DATE,
                REQUISITION_STATUS VARCHAR2(20) NOT NULL CHECK (REQUISITION_STATUS IN ('OPEN', 'FILLED', 'ON_HOLD', 'CANCELLED')),
                CANDIDATE_PIPELINE_COUNT NUMBER(6) NOT NULL,
                OFFER_ACCEPTED_COUNT NUMBER(4) NOT NULL,
                RECRUITING_CHANNEL VARCHAR2(40) NOT NULL,
                BUDGETED_SALARY_LOCAL NUMBER(14,2) NOT NULL,
                SALARY_CURRENCY VARCHAR2(3) NOT NULL,
                CREATED_AT TIMESTAMP NOT NULL,
                CONSTRAINT NL2_HR_REQ_DEPT_FK FOREIGN KEY (DEPARTMENT_ID)
                    REFERENCES NL2_HR_DEPARTMENT (DEPARTMENT_ID),
                CONSTRAINT NL2_HR_REQ_HM_FK FOREIGN KEY (HIRING_MANAGER_ID)
                    REFERENCES NL2_HR_EMPLOYEE (EMPLOYEE_ID),
                CONSTRAINT NL2_HR_REQ_LOC_FK FOREIGN KEY (LOCATION_ID)
                    REFERENCES NL2_HR_LOCATION (LOCATION_ID)
            )
        """,
        "comment": "Human resources recruiting requisition fact table. One row per job requisition and used for hiring volume, pipeline, and time-to-fill analysis.",
        "column_comments": {
            "REQUISITION_ID": "Surrogate primary key for the requisition.",
            "REQUISITION_CODE": "Business-friendly requisition identifier used by recruiters and managers.",
            "DEPARTMENT_ID": "Department requesting the hire.",
            "HIRING_MANAGER_ID": "Employee identifier of the hiring manager for the requisition.",
            "LOCATION_ID": "Planned work location for the requisition.",
            "JOB_TITLE": "Job title being recruited for.",
            "EMPLOYMENT_TYPE": "Requested employment type for the requisition.",
            "REQUISITION_REASON": "Business reason for opening the requisition such as BACKFILL or GROWTH.",
            "PRIORITY_LEVEL": "Hiring urgency for the requisition.",
            "OPENINGS_COUNT": "Number of positions the requisition is expected to fill.",
            "OPEN_DATE": "Date the requisition was opened.",
            "TARGET_FILL_DATE": "Target date the requisition should be filled by.",
            "FILLED_DATE": "Date the requisition was marked filled.",
            "REQUISITION_STATUS": "Current requisition status such as OPEN, FILLED, ON_HOLD, or CANCELLED.",
            "CANDIDATE_PIPELINE_COUNT": "Number of candidates currently or historically in the funnel.",
            "OFFER_ACCEPTED_COUNT": "Number of accepted offers tied to the requisition.",
            "RECRUITING_CHANNEL": "Primary sourcing channel for the requisition.",
            "BUDGETED_SALARY_LOCAL": "Budgeted annual salary in the requisition local currency.",
            "SALARY_CURRENCY": "Currency used for the budgeted salary.",
            "CREATED_AT": "Timestamp when the synthetic requisition row was created.",
        },
    },
    "NL2_SC_SUPPLIER": {
        "ddl": """
            CREATE TABLE NL2_SC_SUPPLIER (
                SUPPLIER_ID NUMBER PRIMARY KEY,
                SUPPLIER_CODE VARCHAR2(20) NOT NULL UNIQUE,
                SUPPLIER_NAME VARCHAR2(120) NOT NULL,
                SUPPLIER_CATEGORY VARCHAR2(60) NOT NULL,
                SUPPLIER_TIER VARCHAR2(20) NOT NULL,
                SUPPLIER_STATUS VARCHAR2(20) NOT NULL CHECK (SUPPLIER_STATUS IN ('ACTIVE', 'PROBATION', 'INACTIVE')),
                COUNTRY_NAME VARCHAR2(80) NOT NULL,
                REGION_NAME VARCHAR2(40) NOT NULL,
                PREFERRED_FLAG CHAR(1) DEFAULT 'N' NOT NULL CHECK (PREFERRED_FLAG IN ('Y', 'N')),
                RISK_LEVEL VARCHAR2(20) NOT NULL CHECK (RISK_LEVEL IN ('LOW', 'MEDIUM', 'HIGH')),
                CATEGORY_MANAGER VARCHAR2(100) NOT NULL,
                PAYMENT_TERMS_DAYS NUMBER(4) NOT NULL,
                LEAD_TIME_DAYS NUMBER(4) NOT NULL,
                QUALITY_RATING NUMBER(3,2) NOT NULL,
                CREATED_AT TIMESTAMP NOT NULL
            )
        """,
        "comment": "Supply chain supplier dimension. One row per supplier and includes commercial, quality, risk, and lead time attributes used in procurement analysis.",
        "column_comments": {
            "SUPPLIER_ID": "Surrogate primary key for the supplier.",
            "SUPPLIER_CODE": "Short supplier identifier used by sourcing teams.",
            "SUPPLIER_NAME": "Legal or business-facing supplier name.",
            "SUPPLIER_CATEGORY": "Primary sourcing category or commodity supplied by the vendor.",
            "SUPPLIER_TIER": "Supplier segmentation tier such as Tier 1 or Tier 2.",
            "SUPPLIER_STATUS": "Operational supplier status such as ACTIVE or PROBATION.",
            "COUNTRY_NAME": "Country where the supplier primarily operates.",
            "REGION_NAME": "Reporting region for the supplier country.",
            "PREFERRED_FLAG": "Y when the supplier is a preferred or strategic source.",
            "RISK_LEVEL": "Sourcing risk level used by procurement teams.",
            "CATEGORY_MANAGER": "Procurement leader owning the supplier relationship.",
            "PAYMENT_TERMS_DAYS": "Standard payment term in days.",
            "LEAD_TIME_DAYS": "Baseline replenishment lead time in days.",
            "QUALITY_RATING": "Supplier quality score on a 1 to 5 scale.",
            "CREATED_AT": "Timestamp when the synthetic supplier row was created.",
        },
    },
    "NL2_SC_WAREHOUSE": {
        "ddl": """
            CREATE TABLE NL2_SC_WAREHOUSE (
                WAREHOUSE_ID NUMBER PRIMARY KEY,
                WAREHOUSE_CODE VARCHAR2(20) NOT NULL UNIQUE,
                WAREHOUSE_NAME VARCHAR2(120) NOT NULL,
                CITY VARCHAR2(80) NOT NULL,
                STATE_PROVINCE VARCHAR2(80),
                COUNTRY_NAME VARCHAR2(80) NOT NULL,
                REGION_NAME VARCHAR2(40) NOT NULL,
                WAREHOUSE_TYPE VARCHAR2(40) NOT NULL,
                SERVICE_LEVEL_TARGET_PCT NUMBER(5,2) NOT NULL,
                STORAGE_CAPACITY_UNITS NUMBER(10) NOT NULL,
                TEMPERATURE_CONTROL_FLAG CHAR(1) DEFAULT 'N' NOT NULL CHECK (TEMPERATURE_CONTROL_FLAG IN ('Y', 'N')),
                CREATED_AT TIMESTAMP NOT NULL
            )
        """,
        "comment": "Supply chain warehouse dimension. One row per warehouse, plant warehouse, or 3PL site used in inventory and order fulfillment analysis.",
        "column_comments": {
            "WAREHOUSE_ID": "Surrogate primary key for the warehouse.",
            "WAREHOUSE_CODE": "Short warehouse code used by planners and logistics teams.",
            "WAREHOUSE_NAME": "Business-friendly warehouse name.",
            "CITY": "City of the warehouse site.",
            "STATE_PROVINCE": "State or province of the warehouse site.",
            "COUNTRY_NAME": "Country where the warehouse operates.",
            "REGION_NAME": "Reporting region for the warehouse.",
            "WAREHOUSE_TYPE": "Warehouse classification such as Distribution Center, Plant Warehouse, or 3PL.",
            "SERVICE_LEVEL_TARGET_PCT": "Target customer service level or fill rate for the warehouse.",
            "STORAGE_CAPACITY_UNITS": "Estimated storage capacity measured in inventory units.",
            "TEMPERATURE_CONTROL_FLAG": "Y when the warehouse supports temperature-controlled products.",
            "CREATED_AT": "Timestamp when the synthetic warehouse row was created.",
        },
    },
    "NL2_SC_PRODUCT": {
        "ddl": """
            CREATE TABLE NL2_SC_PRODUCT (
                PRODUCT_ID NUMBER PRIMARY KEY,
                SKU_CODE VARCHAR2(30) NOT NULL UNIQUE,
                PRODUCT_NAME VARCHAR2(120) NOT NULL,
                PRODUCT_CATEGORY VARCHAR2(60) NOT NULL,
                PRODUCT_FAMILY VARCHAR2(60) NOT NULL,
                UNIT_OF_MEASURE VARCHAR2(20) NOT NULL,
                STANDARD_COST_USD NUMBER(14,2) NOT NULL,
                LIST_PRICE_USD NUMBER(14,2) NOT NULL,
                PRIMARY_SUPPLIER_ID NUMBER NOT NULL,
                MAKE_BUY_FLAG VARCHAR2(10) NOT NULL CHECK (MAKE_BUY_FLAG IN ('MAKE', 'BUY')),
                SOURCING_REGION VARCHAR2(40) NOT NULL,
                CRITICALITY_BAND VARCHAR2(20) NOT NULL CHECK (CRITICALITY_BAND IN ('LOW', 'MEDIUM', 'HIGH')),
                REORDER_POINT_UNITS NUMBER(10) NOT NULL,
                REORDER_QTY_UNITS NUMBER(10) NOT NULL,
                LIFECYCLE_STATUS VARCHAR2(20) NOT NULL CHECK (LIFECYCLE_STATUS IN ('ACTIVE', 'NPI', 'EOL')),
                CREATED_AT TIMESTAMP NOT NULL,
                CONSTRAINT NL2_SC_PROD_SUP_FK FOREIGN KEY (PRIMARY_SUPPLIER_ID)
                    REFERENCES NL2_SC_SUPPLIER (SUPPLIER_ID)
            )
        """,
        "comment": "Supply chain product dimension. One row per stocked product or component used in purchasing and inventory analysis.",
        "column_comments": {
            "PRODUCT_ID": "Surrogate primary key for the product.",
            "SKU_CODE": "Stock keeping unit code used by supply chain systems.",
            "PRODUCT_NAME": "Business-facing product name.",
            "PRODUCT_CATEGORY": "Broad product category such as Electronics or Packaging.",
            "PRODUCT_FAMILY": "More specific product family within the category.",
            "UNIT_OF_MEASURE": "Primary unit of measure used for purchasing and inventory.",
            "STANDARD_COST_USD": "Standard unit cost in USD.",
            "LIST_PRICE_USD": "Reference unit selling price in USD.",
            "PRIMARY_SUPPLIER_ID": "Preferred or primary supplier for the product.",
            "MAKE_BUY_FLAG": "Indicates whether the item is made internally or bought externally.",
            "SOURCING_REGION": "Primary region the product is sourced from.",
            "CRITICALITY_BAND": "Planning criticality band used for service-risk prioritization.",
            "REORDER_POINT_UNITS": "Inventory level that should trigger replenishment.",
            "REORDER_QTY_UNITS": "Typical replenishment quantity ordered when the item is restocked.",
            "LIFECYCLE_STATUS": "Product lifecycle stage such as ACTIVE, NPI, or EOL.",
            "CREATED_AT": "Timestamp when the synthetic product row was created.",
        },
    },
    "NL2_SC_PURCHASE_ORDER_LINE": {
        "ddl": """
            CREATE TABLE NL2_SC_PURCHASE_ORDER_LINE (
                PO_LINE_ID NUMBER PRIMARY KEY,
                PO_NUMBER VARCHAR2(20) NOT NULL,
                PO_LINE_NUMBER NUMBER(4) NOT NULL,
                SUPPLIER_ID NUMBER NOT NULL,
                PRODUCT_ID NUMBER NOT NULL,
                WAREHOUSE_ID NUMBER NOT NULL,
                BUYER_NAME VARCHAR2(100) NOT NULL,
                ORDER_DATE DATE NOT NULL,
                PROMISED_DATE DATE NOT NULL,
                RECEIPT_DATE DATE,
                PO_STATUS VARCHAR2(30) NOT NULL CHECK (PO_STATUS IN ('OPEN', 'PARTIALLY_RECEIVED', 'RECEIVED', 'CANCELLED')),
                ORDERED_QTY NUMBER(12,2) NOT NULL,
                RECEIVED_QTY NUMBER(12,2) NOT NULL,
                UNIT_COST_USD NUMBER(14,2) NOT NULL,
                LINE_AMOUNT_USD NUMBER(14,2) NOT NULL,
                FREIGHT_AMOUNT_USD NUMBER(14,2) NOT NULL,
                EXPEDITE_FLAG CHAR(1) DEFAULT 'N' NOT NULL CHECK (EXPEDITE_FLAG IN ('Y', 'N')),
                INCOTERM_CODE VARCHAR2(10) NOT NULL,
                INVOICE_MATCH_STATUS VARCHAR2(20) NOT NULL CHECK (INVOICE_MATCH_STATUS IN ('MATCHED', 'PRICE_VARIANCE', 'QTY_VARIANCE', 'PENDING')),
                CREATED_AT TIMESTAMP NOT NULL,
                CONSTRAINT NL2_SC_PO_SUP_FK FOREIGN KEY (SUPPLIER_ID)
                    REFERENCES NL2_SC_SUPPLIER (SUPPLIER_ID),
                CONSTRAINT NL2_SC_PO_PROD_FK FOREIGN KEY (PRODUCT_ID)
                    REFERENCES NL2_SC_PRODUCT (PRODUCT_ID),
                CONSTRAINT NL2_SC_PO_WH_FK FOREIGN KEY (WAREHOUSE_ID)
                    REFERENCES NL2_SC_WAREHOUSE (WAREHOUSE_ID),
                CONSTRAINT NL2_SC_PO_LINE_UQ UNIQUE (PO_NUMBER, PO_LINE_NUMBER)
            )
        """,
        "comment": "Supply chain purchase order line fact table. One row per purchase order line used for spend, lead time, and supplier delivery analysis.",
        "column_comments": {
            "PO_LINE_ID": "Surrogate primary key for the purchase order line.",
            "PO_NUMBER": "Purchase order number shared by one or more lines.",
            "PO_LINE_NUMBER": "Line number within the purchase order.",
            "SUPPLIER_ID": "Supplier fulfilling the purchase order line.",
            "PRODUCT_ID": "Product ordered on the line.",
            "WAREHOUSE_ID": "Destination warehouse for the ordered goods.",
            "BUYER_NAME": "Procurement buyer or planner who created the line.",
            "ORDER_DATE": "Date the purchase order line was placed.",
            "PROMISED_DATE": "Supplier promised delivery date.",
            "RECEIPT_DATE": "Actual receipt date when goods were received.",
            "PO_STATUS": "Current receipt status for the line.",
            "ORDERED_QTY": "Quantity ordered on the line.",
            "RECEIVED_QTY": "Quantity physically received against the line.",
            "UNIT_COST_USD": "Unit purchase cost in USD.",
            "LINE_AMOUNT_USD": "Extended line amount in USD excluding freight.",
            "FREIGHT_AMOUNT_USD": "Freight or landed cost component in USD.",
            "EXPEDITE_FLAG": "Y when the order line was expedited.",
            "INCOTERM_CODE": "Incoterm such as FOB, CIF, DDP, or FCA.",
            "INVOICE_MATCH_STATUS": "Three-way match result for accounts payable processing.",
            "CREATED_AT": "Timestamp when the synthetic purchase order line was created.",
        },
    },
    "NL2_SC_INVENTORY_DAILY": {
        "ddl": """
            CREATE TABLE NL2_SC_INVENTORY_DAILY (
                INVENTORY_SNAPSHOT_ID NUMBER PRIMARY KEY,
                SNAPSHOT_DATE DATE NOT NULL,
                PRODUCT_ID NUMBER NOT NULL,
                WAREHOUSE_ID NUMBER NOT NULL,
                ON_HAND_QTY NUMBER(12,2) NOT NULL,
                ON_ORDER_QTY NUMBER(12,2) NOT NULL,
                RESERVED_QTY NUMBER(12,2) NOT NULL,
                DAMAGED_QTY NUMBER(12,2) NOT NULL,
                BACKORDER_QTY NUMBER(12,2) NOT NULL,
                DAILY_DEMAND_QTY NUMBER(12,2) NOT NULL,
                DAILY_RECEIPT_QTY NUMBER(12,2) NOT NULL,
                INVENTORY_VALUE_USD NUMBER(14,2) NOT NULL,
                STOCKOUT_FLAG CHAR(1) DEFAULT 'N' NOT NULL CHECK (STOCKOUT_FLAG IN ('Y', 'N')),
                CREATED_AT TIMESTAMP NOT NULL,
                CONSTRAINT NL2_SC_INV_PROD_FK FOREIGN KEY (PRODUCT_ID)
                    REFERENCES NL2_SC_PRODUCT (PRODUCT_ID),
                CONSTRAINT NL2_SC_INV_WH_FK FOREIGN KEY (WAREHOUSE_ID)
                    REFERENCES NL2_SC_WAREHOUSE (WAREHOUSE_ID),
                CONSTRAINT NL2_SC_INV_GRAIN_UQ UNIQUE (SNAPSHOT_DATE, PRODUCT_ID, WAREHOUSE_ID)
            )
        """,
        "comment": "Supply chain daily inventory fact table. One row per product per warehouse per day and includes inventory position, receipts, demand, and stockout signals.",
        "column_comments": {
            "INVENTORY_SNAPSHOT_ID": "Surrogate primary key for the daily inventory row.",
            "SNAPSHOT_DATE": "Date of the inventory snapshot.",
            "PRODUCT_ID": "Product identifier for the inventory row.",
            "WAREHOUSE_ID": "Warehouse identifier for the inventory row.",
            "ON_HAND_QTY": "Usable on-hand inventory quantity at end of day.",
            "ON_ORDER_QTY": "Open inbound quantity still on order and not yet received.",
            "RESERVED_QTY": "Quantity reserved for customer or transfer demand.",
            "DAMAGED_QTY": "Quantity deemed damaged or not saleable during the day.",
            "BACKORDER_QTY": "Quantity of demand that could not be fulfilled from stock.",
            "DAILY_DEMAND_QTY": "Daily outbound demand quantity.",
            "DAILY_RECEIPT_QTY": "Daily inbound receipt quantity.",
            "INVENTORY_VALUE_USD": "Extended on-hand inventory value in USD using standard cost.",
            "STOCKOUT_FLAG": "Y when the product experienced a stockout or backorder condition on that day.",
            "CREATED_AT": "Timestamp when the synthetic inventory row was created.",
        },
    },
}


INDEX_DDL = [
    "CREATE INDEX NL2_SUBJ_AREA_NAME_IX ON NL2_SUBJECT_AREA_TABLE_MAP (SUBJECT_AREA_NAME, DISPLAY_SEQUENCE)",
    "CREATE INDEX NL2_SUBJ_SIGNAL_AREA_IX ON NL2_SUBJECT_AREA_SIGNAL_LIB (SUBJECT_AREA_NAME, SIGNAL_TYPE, DISPLAY_SEQUENCE)",
    "CREATE INDEX NL2_HR_EMP_DEPT_IX ON NL2_HR_EMPLOYEE (DEPARTMENT_ID)",
    "CREATE INDEX NL2_HR_EMP_LOC_IX ON NL2_HR_EMPLOYEE (LOCATION_ID)",
    "CREATE INDEX NL2_HR_EMP_MGR_IX ON NL2_HR_EMPLOYEE (MANAGER_EMPLOYEE_ID)",
    "CREATE INDEX NL2_HR_PAYROLL_DATE_IX ON NL2_HR_PAYROLL_MONTHLY (PAY_DATE)",
    "CREATE INDEX NL2_HR_REQ_STATUS_IX ON NL2_HR_REQUISITION (REQUISITION_STATUS, OPEN_DATE)",
    "CREATE INDEX NL2_SC_PROD_SUP_IX ON NL2_SC_PRODUCT (PRIMARY_SUPPLIER_ID)",
    "CREATE INDEX NL2_SC_PO_ORDERDATE_IX ON NL2_SC_PURCHASE_ORDER_LINE (ORDER_DATE, PROMISED_DATE)",
    "CREATE INDEX NL2_SC_PO_SUP_IX ON NL2_SC_PURCHASE_ORDER_LINE (SUPPLIER_ID, PO_STATUS)",
    "CREATE INDEX NL2_SC_INV_DATE_IX ON NL2_SC_INVENTORY_DAILY (SNAPSHOT_DATE)",
    "CREATE INDEX NL2_SC_INV_WH_PROD_IX ON NL2_SC_INVENTORY_DAILY (WAREHOUSE_ID, PRODUCT_ID)",
]


TABLE_INSERT_ORDER = [
    "NL2_SUBJECT_AREA_TABLE_MAP",
    "NL2_SUBJECT_AREA_SIGNAL_LIB",
    "NL2_HR_LOCATION",
    "NL2_HR_DEPARTMENT",
    "NL2_HR_EMPLOYEE",
    "NL2_HR_PAYROLL_MONTHLY",
    "NL2_HR_REQUISITION",
    "NL2_SC_SUPPLIER",
    "NL2_SC_WAREHOUSE",
    "NL2_SC_PRODUCT",
    "NL2_SC_PURCHASE_ORDER_LINE",
    "NL2_SC_INVENTORY_DAILY",
]


DROP_ORDER = list(reversed(TABLE_INSERT_ORDER))


def execute_ddl(cur: oracledb.Cursor, statement: str) -> None:
    cur.execute(statement)


def safe_drop(cur: oracledb.Cursor, table_name: str) -> None:
    plsql = f"""
    BEGIN
        EXECUTE IMMEDIATE 'DROP TABLE {table_name} CASCADE CONSTRAINTS PURGE';
    EXCEPTION
        WHEN OTHERS THEN
            IF SQLCODE != -942 THEN
                RAISE;
            END IF;
    END;
    """
    cur.execute(plsql)


def create_schema(cur: oracledb.Cursor) -> None:
    for table_name in DROP_ORDER:
        safe_drop(cur, table_name)
    for table_name in TABLE_INSERT_ORDER:
        execute_ddl(cur, TABLES[table_name]["ddl"])
    for statement in INDEX_DDL:
        execute_ddl(cur, statement)
    apply_comments(cur)


def apply_comments(cur: oracledb.Cursor) -> None:
    for table_name, table_def in TABLES.items():
        table_comment = str(table_def["comment"]).replace("'", "''")
        cur.execute(f"COMMENT ON TABLE {table_name} IS '{table_comment}'")
        for column_name, comment in table_def["column_comments"].items():
            escaped = str(comment).replace("'", "''")
            cur.execute(f"COMMENT ON COLUMN {table_name}.{column_name} IS '{escaped}'")


def insert_rows(cur: oracledb.Cursor, table_name: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    columns = list(rows[0].keys())
    binds = ", ".join(f":{idx + 1}" for idx in range(len(columns)))
    sql = f"INSERT INTO {table_name} ({', '.join(columns)}) VALUES ({binds})"
    data = [tuple(row[column] for column in columns) for row in rows]
    cur.executemany(sql, data)


def salary_to_local(usd_salary: int, currency_code: str) -> Decimal:
    return q(Decimal(usd_salary) * FX_TO_LOCAL[currency_code])


def random_date(rnd: random.Random, start: date, end: date) -> date:
    delta = (end - start).days
    return start + timedelta(days=rnd.randint(0, max(delta, 0)))


def performance_rating_for(status: str, level: str, rnd: random.Random) -> Decimal:
    if status == "TERMINATED":
        return q(rnd.uniform(2.2, 3.7))
    low, high = (3.2, 4.9)
    if level == "Director":
        low, high = (3.6, 4.9)
    elif level == "Manager":
        low, high = (3.4, 4.8)
    elif level.startswith("IC4"):
        low, high = (3.3, 4.7)
    return q(rnd.uniform(low, high))


def attrition_risk_for(status: str, performance_rating: Decimal, dept_code: str, rnd: random.Random) -> str:
    if status == "TERMINATED":
        return "HIGH"
    if performance_rating < Decimal("3.2"):
        return "HIGH"
    if dept_code in {"SAL", "LOG"} and rnd.random() < 0.28:
        return "HIGH"
    roll = rnd.random()
    if roll < 0.18:
        return "HIGH"
    if roll < 0.52:
        return "MEDIUM"
    return "LOW"


def remote_pct_for(dept_code: str, level: str, rnd: random.Random) -> Decimal:
    if dept_code in {"ENG", "PRD", "FIN", "HR"}:
        return q(rnd.choice([40, 50, 60, 70, 80]))
    if dept_code in {"SAL", "CSS"}:
        return q(rnd.choice([30, 40, 50, 60]))
    if dept_code in {"PRC"}:
        return q(rnd.choice([20, 30, 40, 50]))
    if level == "Director":
        return q(rnd.choice([15, 20, 25, 30]))
    return q(rnd.choice([0, 5, 10, 15]))


def worker_type_for(dept_code: str, level: str, rnd: random.Random) -> str:
    if level in {"Director", "Manager"}:
        return "FULL_TIME"
    if dept_code in {"ENG", "PRD"} and rnd.random() < 0.08:
        return "CONTRACTOR"
    if dept_code in {"HR", "FIN"} and rnd.random() < 0.06:
        return "PART_TIME"
    if rnd.random() < 0.05:
        return "INTERN"
    if rnd.random() < 0.10:
        return "CONTRACTOR"
    return "FULL_TIME"


def employment_status_for(rnd: random.Random) -> str:
    roll = rnd.random()
    if roll < 0.80:
        return "ACTIVE"
    if roll < 0.88:
        return "ON_LEAVE"
    return "TERMINATED"


def fte_for(worker_type: str, rnd: random.Random) -> Decimal:
    if worker_type == "PART_TIME":
        return q(rnd.choice([0.50, 0.60, 0.75, 0.80]))
    if worker_type == "INTERN":
        return q(rnd.choice([0.50, 0.75, 1.00]))
    return q("1.00")


def pay_tax_rate(country_name: str, rnd: random.Random) -> Decimal:
    if country_name in {"Germany", "United Kingdom", "Canada"}:
        return q(rnd.uniform(0.18, 0.28))
    if country_name in {"India", "Singapore", "Mexico"}:
        return q(rnd.uniform(0.11, 0.22))
    return q(rnd.uniform(0.15, 0.25))


def benefit_rate(worker_type: str, rnd: random.Random) -> Decimal:
    if worker_type == "CONTRACTOR":
        return q(rnd.uniform(0.00, 0.02))
    if worker_type == "INTERN":
        return q(rnd.uniform(0.01, 0.03))
    return q(rnd.uniform(0.03, 0.06))


def title_salary(title: str, dept_code: str, currency_code: str, rnd: random.Random) -> Decimal:
    roles = DEPARTMENT_ROLE_CATALOG[dept_code]
    for group in ("head", "manager_roles", "individual_roles"):
        entries = [roles[group]] if group == "head" else roles[group]
        for entry in entries:
            if entry[0] == title:
                usd_salary = rnd.randint(entry[3], entry[4])
                return salary_to_local(usd_salary, currency_code)
    raise KeyError(f"Missing salary range for title {title}")


def choose_name(rnd: random.Random, used: set[str]) -> tuple[str, str, str]:
    while True:
        first_name = rnd.choice(FIRST_NAMES)
        last_name = rnd.choice(LAST_NAMES)
        display_name = f"{first_name} {last_name}"
        if display_name not in used:
            used.add(display_name)
            return first_name, last_name, display_name


def build_hr_dimensions(now: datetime) -> dict[str, list[dict[str, Any]]]:
    locations = [
        {
            "LOCATION_ID": spec.location_id,
            "LOCATION_CODE": spec.location_code,
            "LOCATION_NAME": spec.location_name,
            "CITY": spec.city,
            "STATE_PROVINCE": spec.state_province,
            "COUNTRY_CODE": spec.country_code,
            "COUNTRY_NAME": spec.country_name,
            "REGION_NAME": spec.region_name,
            "TIMEZONE_NAME": spec.timezone_name,
            "EMPLOYMENT_MARKET": spec.employment_market,
            "CURRENCY_CODE": spec.currency_code,
            "IS_HUB_FLAG": spec.is_hub_flag,
            "CREATED_AT": now,
        }
        for spec in LOCATION_SPECS
    ]
    location_by_code = {spec.location_code: spec for spec in LOCATION_SPECS}
    departments = [
        {
            "DEPARTMENT_ID": spec.department_id,
            "DEPARTMENT_CODE": spec.department_code,
            "DEPARTMENT_NAME": spec.department_name,
            "BUSINESS_UNIT": spec.business_unit,
            "FUNCTION_GROUP": spec.function_group,
            "COST_CENTER": spec.cost_center,
            "EXECUTIVE_NAME": spec.executive_name,
            "HOME_LOCATION_ID": location_by_code[spec.home_location_code].location_id,
            "ANNUAL_BUDGET_USD": spec.annual_budget_usd,
            "CREATED_AT": now,
        }
        for spec in DEPARTMENT_SPECS
    ]
    return {"NL2_HR_LOCATION": locations, "NL2_HR_DEPARTMENT": departments}


def build_subject_area_table_map(now: datetime) -> list[dict[str, Any]]:
    mappings: list[tuple[str, str, str, int]] = [
        ("Finance", "AI_FCCS_RATIOS_V", "Financial KPI and ratio view", 1),
        ("Finance", "AI_FCCS_ENTITY_VALUES_V", "Entity-level financial values view", 2),
        ("Finance", "AI_FCCS_BUDGET_ACTUAL_V", "Budget versus actual financials view", 3),
        ("Human Resources", "NL2_HR_LOCATION", "HR location dimension", 1),
        ("Human Resources", "NL2_HR_DEPARTMENT", "HR department dimension", 2),
        ("Human Resources", "NL2_HR_EMPLOYEE", "HR employee dimension", 3),
        ("Human Resources", "NL2_HR_PAYROLL_MONTHLY", "HR monthly payroll fact", 4),
        ("Human Resources", "NL2_HR_REQUISITION", "HR recruiting requisition fact", 5),
        ("Supply Chain Management", "NL2_SC_SUPPLIER", "Supply chain supplier dimension", 1),
        ("Supply Chain Management", "NL2_SC_WAREHOUSE", "Supply chain warehouse dimension", 2),
        ("Supply Chain Management", "NL2_SC_PRODUCT", "Supply chain product dimension", 3),
        ("Supply Chain Management", "NL2_SC_PURCHASE_ORDER_LINE", "Supply chain purchase order line fact", 4),
        ("Supply Chain Management", "NL2_SC_INVENTORY_DAILY", "Supply chain daily inventory fact", 5),
    ]
    return [
        {
            "SUBJECT_AREA_NAME": subject_area_name,
            "TABLE_NAME": table_name,
            "TABLE_ROLE": table_role,
            "DISPLAY_SEQUENCE": display_sequence,
            "IS_ACTIVE_FLAG": "Y",
            "CREATED_AT": now,
        }
        for subject_area_name, table_name, table_role, display_sequence in mappings
    ]


def build_subject_area_signal_library(now: datetime) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    next_signal_id = 1
    next_sequence = 1

    def add_signals(
        subject_area_name: str,
        signal_type: str,
        signal_weight: Decimal,
        signal_texts: list[str],
        source_table_name: str | None = None,
    ) -> None:
        nonlocal next_signal_id, next_sequence
        seen: set[str] = set()
        for signal_text in signal_texts:
            normalized = signal_text.strip().lower()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            rows.append(
                {
                    "SIGNAL_ID": next_signal_id,
                    "SUBJECT_AREA_NAME": subject_area_name,
                    "SIGNAL_TYPE": signal_type,
                    "SIGNAL_TEXT": signal_text.strip(),
                    "SIGNAL_WEIGHT": signal_weight,
                    "SOURCE_TABLE_NAME": source_table_name,
                    "DISPLAY_SEQUENCE": next_sequence,
                    "IS_ACTIVE_FLAG": "Y",
                    "CREATED_AT": now,
                }
            )
            next_signal_id += 1
            next_sequence += 1

    add_signals(
        "Finance",
        "KEYWORD",
        q("4.50"),
        [
            "finance",
            "financials",
            "financial performance",
            "budget versus actual",
            "actual versus budget",
            "budget variance",
            "forecast versus actual",
            "p and l",
            "profit and loss",
            "cash flow",
            "balance sheet",
            "income statement",
            "liquidity ratio",
            "leverage ratio",
        ],
    )
    add_signals(
        "Finance",
        "METRIC",
        q("5.00"),
        [
            "net profit",
            "net income",
            "net earnings",
            "after tax profit",
            "gross profit",
            "operating profit",
            "income from operations",
            "ebitda",
            "ebit",
            "revenue",
            "sales revenue",
            "gross revenue",
            "total revenue",
            "equity",
            "shareholders equity",
            "net worth",
            "total liabilities",
            "current liabilities",
            "total assets",
            "current assets",
            "cash",
            "accounts receivable",
            "ar",
            "interest expense",
            "return on equity",
            "roe",
            "return on assets",
            "roa",
            "ebitda margin",
            "current ratio",
            "quick ratio",
            "acid test ratio",
            "debt to equity ratio",
            "debt to asset ratio",
            "loan to assets ratio",
            "net profit margin",
            "working capital",
            "interest coverage ratio",
            "gross profit percentage",
            "direct cost",
            "cost of sales",
            "g and a expense",
            "administrative expense",
            "overhead",
            "depreciation",
            "net finance cost",
            "tax liability",
            "net debt",
            "total debt",
            "property plant and equipment",
            "ppe",
            "investment properties",
            "financial investments",
            "investments in financial assets",
            "right of use assets",
            "inventory",
            "accounts payable",
            "trade payables",
            "leases",
            "provisions",
            "end of service benefits",
            "deferred income",
            "deferred revenue",
            "income tax provision",
            "bank overdraft",
            "deferred tax liability",
            "cash from financing",
            "cash from investments",
            "cash from operations",
            "operating cash flow",
            "cash balance beginning",
            "cash balance end",
            "net profit before tax",
            "capex",
            "free cash flow",
            "non cash adjustment",
            "working capital adjustment",
            "group cash flow",
        ],
    )
    add_signals(
        "Finance",
        "KPI",
        q("5.50"),
        ["Net Profit", "Operating Profit", "Revenue", "EBITDA", "Group Cash Flow"],
        "AI_FCCS_BUDGET_ACTUAL_V",
    )
    add_signals(
        "Finance",
        "QUESTION_EXAMPLE",
        q("6.00"),
        [
            "show ebitda by quarter",
            "budget vs actual revenue for fy25",
            "compare net profit and budget by month",
            "what is the current ratio by entity",
            "show total debt and cash by entity",
            "which entities have the highest free cash flow",
            "show revenue trend over time",
        ],
    )
    add_signals(
        "Finance",
        "BUSINESS_TERM",
        q("4.75"),
        [
            "fiscal year",
            "quarter",
            "half year",
            "month",
            "entity",
            "entity code",
            "entity name",
            "time dimension",
            "monthly",
            "quarterly",
            "yearly",
            "ytd",
        ],
    )

    add_signals(
        "Human Resources",
        "KEYWORD",
        q("4.50"),
        [
            "human resources",
            "hr",
            "people analytics",
            "workforce",
            "employee",
            "employees",
            "worker",
            "workers",
            "person number",
            "manager hierarchy",
            "direct reports",
            "headcount",
            "active headcount",
            "attrition",
            "turnover",
            "termination",
            "hire",
            "hiring",
            "recruiting",
            "requisition",
            "open positions",
            "payroll",
            "compensation",
        ],
    )
    add_signals(
        "Human Resources",
        "METRIC",
        q("5.00"),
        [
            "headcount",
            "active headcount",
            "employee count",
            "hire date",
            "termination date",
            "tenure",
            "base salary",
            "salary",
            "compensation",
            "fte",
            "full time equivalent",
            "remote work percent",
            "performance rating",
            "attrition risk",
            "gross pay",
            "net pay",
            "base pay",
            "bonus amount",
            "overtime amount",
            "allowance amount",
            "tax amount",
            "benefit cost",
            "deductions",
            "leave days",
            "overtime hours",
            "time to fill",
            "openings count",
            "candidate pipeline",
            "offer accepted count",
            "budgeted salary",
            "department budget",
            "cost center",
        ],
    )
    add_signals(
        "Human Resources",
        "BUSINESS_TERM",
        q("4.75"),
        [
            "department",
            "business unit",
            "job title",
            "job family",
            "job level",
            "employment status",
            "worker type",
            "location",
            "office",
            "country",
            "region",
            "hiring manager",
            "recruiting channel",
            "priority level",
            "filled date",
            "open date",
            "pay date",
        ],
    )
    add_signals(
        "Human Resources",
        "QUESTION_EXAMPLE",
        q("6.00"),
        [
            "show active headcount by department",
            "what was total gross payroll by month in 2025",
            "which managers have the most high attrition risk direct reports",
            "what is attrition rate by quarter",
            "how long does it take to fill requisitions by department",
            "how many open requisitions do we have by location and priority",
            "show overtime hours by department",
        ],
    )

    add_signals(
        "Supply Chain Management",
        "KEYWORD",
        q("4.50"),
        [
            "supply chain",
            "supply chain management",
            "procurement",
            "sourcing",
            "supplier",
            "vendor",
            "warehouse",
            "inventory",
            "stock",
            "sku",
            "product",
            "purchase order",
            "po line",
            "fulfillment",
            "logistics",
            "lead time",
            "backorder",
            "stockout",
        ],
    )
    add_signals(
        "Supply Chain Management",
        "METRIC",
        q("5.00"),
        [
            "quality rating",
            "payment terms",
            "lead time days",
            "preferred supplier",
            "supplier risk",
            "standard cost",
            "list price",
            "reorder point",
            "reorder quantity",
            "criticality band",
            "ordered quantity",
            "received quantity",
            "unit cost",
            "line amount",
            "freight amount",
            "receipt date",
            "promised date",
            "late delivery",
            "on time delivery",
            "expedite flag",
            "invoice match",
            "price variance",
            "quantity variance",
            "on hand quantity",
            "on order quantity",
            "reserved quantity",
            "damaged quantity",
            "backorder quantity",
            "daily demand quantity",
            "daily receipt quantity",
            "inventory value",
            "stockout flag",
            "service level target",
            "storage capacity",
        ],
    )
    add_signals(
        "Supply Chain Management",
        "BUSINESS_TERM",
        q("4.75"),
        [
            "supplier category",
            "supplier tier",
            "category manager",
            "warehouse type",
            "distribution center",
            "regional hub",
            "plant warehouse",
            "temperature control",
            "product category",
            "product family",
            "sourcing region",
            "lifecycle status",
            "make buy",
            "incoterm",
            "buyer name",
            "inventory snapshot",
        ],
    )
    add_signals(
        "Supply Chain Management",
        "QUESTION_EXAMPLE",
        q("6.00"),
        [
            "what is inventory value by warehouse on the latest snapshot date",
            "how many late purchase order lines did each supplier have",
            "which products are below reorder point",
            "what is the average actual lead time by supplier",
            "how many stockout days did each sku have",
            "which suppliers had above average spend but low quality",
            "which warehouse and product categories have rising backorders",
        ],
    )

    return rows


def allocate_department_sizes(total_employees: int) -> dict[str, int]:
    total_weight = sum(spec.workforce_weight for spec in DEPARTMENT_SPECS)
    raw_sizes = {
        spec.department_code: max(6, round(total_employees * spec.workforce_weight / total_weight))
        for spec in DEPARTMENT_SPECS
    }
    assigned = sum(raw_sizes.values())
    if assigned == total_employees:
        return raw_sizes

    ordered = sorted(DEPARTMENT_SPECS, key=lambda item: item.workforce_weight, reverse=True)
    while assigned != total_employees:
        for spec in ordered:
            code = spec.department_code
            if assigned == total_employees:
                break
            if assigned < total_employees:
                raw_sizes[code] += 1
                assigned += 1
            elif raw_sizes[code] > 6:
                raw_sizes[code] -= 1
                assigned -= 1
    return raw_sizes


def generate_employees(total_employees: int, seed: int, now: datetime) -> list[dict[str, Any]]:
    rnd = random.Random(seed)
    used_names: set[str] = set()
    locations = {spec.location_id: spec for spec in LOCATION_SPECS}
    departments = {spec.department_code: spec for spec in DEPARTMENT_SPECS}
    sizes = allocate_department_sizes(total_employees)
    employees: list[dict[str, Any]] = []
    next_number = 10001

    for dept_code, target_count in sizes.items():
        dept_spec = departments[dept_code]
        location_spec = next(spec for spec in LOCATION_SPECS if spec.location_code == dept_spec.home_location_code)
        catalog = DEPARTMENT_ROLE_CATALOG[dept_code]

        first_name, last_name, display_name = choose_name(rnd, used_names)
        head_id = f"E{next_number:05d}"
        next_number += 1
        head_salary = title_salary(catalog["head"][0], dept_code, location_spec.currency_code, rnd)
        employees.append(
            {
                "EMPLOYEE_ID": head_id,
                "PERSON_NUMBER": f"P{next_number:05d}",
                "FIRST_NAME": first_name,
                "LAST_NAME": last_name,
                "DISPLAY_NAME": display_name,
                "EMAIL_ADDRESS": f"{first_name.lower()}.{last_name.lower()}.{head_id.lower()}@synthetic.example.com",
                "GENDER": rnd.choice(["Female", "Male", "Non-Binary"]),
                "BIRTH_DATE": random_date(rnd, date(1973, 1, 1), date(1987, 12, 31)),
                "HIRE_DATE": random_date(rnd, date(2016, 1, 1), date(2021, 12, 31)),
                "TERMINATION_DATE": None,
                "EMPLOYMENT_STATUS": "ACTIVE",
                "WORKER_TYPE": "FULL_TIME",
                "JOB_TITLE": catalog["head"][0],
                "JOB_FAMILY": catalog["head"][1],
                "JOB_LEVEL": catalog["head"][2],
                "DEPARTMENT_ID": dept_spec.department_id,
                "LOCATION_ID": location_spec.location_id,
                "MANAGER_EMPLOYEE_ID": None,
                "BASE_SALARY_LOCAL": head_salary,
                "SALARY_CURRENCY": location_spec.currency_code,
                "FULL_TIME_EQUIVALENT": q("1.00"),
                "REMOTE_WORK_PCT": remote_pct_for(dept_code, "Director", rnd),
                "PERFORMANCE_RATING": q(rnd.uniform(3.8, 4.9)),
                "ATTRITION_RISK_BAND": "LOW",
                "CREATED_AT": now,
                "UPDATED_AT": now,
            }
        )

        manager_count = max(1, min(4, target_count // 6))
        manager_ids: list[str] = []
        for _ in range(manager_count):
            title, family, level, min_salary, max_salary = rnd.choice(catalog["manager_roles"])
            first_name, last_name, display_name = choose_name(rnd, used_names)
            employee_id = f"E{next_number:05d}"
            next_number += 1
            salary = salary_to_local(rnd.randint(min_salary, max_salary), location_spec.currency_code)
            manager_ids.append(employee_id)
            employees.append(
                {
                    "EMPLOYEE_ID": employee_id,
                    "PERSON_NUMBER": f"P{next_number:05d}",
                    "FIRST_NAME": first_name,
                    "LAST_NAME": last_name,
                    "DISPLAY_NAME": display_name,
                    "EMAIL_ADDRESS": f"{first_name.lower()}.{last_name.lower()}.{employee_id.lower()}@synthetic.example.com",
                    "GENDER": rnd.choice(["Female", "Male", "Non-Binary"]),
                    "BIRTH_DATE": random_date(rnd, date(1978, 1, 1), date(1992, 12, 31)),
                    "HIRE_DATE": random_date(rnd, date(2017, 1, 1), date(2023, 6, 30)),
                    "TERMINATION_DATE": None,
                    "EMPLOYMENT_STATUS": "ACTIVE",
                    "WORKER_TYPE": "FULL_TIME",
                    "JOB_TITLE": title,
                    "JOB_FAMILY": family,
                    "JOB_LEVEL": level,
                    "DEPARTMENT_ID": dept_spec.department_id,
                    "LOCATION_ID": location_spec.location_id,
                    "MANAGER_EMPLOYEE_ID": head_id,
                    "BASE_SALARY_LOCAL": salary,
                    "SALARY_CURRENCY": location_spec.currency_code,
                    "FULL_TIME_EQUIVALENT": q("1.00"),
                    "REMOTE_WORK_PCT": remote_pct_for(dept_code, "Manager", rnd),
                    "PERFORMANCE_RATING": q(rnd.uniform(3.4, 4.8)),
                    "ATTRITION_RISK_BAND": "LOW" if rnd.random() < 0.65 else "MEDIUM",
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                }
            )

        while len([row for row in employees if row["DEPARTMENT_ID"] == dept_spec.department_id]) < target_count:
            role = rnd.choice(catalog["individual_roles"])
            title, family, level, min_salary, max_salary = role
            first_name, last_name, display_name = choose_name(rnd, used_names)
            status = employment_status_for(rnd)
            worker_type = worker_type_for(dept_code, level, rnd)
            if worker_type == "INTERN":
                title = "Intern"
                family = f"{dept_spec.department_name} Internship"
                level = "IC1"
                min_salary, max_salary = 28000, 46000
            employee_id = f"E{next_number:05d}"
            next_number += 1

            if rnd.random() < 0.72:
                emp_location = location_spec
            else:
                emp_location = rnd.choice(LOCATION_SPECS)

            base_salary = salary_to_local(rnd.randint(min_salary, max_salary), emp_location.currency_code)
            fte = fte_for(worker_type, rnd)
            if worker_type == "PART_TIME":
                base_salary = q(base_salary * fte)
            elif worker_type == "INTERN":
                base_salary = q(base_salary * Decimal("0.85"))
            elif worker_type == "CONTRACTOR":
                base_salary = q(base_salary * Decimal("1.10"))

            hire_date = random_date(rnd, date(2018, 1, 1), date(2026, 2, 15))
            termination_date = None
            if status == "TERMINATED":
                termination_start = max(hire_date + timedelta(days=90), date(2024, 1, 1))
                termination_end = min(PAYROLL_END, hire_date + timedelta(days=900))
                if termination_start <= termination_end:
                    termination_date = random_date(rnd, termination_start, termination_end)
                else:
                    status = "ACTIVE"
            performance_rating = performance_rating_for(status, level, rnd)
            attrition_risk = attrition_risk_for(status, performance_rating, dept_code, rnd)
            manager_employee_id = rnd.choice(manager_ids) if manager_ids else head_id

            employees.append(
                {
                    "EMPLOYEE_ID": employee_id,
                    "PERSON_NUMBER": f"P{next_number:05d}",
                    "FIRST_NAME": first_name,
                    "LAST_NAME": last_name,
                    "DISPLAY_NAME": display_name,
                    "EMAIL_ADDRESS": f"{first_name.lower()}.{last_name.lower()}.{employee_id.lower()}@synthetic.example.com",
                    "GENDER": rnd.choice(["Female", "Male", "Non-Binary"]),
                    "BIRTH_DATE": random_date(rnd, date(1988, 1, 1), date(2003, 12, 31)),
                    "HIRE_DATE": hire_date,
                    "TERMINATION_DATE": termination_date,
                    "EMPLOYMENT_STATUS": status,
                    "WORKER_TYPE": worker_type,
                    "JOB_TITLE": title,
                    "JOB_FAMILY": family,
                    "JOB_LEVEL": level,
                    "DEPARTMENT_ID": dept_spec.department_id,
                    "LOCATION_ID": emp_location.location_id,
                    "MANAGER_EMPLOYEE_ID": manager_employee_id,
                    "BASE_SALARY_LOCAL": base_salary,
                    "SALARY_CURRENCY": emp_location.currency_code,
                    "FULL_TIME_EQUIVALENT": fte,
                    "REMOTE_WORK_PCT": remote_pct_for(dept_code, level, rnd),
                    "PERFORMANCE_RATING": performance_rating,
                    "ATTRITION_RISK_BAND": attrition_risk,
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                }
            )

    employees.sort(key=lambda row: (row["DEPARTMENT_ID"], {"Director": 0, "Manager": 1}.get(str(row["JOB_LEVEL"]), 2), row["EMPLOYEE_ID"]))
    return employees


def generate_payroll_rows(employees: list[dict[str, Any]], seed: int, now: datetime) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    payroll_id = 1
    location_map = {spec.location_id: spec for spec in LOCATION_SPECS}
    department_code_by_id = {spec.department_id: spec.department_code for spec in DEPARTMENT_SPECS}

    for employee in employees:
        rnd = random.Random(f"{seed}:payroll:{employee['EMPLOYEE_ID']}")
        hire_date = employee["HIRE_DATE"]
        termination_date = employee["TERMINATION_DATE"]
        worker_type = str(employee["WORKER_TYPE"])
        dept_code = department_code_by_id[int(employee["DEPARTMENT_ID"])]
        location = location_map[int(employee["LOCATION_ID"])]
        annual_salary = q(employee["BASE_SALARY_LOCAL"])
        monthly_base = q(annual_salary / Decimal("12"))

        for month_start in month_starts(PAYROLL_START, PAYROLL_END):
            period_end = month_end(month_start)
            if hire_date > period_end:
                continue
            if termination_date and termination_date < month_start:
                continue

            pay_factor = Decimal("1.00")
            if hire_date.year == month_start.year and hire_date.month == month_start.month:
                pay_factor = q(rnd.uniform(0.45, 1.00))
            if termination_date and termination_date.year == month_start.year and termination_date.month == month_start.month:
                pay_factor = q(rnd.uniform(0.35, 0.90))

            leave_days = q(rnd.uniform(0.0, 2.0))
            if employee["EMPLOYMENT_STATUS"] == "ON_LEAVE" and month_start >= date(2025, 7, 1):
                leave_days = q(rnd.uniform(5.0, 18.0))

            base_pay = q(monthly_base * pay_factor)
            bonus_rate = Decimal("0.00")
            if month_start.month in (3, 6, 9, 12):
                if dept_code in {"SAL", "CSS"}:
                    bonus_rate = q(rnd.uniform(0.08, 0.25))
                elif dept_code in {"ENG", "PRD", "FIN"}:
                    bonus_rate = q(rnd.uniform(0.03, 0.12))
                else:
                    bonus_rate = q(rnd.uniform(0.02, 0.10))
            bonus_amount = q(base_pay * bonus_rate)

            overtime_amount = q(0)
            overtime_hours = q(0)
            if dept_code in {"MFG", "LOG", "QTY"}:
                overtime_hours = q(rnd.uniform(2.0, 18.0) if leave_days < Decimal("5.0") else rnd.uniform(0.0, 4.0))
                overtime_amount = q(base_pay * Decimal("0.0045") * overtime_hours)
            elif worker_type == "CONTRACTOR":
                overtime_hours = q(rnd.uniform(0.0, 6.0))
                overtime_amount = q(base_pay * Decimal("0.0035") * overtime_hours)

            allowance_amount = q(base_pay * q(rnd.uniform(0.01, 0.05)))
            gross_pay = q(base_pay + bonus_amount + overtime_amount + allowance_amount)
            tax_amount = q(gross_pay * pay_tax_rate(location.country_name, rnd))
            benefit_cost = q(gross_pay * benefit_rate(worker_type, rnd))
            other_deduction = q(gross_pay * q(rnd.uniform(0.005, 0.018)))
            deductions = q(tax_amount + benefit_cost + other_deduction)
            net_pay = q(gross_pay - deductions)

            rows.append(
                {
                    "PAYROLL_ID": payroll_id,
                    "EMPLOYEE_ID": employee["EMPLOYEE_ID"],
                    "PAYROLL_YEAR": month_start.year,
                    "PAYROLL_MONTH": month_start.month,
                    "PERIOD_START_DATE": month_start,
                    "PERIOD_END_DATE": period_end,
                    "PAY_DATE": period_end + timedelta(days=5),
                    "BASE_PAY_AMOUNT": base_pay,
                    "BONUS_AMOUNT": bonus_amount,
                    "OVERTIME_AMOUNT": overtime_amount,
                    "ALLOWANCE_AMOUNT": allowance_amount,
                    "GROSS_PAY_AMOUNT": gross_pay,
                    "TAX_AMOUNT": tax_amount,
                    "BENEFIT_COST_AMOUNT": benefit_cost,
                    "DEDUCTIONS_AMOUNT": deductions,
                    "NET_PAY_AMOUNT": net_pay,
                    "LEAVE_DAYS": leave_days,
                    "OVERTIME_HOURS": overtime_hours,
                    "PAY_STATUS": "PAID",
                    "CREATED_AT": now,
                }
            )
            payroll_id += 1

    return rows


def generate_requisitions(
    requisition_count: int,
    employees: list[dict[str, Any]],
    seed: int,
    now: datetime,
) -> list[dict[str, Any]]:
    rnd = random.Random(f"{seed}:requisitions")
    managers_by_dept: dict[int, list[dict[str, Any]]] = defaultdict(list)
    department_code_by_id = {spec.department_id: spec.department_code for spec in DEPARTMENT_SPECS}
    location_map = {spec.location_id: spec for spec in LOCATION_SPECS}

    for employee in employees:
        if employee["JOB_LEVEL"] in {"Director", "Manager"} and employee["EMPLOYMENT_STATUS"] == "ACTIVE":
            managers_by_dept[int(employee["DEPARTMENT_ID"])].append(employee)

    weighted_departments = []
    for spec in DEPARTMENT_SPECS:
        weight = spec.workforce_weight + (8 if spec.department_code in {"ENG", "SAL", "MFG", "LOG"} else 0)
        weighted_departments.extend([spec] * weight)

    rows: list[dict[str, Any]] = []
    for idx in range(1, requisition_count + 1):
        dept_spec = rnd.choice(weighted_departments)
        dept_code = dept_spec.department_code
        hiring_manager = rnd.choice(managers_by_dept[dept_spec.department_id])
        location_id = hiring_manager["LOCATION_ID"]
        location = location_map[int(location_id)]
        role = rnd.choice(DEPARTMENT_ROLE_CATALOG[dept_code]["individual_roles"])
        title = role[0]

        employment_type = rnd.choices(
            ["FULL_TIME", "PART_TIME", "CONTRACTOR", "INTERN"],
            weights=[75, 8, 12, 5],
            k=1,
        )[0]
        openings_count = rnd.choices([1, 2, 3, 4], weights=[66, 18, 10, 6], k=1)[0]
        reason = rnd.choices(
            ["BACKFILL", "GROWTH", "INTERNAL_MOVE", "NEW_PRODUCT"],
            weights=[42, 34, 10, 14],
            k=1,
        )[0]
        priority = rnd.choices(["CRITICAL", "HIGH", "MEDIUM", "LOW"], weights=[18, 34, 36, 12], k=1)[0]
        open_date = random_date(rnd, date(2024, 1, 1), date(2026, 3, 10))
        target_fill_date = open_date + timedelta(days=rnd.randint(35, 95))
        status = rnd.choices(
            ["FILLED", "OPEN", "ON_HOLD", "CANCELLED"],
            weights=[56, 24, 10, 10],
            k=1,
        )[0]
        filled_date = None
        if status == "FILLED":
            filled_date = target_fill_date + timedelta(days=rnd.randint(-18, 35))
        pipeline_count = rnd.randint(4, 32) * openings_count
        offer_accepted_count = 0
        if status == "FILLED":
            offer_accepted_count = openings_count
        elif status == "OPEN" and rnd.random() < 0.18:
            offer_accepted_count = rnd.randint(0, max(1, openings_count - 1))
        budgeted_salary = title_salary(title, dept_code, location.currency_code, rnd)
        if employment_type == "PART_TIME":
            budgeted_salary = q(budgeted_salary * Decimal("0.65"))
        elif employment_type == "CONTRACTOR":
            budgeted_salary = q(budgeted_salary * Decimal("1.12"))
        elif employment_type == "INTERN":
            budgeted_salary = q(budgeted_salary * Decimal("0.42"))

        rows.append(
            {
                "REQUISITION_ID": idx,
                "REQUISITION_CODE": f"REQ-{open_date.year}-{idx:04d}",
                "DEPARTMENT_ID": dept_spec.department_id,
                "HIRING_MANAGER_ID": hiring_manager["EMPLOYEE_ID"],
                "LOCATION_ID": location_id,
                "JOB_TITLE": title,
                "EMPLOYMENT_TYPE": employment_type,
                "REQUISITION_REASON": reason,
                "PRIORITY_LEVEL": priority,
                "OPENINGS_COUNT": openings_count,
                "OPEN_DATE": open_date,
                "TARGET_FILL_DATE": target_fill_date,
                "FILLED_DATE": filled_date,
                "REQUISITION_STATUS": status,
                "CANDIDATE_PIPELINE_COUNT": pipeline_count,
                "OFFER_ACCEPTED_COUNT": offer_accepted_count,
                "RECRUITING_CHANNEL": rnd.choice(["Employee Referral", "Agency", "Job Board", "Campus", "Internal Mobility"]),
                "BUDGETED_SALARY_LOCAL": budgeted_salary,
                "SALARY_CURRENCY": location.currency_code,
                "CREATED_AT": now,
            }
        )

    return rows


def build_supply_chain_dimensions(now: datetime, product_count: int, seed: int) -> dict[str, list[dict[str, Any]]]:
    suppliers = [
        {
            "SUPPLIER_ID": spec.supplier_id,
            "SUPPLIER_CODE": spec.supplier_code,
            "SUPPLIER_NAME": spec.supplier_name,
            "SUPPLIER_CATEGORY": spec.supplier_category,
            "SUPPLIER_TIER": spec.supplier_tier,
            "SUPPLIER_STATUS": spec.supplier_status,
            "COUNTRY_NAME": spec.country_name,
            "REGION_NAME": spec.region_name,
            "PREFERRED_FLAG": spec.preferred_flag,
            "RISK_LEVEL": spec.risk_level,
            "CATEGORY_MANAGER": spec.category_manager,
            "PAYMENT_TERMS_DAYS": spec.payment_terms_days,
            "LEAD_TIME_DAYS": spec.lead_time_days,
            "QUALITY_RATING": spec.quality_rating,
            "CREATED_AT": now,
        }
        for spec in SUPPLIER_SPECS
    ]
    warehouses = [
        {
            "WAREHOUSE_ID": spec.warehouse_id,
            "WAREHOUSE_CODE": spec.warehouse_code,
            "WAREHOUSE_NAME": spec.warehouse_name,
            "CITY": spec.city,
            "STATE_PROVINCE": spec.state_province,
            "COUNTRY_NAME": spec.country_name,
            "REGION_NAME": spec.region_name,
            "WAREHOUSE_TYPE": spec.warehouse_type,
            "SERVICE_LEVEL_TARGET_PCT": spec.service_level_target_pct,
            "STORAGE_CAPACITY_UNITS": spec.storage_capacity_units,
            "TEMPERATURE_CONTROL_FLAG": spec.temperature_control_flag,
            "CREATED_AT": now,
        }
        for spec in WAREHOUSE_SPECS
    ]

    rnd = random.Random(f"{seed}:products")
    suppliers_by_category: dict[str, list[SupplierSpec]] = defaultdict(list)
    for spec in SUPPLIER_SPECS:
        suppliers_by_category[spec.supplier_category].append(spec)

    product_templates = [
        ("Electronics", "Sensors", "Pressure Sensor", 45, 95, "BUY", "HIGH"),
        ("Electronics", "Controllers", "Motor Controller", 120, 240, "BUY", "HIGH"),
        ("Electronics", "Harnesses", "Wire Harness", 28, 58, "BUY", "MEDIUM"),
        ("Mechanical Components", "Valves", "Flow Control Valve", 55, 115, "BUY", "HIGH"),
        ("Mechanical Components", "Drive Assemblies", "Servo Drive Assembly", 150, 320, "BUY", "HIGH"),
        ("Mechanical Components", "Fasteners", "Precision Fastener Kit", 9, 18, "BUY", "LOW"),
        ("Packaging", "Cartons", "Corrugated Carton", 2, 5, "BUY", "LOW"),
        ("Packaging", "Sterile Trays", "Sterile Packaging Tray", 3, 8, "BUY", "MEDIUM"),
        ("Chemicals", "Resins", "Industrial Resin Blend", 18, 42, "BUY", "MEDIUM"),
        ("Energy Storage", "Battery Packs", "Lithium Battery Pack", 130, 290, "BUY", "HIGH"),
    ]

    products: list[dict[str, Any]] = []
    for idx in range(1, product_count + 1):
        category, family, base_name, low_cost, high_cost, make_buy, criticality = product_templates[(idx - 1) % len(product_templates)]
        matching_suppliers = suppliers_by_category[category]
        primary_supplier = rnd.choice(matching_suppliers)
        standard_cost = q(rnd.uniform(low_cost, high_cost))
        list_price = q(standard_cost * q(rnd.uniform(1.35, 2.25)))
        reorder_point = rnd.randint(120, 1800) if criticality != "LOW" else rnd.randint(250, 2400)
        reorder_qty = int(reorder_point * rnd.uniform(1.5, 3.2))
        lifecycle_status = rnd.choices(["ACTIVE", "NPI", "EOL"], weights=[84, 10, 6], k=1)[0]

        products.append(
            {
                "PRODUCT_ID": idx,
                "SKU_CODE": f"SKU-{category[:3].upper()}-{idx:04d}",
                "PRODUCT_NAME": f"{base_name} {idx:02d}",
                "PRODUCT_CATEGORY": category,
                "PRODUCT_FAMILY": family,
                "UNIT_OF_MEASURE": "EA",
                "STANDARD_COST_USD": standard_cost,
                "LIST_PRICE_USD": list_price,
                "PRIMARY_SUPPLIER_ID": primary_supplier.supplier_id,
                "MAKE_BUY_FLAG": make_buy,
                "SOURCING_REGION": primary_supplier.region_name,
                "CRITICALITY_BAND": criticality,
                "REORDER_POINT_UNITS": reorder_point,
                "REORDER_QTY_UNITS": reorder_qty,
                "LIFECYCLE_STATUS": lifecycle_status,
                "CREATED_AT": now,
            }
        )

    return {
        "NL2_SC_SUPPLIER": suppliers,
        "NL2_SC_WAREHOUSE": warehouses,
        "NL2_SC_PRODUCT": products,
    }


def warehouse_candidates_for_region(region_name: str) -> list[WarehouseSpec]:
    candidates = [spec for spec in WAREHOUSE_SPECS if spec.region_name == region_name]
    return candidates or WAREHOUSE_SPECS


def assign_product_warehouses(products: list[dict[str, Any]], seed: int) -> dict[int, list[int]]:
    rnd = random.Random(f"{seed}:warehouse-assign")
    assignments: dict[int, list[int]] = {}
    for product in products:
        region_candidates = warehouse_candidates_for_region(str(product["SOURCING_REGION"]))
        fallback = [spec for spec in WAREHOUSE_SPECS if spec.warehouse_type != "Plant Warehouse"]
        primary = rnd.choice(region_candidates)
        pool = {primary.warehouse_id}
        extra_pool = [spec.warehouse_id for spec in fallback if spec.warehouse_id != primary.warehouse_id]
        extra_count = rnd.choices([0, 1, 2], weights=[18, 62, 20], k=1)[0]
        rnd.shuffle(extra_pool)
        for warehouse_id in extra_pool[:extra_count]:
            pool.add(warehouse_id)
        assignments[int(product["PRODUCT_ID"])] = sorted(pool)
    return assignments


def generate_purchase_orders(
    products: list[dict[str, Any]],
    assignments: dict[int, list[int]],
    po_target: int,
    seed: int,
    now: datetime,
) -> list[dict[str, Any]]:
    rnd = random.Random(f"{seed}:po-lines")
    product_map = {int(product["PRODUCT_ID"]): product for product in products}
    supplier_map = {spec.supplier_id: spec for spec in SUPPLIER_SPECS}
    rows: list[dict[str, Any]] = []
    po_line_id = 1
    po_number_id = 5001
    buyers = ["Ava Brooks", "Noah Carter", "Mia Campbell", "Ethan Reed", "Priya Menon", "Liam Foster"]
    incoterms = ["FOB", "CIF", "DDP", "FCA"]

    combos: list[tuple[int, int]] = []
    for product_id, warehouse_ids in assignments.items():
        for warehouse_id in warehouse_ids:
            combos.append((product_id, warehouse_id))
    rnd.shuffle(combos)

    while len(rows) < po_target:
        for product_id, warehouse_id in combos:
            if len(rows) >= po_target:
                break
            product = product_map[product_id]
            supplier = supplier_map[int(product["PRIMARY_SUPPLIER_ID"])]
            order_date = random_date(rnd, date(2024, 1, 1), date(2026, 3, 15))
            promised_date = order_date + timedelta(days=max(5, supplier.lead_time_days + rnd.randint(-6, 18)))
            status = rnd.choices(
                ["RECEIVED", "PARTIALLY_RECEIVED", "OPEN", "CANCELLED"],
                weights=[62, 15, 18, 5],
                k=1,
            )[0]
            receipt_date = None
            ordered_qty = Decimal(rnd.randint(int(product["REORDER_QTY_UNITS"] * 0.6), int(product["REORDER_QTY_UNITS"] * 1.8)))
            received_qty = Decimal("0")
            if status == "RECEIVED":
                receipt_date = promised_date + timedelta(days=rnd.randint(-3, 14))
                received_qty = ordered_qty
            elif status == "PARTIALLY_RECEIVED":
                receipt_date = promised_date + timedelta(days=rnd.randint(0, 18))
                received_qty = q(ordered_qty * q(rnd.uniform(0.45, 0.92)))
            elif status == "OPEN" and promised_date < INVENTORY_END:
                if rnd.random() < 0.35:
                    receipt_date = promised_date + timedelta(days=rnd.randint(2, 20))
                    received_qty = q(ordered_qty * q(rnd.uniform(0.15, 0.55)))
                    status = "PARTIALLY_RECEIVED"
            unit_cost = q(product["STANDARD_COST_USD"] * q(rnd.uniform(0.92, 1.11)))
            line_amount = q(unit_cost * ordered_qty)
            expedite_flag = "Y" if product["CRITICALITY_BAND"] == "HIGH" and rnd.random() < 0.22 else "N"
            freight_amount = q(line_amount * q(rnd.uniform(0.01, 0.07 if expedite_flag == "Y" else 0.045)))

            rows.append(
                {
                    "PO_LINE_ID": po_line_id,
                    "PO_NUMBER": f"PO-{order_date.year}-{po_number_id:05d}",
                    "PO_LINE_NUMBER": 1,
                    "SUPPLIER_ID": supplier.supplier_id,
                    "PRODUCT_ID": product_id,
                    "WAREHOUSE_ID": warehouse_id,
                    "BUYER_NAME": rnd.choice(buyers),
                    "ORDER_DATE": order_date,
                    "PROMISED_DATE": promised_date,
                    "RECEIPT_DATE": receipt_date,
                    "PO_STATUS": status,
                    "ORDERED_QTY": q(ordered_qty),
                    "RECEIVED_QTY": q(received_qty),
                    "UNIT_COST_USD": unit_cost,
                    "LINE_AMOUNT_USD": line_amount,
                    "FREIGHT_AMOUNT_USD": freight_amount,
                    "EXPEDITE_FLAG": expedite_flag,
                    "INCOTERM_CODE": rnd.choice(incoterms),
                    "INVOICE_MATCH_STATUS": rnd.choices(
                        ["MATCHED", "PRICE_VARIANCE", "QTY_VARIANCE", "PENDING"],
                        weights=[72, 10, 10, 8],
                        k=1,
                    )[0],
                    "CREATED_AT": now,
                }
            )
            po_line_id += 1
            po_number_id += 1
    return rows


def generate_inventory_snapshots(
    products: list[dict[str, Any]],
    assignments: dict[int, list[int]],
    po_lines: list[dict[str, Any]],
    seed: int,
    now: datetime,
) -> list[dict[str, Any]]:
    rnd = random.Random(f"{seed}:inventory")
    rows: list[dict[str, Any]] = []
    snapshot_id = 1
    product_map = {int(product["PRODUCT_ID"]): product for product in products}

    receipts_by_combo: dict[tuple[int, int], dict[date, Decimal]] = defaultdict(lambda: defaultdict(lambda: Decimal("0")))
    on_order_events: dict[tuple[int, int], dict[date, Decimal]] = defaultdict(lambda: defaultdict(lambda: Decimal("0")))
    for po in po_lines:
        combo = (int(po["PRODUCT_ID"]), int(po["WAREHOUSE_ID"]))
        order_date = po["ORDER_DATE"]
        on_order_events[combo][order_date] += Decimal(str(po["ORDERED_QTY"]))
        if po["RECEIPT_DATE"] is not None and Decimal(str(po["RECEIVED_QTY"])) > 0:
            receipt_date = po["RECEIPT_DATE"]
            received_qty = Decimal(str(po["RECEIVED_QTY"]))
            receipts_by_combo[combo][receipt_date] += received_qty
            on_order_events[combo][receipt_date] -= received_qty

    for product in products:
        product_id = int(product["PRODUCT_ID"])
        reorder_point = Decimal(str(product["REORDER_POINT_UNITS"]))
        reorder_qty = Decimal(str(product["REORDER_QTY_UNITS"]))
        base_daily_demand = max(1, int(reorder_point / Decimal("22")))
        if str(product["CRITICALITY_BAND"]) == "HIGH":
            base_daily_demand = int(base_daily_demand * 1.25)
        elif str(product["CRITICALITY_BAND"]) == "LOW":
            base_daily_demand = max(1, int(base_daily_demand * 0.8))

        for warehouse_id in assignments[product_id]:
            combo = (product_id, warehouse_id)
            combo_rnd = random.Random(f"{seed}:inventory:{product_id}:{warehouse_id}")
            on_hand = q(reorder_qty * Decimal(str(combo_rnd.uniform(1.2, 2.2))))
            on_order_qty = Decimal("0")

            for snapshot_date in daterange(INVENTORY_START, INVENTORY_END):
                on_order_qty += on_order_events[combo].get(snapshot_date, Decimal("0"))
                daily_receipt = q(receipts_by_combo[combo].get(snapshot_date, Decimal("0")))
                weekday_factor = Decimal("0.75") if snapshot_date.weekday() >= 5 else Decimal("1.00")
                daily_demand = q(Decimal(base_daily_demand) * weekday_factor * Decimal(str(combo_rnd.uniform(0.65, 1.35))))
                damaged_qty = q(daily_demand * Decimal(str(combo_rnd.uniform(0.00, 0.03))))
                reserved_qty = q(daily_demand * Decimal(str(combo_rnd.uniform(0.08, 0.30))))

                available_before_demand = on_hand + daily_receipt
                fulfilled = min(available_before_demand, daily_demand + damaged_qty)
                backorder_qty = q(max(Decimal("0"), (daily_demand + damaged_qty) - available_before_demand))
                on_hand = q(max(Decimal("0"), available_before_demand - fulfilled))
                stockout_flag = "Y" if backorder_qty > 0 or on_hand == 0 else "N"
                inventory_value = q(on_hand * Decimal(str(product["STANDARD_COST_USD"])))

                rows.append(
                    {
                        "INVENTORY_SNAPSHOT_ID": snapshot_id,
                        "SNAPSHOT_DATE": snapshot_date,
                        "PRODUCT_ID": product_id,
                        "WAREHOUSE_ID": warehouse_id,
                        "ON_HAND_QTY": on_hand,
                        "ON_ORDER_QTY": q(max(Decimal("0"), on_order_qty)),
                        "RESERVED_QTY": reserved_qty,
                        "DAMAGED_QTY": damaged_qty,
                        "BACKORDER_QTY": backorder_qty,
                        "DAILY_DEMAND_QTY": daily_demand,
                        "DAILY_RECEIPT_QTY": daily_receipt,
                        "INVENTORY_VALUE_USD": inventory_value,
                        "STOCKOUT_FLAG": stockout_flag,
                        "CREATED_AT": now,
                    }
                )
                snapshot_id += 1

                if on_hand < reorder_point * Decimal("0.40") and combo_rnd.random() < 0.25:
                    on_hand = q(on_hand + reorder_qty * Decimal(str(combo_rnd.uniform(0.20, 0.45))))

    return rows


def build_dataset(
    employee_count: int,
    requisition_count: int,
    product_count: int,
    po_target: int,
    seed: int,
) -> dict[str, list[dict[str, Any]]]:
    now = datetime.utcnow()
    dataset: dict[str, list[dict[str, Any]]] = {}

    dataset["NL2_SUBJECT_AREA_TABLE_MAP"] = build_subject_area_table_map(now)
    dataset["NL2_SUBJECT_AREA_SIGNAL_LIB"] = build_subject_area_signal_library(now)
    dataset.update(build_hr_dimensions(now))
    employees = generate_employees(employee_count, seed, now)
    payroll = generate_payroll_rows(employees, seed, now)
    requisitions = generate_requisitions(requisition_count, employees, seed, now)
    dataset["NL2_HR_EMPLOYEE"] = employees
    dataset["NL2_HR_PAYROLL_MONTHLY"] = payroll
    dataset["NL2_HR_REQUISITION"] = requisitions

    sc_dimensions = build_supply_chain_dimensions(now, product_count, seed)
    dataset.update(sc_dimensions)
    products = sc_dimensions["NL2_SC_PRODUCT"]
    assignments = assign_product_warehouses(products, seed)
    po_lines = generate_purchase_orders(products, assignments, po_target, seed, now)
    inventory = generate_inventory_snapshots(products, assignments, po_lines, seed, now)
    dataset["NL2_SC_PURCHASE_ORDER_LINE"] = po_lines
    dataset["NL2_SC_INVENTORY_DAILY"] = inventory
    return dataset


def print_summary(dataset: dict[str, list[dict[str, Any]]]) -> None:
    print("TABLE_ROW_COUNTS")
    for table_name in TABLE_INSERT_ORDER:
        print(f"{table_name}\t{len(dataset.get(table_name, []))}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Create and seed an NL2SQL evaluation schema for HR and Supply Chain.")
    parser.add_argument("--seed", type=int, default=SEED, help="Random seed for deterministic synthetic data.")
    parser.add_argument("--employee-count", type=int, default=180, help="Number of employees to generate.")
    parser.add_argument("--requisition-count", type=int, default=72, help="Number of requisitions to generate.")
    parser.add_argument("--product-count", type=int, default=60, help="Number of products to generate.")
    parser.add_argument("--po-line-count", type=int, default=900, help="Number of purchase order lines to generate.")
    parser.add_argument("--dry-run", action="store_true", help="Create the schema and load data, then rollback instead of commit.")
    args = parser.parse_args()

    dataset = build_dataset(
        employee_count=args.employee_count,
        requisition_count=args.requisition_count,
        product_count=args.product_count,
        po_target=args.po_line_count,
        seed=args.seed,
    )
    print_summary(dataset)

    conn = get_connection()
    try:
        cur = conn.cursor()
        create_schema(cur)
        for table_name in TABLE_INSERT_ORDER:
            insert_rows(cur, table_name, dataset.get(table_name, []))
        if args.dry_run:
            conn.rollback()
            print("ROLLED_BACK")
        else:
            conn.commit()
            print("COMMITTED")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
