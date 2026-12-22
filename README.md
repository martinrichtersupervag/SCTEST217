# SCTEST217 – Scientific Testbed & Digital Shadow Orchestrator (Department K217)

Univerzální, modulární vědecký **FAIR testbed a ISO 23247 Digital Shadow orchestrátor katedry K217** (model **Hub & Spoke**). Slouží pro:
1. **Automatizovanou multi-projektovou orchestraci** libovolných testbedů implementujících kontrakt `testbed.yml` + 5 Ansible playbooků (např. `5Gtestbed`).
2. **Centralizovaný monitoring (Prometheus + Grafana)** s filtrem podle `run_id`, který uchovává data i po smazání efemérních testbed uzlů.
3. **FAIR archivaci a ruční analýzu** externích i živých měření v **Kadi4Mat** (`01-bronze` / `02-silver` / `03-gold`), **RO-Crate 1.1**, **Zenodo Sandbox (DOI)** a volitelných **JupyterLab** LXC instancích.

Podrobný architektonický návrh (včetně ISO 23247, MikroTik SPAN schématu a BOM): [`sctest_orchestrator_design.md`](sctest_orchestrator_design.md).

---

## Architektura

```mermaid
flowchart TB
    subgraph CoreHub ["Sdilené jádro SCTEST217 (deploy_core.yml)"]
        Kadi["CT 311: sctest217-kadi (192.168.0.240) - Kadi4Mat (:80) + Zenodo Sandbox (:8095)"]
        Core["CT 312: sctest217-core (192.168.0.241) - Web UI & Orchestrator (:8501): /config, /targets, /runs, /runs/history"]
        Mon["CT 313: sctest217-monitoring (192.168.0.242) - Prometheus TSDB (:9090) + Grafana (:3000)"]
        Core -->|"REST API (01-bronze / 02-silver / 03-gold)"| Kadi
        Core -->|"file_sd_configs (run_id)"| Mon
    end

    subgraph Projects ["Volitelné projektové JupyterLab instance (create_project.yml)"]
        P1["CT 320: sctest217-proj-icaros48 (192.168.0.245) - JupyterLab (:8888) + sctest217 SDK"]
        P2["CT 321+: sctest217-proj-<dalsi> - Vlastní venv a Kadi kolekce"]
        Local["Lokální PC (Windows / Linux) - Python SDK bez nutnosti LXC"]
    end

    P1 -->|"Bronze / Silver / Gold"| Kadi
    P2 -->|"Bronze / Silver / Gold"| Kadi
    Local -->|"Bronze / Silver / Gold"| Kadi
```

### Přehled kontejnerů (Proxmox `hermes` – `192.168.0.232`)

| CTID | Hostname | IP | Zdroje | Služby a porty | `onboot` |
| :---: | :--- | :--- | :--- | :--- | :---: |
| **311** | `sctest217-kadi` | `192.168.0.240` | 4 vCPU, 3 GB RAM, 80 GB | Kadi4Mat (`:80`), Lokální Zenodo Sandbox (`:8095`) | `1` |
| **312** | `sctest217-core` | `192.168.0.241` | 2 vCPU, 1 GB RAM, 25 GB | SCTEST217 Core, Orchestrátor & API (`:8501`) | `1` |
| **313** | `sctest217-monitoring` | `192.168.0.242` | 2 vCPU, 2.5 GB RAM, 20 GB | Prometheus TSDB (`:9090`, retence 30d), Grafana (`:3000`, filtr `run_id`) | `1` |
| **320+** | `sctest217-proj-<id>` | `192.168.0.245+` | 2 vCPU, 2 GB RAM, 20 GB | **Volitelný** JupyterLab (`:8888`), `sctest217` SDK *(vytváří se až přes `create_project.yml`)* | `0` |

> **Poznámka k JupyterLab kontejnerům (`CT 320+`):** `deploy_core.yml` nasazuje pouze sdílené jádro (`CT 311`, `CT 312`, `CT 313`). Projektové JupyterLab kontejnery se vytvářejí až **na vyžádání** pro konkrétní projekt pomocí `create_project.yml` – pokud pracuješ lokálně (např. z Windows přes `sctest217` SDK) nebo jen přes orchestrátor `/runs`, nejsou vůbec potřeba.

---

## Webové rozhraní a služby

- **Přehled & správa uživatelů Kadi4Mat:** `http://192.168.0.241:8501/`
- **Konfigurace HW sestav & způsobu síťového zapojení:** `http://192.168.0.241:8501/config`
- **Registr počítačů & SSH bootstrap (Proxmox / RPi / Banana Pi / OpenWrt):** `http://192.168.0.241:8501/targets`
- **Orchestrátor testů, plánovač & opakování běhů:** `http://192.168.0.241:8501/runs`
- **Kompletní historie všech běhů:** `http://192.168.0.241:8501/runs/history`
- **Výukový portál (5 videí s CZ titulky):** `http://192.168.0.241:8501/tutorials`
- **Grafana (Digital Shadow dashboard s filtrem `run_id`):** `http://192.168.0.242:3000/d/sctest217_runs/sctest217-digital-shadow-runs`
- **Prometheus TSDB:** `http://192.168.0.242:9090`
- **Kadi4Mat (FAIR RDM):** `http://192.168.0.240`
- **Lokální Zenodo Sandbox (DOI):** `http://192.168.0.240:8095`

---

## Rychlý start (Ansible)

### 1. Nasazení sdíleného jádra (`CT 311`, `CT 312`, `CT 313`)
```bash
cd ansible
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml
```
Pro nasazení nebo aktualizaci samotného monitoringu (`CT 313`):
```bash
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml --tags monitoring
```

### 2. Vytvoření volitelné projektové JupyterLab instance (`CT 320+`)
Připrav manifest v `projects/<nazev>.yml` (viz šablony [`projects/icaros48.yml`](projects/icaros48.yml) nebo [`projects/5gtestbed.yml`](projects/5gtestbed.yml)) a spusť:
```bash
cd ansible
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/create_project.yml -e @../projects/icaros48.yml
```
Playbook automaticky:
1. vytvoří LXC kontejner s JupyterLabem (`:8888`) a `sctest217` SDK,
2. vygeneruje `/opt/sctest217/project/.env` s napojením na Kadi4Mat, Zenodo Sandbox a Core,
3. založí izolovaný strom kolekcí v Kadi4Mat (`proj-<id>` → `01-bronze`, `02-silver`, `03-gold`),
4. zaregistruje projekt v `SCTEST217 Core` (`:8501`).

### 3. Bezpečné smazání jedné projektové instance (jádro zůstává)
```bash
cd ansible
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/destroy_project.yml -e @../projects/icaros48.yml
```

---

## Použití Python SDK bez živého měření (externí data, např. `icaros48`)

```python
from sctest217 import TestbedClient

tb = TestbedClient(project_id="icaros48")

# 1. Nahrání surového měření do 01 Bronze (neměnné)
tb.upload_bronze("data/1 C.txt", identifier="icaros48-raw-1c", title="Měření 1 °C")

# 2. Uložení vyčištěných dat do 02 Silver s automatickou vazbou is_derived_from
tb.save_silver(
    "data_correctedTimeStamp/1 C.txt",
    identifier="icaros48-silver-1c",
    title="Měření 1 °C (opravený timestamp 15 Hz)",
    derived_from="icaros48-raw-1c",
)

# 3. Testovací zveřejnění do lokálního Zenodo Sandboxu a přidělení DOI
pub = tb.publish_to_zenodo(
    title="Icaros48 – Kalibrovaná teplotní odezva optického vlákna",
    description="Opravená časová řada 15 Hz + analýza kumulace a Hilbertovy transformace",
    files=["README_INPUTSIGNAL_TIMING.MD"],
    layer="SILVER",
)
print("Přidělené testovací DOI:", pub["doi"])
```

### CLI příkazy (`sctest217`)
```bash
sctest217 seed-core
sctest217 seed-project --project icaros48 --title "Icaros48"
sctest217 export-rocrate --project icaros48 --title "Icaros48 Snapshot" --output icaros48.rocrate.zip README.md
sctest217 verify-rocrate icaros48.rocrate.zip
sctest217 publish-zenodo --project icaros48 --title "Icaros48 Dataset" icaros48.rocrate.zip
```

---

## Testování kódu
```bash
pip install -e ".[dev]"
pytest -v
```
