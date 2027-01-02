# AGENTS.md – SCTEST217 (FAIR RDM & Testbed Orchestrator)

Tento soubor definuje architekturu, strukturu služeb a nepřekročitelné postupy pro repozitář `SCTEST217`.

## 1. Sdílené jádro SCTEST217 (`hermes` – `192.168.0.232`)

| CT ID | Hostname | IP : Port | Služba / role |
| :---: | :--- | :--- | :--- |
| `CT 311` | `sctest217-kadi` | `192.168.0.240:80`, `:8095` | **Kadi4Mat** (FAIR RDM `01-bronze` / `02-silver` / `03-gold`) + **Lokální Zenodo Sandbox** (DOI) |
| `CT 312` | `sctest217-core` | `192.168.0.241:8501` | **SCTEST217 Core Web UI & Orchestrátor** (horní petrol/teal menu, SQLite registry, REST API) |
| `CT 313` | `sctest217-monitoring` | `192.168.0.242:9090`, `:3000` | **Prometheus** (30d retention) + **Grafana** (15 anglických panelů `sctest217_runs`) |
| `CT 314` | `sctest217-git` | `192.168.0.243:3000` | **Forgejo Git & PyPI** (zdrojové kódy, denní Pull Mirror z primárního Git remote a lokální PyPI registr pro offline deploy testbedů) |
| `CT 315` | `sctest217-jupyter` | `192.168.0.244:8888` | **Sdílený JupyterLab** (`/workspace/<project_id>/`) + headless **papermill/nbconvert** runner |

> Na 8 GB serveru `hermes` používáme **jeden sdílený `CT 315` (1.5 GiB RAM)** místo samostatného 2 GB LXC pro každý projekt. Playbook `ansible/playbooks/create_project.yml` zůstává pro volitelné dedikované LXC na větších serverech (např. Dell R430).

## 2. Dvourežimové FAIR RDM workflow

Oba typy projektů sdílejí stejnou medailonovou strukturu v Kadi4Mat (`proj-<id>` → `01-bronze` → `02-silver` → `03-gold` → Zenodo DOI):

- **Režim A – Externí / laboratorní měření (`profile: external_rdm`, např. `icaros48`):**
  - Registrace přes **`/projects/new`** (bez Ansible testbedu, auto-seed kolekcí v Kadi4Mat + `/workspace/<id>/`).
  - Nahrání dat přes **`/projects/<id>/upload`** (webový multipart upload do `01-bronze` + auto `SHA256SUMS.txt` + `ro-crate-metadata.json` + QUDT/SOSA Extras + `is_valid`) nebo hromadně přes `TestbedClient.upload_bronze_batch()`.
- **Režim B – Automatizovaný testbed (`profile: ansible_testbed`, např. `5gtestbed`):**
  - Spouštění přes **`/runs`** (3-krokové workflow, FIFO fronta, kontrakt `testbed.yml` + 5 Ansible playbooků).
  - **Offline / LAN závislosti (1× denně):** `scripts/sync_deps_to_forgejo.py` + `sync-deps-to-forgejo.timer` (`03:00`) udržují ve Forgejo (`CT 314`) *Pull Mirror* uživatelem nastaveného primárního Git repozitáře (`24h`) a lokální **PyPI Package Registry** (`cp310`/`cp311` binary wheels včetně `cyclonedds>=0.10.5` a `PyYAML>=6.0`). Aktivuje se přes `SCTEST217_FORGEJO_MIRROR_ENABLED=true` a `SCTEST217_PIP_INDEX_URL`.
  - **Automatický `warm` režim pro dávková opakování:** při `repeat_count > 1` (`execution_mode="auto"`) běží `1.` běh jako `cold` (`provision+deploy` → `stop_services`), `2.–(N−1).` běh jako `warm` (přeskočí `provision.yml` i `deploy.yml` při shodě commit SHA na slotu → `stop_services`) a `N.` běh jako `warm` → finální `teardown_policy` (typicky `destroy_nodes`).

## 3. Jupyter notebooky – dvojí provenience (Git + Kadi4Mat)

- **Živý zdrojový kód (`notebooks/*.ipynb` bez výstupů + `.py`):** verzovaný ve **Forgejo Git (`CT 314`)** a naklonovaný v `/workspace/<project_id>/` na `CT 315`.
- **Vyhodnocený výsledek analýzy (`in: bronze/silver` → `out: silver/gold`):**
  - `TestbedClient` (`src/sctest217/sdk/client.py`): `list_records()`, `fetch_record()`, `save_silver()`, `save_gold()`, `upload_bronze_batch()`.
  - Při předání `notebook_path=...` (nebo přes webový spouštěč `POST /ui/projects/<id>/analyze`) se do výsledného záznamu v Kadi4Mat automaticky přiloží **vyhodnocený `.ipynb`**, exportovaný **`.html` report**, **`git_commit_sha` / `git_repo_url`** a směrovaná vazba **`is_derived_from`**.

## 4. Výukový portál a automatická tvorba videí

- Portál `/tutorials` používá jednotný layout `ui_layout.py`.
- Generátor `docs/tutorials/build_video.py` (Playwright + `edge-tts` + `ffmpeg` + `.vtt` titulky) podporuje symbolické URL šablony (`{{ core_url }}`, `{{ kadi_url }}`, `{{ jupyter_url }}`, `{{ grafana_url }}`) a automatické API překlady `kadi_record_id` / `kadi_collection_id` na aktuální číselná ID v Kadi4Mat.

## 5. Ověřovací příkazy

- Unit testy: `$env:PYTHONPATH='src'; python -m pytest tests -v`
- Nasazení jádra: `ansible-playbook -i ansible/inventories/proxmox/hosts.yml ansible/playbooks/deploy_core.yml`

## 6. Zákaz přímých úprav na serverech (pouze Git workflow)

- Veškeré úpravy kódu a konfigurace se provádějí **výhradně lokálně** v repozitáři.
- Lokální repozitář se vždy **commitne a pushne** do vzdáleného repozitáře.
- Na cílovém serveru / nasazení se provádí **pouze `git pull`**.
- **Přímé úpravy souborů na serveru nejsou povoleny** (ad-hoc `scp`/`rsync` patche jsou zakázány; cílové adresáře jako `/opt/sctest217/src` mají být git repozitáře).
