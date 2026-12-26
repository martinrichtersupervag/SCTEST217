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

---

## 6. Centralizovaný monitoring jako **ISO 23247 Digital Shadow** (jednosměrné digitální dvojče)

Monitoring (`Prometheus` + `Grafana`) je vyčleněn z efemérního `monitor-node` do permanentního kontejneru **`CT 313` (`sctest217-monitoring`, `192.168.0.242`)** v rámci deploymentu `SCTEST217`. Během fáze měření (`RUNNING`) funguje vazba `Testbed → Digital Shadow` **přísně jednosměrně** (bez možnosti zasahovat do testovaných uzlů – nulový Heisenbergův efekt a `0` RTPS úniků).

- **Observable Element (OME):** fyzické i virtualizované uzly (Proxmox LXC sloty, Raspberry Pi, Banana Pi, 5G/OpenWrt).
- **Data Collection Entity (DCDE):** pasivní **MikroTik SPAN (port mirroring)** bez IP adresy na zrcadlovém portu + `DDS_ISOLATION_GUARD` (`strict`) + lehké exportery (`node_exporter :9100`, `dds_discovery_exporter :9106`, `dds_isolation_exporter :9105`) čtené jednosměrným PULL.
- **Core Entity (CE / Digital Shadow):** `CT 311` (Kadi4Mat), `CT 312` (`sctest217-core`, zapisuje dynamické Prometheus `file_sd_configs` targety per `run_id`), `CT 313` (Prometheus TSDB + pasivní PCAP/RTPS sonda).
- **User Entity (UE):** Grafana (`:3000`) s filtrem podle **`run_id`** (data zůstanou dostupná i po smazání LXC slotu), `/runs/<run_id>/log` a JupyterLab.

*(Pozn.: v `5Gtestbed/ansible/deploy.yml` tak `monitor-node` zůstane ultralehký; původní samostatná Grafana v `site.yml` může zůstat jako volitelná pro běh bez `SCTEST217`.)*

---

## 7. HW schéma zapojení (propojení routerů, Proxmoxu, RPi a SPAN odposlechu)

Pro bezpečné oddělení řídicí sítě (`Mgmt LAN`, `192.168.0.0/24`) od izolované testovací sběrnice (`Testbed VLAN 20`, `192.168.20.0/24`) a **hardwarově jednosměrného zrcadlení provozu (SPAN)**:

```mermaid
flowchart LR
    ISP["Hlavni router (Mgmt LAN 192.168.0.0/24)"]
    H1["Proxmox hermes (.232) - CT 311 Kadi, CT 312 Core, CT 313 Prom/Grafana"]
    H2["Proxmox hermes2 (.233) - LXC sloty vmbr20 + DDS_ISOLATION_GUARD"]
    MT["MikroTik hEX RB750Gr3 / hEX S - VLAN 20 + SPAN Mirror + NTP"]
    RPI["Raspberry Pi 5 (8 GB) - eth0 (VLAN 20 Data) / Wi-Fi (OOB Mgmt)"]
    CAP["Capture NIC bez IP (USB-GbE) na hermes / CT 313"]

    ISP ---|"Mgmt (modry Cat6)"| H1
    ISP ---|"Mgmt (modry Cat6)"| H2
    ISP ---|"OOB Mgmt / Wi-Fi (jen maint)"| RPI
    H2 ---|"ether1 VLAN 20 (zluty Cat6)"| MT
    MT ---|"ether2 VLAN 20 (zluty Cat6)"| RPI
    MT -->|"ether5 SPAN Mirror bez IP (oranzovy Cat6)"| CAP
    CAP -->|"Pasivni tcpdump / RTPS sonda"| H1
```

**Konfigurace MikroTiku (jednorázově):**
- `ether1–ether4`: izolovaný bridge / VLAN 20 (žádný uplink na hlavní router, žádný DHCP na `ether5`).
- `ether5`: **`mirror-target`**, bez IP adresy, bez bridge příslušnosti (čistá L2 jednosměrka). Zrcadlení (`ingress + egress`) z `ether1` a `ether2` běží na **switch čipu** (0 % zátěž CPU).
- Integrovaný NTP server na MikroTiku / Proxmoxu pro společnou časovou značku mezi LXC i Raspberry Pi.

---

## 8. BOM (Bill of Materials – nákupní seznam pro startovní sestavu)

| Kategorie | Položka | Počet | Parametry / doporučení | Účel |
| :--- | :--- | :---: | :--- | :--- |
| **Síť (SPAN)** | **MikroTik hEX (`RB750Gr3`)** nebo **hEX S (`RB760iGS`)** | 1× | 5× 1 GbE, HW port mirroring na switch čipu, RouterOS, NTP | Izolovaný testbed switch/router (VLAN 20) + hardwarový SPAN port (`ether5`) |
| **Fyzický uzel** | **Raspberry Pi 5 (8 GB RAM)** | 1× | `arm64`, 4 jádra, 1× GbE, Wi-Fi | První reálný fyzický DDS/ROS2/kamera uzel |
| **Příslušenství RPi** | Napájecí zdroj 27 W USB-C (oficiální) | 1× | 5.1 V / 5 A USB-C PD | Stabilní napájení bez undervoltage |
| **Příslušenství RPi** | Aktivní chladič + krabička (Active Cooler) | 1× | PWM ventilátor + pasiv | Zamezení thermal throttlingu při dlouhých bězích |
| **Příslušenství RPi** | microSD karta A2 (64–128 GB) *(nebo NVMe HAT)* | 1× | SanDisk Extreme / Samsung PRO Plus | OS + logy + `node_exporter` |
| **Capture NIC** | **USB 3.0 → Gigabit Ethernet adaptér** | 1× | Čipset RTL8153 / AX88179 (Linux nativní podpora) | Dedikovaná pasivní síťovka bez IP pro `ether5 (SPAN)` na `hermes` / `CT 313` *(pokud hostitel nemá volný RJ-45)* |
| **Kabely (Data)** | Patch kabel **UTP Cat6, žlutý** (1–2 m) | 4× | RJ-45, měděný (Cu), ne CCA | Izolovaná testbed síť VLAN 20 (`vmbr20` ↔ MikroTik, RPi ↔ MikroTik, rezerva) |
| **Kabely (Mirror)** | Patch kabel **UTP Cat6, oranžový** (1 m) | 1× | RJ-45, výrazně odlišená barva | Jednosměrný SPAN port (`ether5` ↔ Capture NIC bez IP) |
| **Kabely (Mgmt)** | Patch kabel **UTP Cat6, modrý** (1–2 m) | 3× | RJ-45, měděný (Cu) | Propojení do hlavního routeru (`192.168.0.0/24`: `hermes`, `hermes2`, rezerva) |
| **Volitelné** | microHDMI → HDMI kabel (1 m) | 1× | Pro prvotní lokální debug RPi | Není nutný pro bezhlavý provoz |

*Pozn. pro budoucí rozšíření:* při zapojení více než 3–4 fyzických uzlů (další Raspberry Pi, Banana Pi, reálný 5G modem/OpenWrt) stačí vyměnit `hEX` za 8portový/16portový managed switch s HW mirroringem (např. **MikroTik CRS310-8G+2S+IN** nebo **CSS326-24G-2S+RM**).

---

## 9. Použití `SCTEST217` bez živého měření (pouze záznam a zpracování externích dat)

Aktivní monitoring (`CT 313`), Ansible orchestrace (`/runs`) i MikroTik SPAN jsou **čistě volitelné moduly**. `SCTEST217` lze kdykoli používat samostatně jako lehké FAIR úložiště a analytickou pomůcku pro externě naměřená data (typicky např. projekt `icaros48` z lokálního PC `d:\prog\python\jupyter\icaros48`).

### Krok za krokem
1. **Založení projektu:**
   - Přes webové rozhraní `http://<core_ip>:8501/projects/new` (včetně správy SSH klíčů přes `/targets` a TLS certifikátů).
   - V Kadi4Mat se automaticky založí izolované kolekce `proj-<id>` (`01-bronze`, `02-silver`, `03-gold`) a připraví složka `/workspace/<id>/` ve sdíleném JupyterLabu (`CT 315`).
   - Lze pracovat také čistě lokálně přes `sctest217` Python SDK.
2. **Nahrání surových externích dat do `01-bronze` (neměnná vrstva):**
   ```python
   from sctest217 import TestbedClient

   tb = TestbedClient(project_id="icaros48")
   tb.upload_bronze(
       "data/1 C.txt",
       identifier="icaros48-raw-1c",
       title="Měření 1 °C",
   )
   ```
3. **Zpracování dat a uložení do `02-silver` (s lineage vazbou `is_derived_from`):**
   ```python
   tb.save_silver(
       "data_correctedTimeStamp/1 C.txt",
       identifier="icaros48-silver-1c",
       title="Měření 1 °C (opravený timestamp 15 Hz)",
       derived_from="icaros48-raw-1c",
   )
   ```
4. **Volitelný RO-Crate export a publikace DOI v lokálním Zenodo Sandboxu (`03-gold`):**
   ```python
   pub = tb.publish_to_zenodo(
       title="Icaros48 – Teplotní odezva optického vlákna",
       files=["README_INPUTSIGNAL_TIMING.MD"],
       layer="SILVER",
   )
   print("Testovací DOI:", pub["doi"])
   ```

*(Stránky `/config`, `/targets`, `/runs` a případný `CT 313` se v tomto režimu vůbec nevyužívají a běh projektu nijak neovlivňují.)*


