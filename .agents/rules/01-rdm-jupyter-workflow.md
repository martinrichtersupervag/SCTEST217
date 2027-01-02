---
description: Dvourežimové FAIR RDM workflow SCTEST217 (externí měření Icaros48 vs. testbed 5Gtestbed), sdílený JupyterLab CT 315, dvojí provenience notebooků a výuková videa.
---

# SCTEST217 – Struktura služeb, RDM & JupyterLab workflow

- **Permanentní jádro (`hermes`, `192.168.0.232`):**
  - `CT 311` (`192.168.0.240`): Kadi4Mat (`:80`) + Zenodo Sandbox (`:8095`)
  - `CT 312` (`192.168.0.241:8501`): Core Web UI & Orchestrátor (petrol/teal menu `ui_layout.py`)
  - `CT 313` (`192.168.0.242`): Prometheus (`:9090`) + Grafana (`:3000`, 15 anglických panelů)
  - `CT 314` (`192.168.0.243:3000`): Forgejo Git server + denní Pull Mirror + lokální PyPI registr (`sync-deps-to-forgejo.timer` na `CT 312`, `cp310`/`cp311` binary wheels)
  - `CT 315` (`192.168.0.244:8888`): Sdílený JupyterLab (`/workspace/<project_id>/`) + `papermill`/`nbconvert`
- **Offline testbed běhy a automatický `warm` režim:** `CT 312` používá `SCTEST217_FORGEJO_MIRROR_ENABLED=true` a `SCTEST217_PIP_INDEX_URL`; při dávkovém opakování (`repeat_count > 1`) je výchozí `warm` režim (`1.` běh `cold` → `stop_services`, `2.–(N−1).` `warm` bez `provision`/`deploy` → `stop_services`, `N.` `warm` → `destroy_nodes`).
- **Registrace a nahrávání externích měření:** `/projects/new` (`external_rdm` / `ansible_testbed`), `/projects/<id>/upload` (multipart upload do `01-bronze` s `SHA256SUMS.txt` a `ro-crate-metadata.json`), SDK `upload_bronze_batch()`.
- **Analýzy (`in: bronze/silver` → `out: silver/gold`):** panel na `/projects/<id>` (`POST /ui/projects/<id>/analyze`) nebo interaktivně v `CT 315` přes `TestbedClient.list_records()`, `fetch_record()`, `save_silver()`, `save_gold()`.
- **Úložiště notebooků:** zdrojáky `.ipynb` ve Forgejo Gitu (`CT 314`); vyhodnocený `.ipynb` + `.html` snapshot + `git_commit_sha` jako příloha v Kadi4Mat (`02-silver` / `03-gold`).
- **Výuková videa:** `docs/tutorials/build_video.py` překládá symbolické `kadi_record_id` / `kadi_collection_id` a `{{ core_url }}` / `{{ kadi_url }}` / `{{ jupyter_url }}` za běhu.
- **Zákaz přímých úprav na serverech:** veškeré úpravy se provádějí **výhradně lokálně**, lokální repozitář se vždy **commitne a pushne** a na nasazení se provádí **pouze `git pull`**. Přímé úpravy na serveru nejsou povoleny.
- **Provisioning a SSH klíče na LXC (`CT 311–315`):** po přidání nového kontejneru nebo změně SSH klíčů v `group_vars/all.yml` vždy spusť `deploy_core.yml --tags lxc` (nebo celý playbook bez vynechání `lxc`), ne jen tag jednotlivé služby (`--tags jupyter`, `--tags forgejo`). Po doběhnutí ověř SSH přístup na dotčené kontejnery (`root@192.168.0.24x`) a v případě potřeby restartuj službu (`ssh`, `sctest217-jupyter`, apod.).
