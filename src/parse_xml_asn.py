
############################################################
# Script Name: parse_xml_asn.py
#
# Objective:
# Load a supplier Advance Shipping Notice (XML) into
# PostgreSQL. Extract the header attributes and line items,
# calculate each line total, and load stg_xml_supplier_asn
# idempotently.
# Created by : Vijayalakshmi R
# Created Date: 17/12/26
#
# Modified by:
# Modified date:
#
# Comments:
#
#
############################################################
# Pseudocode:
# START
#
# Step 1:  Import the required Python libraries.
# Step 2:  Read the settings from config/settings.ini.
# Step 3:  Set up logging to the console and a log file.
# Step 4:  Create the PostgreSQL engine and connect to it.
# Step 5:  Run the SQL file to create the staging tables.
# Step 6:  Read the XML file and handle malformed XML.
# Step 7:  Extract asn_id, supplier name and dispatch date
#          from the header.
# Step 8:  Read each line item and calculate its line total.
# Step 9:  Truncate stg_xml_supplier_asn and insert the
#          records in one transaction.
# Step 10: Log the row count and shipment value, then close
#          the database connection.
#
# END
############################################################
"""XML Supplier ASN Parser."""

# ----------------------------------------------------------
# Step 1: Import the required Python libraries
# ----------------------------------------------------------
import configparser
import logging
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = BASE_DIR / "config" / "settings.ini"
logger = logging.getLogger("xml_parser")


# ==========================================================
# Step 2: Read the settings
# ==========================================================
def load_config():
    """Read config/settings.ini."""
    config = configparser.ConfigParser(interpolation=None)
    if not config.read(CONFIG_FILE, encoding="utf-8"):
        raise FileNotFoundError(f"Config file not found: {CONFIG_FILE}")
    return config


# ==========================================================
# Step 3: Set up logging
# ==========================================================
def setup_logging(log_file):
    """Send log messages to the console and a timestamped log file."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = log_file.with_name(f"{log_file.stem}_{Path(__file__).stem}_{stamp}{log_file.suffix}")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%d/%m/%Y %H:%M:%S",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler()],
    )
    return log_file


def now():
    """Current date and time for the start and end log lines."""
    return datetime.now().strftime("%d/%m/%Y %H:%M:%S")


# ==========================================================
# Step 4: Create the PostgreSQL engine
# ==========================================================
def get_engine(config):
    """Create the SQLAlchemy engine for PostgreSQL."""
    db = config["database"]
    url = URL.create(
        "postgresql+psycopg2",
        username=db["user"],
        password=db["password"],
        host=db["host"],
        port=db.getint("port"),
        database=db["dbname"],
    )
    return create_engine(url)


# ==========================================================
# Step 5: Schema initialization
# ==========================================================
def init_schema(engine, sql_file):
    """Run the SQL file so the staging tables exist."""
    with engine.begin() as conn:
        conn.exec_driver_sql(sql_file.read_text(encoding="utf-8"))
    logger.info("Successfully executed SQL script: %s", sql_file.name)


# ==========================================================
# Step 6: Safe XML document ingestion
# ==========================================================
def read_xml(xml_file):
    """Parse the XML file. Return None if it is malformed."""
    try:
        return ET.parse(xml_file).getroot()
    except ET.ParseError as err:
        logger.error("Malformed XML in %s: %s", xml_file.name, err)
        return None


# ==========================================================
# Step 7: Attribute and child element extraction
# ==========================================================
def read_header(root):
    """Read the attributes from the root and ShipmentHeader."""
    header = root.find("ShipmentHeader")
    details = {
        "asn_id": root.get("asn_id"),
        "supplier_name": root.get("supplier"),
        "dispatch_date": header.get("dispatch_date") if header is not None else None,
    }
    if not all(details.values()):
        logger.error("ASN header is missing asn_id, supplier or dispatch_date")
        return None
    return details


# ==========================================================
# Step 8: Line-item flattening and calculation
# ==========================================================
def flatten(root, header):
    """Make one record per Item and calculate its line total."""
    records = []
    for item in root.findall("./Items/Item"):
        drug_code = item.findtext("drug_code", default="").strip()
        batch_no = item.findtext("batch_no", default="").strip()
        try:
            vials = int(item.findtext("shipped_vials", default=""))
            unit_cost = float(item.findtext("unit_cost_usd", default=""))
        except ValueError:
            logger.warning("Skipped item %s: invalid quantity or cost", drug_code)
            continue
        if not drug_code or not batch_no:
            logger.warning("Skipped item with missing drug_code or batch_no")
            continue

        records.append({
            **header,
            "drug_code": drug_code,
            "batch_no": batch_no,
            "shipped_vials": vials,
            "unit_cost_usd": unit_cost,
            "line_total_usd": round(vials * unit_cost, 2),
        })
    return records


# ==========================================================
# Step 9: Transactional database persistence
# ==========================================================
def load(engine, records):
    """Empty the table and insert the records."""
    df = pd.DataFrame(records)
    df["dispatch_date"] = pd.to_datetime(df["dispatch_date"]).dt.date
    # One transaction: if the insert fails, the truncate is rolled back too
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE stg_xml_supplier_asn RESTART IDENTITY"))
        df.to_sql("stg_xml_supplier_asn", conn, if_exists="append", index=False)


# ==========================================================
# Main program: runs the steps in order, then Step 10 (summary)
# ==========================================================
def main():
    # Step 2: Read the settings
    config = load_config()
    paths = config["paths"]

    # Step 3: Set up logging
    log_file = setup_logging(BASE_DIR / paths["log_file"])
    script = Path(__file__).name
    logger.info("%s started at %s", script, now())
    logger.info("Log file: %s", log_file.name)
    logger.info("step_1: Importing the required Python libraries completed.")
    logger.info("step_2: Reading the configuration file completed.")
    logger.info("step_3: Configuring logging completed.")

    engine = None
    try:
        # Step 4: Create the engine and connect
        logger.info("step_4: Connecting to PostgreSQL started.")
        db = config["database"]
        logger.info("Database: %s on %s:%s as user %s", db["dbname"], db["host"], db["port"], db["user"])
        engine = get_engine(config)
        with engine.connect():
            logger.info("Database connection established.")
        logger.info("step_4 completed successfully.")

        # Step 5: Create the staging tables
        sql_file = BASE_DIR / paths["sql_init_file"]
        logger.info("step_5: Executing %s started.", sql_file.name)
        init_schema(engine, sql_file)
        logger.info("step_5 completed successfully.")

        # Step 6: Read the XML feed
        logger.info("step_6: Reading the XML feed started.")
        root = read_xml(BASE_DIR / paths["xml_input_file"])
        if root is None:
            return 1
        logger.info("step_6 completed successfully.")

        # Step 7: Extract the header details
        logger.info("step_7: Extracting the ASN header started.")
        header = read_header(root)
        if header is None:
            return 1
        logger.info("step_7 completed successfully.")

        # Step 8: Flatten the line items
        logger.info("step_8: Reading line items and calculating totals started.")
        records = flatten(root, header)
        if not records:
            logger.warning("No valid line items found; table left unchanged")
            return 1
        logger.info("step_8 completed successfully.")

        # Step 9: Load into PostgreSQL
        logger.info("step_9: Loading rows into stg_xml_supplier_asn started.")
        load(engine, records)
        logger.info("step_9 completed successfully.")

        # Step 10: Log the summary
        logger.info("step_10: Writing the load summary started.")
        total = sum(r["line_total_usd"] for r in records)
        logger.info("Rows loaded: %d | Total shipment value: $%s", len(records), f"{total:,.2f}")
        logger.info("step_10 completed successfully.")
        return 0
    except Exception:
        logger.exception("XML ASN load failed")
        return 1
    finally:
        # Close the database connection (end of Step 10)
        if engine is not None:
            engine.dispose()
            logger.info("Database connection resources released.")
        logger.info("%s completed at %s", script, now())


if __name__ == "__main__":
    sys.exit(main())

