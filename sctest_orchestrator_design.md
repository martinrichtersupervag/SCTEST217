# Architektonický návrh v3: Univerzální orchestrátor testů a compliance záznamový systém (`5Gtestbed` ↔ `SCTEST217` / Kadi4Mat)

Tento dokument popisuje obecnou architekturu integrace **`SCTEST217`** (Kadi4Mat + Core Registry + Zenodo Sandbox + RO-Crate + JupyterLab) s testbedem **`5Gtestbed`** pro prokazování DDS/QoS compliance.

Architektura je navržena **abstraktně a nezávisle na konkrétní lokalitě či hardwaru**: jednotlivé laboratoře, mobilní sestavy nebo serverovny (např. domácí sestava, školní serverovna, polní 5G sestava) jsou pouze **konfigurovatelná prostředí (`environments`)** spravovaná přímo z webové konfigurační stránky `/config` v `SCTEST217`.

---

## 1. Abstraktní model prostředí, HW sestav a zapojení (`/config`)

Namísto pevně zakódovaných lokalit a IP plánů spravuje `SCTEST217` konfigurační profil každého prostředí na stránce **`/config`**:

- **Prostředí / HW sestava (`env_id`):** libovolný počet nezávislých prostředí (např. *Domácí laboratoř*, *Školní serverovna Daidalos*, *Polní 5G vozidlo*), každé s vlastním popisem, management podsítí (`mgmt_cidr`) a základnou interní testbed podsítě (`internal_dds_base_cidr`, výchozí `192.168.20.0/24` pro Slot 0, `192.168.21.0/24` pro Slot 1 atd.).
- **Způsob zapojení a síťové linky (`connectivity_type` & `routing_mode`):**
  - Přenosová vrstva: `ethernet`, `wifi`, `5g_simulated` (Open5GS/UERANSIM), `5g_real` (fyzický 5G modem/RAN), `vpn_tunnel`, případně jejich kombinace.
  - Směrování / topologie: `router_l2` (L2 switch/bridge/VLAN), `router_nat` (L3 router s NAT/masquerade), `direct_bridge` (izolovaný lokální bridge).
  - Izolační politika: `strict` (výchozí – nulový únik RTPS ven), `maintenance` (dočasně při nasazování).
- **Přenositelnost dat:** Díky sjednocenému modelu slotů a metadat fungují Ansible playbooky, `cyclonedds.xml` šablony i compliance testy identicky v každém prostředí. Přenos výsledků mezi nezávislými instancemi `SCTEST217` zajišťuje standardní **RO-Crate 1.1** (`sctest217 export-rocrate` / import).

---

## 2. Permanentní jádro vs. Heterogenní registr výpočetních cílů

`SCTEST217` tvoří permanentní řídicí a datovou vrstvu (nevyžaduje Proxmox cluster) a cílové stroje řídí přes **SSH + Ansible**. Zničení nebo přestavba libovolného testbedu se uložených měření v Kadi4Mat nikdy nedotkne.

```mermaid
flowchart LR
    subgraph Core["Permanentní jádro (SCTEST217)"]
        UI["Web UI & Orchestrátor (:8501)\n• /config (Prostředí & síťové zapojení)\n• /targets (Registr výpočetních uzlů)\n• /runs (Preflight, spouštění, compliance)"]
        RDM["Kadi4Mat & Zenodo Sandbox\n• 01-bronze (surová data)\n• 02-silver (compliance reporty)\n• 03-gold (RO-Crate + DOI)"]
        ANA["Analytické prostředí\n• JupyterLab + sctest217 SDK"]
        UI <--> RDM
        ANA <--> RDM
    end

    subgraph SUT["Efemérní / Heterogenní Testbed (libovolné prostředí)"]
        VIRT["Virtualizované uzly\n(Proxmox LXC sloty / VM / kontejnery)"]
        HW["Fyzické uzly & SBC\n(Server, Workstation, RPi, Banana Pi)"]
        NET["Síťová vrstva\n(Ethernet / Wi-Fi / 5G / L2 / NAT)\n+ DDS_ISOLATION_GUARD (strict)"]
        VIRT <--> NET
        HW <--> NET
    end

    UI -->|"SSH / Ansible\n(preflight, deploy, měření)"| SUT
    SUT -.->|"Out-of-Band Pull\n(surová data, PCAP, metriky)"| UI
```

### 2.1 Registr výpočetních cílů (`compute_targets`)
Na stránce **`/targets`** lze kdykoli zaregistrovat libovolný počítač a přiřadit ho ke zvolenému prostředí z `/config`:

| Pole | Popis |
| :--- | :--- |
| `target_id` | Unikátní název stroje (např. `pve-node-01`, `rpi5-cam-01`, `bpi-sensor-02`, `ws-gpu-01`) |
| `site_profile` (`env_id`) | Vazba na prostředí definované v `/config` |
| `target_type` | `proxmox_lxc_host` (dynamické `pct` sloty), `bare_metal_sbc` (RPi / Banana Pi), `bare_metal_server` (server / workstation) |
| `mgmt_ip` / `ssh_user` | Management adresa pro orchestrátor a SSH účet |
| `dds_ip` / `dds_iface` | Interní DDS IP a rozhraní (u LXC dynamicky ze slotu, u fyzických uzlů konfigurovatelné) |
| `arch` & `hw_specs` | Architektura (`amd64` / `arm64`), počet CPU jader, RAM (MB), volný disk (GB) |

### 2.2 Flexibilní přiřazení rolí v testu (Role → Target)
Při zakládání testu na stránce **`/runs`** uživatel vybere prostředí a pro každou logickou roli (`dds-node`, `ros2-node`, `gateway-node`, `monitor-node` a případné další) zvolí cílový stroj (LXC hostitel nebo konkrétní fyzický uzel). Orchestrátor automaticky vygeneruje dynamický `inventory.ini` (s `is_lxc=true|false`, `dds_iface`, `target_arch`) a unicast `/etc/cyclonedds.xml` (`<AllowMulticast>false</AllowMulticast>`).

---

## 3. Kapacitní kalkulačka & Preflight kontrola (RAM / HDD → max. délka testu)

Před každým spuštěním testu provádí orchestrátor **kapacitní preflight kontrolu**:

1. **Paměťová kontrola (RAM):** porovná součet požadavků LXC rolí (standardní nebo odlehčený RAM profil) s využitelnou RAM hostitele (s rezervou 15 % pro OS/Proxmox).
2. **Disková kontrola a výpočet `max_safe_duration_s`:**
   - Odhad rychlosti zápisu $R_{\text{total}}$ (MB/min) podle režimu PCAP (`headers_only` ≈ 1 MB/min, `full_with_video` ≈ 60 MB/min) + telemetrie/metriky (≈ 1.5 MB/min).
   - Bezpečný diskový budget: 80 % menšího z volných míst na cílovém uzlu a v Kadi4Mat stagingu.
   - Výpočet: $T_{\text{max}} = \lfloor D_{\text{budget}} / R_{\text{total}} \rfloor$.
3. **Semafor v UI:**
   - 🟢 **`OK`**: `duration_s <= 75 % max_safe_duration_s` a RAM v limitu.
   - 🟡 **`WARN`**: blízko limitu (75–100 % disku nebo >80 % RAM).
   - 🔴 **`BLOCK`**: překračuje volný disk nebo RAM – spuštění je zablokováno s konkrétním doporučením.

---

## 4. Režimy PCAP a dodržení `DDS_ISOLATION_GUARD` (`strict`)

1. **Implicitní PCAP režim (`headers_only`):** na hranici izolovaného rozhraní zachytává `tcpdump` pouze hlavičky (`-s 256`) bez objemného video payloadu (`not (udp port 5100 or tcp port 5000)`), což zachová kompletní důkazy o RTPS/DDS discovery a QoS vyjednávání i při dlouhých bězích.
2. **Volitelný režim (`full_with_video`):** na vyžádání v UI, automaticky přepočítá `max_safe_duration_s`.
3. **Out-of-Band Pull & nulový únik:** během celého měření zůstává testbed v režimu **`strict`** (`dds_external_rtps_observed_total == 0`). Uzly uvnitř testbedu nikdy nekomunikují s Kadi4Mat přímo – data po skončení testu stahuje zvenčí orchestrátor (`scp` / `pct pull`) a teprve on je archivuje do Kadi4Mat.

---

## 5. Datový model a hlavička v Kadi4Mat (`01-bronze` → `02-silver` → `03-gold`)

- **`01-bronze` (neměnná surová data):** obsahuje kompletní hlavičku (`run_id`, operátor, prostředí včetně popisu zapojení a routeru/linky, přesná topologie a HW parametry všech uzlů, kapacitní preflight snapshot, git commit SHA nasazených repozitářů, DDS vendor, očekávané QoS, 5G/síťový profil, režim PCAP a výsledek izolace) + surové soubory (`run_manifest.json`, `dds_qos_audit.jsonl`, `telemetry_raw.jsonl`, `traffic.pcap`, `isolation_audit.json`, `SHA256SUMS.txt`).
- **`02-silver` (automatická i ruční analýza, vazba `is_derived_from`):** automatický Compliance Evaluator vyhodnotí izolaci (`0` úniků), DDS QoS shodu a SLA latenci/ztrátovost a uloží `compliance_report.json` + `.html` (`PASS`/`WARN`/`FAIL`). Ruční hloubková analýza probíhá v JupyterLabu nad `01-bronze`.
- **`03-gold` (publikace & audit):** certifikační RO-Crate balíček s přiděleným DOI v lokálním Zenodo Sandboxu.
