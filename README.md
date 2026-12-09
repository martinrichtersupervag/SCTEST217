# SCTEST217 – Scientific Testbed (Department K217)

Univerzální, modulární vědecký **FAIR testbed katedry K217** vycházející z architektury `icaros3`, přepracovaný do lehkého modelu **Hub & Spoke** pro správu více nezávislých vědeckých projektů (např. `icaros48` a další).

---

## Architektura (Lehké jádro + Zenodo Sandbox + Project LXC)

```mermaid
flowchart TB
    subgraph CoreHub ["Sdílené jádro SCTEST217 (deploy_core.yml – 1× pro cluster)"]
        Kadi["CT 311: sctest217-kadi (192.168.0.240, hermes)\n• Kadi4Mat FAIR RDM (:80)\n• Lokální Zenodo Sandbox (:8095) – testovací DOI"]
        Core["CT 312: sctest217-core (192.168.0.241, hermes)\n• Multi-Project Registry (SQLite)\n• Web Dashboard & REST API (:8501)\n• RO-Crate 1.1 Export / Import"]
    end

    subgraph Projects ["Projektové instance (create_project.yml – 1× per projekt)"]
        P1["CT 320: sctest217-proj-icaros48 (192.168.0.245)\n• JupyterLab (:8888) + izolovaný venv\n• sctest217 SDK + .env (proj-icaros48)"]
        P2["CT 321+: sctest217-proj-<další>\n• Vlastní prostředí, vlastní Kadi kolekce"]
        Local["Lokální PC (Windows / Linux)\n• Připojení stejným Python SDK"]
    end

    P1 & P2 & Local -->|"Bronze / Silver / Gold + Lineage"| Kadi
    P1 & P2 & Local -->|"Registrace & přehled projektů"| Core
    P1 & P2 & Local -->|"Testovací zveřejnění + přidělení DOI"| Kadi
```

### Přehled kontejnerů (Single-Node Proxmox `hermes` – `192.168.0.232`)

| CTID | Hostname | Proxmox uzel | IP | Služby a porty | `onboot` |
| :---: | :--- | :--- | :--- | :--- | :---: |
| **311** | `sctest217-kadi` | `pve_hermes` (`192.168.0.232`) | `192.168.0.240` | Kadi4Mat (`:80`), Lokální Zenodo Sandbox (`:8095`) | `1` |
| **312** | `sctest217-core` | `pve_hermes` (`192.168.0.232`) | `192.168.0.241` | SCTEST217 Core Dashboard & API (`:8501`) | `1` |
| **320+** | `sctest217-proj-<id>` | `pve_hermes` (`192.168.0.232`) | `192.168.0.245+` | JupyterLab (`:8888`), `sctest217` SDK, `.env` projektu | `0` |

---

## Rychlý start (Ansible)

### 1. Nasazení sdíleného jádra (1×)
```bash
cd ansible
ansible-playbook playbooks/deploy_core.yml
```
Po nasazení jsou dostupné:
- **Kadi4Mat:** `http://192.168.0.240`
- **Lokální Zenodo Sandbox (testovací DOI):** `http://192.168.0.240:8095`
- **SCTEST217 Core Dashboard:** `http://192.168.0.241:8501`

### 2. Vytvoření nové projektové instance (např. `icaros48`)
Připrav manifest v `projects/<nazev>.yml` (viz šablona [projects/icaros48.yml](projects/icaros48.yml)) a spusť:
```bash
cd ansible
ansible-playbook playbooks/create_project.yml -e @../projects/icaros48.yml
```
Playbook automaticky:
1. vytvoří lehký LXC kontejner s JupyterLabem a `sctest217` SDK,
2. vygeneruje `/opt/sctest217/project/.env` s napojením na Kadi4Mat, Zenodo Sandbox a Core,
3. založí izolovaný strom kolekcí v Kadi4Mat (`proj-icaros48` → `01-bronze`, `02-silver`, `03-gold`),
4. zaregistruje projekt v `SCTEST217 Core` (`:8501`).

### 3. Bezpečné smazání jedné projektové instance (jádro zůstává)
```bash
cd ansible
ansible-playbook playbooks/destroy_project.yml -e @../projects/icaros48.yml
```

---

## Použití Python SDK a testovací publikace DOI (Zenodo Sandbox)

Z projektového JupyterLabu i lokálně z Windows (po `pip install -e d:\prog\python\jupyter\SCTEST217`):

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

## Přenos a nasazení na nový Proxmox server (bez dat, včetně 5 výukových videí)

Repozitář `SCTEST217` obsahuje kompletní čistý testbed **bez měřených dat a bez tajných tokenů**, ale **včetně všech 5 hotových výukových videí a českých titulků** v [`docs/tutorials/videos/`](docs/tutorials/videos/) (~13,1 MB celkem). Při nasazení role `sctest217_core` automaticky nakopíruje clusterový SSH klíč do CT 312 i všechna videa, takže výukový portál (`/tutorials`) i zakládání uživatelů z webu fungují na novém serveru okamžitě.

### Postup nasazení na novém Proxmox serveru (4 kroky)

1. **Naklonuj repozitář** na nový Proxmox server (nebo řídicí stroj s Ansible):
   ```bash
   git clone https://github.com/martinrichtersupervag/SCTEST217.git
   cd SCTEST217
   ```
2. **Uprav IP adresy a šablonu pro nový server** (jen 2 soubory):
   - [`ansible/inventories/proxmox/hosts.yml`](ansible/inventories/proxmox/hosts.yml) – IP nového Proxmoxu, IP pro CT 311 a CT 312, `pve_ostemplate` a `pve_storage`.
   - [`ansible/inventories/proxmox/group_vars/all.yml`](ansible/inventories/proxmox/group_vars/all.yml) – `pve_gateway`, `kadi_ip`, `core_ip`, `cluster_root_ssh_pubkey`.
3. **Spusť nasazení čistého jádra** (Kadi4Mat + lokální Zenodo Sandbox + Core + všech 5 výukových videí):
   ```bash
   cd ansible
   ansible-playbook playbooks/deploy_core.yml
   ```
4. **Po naběhnutí (`http://<core_ip>:8501/`):**
   - založ prvního uživatele ve webovém rozhraní na `http://<core_ip>:8501/` (automaticky se vytvoří v Kadi4Mat, vygeneruje se plný PAT token a založí se FAIR šablony – žádné tokeny nepatří do Gitu),
   - výukový portál se všemi 5 videi je rovnou na `http://<core_ip>:8501/tutorials`,
   - pro každý nový vědecký projekt spusť:
     ```bash
     ansible-playbook playbooks/create_project.yml -e @../projects/<projekt>.yml
     ```

---

## Testování kódu
```bash
pip install -e ".[dev]"
pytest -v
```
