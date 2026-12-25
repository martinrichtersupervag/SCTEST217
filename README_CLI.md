# SCTEST217 – CLI & Python SDK Reference

For day-to-day work, use the web interface described in [`README.md`](README.md). This reference documents the optional `sctest217` CLI commands and Python SDK for scripting, batch uploads, and Jupyter notebooks.

---

## 1. CLI Commands (`sctest217`)

Install the package in your environment:
```bash
pip install -e .
```

Available commands:
```bash
# Seed core FAIR collections and metadata templates in Kadi4Mat
sctest217 seed-core

# Seed project-specific medallion collections (proj-<id> -> 01-bronze / 02-silver / 03-gold)
sctest217 seed-project --project icaros48 --title "Icaros48"

# Export an RO-Crate 1.1 archive
sctest217 export-rocrate --project icaros48 --title "Icaros48 Snapshot" --output icaros48.rocrate.zip README.md

# Verify integrity and structure of an RO-Crate archive
sctest217 verify-rocrate icaros48.rocrate.zip

# Publish an archive to the Local Zenodo Sandbox and receive a test DOI
sctest217 publish-zenodo --project icaros48 --title "Icaros48 Dataset" icaros48.rocrate.zip
```

---

## 2. Python SDK (`TestbedClient`)

The SDK can be used from notebooks inside the shared JupyterLab (`CT 315`) or from a local Windows/Linux workstation without needing a dedicated LXC container.

```python
from sctest217 import TestbedClient

tb = TestbedClient(project_id="icaros48")

# 1. Upload immutable raw measurement into 01-bronze
tb.upload_bronze("data/1 C.txt", identifier="icaros48-raw-1c", title="Measurement 1 C")

# 2. Or batch-upload multiple raw files into 01-bronze
ids = tb.upload_bronze_batch("data/", pattern="*.txt")
print(f"Uploaded {len(ids)} files into 01-bronze.")

# 3. List and fetch records
records = tb.list_records(layer="bronze")
tb.fetch_record("icaros48-raw-1c", dest_dir="tmp_inputs")

# 4. Save processed output into 02-silver with automatic is_derived_from lineage
tb.save_silver(
    "data_correctedTimeStamp/1 C.txt",
    identifier="icaros48-silver-1c",
    title="Measurement 1 C (corrected 15 Hz timestamp)",
    derived_from="icaros48-raw-1c",
    notebook_path="notebooks/executed_01_prvni_analyza_dat.ipynb",
)

# 5. Save final curated dataset into 03-gold
tb.save_gold(
    identifier="icaros48-gold-summary",
    title="Icaros48 Final Dataset",
    derived_from=["icaros48-silver-1c"],
)

# 6. Publish to Local Zenodo Sandbox and obtain a test DOI
pub = tb.publish_to_zenodo(
    title="Icaros48 - Calibrated optical fiber thermal response",
    description="Corrected 15 Hz time series with cumulative and Hilbert analysis",
    files=["README_INPUTSIGNAL_TIMING.MD"],
    layer="SILVER",
)
print("Assigned test DOI:", pub["doi"])
```
