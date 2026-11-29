r"""Download 30 World Bank indicators for Iraq, export CSVs, and load SQL Server.

Requirements:
    pip install requests pandas pyodbc

Configure SQL Server with environment variables (or edit the defaults below):
    SQL_SERVER  - e.g. localhost\SQLEXPRESS or localhost
    SQL_DRIVER  - e.g. ODBC Driver 18 for SQL Server
    SQL_USER    - optional; omit for Windows Integrated Authentication
    SQL_PASSWORD- optional; used with SQL_USER
"""

from __future__ import annotations

import os
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pandas as pd
import pyodbc
import requests

# ---------------------------------------------------------------------------
# 1. Project settings
# ---------------------------------------------------------------------------
COUNTRY_CODE = "IRQ"
DATABASE_NAME = "Iraq_Economic_Analysis"
SOURCE_ID = 2  # World Development Indicators (WDI)
SOURCE_NAME = "World Development Indicators"
API_BASE = "https://api.worldbank.org/v2"
SQL_VALUE_PRECISION = 38
SQL_VALUE_SCALE = 26

OUTPUT_DIR = Path(__file__).resolve().parent / "output"
LONG_CSV = OUTPUT_DIR / "iraq_economic_indicators_long.csv"
WIDE_CSV = OUTPUT_DIR / "iraq_economic_indicators_wide.csv"

# Indicator code: fallback English name. The API-provided official name
# replaces this fallback whenever the series is present in the response.
INDICATORS: dict[str, str] = {
    "NY.GDP.MKTP.CD": "GDP (current US$)",
    "NY.GDP.MKTP.KD.ZG": "GDP growth (annual %)",
    "NY.GDP.PCAP.CD": "GDP per capita (current US$)",
    "NY.GDP.PCAP.KD.ZG": "GDP per capita growth (annual %)",
    "FP.CPI.TOTL.ZG": "Inflation, consumer prices (annual %)",
    "SL.UEM.TOTL.ZS": "Unemployment, total (% of total labor force)",
    "SL.TLF.TOTL.IN": "Labor force, total",
    "NE.EXP.GNFS.ZS": "Exports of goods and services (% of GDP)",
    "NE.IMP.GNFS.ZS": "Imports of goods and services (% of GDP)",
    "NE.TRD.GNFS.ZS": "Trade (% of GDP)",
    "BN.CAB.XOKA.GD.ZS": "Current account balance (% of GDP)",
    "BX.KLT.DINV.WD.GD.ZS": "Foreign direct investment, net inflows (% of GDP)",
    "NE.GDI.TOTL.ZS": "Gross capital formation (% of GDP)",
    "NY.GNS.ICTR.ZS": "Gross savings (% of GDP)",
    "NV.AGR.TOTL.ZS": "Agriculture, value added (% of GDP)",
    "NV.IND.TOTL.ZS": "Industry, value added (% of GDP)",
    "NV.IND.MANF.ZS": "Manufacturing, value added (% of GDP)",
    "NV.SRV.TOTL.ZS": "Services, value added (% of GDP)",
    "SL.AGR.EMPL.ZS": "Employment in agriculture (% of total employment)",
    "SL.IND.EMPL.ZS": "Employment in industry (% of total employment)",
    "SL.SRV.EMPL.ZS": "Employment in services (% of total employment)",
    "GC.DOD.TOTL.GD.ZS": "Central government debt, total (% of GDP)",
    "GC.REV.XGRT.GD.ZS": "Revenue, excluding grants (% of GDP)",
    "GC.XPN.TOTL.GD.ZS": "Expense (% of GDP)",
    "SP.POP.TOTL": "Population, total",
    "SP.POP.GROW": "Population growth (annual %)",
    "SP.URB.TOTL.IN.ZS": "Urban population (% of total population)",
    "EG.ELC.ACCS.ZS": "Access to electricity (% of population)",
    "IT.NET.USER.ZS": "Individuals using the Internet (% of population)",
    "SP.DYN.LE00.IN": "Life expectancy at birth, total (years)",
}

session = requests.Session()
session.headers.update({"User-Agent": "IraqEconomicAnalysis/1.0 (World Bank API data project)"})


# ---------------------------------------------------------------------------
# 2. World Bank API helpers
# ---------------------------------------------------------------------------
def wb_get_json(url: str, params: dict[str, Any] | None = None) -> Any:
    """GET JSON from the World Bank API with basic retry/backoff."""
    last_error: Exception | None = None

    for attempt in range(4):
        try:
            response = session.get(url, params=params, timeout=60)
            if response.status_code in (429, 500, 502, 503, 504):
                response.raise_for_status()
            response.raise_for_status()
            payload = response.json(parse_float=Decimal)

            # World Bank sometimes returns API errors inside a JSON array.
            if (
                isinstance(payload, list)
                and payload
                and isinstance(payload[0], dict)
                and "message" in payload[0]
            ):
                raise RuntimeError(f"World Bank API error: {payload[0]['message']}")

            return payload

        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt == 3:
                break
            time.sleep(2 ** attempt)

    raise RuntimeError(f"Could not retrieve World Bank API response: {last_error}")


def fetch_all_pages(endpoint: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Fetch every page returned by a World Bank API endpoint."""
    all_records: list[dict[str, Any]] = []
    page = 1

    while True:
        page_params = {**params, "page": page}
        payload = wb_get_json(endpoint, page_params)

        if not isinstance(payload, list) or len(payload) < 2:
            raise RuntimeError(f"Unexpected World Bank API response: {payload!r}")

        metadata = payload[0] or {}
        page_records = payload[1] or []
        if page_records:
            all_records.extend(page_records)

        total_pages = int(metadata.get("pages", 1))
        if page >= total_pages:
            break
        page += 1

    return all_records


def fetch_world_bank_records() -> list[dict[str, Any]]:
    """Fetch the 30 WDI series in one request; fall back to per-series calls."""
    codes = list(INDICATORS.keys())
    batch_endpoint = f"{API_BASE}/country/{COUNTRY_CODE}/indicator/{';'.join(codes)}"
    common_params = {"format": "json", "source": SOURCE_ID, "per_page": 20000}

    try:
        records = fetch_all_pages(batch_endpoint, common_params)
        if records:
            found_codes = {
                (item.get("indicator") or {}).get("id")
                for item in records
                if (item.get("indicator") or {}).get("id")
            }
            missing_codes = [code for code in codes if code not in found_codes]
            if missing_codes:
                print(f"Batch returned data for {len(found_codes)} indicators; checking {len(missing_codes)} without rows individually...")
                for code in missing_codes:
                    endpoint = f"{API_BASE}/country/{COUNTRY_CODE}/indicator/{code}"
                    try:
                        extra = fetch_all_pages(endpoint, common_params)
                        records.extend(extra)
                        if not extra:
                            print(f"  No records returned for {code}.")
                    except Exception as series_exc:
                        print(f"  WARNING: could not retrieve {code}: {series_exc}")
                    time.sleep(0.1)
            print(f"Retrieved {len(records):,} observations in total.")
            return records
        raise RuntimeError("The batch request returned no observations.")

    except Exception as exc:
        print(f"Batch request failed ({exc}). Trying indicators individually...")
        all_records: list[dict[str, Any]] = []

        for code in codes:
            endpoint = f"{API_BASE}/country/{COUNTRY_CODE}/indicator/{code}"
            try:
                one_series = fetch_all_pages(endpoint, common_params)
                all_records.extend(one_series)
                print(f"  {code}: {len(one_series):,} observations")
            except Exception as series_exc:
                print(f"  WARNING: skipped {code}: {series_exc}")
            time.sleep(0.1)

        return all_records


def fetch_country_metadata() -> dict[str, Any]:
    """Get Iraq's official country metadata from the World Bank API."""
    payload = wb_get_json(f"{API_BASE}/country/{COUNTRY_CODE}", {"format": "json"})
    if isinstance(payload, list) and len(payload) > 1 and payload[1]:
        return payload[1][0]

    # Fallback metadata if the country endpoint is temporarily unavailable.
    return {
        "id": COUNTRY_CODE,
        "iso2Code": "IQ",
        "name": "Iraq",
        "region": {"value": None},
        "incomeLevel": {"value": None},
        "capitalCity": None,
    }


def normalize_observations(
    raw_records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Normalize API records and collect indicator names/units."""
    indicator_metadata: dict[str, dict[str, Any]] = {
        code: {"name": fallback_name, "unit": None}
        for code, fallback_name in INDICATORS.items()
    }
    normalized: dict[tuple[str, int], dict[str, Any]] = {}

    for record in raw_records:
        indicator = record.get("indicator") or {}
        code = indicator.get("id")
        if code not in INDICATORS:
            continue

        official_name = indicator.get("value")
        unit = record.get("unit")
        if official_name:
            indicator_metadata[code]["name"] = official_name
        if unit not in (None, ""):
            indicator_metadata[code]["unit"] = unit

        raw_year = record.get("date")
        raw_value = record.get("value")
        if raw_year is None or raw_value is None:
            continue  # Missing observations remain missing; they are not zero.

        try:
            year = int(raw_year)
            value = Decimal(str(raw_value))
        except (ValueError, InvalidOperation):
            continue

        key = (code, year)
        normalized[key] = {
            "CountryCode": COUNTRY_CODE,
            "IndicatorCode": code,
            "Year": year,
            "Value": value,
            "ObservationStatus": record.get("obs_status") or None,
            "DecimalPlaces": record.get("decimal"),
        }

    return list(normalized.values()), indicator_metadata


# ---------------------------------------------------------------------------
# 3. CSV export
# ---------------------------------------------------------------------------
def export_csv_files(
    observations: list[dict[str, Any]],
    indicator_metadata: dict[str, dict[str, Any]],
    country_name: str,
) -> pd.DataFrame:
    """Write normalized (long) and Power BI-friendly (wide) CSV files."""
    rows = []
    for observation in observations:
        code = observation["IndicatorCode"]
        meta = indicator_metadata[code]
        rows.append({
            "CountryCode": observation["CountryCode"],
            "CountryName": country_name,
            "IndicatorCode": code,
            "IndicatorName": meta["name"],
            "Unit": meta["unit"],
            "Year": observation["Year"],
            "Value": observation["Value"],
            "ObservationStatus": observation["ObservationStatus"],
            "DecimalPlaces": observation["DecimalPlaces"],
        })

    df = pd.DataFrame(rows)
    if df.empty:
        raise RuntimeError("No non-null observations were returned; CSV/SQL load was stopped.")

    df = df.sort_values(["IndicatorCode", "Year"]).reset_index(drop=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(LONG_CSV, index=False, encoding="utf-8-sig")

    wide_df = df.pivot(
        index=["CountryCode", "CountryName", "Year"],
        columns="IndicatorCode",
        values="Value",
    ).reset_index()
    wide_df.columns.name = None
    wide_df.to_csv(WIDE_CSV, index=False, encoding="utf-8-sig")

    print(f"Long CSV saved: {LONG_CSV}")
    print(f"Wide CSV saved: {WIDE_CSV}")
    return df


# ---------------------------------------------------------------------------
# 4. SQL Server connection and database setup
# ---------------------------------------------------------------------------
def sql_connection_string(database: str) -> str:
    driver = os.getenv("SQL_DRIVER", "ODBC Driver 18 for SQL Server")
    server = os.getenv("SQL_SERVER", r"localhost\SQLEXPRESS")
    username = os.getenv("SQL_USER")
    password = os.getenv("SQL_PASSWORD")

    connection = (
        f"DRIVER={{{driver}}};"
        f"SERVER={server};"
        f"DATABASE={database};"
        "Encrypt=yes;TrustServerCertificate=yes;"
        "Connection Timeout=30;"
    )

    if username and password:
        connection += f"UID={username};PWD={password};"
    else:
        connection += "Trusted_Connection=yes;"

    return connection


def validate_sql_decimal(value: Decimal, indicator_code: str, year: int) -> None:
    """Reject values that SQL DECIMAL(38, 26) would have to round or overflow."""
    if not value.is_finite():
        raise ValueError(
            f"Non-finite value for {indicator_code} in {year}: {value}"
        )
    if value.is_zero():
        return

    digits = value.as_tuple().digits
    exponent = value.as_tuple().exponent
    while digits[-1] == 0:
        digits = digits[:-1]
        exponent += 1

    fractional_digits = max(-exponent, 0)
    integer_digits = max(len(digits) + exponent, 0)
    integer_capacity = SQL_VALUE_PRECISION - SQL_VALUE_SCALE
    if fractional_digits > SQL_VALUE_SCALE or integer_digits > integer_capacity:
        raise ValueError(
            f"Value for {indicator_code} in {year} cannot be represented exactly "
            f"as DECIMAL({SQL_VALUE_PRECISION}, {SQL_VALUE_SCALE}): {value}"
        )


def create_database_if_needed() -> None:
    """Create the project database if it does not already exist."""
    connection = pyodbc.connect(
        sql_connection_string("master"),
        autocommit=True,
    )
    try:
        cursor = connection.cursor()
        cursor.execute(
            f"IF DB_ID(N'{DATABASE_NAME}') IS NULL "
            f"EXEC(N'CREATE DATABASE [{DATABASE_NAME}]');"
        )
    finally:
        connection.close()


def create_sql_schema(cursor: pyodbc.Cursor) -> None:
    """Create normalized dimension/fact tables and a reporting view."""
    cursor.execute("""
        IF OBJECT_ID(N'dbo.DimCountry', N'U') IS NULL
        BEGIN
            CREATE TABLE dbo.DimCountry (
                CountryCode CHAR(3) NOT NULL PRIMARY KEY,
                CountryName NVARCHAR(150) NOT NULL,
                ISO2Code CHAR(2) NULL,
                Region NVARCHAR(150) NULL,
                IncomeLevel NVARCHAR(100) NULL,
                CapitalCity NVARCHAR(150) NULL
            );
        END;
    """)

    cursor.execute("""
        IF OBJECT_ID(N'dbo.DimIndicator', N'U') IS NULL
        BEGIN
            CREATE TABLE dbo.DimIndicator (
                IndicatorCode NVARCHAR(50) NOT NULL PRIMARY KEY,
                IndicatorName NVARCHAR(300) NOT NULL,
                Unit NVARCHAR(150) NULL,
                SourceID INT NOT NULL,
                SourceName NVARCHAR(150) NOT NULL
            );
        END;
    """)

    cursor.execute(f"""
        IF OBJECT_ID(N'dbo.FactEconomicIndicator', N'U') IS NULL
        BEGIN
            CREATE TABLE dbo.FactEconomicIndicator (
                CountryCode CHAR(3) NOT NULL,
                IndicatorCode NVARCHAR(50) NOT NULL,
                [Year] SMALLINT NOT NULL,
                [Value] DECIMAL({SQL_VALUE_PRECISION}, {SQL_VALUE_SCALE}) NOT NULL,
                ObservationStatus NVARCHAR(20) NULL,
                DecimalPlaces TINYINT NULL,
                CONSTRAINT PK_FactEconomicIndicator
                    PRIMARY KEY (CountryCode, IndicatorCode, [Year]),
                CONSTRAINT FK_FactEconomicIndicator_Country
                    FOREIGN KEY (CountryCode) REFERENCES dbo.DimCountry(CountryCode),
                CONSTRAINT FK_FactEconomicIndicator_Indicator
                    FOREIGN KEY (IndicatorCode) REFERENCES dbo.DimIndicator(IndicatorCode)
            );
        END;
    """)

    cursor.execute(f"""
        IF EXISTS (
            SELECT 1
            FROM sys.columns
            WHERE object_id = OBJECT_ID(N'dbo.FactEconomicIndicator')
              AND name = N'Value'
              AND (
                  precision <> {SQL_VALUE_PRECISION}
                  OR scale <> {SQL_VALUE_SCALE}
              )
        )
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM dbo.FactEconomicIndicator
                WHERE TRY_CONVERT(
                    DECIMAL({SQL_VALUE_PRECISION}, {SQL_VALUE_SCALE}), [Value]
                ) IS NULL
                   OR TRY_CONVERT(
                       DECIMAL({SQL_VALUE_PRECISION}, {SQL_VALUE_SCALE}), [Value]
                   ) <> [Value]
            )
            BEGIN
                ;THROW 50001,
                    'Existing fact values cannot be converted to DECIMAL(38, 26) without precision loss.',
                    1;
            END;

            ALTER TABLE dbo.FactEconomicIndicator
                ALTER COLUMN [Value]
                DECIMAL({SQL_VALUE_PRECISION}, {SQL_VALUE_SCALE}) NOT NULL;
        END;
    """)

    cursor.execute("""
        CREATE OR ALTER VIEW dbo.vw_IraqEconomicData AS
        SELECT
            c.CountryCode,
            c.CountryName,
            f.[Year],
            i.IndicatorCode,
            i.IndicatorName,
            i.Unit,
            f.[Value],
            f.ObservationStatus,
            f.DecimalPlaces
        FROM dbo.FactEconomicIndicator AS f
        INNER JOIN dbo.DimCountry AS c
            ON c.CountryCode = f.CountryCode
        INNER JOIN dbo.DimIndicator AS i
            ON i.IndicatorCode = f.IndicatorCode;
    """)


def load_into_sql_server(
    observations: list[dict[str, Any]],
    indicator_metadata: dict[str, dict[str, Any]],
    country_metadata: dict[str, Any],
) -> None:
    """Create the database/schema and replace this project's Iraq observations."""
    for item in observations:
        value = item["Value"]
        if not isinstance(value, Decimal):
            raise TypeError(
                f"Expected Decimal for {item['IndicatorCode']} in {item['Year']}, "
                f"got {type(value).__name__}"
            )
        validate_sql_decimal(value, item["IndicatorCode"], item["Year"])

    create_database_if_needed()
    connection = pyodbc.connect(sql_connection_string(DATABASE_NAME))

    try:
        cursor = connection.cursor()
        create_sql_schema(cursor)

        country_code = country_metadata.get("id") or COUNTRY_CODE
        country_name = country_metadata.get("name") or "Iraq"
        region = (country_metadata.get("region") or {}).get("value")
        income_level = (country_metadata.get("incomeLevel") or {}).get("value")

        # Upsert the country dimension.
        cursor.execute("""
            IF EXISTS (SELECT 1 FROM dbo.DimCountry WHERE CountryCode = ?)
                UPDATE dbo.DimCountry
                SET CountryName = ?, ISO2Code = ?, Region = ?,
                    IncomeLevel = ?, CapitalCity = ?
                WHERE CountryCode = ?;
            ELSE
                INSERT INTO dbo.DimCountry
                    (CountryCode, CountryName, ISO2Code, Region, IncomeLevel, CapitalCity)
                VALUES (?, ?, ?, ?, ?, ?);
        """, (
            country_code, country_name, country_metadata.get("iso2Code"),
            region, income_level, country_metadata.get("capitalCity"),
            country_code,
            country_code, country_name, country_metadata.get("iso2Code"),
            region, income_level, country_metadata.get("capitalCity"),
        ))

        # Upsert all 30 indicator definitions, including series with no current values.
        for code, fallback_name in INDICATORS.items():
            meta = indicator_metadata.get(code, {})
            name = meta.get("name") or fallback_name
            unit = meta.get("unit")
            cursor.execute("""
                IF EXISTS (SELECT 1 FROM dbo.DimIndicator WHERE IndicatorCode = ?)
                    UPDATE dbo.DimIndicator
                    SET IndicatorName = ?, Unit = ?, SourceID = ?, SourceName = ?
                    WHERE IndicatorCode = ?;
                ELSE
                    INSERT INTO dbo.DimIndicator
                        (IndicatorCode, IndicatorName, Unit, SourceID, SourceName)
                    VALUES (?, ?, ?, ?, ?);
            """, (
                code, name, unit, SOURCE_ID, SOURCE_NAME, code,
                code, name, unit, SOURCE_ID, SOURCE_NAME,
            ))

        # This script owns these Iraq series, so replace their previous snapshot
        # inside the same transaction before inserting the newly downloaded data.
        cursor.execute(
            "DELETE FROM dbo.FactEconomicIndicator WHERE CountryCode = ?",
            country_code,
        )

        fact_rows = [
            (
                country_code,
                item["IndicatorCode"],
                item["Year"],
                item["Value"],
                item["ObservationStatus"],
                item["DecimalPlaces"],
            )
            for item in observations
        ]

        cursor.fast_executemany = True
        cursor.executemany("""
            INSERT INTO dbo.FactEconomicIndicator
                (CountryCode, IndicatorCode, [Year], [Value], ObservationStatus, DecimalPlaces)
            VALUES (?, ?, ?, ?, ?, ?);
        """, fact_rows)

        connection.commit()
        print(f"Loaded {len(fact_rows):,} observations into [{DATABASE_NAME}].")

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# 5. Run the complete ETL pipeline
# ---------------------------------------------------------------------------
def main() -> None:
    print("Starting World Bank data download for Iraq...")
    raw_records = fetch_world_bank_records()
    if not raw_records:
        raise RuntimeError("The World Bank API returned no records for the selected indicators.")

    observations, indicator_metadata = normalize_observations(raw_records)
    if not observations:
        raise RuntimeError("The API returned records, but none contained numeric observations.")

    country_metadata = fetch_country_metadata()
    country_name = country_metadata.get("name") or "Iraq"

    print(f"Selected indicators: {len(INDICATORS)}")
    print(f"Indicators with observations: {len({x['IndicatorCode'] for x in observations})}")
    print(f"Non-null annual observations: {len(observations):,}")

    export_csv_files(observations, indicator_metadata, country_name)
    load_into_sql_server(observations, indicator_metadata, country_metadata)

    print("\nETL completed successfully.")
    print(f"Database: {DATABASE_NAME}")
    print("SQL view: dbo.vw_IraqEconomicData")
    print(f"CSV folder: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
