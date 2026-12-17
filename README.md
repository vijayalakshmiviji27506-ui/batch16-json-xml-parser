

Loads cold-chain telemetry (JSON) and a supplier Advance Shipping Notice (XML) into PostgreSQL staging tables.

## Setup
1. In PostgreSQL, create the user `pharma_admin` and the database `pharma_ops_db` owned by that user.
2. Copy `config/settings.example.ini` to `config/settings.ini` and set the password.
3. Install packages: `pip install -r requirements.txt`

## Run (from the project folder)
```
python src/parse_json_telemetry.py
python src/parse_xml_asn.py
```

## Expected results
- `stg_json_cold_chain`: 4 rows, 2 excursions (outside 2.0 to 8.0 C)
- `stg_xml_supplier_asn`: 3 rows, total value $162,600.00

## Logs
Each run writes a timestamped log file in the `logs/` folder.

## Re-running
Both scripts truncate their table before loading, so re-running does not create duplicates.