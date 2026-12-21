# Architektonický návrh v4: Univerzální multi-projektový orchestrátor a compliance systém (`SCTEST217` ↔ testbed projekty)

Tento dokument popisuje architekturu, ve které je **`SCTEST217`** (Kadi4Mat + Core Registry + Zenodo Sandbox + RO-Crate + JupyterLab) **univerzálním orchestrátorem a FAIR datovým jádrem**. Neobsahuje žádné pevné vazby na jediný testbed – libovolný projekt implementující standardní kontrakt (`testbed.yml` + 5 Ansible playbooků) lze k `SCTEST217` připojit a spouštět na heterogenních strojích **souběžně i napřeskáčku**.

---

## 1. Architektura

### Permanentní jádro (`SCTEST217`)

```mermaid
flowchart LR
    UI["Web UI a Orchestrator (:8501) - /config, /targets, /runs"]
    RDM["Kadi4Mat a Zenodo Sandbox (01-bronze, 02-silver, 03-gold)"]
    ANA["Analyticke prostredi (JupyterLab + sctest217 SDK)"]
    UI <--> RDM
    ANA <--> RDM
```

### Efemérní / Heterogenní Testbed (libovolný projekt a prostředí)

```mermaid
flowchart TB
    NET["Router / Sitova vrstva (L2 / NAT + per-bridge DDS_GUARD_vmbr2k)"]
    NODES["Uzly testbedu (fyzicke i virtualizovane: Proxmox LXC / VM / Server / RPi / Banana Pi / OpenWrt)"]
    NET <-->|"Ethernet / VLAN"| NODES
    NET <-->|"Wi-Fi"| NODES
    NET <-->|"5G (simulovane / realne)"| NODES
```

---

## 2. Standardní kontrakt spouštěného projektu (`testbed.yml` + 5 Ansible playbooků)

Každý testbed projekt připojovaný do `SCTEST217` (prvním referenčním projektem je `5Gtestbed`) definuje v kořeni svého Git repozitáře `testbed.yml` a 5 standardních vstupních bodů v `ansible/`:

| Playbook | Účel |
| :--- | :--- |
| `ansible/provision.yml` | Vytvoří izolovaný bridge `vmbr2<k>` a efemérní LXC/VM uzly v přiděleném slotu (fyzické uzly `is_lxc=false` jen ověří). |
| `ansible/deploy.yml` | Nasadí software projektu, unicast konfiguraci (`AllowMulticast=false`) a uzamkne bridge do `strict`. |
| `ansible/run_test.yml` | Spustí pasivní sondy (`tcpdump`, `dds_qos_auditor.py`) a samotné měření po dobu `duration_planned_s`. |
| `ansible/collect.yml` | Out-of-Band stáhne surová data a `isolation_audit.json` do `{{ run_bundle_dir }}`. |
| `ansible/teardown.yml` | Uklidí slot podle `teardown_policy`: `destroy_nodes` (smaže LXC) / `stop_services` / `keep_running`. |

Orchestrátor volá každý playbook s jednotným rozhraním: `-i <run_dir>/inventory.ini -e @<run_dir>/run_vars.json` (včetně `[proxmox_hosts]` a `ProxyJump` pro izolované LXC kontejnery).

---

## 3. Inicializace strojů a distribuce SSH klíčů (`/targets`)

1. `SCTEST217` spravuje vlastní Ed25519 SSH klíč (zobrazovaný na stránce `/targets` i přes `GET /api/v1/ssh/pubkey`).
2. Pro jakýkoli nový stroj (**Proxmox VE**, **Linux server**, **Raspberry Pi / Banana Pi** i **OpenWrt router**) lze přímo z webového rozhraní `/targets` (nebo přes `POST /api/v1/targets/<id>/bootstrap`) nahrát veřejný klíč pomocí **jednorázového hesla** (`sshpass -e`, heslo se nikdy neukládá na disk ani do DB).
3. Instalační skript je čistý **POSIX `/bin/sh`** – kromě `~/.ssh/authorized_keys` podporuje i **OpenWrt Dropbear** (`/etc/dropbear/authorized_keys`).
4. Po nahrání klíče proběhne automatická POSIX detekce typu zařízení (`proxmox_lxc_host`, `bare_metal_sbc`, `bare_metal_server`, `openwrt_router`), architektury, CPU, RAM a volného disku (`ssh_status = READY`).

---

## 4. Konfigurace prostředí (`/config`), paralelní sloty a opakování testů (`/runs`)

- **Konfigurace prostředí (`/config`):** libovolný počet HW sestav a způsobů zapojení (`ethernet`, `wifi`, `5g_simulated`, `5g_real`, `router_l2`, `router_nat`, `vpn_tunnel`, `direct_bridge`).
- **Nezávislá izolace per bridge:** `vmbr20` zachovává řetězec `DDS_ISOLATION_GUARD` a `/etc/dds_isolation_mode`; další sloty (`vmbr21`, `vmbr22`…) používají vlastní `DDS_GUARD_vmbr2<k>` a `/etc/dds_isolation_mode_vmbr2<k>`, takže jeden slot může běžet v `maintenance` zatímco druhý měří v `strict`.
- **Kapacitní preflight (RAM / HDD → `max_safe_duration_s`):** vyhodnocuje RAM limity i odhad objemu dat dle režimu PCAP (`headers_only` výchozí vs. `full_with_video`) a zobrazuje semafor `OK` / `WARN` / `BLOCK`.
- **Opakování / klonování testu:** u každého běhu na `/runs` je tlačítko **`🔁 Zkopírovat / Opakovat`** (`/runs?clone=<run_id>`) a API `POST /api/v1/runs/<run_id>/clone`, které spustí nový běh se zadaným novým názvem a identickou uloženou konfigurací (`parent_run_id` zachovává vazbu v Kadi4Mat).

---

## 5. Datový model a hlavička v Kadi4Mat (`01-bronze` → `02-silver` → `03-gold`)

- **`01-bronze` (neměnná surová data):** kompletní hlavička (`run_id`, operátor, prostředí, topologie a HW parametry uzlů, kapacitní preflight, git commit SHA projektu, DDS vendor, 5G profil, PCAP režim, `teardown_policy`, `parent_run_id`, počet RTPS úniků) + surové artefakty (`run_manifest.json`, `inventory.ini`, `run_vars.json`, `ansible_*.log`, `dds_qos_audit.jsonl`, `telemetry_raw.jsonl`, `traffic.pcap`, `isolation_audit.json`, `SHA256SUMS.txt`).
- **`02-silver` (automatická i ruční analýza, vazba `is_derived_from`):** `compliance_report.json` + `.html` (`PASS` / `WARN` / `FAIL`).
- **`03-gold` (certifikace & publikace):** RO-Crate balíček s DOI v lokálním Zenodo Sandboxu.
