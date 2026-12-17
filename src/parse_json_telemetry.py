
############################################################
# Script Name: parse_json_telemetry.py
#
# 
#
# Objective:
# Load cold-chain sensor telemetry from a nested JSON feed
# into PostgreSQL. Flatten each shipment's readings into one
# row per reading, flag temperatures outside 2.0 to 8.0 C as
# EXCURSION_BREACH, and load stg_json_cold_chain
# idempotently.
#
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
# Step 6:  Read the JSON file and handle malformed JSON.
# Step 7:  Flatten the nested readings into one record per
#          sensor reading.
# Step 8:  Mark each reading SAFE or EXCURSION_BREACH.
# Step 9:  Truncate stg_json_cold_chain and insert the
#          records in one transaction.
# Step 10: Log the row and excursion counts, then close the
#          database connection.
#
# END
############################################################
# """JSON Cold-Chain Telemetry Parser."""

# ----------------------------------------------------------
# Step 1: Import the required Python libraries
# ----------------------------------------------------------
import configparser
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = BASE_DIR / "config" / "settings.ini"
logger = logging.getLogger("json_parser")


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
# Step 6: Safe ingestion and parse error handling
# ==========================================================
def read_json(json_file):
    """Load the JSON file. Return None if it is malformed."""
    try:
        with json_file.open(encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as err:
        logger.error("Malformed JSON in %s: %s", json_file.name, err)
        return None


# ==========================================================
# Step 7: Relational flattening
# ==========================================================
def flatten(shipments):
    """Turn each nested sensor reading into one flat record."""
    records = []
    for item in shipments:
        # "or {}" avoids an error if carrier or route is missing or null
        shipment_id = item.get("shipment_id")
        carrier_name = (item.get("carrier") or {}).get("name", "UNKNOWN")
        route = item.get("route") or {}

        for reading in item.get("readings") or []:
            timestamp = reading.get("timestamp")
            temp = reading.get("temp_celsius")
            if not shipment_id or not timestamp or temp is None:
                logger.warning("Skipped incomplete reading for shipment %s", shipment_id)
                continue

            records.append({
                "shipment_id": shipment_id,
                "carrier_name": carrier_name,
                "origin_hub": route.get("origin_hub", "UNKNOWN"),
                "destination_site": route.get("destination_site", "UNKNOWN"),
                "sensor_timestamp": timestamp,
                "temp_celsius": temp,
            })
    return records


# ==========================================================
# Step 8: Cold-chain rule evaluation
# ==========================================================
def apply_cold_chain_rule(records, min_temp, max_temp):
    """Mark each reading SAFE or EXCURSION_BREACH."""
    for record in records:
        temp = record["temp_celsius"]
        breach = temp < min_temp or temp > max_temp
        record["compliance_status"] = "EXCURSION_BREACH" if breach else "SAFE"
    return records


# ==========================================================
# Step 9: Transactional idempotent load
# ==========================================================
def load(engine, records):
    """Empty the table and insert the records."""
    df = pd.DataFrame(records)
    df["sensor_timestamp"] = pd.to_datetime(df["sensor_timestamp"])
    # One transaction: if the insert fails, the truncate is rolled back too
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE stg_json_cold_chain RESTART IDENTITY"))
        df.to_sql("stg_json_cold_chain", conn, if_exists="append", index=False)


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

        # Step 6: Read the JSON feed
        logger.info("step_6: Reading the JSON feed started.")
        shipments = read_json(BASE_DIR / paths["json_input_file"])
        if shipments is None:
            return 1
        logger.info("Found %d shipment(s) to process.", len(shipments))
        logger.info("step_6 completed successfully.")

        # Step 7: Flatten the nested readings
        logger.info("step_7: Flattening the readings started.")
        records = flatten(shipments)
        if not records:
            logger.warning("No valid readings found; table left unchanged")
            return 1
        logger.info("step_7 completed successfully.")

        # Step 8: Apply the temperature limits
        logger.info("step_8: Checking cold-chain limits started.")
        apply_cold_chain_rule(
            records,
            config.getfloat("compliance", "min_safe_temp_c"),
            config.getfloat("compliance", "max_safe_temp_c"),
        )
        logger.info("step_8 completed successfully.")

        # Step 9: Load into PostgreSQL
        logger.info("step_9: Loading rows into stg_json_cold_chain started.")
        load(engine, records)
        logger.info("step_9 completed successfully.")

        # Step 10: Log the summary
        logger.info("step_10: Writing the load summary started.")
        excursions = sum(r["compliance_status"] == "EXCURSION_BREACH" for r in records)
        logger.info("Rows persisted: %d | Excursions detected: %d", len(records), excursions)
        logger.info("step_10 completed successfully.")
        return 0
    except Exception:
        logger.exception("JSON telemetry load failed")
        return 1
    finally:
        # Close the database connection (end of Step 10)
        if engine is not None:
            engine.dispose()
            logger.info("Database connection resources released.")
        logger.info("%s completed at %s", script, now())


if __name__ == "__main__":
    sys.exit(main())

