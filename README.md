Iraq Economic Dashboard

An end-to-end data analytics project covering 30 key economic and social indicators for Iraq. Python pulls the data from the World Bank API, SQL Server stores it in a star schema, and Power BI turns it into an interactive report.

🎯 Overview

• Downloads 30 annual indicators for Iraq (IRQ) from the World Bank's World Development Indicators (WDI).
• Loads the data into SQL Server using a star schema.
• Builds a Power BI data model, DAX measures, and an interactive report on top of it.

🛠️ Tech Stack

Tool
Purpose
Python (requests, pandas, pyodbc)
Data extraction, cleaning, CSV export, and SQL loading
SQL Server
Database, star schema, and date dimension
Power BI
Data model, DAX measures, and report

🔄 Pipeline

1. Extract: Fetch all indicators from the World Bank API in a single request. Failed calls are retried with exponential backoff, and any indicator missing from the batch is requested individually.
2. Transform: Normalize the records and skip missing observations (they are never converted to zero). Export the results as Long and Wide CSV files.
3. Load: Create the Iraq_Economic_Analysis database and load the data in a single transaction. Each run replaces the previous snapshot, so the script is safe to re-run.
4. Date dimension: Build the date dimension table with SQL.
5. Model & DAX: Create relationships and write measures in Power BI.
6. Visualize: Design the interactive report pages.

🗂️ Data Model (Star Schema)

Table
Type
Description
FactEconomicIndicator
Fact
One row per country, indicator, and year. Values are stored as DECIMAL(38,26) to preserve exact precision.
DimCountry
Dimension
Country name, ISO code, region, income level, and capital city
DimIndicator
Dimension
Indicator code, name, unit, and source
Date dimension
Dimension
Calendar table created with SQL

A reporting view, dbo.vw_IraqEconomicData, joins the fact table with its dimensions.

All 30 indicators are registered in DimIndicator, even if the World Bank currently has no observations for some of them.

📈 Indicators

• Growth: GDP, GDP growth, GDP per capita, and its growth
• Prices & labor: Inflation, unemployment, labor force
• Trade & investment: Exports, imports, trade openness, current account, FDI, capital formation, savings
• Sectors: Agriculture, industry, manufacturing, and services (value added and employment)
• Public finance: Central government debt, revenue, expense
• Population & services: Population, growth, urbanization, electricity access, internet use, life expectancy

⚙️ Prerequisites

• Python 3.9 or later
• SQL Server (Express edition works) and ODBC Driver 18 for SQL Server
• Power BI Desktop

Configuration

The script reads its SQL Server settings from environment variables. All are optional.

Variable
Default
SQL_SERVER
localhost\SQLEXPRESS
SQL_DRIVER
ODBC Driver 18 for SQL Server
SQL_USER and SQL_PASSWORD
Not set (uses Windows Authentication)

⚠️ Security notes: Never commit credentials to the repository. The connection uses TrustServerCertificate=yes, which is fine for local development but not recommended for production.

🚀 Getting Started

1. Install the dependencies:
pip install requests pandas pyodbc
2. Run the ETL script:
python <script_name>.py
This creates the database, tables, and view, loads the data, and writes two CSV files to an output/ folder next to the script:
   ◦ iraq_economic_indicators_long.csv
   ◦ iraq_economic_indicators_wide.csv
3. Run the SQL script that creates the date dimension.
4. Open the .pbix file in Power BI Desktop, update the data source to point to your SQL Server instance, and refresh.

📌 Data Source

World Bank Open Data, World Development Indicators (WDI), accessed through the World Bank Indicators API v2.

👤 Author

Abdullah Abbas — https://www.linkedin.com/in/abdullah-abbas-9912883a6
