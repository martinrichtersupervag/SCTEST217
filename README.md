# SCTEST217 – Scientific Testbed & Digital Shadow Orchestrator (Department K217)

**SCTEST217** is a modular **FAIR Research Data Management (RDM) platform and ISO 23247 Digital Shadow orchestrator** built on a Hub & Spoke architecture. It supports:

1. **External / laboratory measurements** (e.g., `icaros48`) – web-based upload, validation, reproducible Jupyter analysis, and DOI publication without needing an automated testbed.
2. **Automated multi-project testbed orchestration** (e.g., `5gtestbed`) – executing testbeds implementing the `testbed.yml` contract + 5 Ansible playbooks across Proxmox clusters.
3. **Centralized Digital Shadow monitoring** (Prometheus + Grafana) filtered by `run_id`, preserving telemetry even after ephemeral testbed nodes are destroyed.
4. **FAIR archiving** in **Kadi4Mat** (`01-bronze` → `02-silver` → `03-gold`), **RO-Crate 1.1**, **Forgejo Git**, shared **JupyterLab**, and **Local Zenodo Sandbox (DOI)**.

> - **Installation & administration (Proxmox clusters, Ansible, TLS/HTTPS, SSH):** see [`README_INSTALL.md`](README_INSTALL.md)
> - **CLI commands & Python SDK reference:** see [`README_CLI.md`](README_CLI.md)
> - **Architecture & ISO 23247 design:** see [`sctest_orchestrator_design.md`](sctest_orchestrator_design.md)

---

## Architecture & Clusters

```mermaid
flowchart TB
    subgraph CoreCluster ["Core Cluster – Proxmox hermes (192.168.0.232)"]
        Kadi["CT 311: sctest217-kadi (192.168.0.240) - Kadi4Mat (HTTPS :443 / HTTP :80) + Zenodo Sandbox (:8095)"]
        Core["CT 312: sctest217-core (192.168.0.241) - Web UI & Orchestrator (HTTPS :443 / HTTP :8501)"]
        Mon["CT 313: sctest217-monitoring (192.168.0.242) - Grafana (HTTPS :443 / :3000) + Prometheus (:9090)"]
        Git["CT 314: sctest217-git (192.168.0.243) - Forgejo Git + Pull Mirror + PyPI (HTTPS :443 / :3000)"]
        Jup["CT 315: sctest217-jupyter (192.168.0.244) - Shared JupyterLab (HTTPS :443 / :8888)"]
    end

    subgraph TestbedCluster ["Testbed Compute Cluster – e.g. hermes2 (192.168.0.233)"]
        TB["Ephemeral Testbed VMs / LXCs & Edge Nodes (RPi / OpenWrt)"]
    end

    subgraph Optional ["Optional Dedicated Project LXCs (CT 320+)"]
        Proj["sctest217-proj-<id> (192.168.0.245+)"]
    end

    Core -->|"REST API (01-bronze / 02-silver / 03-gold)"| Kadi
    Core -->|"file_sd_configs (run_id)"| Mon
    Core -->|"SSH / papermill"| Jup
    Core -->|"Ansible orchestration"| TB
    Jup -->|"Source .ipynb / .py"| Git
    Jup -->|"Bronze / Silver / Gold"| Kadi
    Proj -->|"Bronze / Silver / Gold"| Kadi
```

### Cluster Nodes

| Cluster / Node | IP | Role |
| :--- | :--- | :--- |
| **`hermes`** | `https://192.168.0.232:8006/` | Primary Proxmox host running the permanent **SCTEST217 core cluster (`CT 311–315`)** |
| **`hermes2`** | `https://192.168.0.233:8006/` | Secondary Proxmox cluster node for isolated testbed workloads & experiments |

---

## Web Interfaces & Services

All core services are accessible over **HTTPS** (using the internal `mkcert` certificate valid for both IPs and hostnames; original internal HTTP ports remain active for cluster communication):

| Service | HTTPS URL | Internal HTTP | Description |
| :--- | :--- | :--- | :--- |
| **SCTEST217 Core Web UI** | `https://192.168.0.241/` | `:8501` | Dashboard, project registry, orchestrator, user provisioning |
| **Kadi4Mat (FAIR RDM)** | `https://192.168.0.240/` | `:80` | Medallion collections (`01-bronze` / `02-silver` / `03-gold`) |
| **Local Zenodo Sandbox** | `https://192.168.0.240:8443/` | `:8095` | Test DOI publication & archive |
| **Grafana (Digital Shadow)** | `https://192.168.0.242/` | `:3000` | Dashboards filtered by `run_id` (`sctest217_runs`) |
| **Prometheus TSDB** | `https://192.168.0.242:9443/` | `:9090` | Time-series database (30-day retention) |
| **Forgejo Git & PyPI Server** | `https://192.168.0.243/` | `:3000` | Source code, clean `.ipynb` notebooks, daily Git pull mirrors, and local PyPI wheelhouse |
| **Shared JupyterLab** | `https://192.168.0.244/` | `:8888` | `/workspace/<project_id>/` + headless `papermill` runner |

### SCTEST217 Core Web Pages (`https://192.168.0.241/`)

- **`/`** – Overview dashboard & operator status
- **`/users`** – Kadi4Mat user provisioning & PAT synchronization
- **`/config`** – Hardware setup profiles & network topology configuration
- **`/targets`** – Compute node registry & SSH bootstrap (Proxmox / RPi / Banana Pi / OpenWrt)
- **`/projects/new`** – Register a new project (`external_rdm` or `ansible_testbed`)
- **`/projects/<id>`** – Project workspace, Kadi4Mat records, and 1-click Jupyter analysis runner
- **`/projects/<id>/upload`** – Multipart upload of raw measurements into `01-bronze`
- **`/publish`** – Automated Zenodo DOI publication & RO-Crate 1.1 export (Kadi4Mat datasets, executed Jupyter notebooks, and GitHub/Forgejo source code + BibTeX & availability statements)
- **`/runs`** – 3-step testbed orchestrator, FIFO queue, and run re-execution
- **`/runs/history`** – Complete searchable history of all experimental runs
- **`/tutorials`** – Training portal (video walkthroughs)

---

## Scientific Workflow (FAIR Medallion Architecture)

Every project shares the same immutable data lineage structure inside Kadi4Mat (`proj-<id>`):

```
01-bronze (raw, immutable)  ──►  02-silver (processed / analyzed)  ──►  03-gold (final / curated)  ──►  Zenodo DOI
     SHA256SUMS.txt                   executed .ipynb + .html               validated dataset            persistent
     ro-crate-metadata.json           git_commit_sha + repo URL             ready for publication        test DOI
     QUDT/SOSA metadata               is_derived_from -> bronze             is_derived_from -> silver
```

### Dual Provenance for Analysis Notebooks
- **Live source code** (`notebooks/*.ipynb` without outputs and `.py` modules) is versioned in **Forgejo Git (`CT 314`)** or your project Git repository and cloned into `/workspace/<project_id>/` on `CT 315`.
- **Executed analysis results** are automatically attached to the resulting Kadi4Mat record in `02-silver` / `03-gold`:
  - executed `.ipynb` snapshot,
  - rendered `.html` report,
  - `git_commit_sha` & `git_repo_url`,
  - directed `is_derived_from` link back to the input record(s).

---

## Web UI Workflow

### Mode A – External / Laboratory Measurements (e.g., `icaros48`)

1. **Create operator account (`/users`):** Provision or link your Kadi4Mat user account and PAT token.
2. **Register project (`/projects/new`):** Select profile **`external_rdm`**. SCTEST217 automatically creates the Kadi4Mat collection hierarchy (`proj-<id>` → `01-bronze`, `02-silver`, `03-gold`) and prepares `/workspace/<id>/` in JupyterLab.
3. **Upload raw data (`/projects/<id>/upload`):** Drag & drop raw measurement files into **`01-bronze`**. Checksums (`SHA256SUMS.txt`), `ro-crate-metadata.json`, and QUDT/SOSA metadata are generated automatically.
4. **Analyze data (`/projects/<id>` → JupyterLab panel):**
   - Click **Open project JupyterLab** to develop or update clean notebooks in `notebooks/` (commit & push changes to Git), **or**
   - Select a notebook, input `01-bronze`/`02-silver` records, output layer (`02-silver`/`03-gold`), optional `papermill` JSON parameters, and click **Run analysis & save to Kadi4Mat**.
5. **Review & publish:** Inspect the generated `.ipynb`/`.html` outputs and provenance links in **Kadi4Mat** (`https://192.168.0.240/`). When the dataset reaches **`03-gold`** (or a curated **`02-silver`** snapshot), publish it to the **Local Zenodo Sandbox** (`http://192.168.0.240:8095/`) to receive a test DOI.

### Mode B – Automated Testbed Experiments (e.g., `5gtestbed`)

1. **Configure hardware & targets (`/config`, `/targets`):** Register Proxmox nodes (e.g., `hermes2` `192.168.0.233`), network topology, and edge devices.
2. **Register testbed project (`/projects/new`):** Select profile **`ansible_testbed`** pointing to a repository implementing `testbed.yml` + the 5 Ansible lifecycle playbooks.
3. **Launch an experiment (`/runs`):** Choose the project, target environment, and parameters. The orchestrator queues the run (FIFO), pulls from the local **Forgejo Pull Mirror / PyPI registry** when enabled (`CT 314`, refreshed daily), and registers Prometheus targets dynamically (`file_sd_configs`). For **batch repetitions (`repeat_count > 1`)**, **`warm` mode is enabled by default**: run `#1` performs full `provision + deploy` (`stop_services`), runs `#2..(N-1)` reuse the warm slot (skipping `provision + deploy`), and run `#N` executes the final `teardown_policy` (`destroy_nodes`).
4. **Monitor live Digital Shadow:** Open **Grafana** (`https://192.168.0.242/d/sctest217_runs/sctest217-digital-shadow-runs`) and filter by `run_id`.
5. **Inspect history & archive (`/runs/history`):** Completed runs automatically collect artifacts into **`01-bronze`** in Kadi4Mat. From there, continue with the same **JupyterLab → `02-silver` → `03-gold` → Zenodo DOI** workflow as Mode A.
