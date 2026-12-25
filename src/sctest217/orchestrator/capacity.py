"""Kapacitní kalkulačka & Preflight kontrola pro testbed běhy (RAM, HDD -> max. doba trvání).

Zajišťuje, aby spuštění testu nezahltilo RAM ani disk na menších domácích strojích
(např. 8 GB RAM) ani na velkém školním serveru (Dell R430, 64 GB RAM, 2x1 TB HDD),
a počítá maximální bezpečnou dobu trvání testu dle zvoleného PCAP režimu.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

# Výchozí RAM nároky rolí v LXC kontejnerech (MB)
DEFAULT_LXC_ROLE_RAM_MB: Dict[str, int] = {
    "dds_nodes": 1024,
    "ros2_nodes": 3072,
    "gateway_nodes": 1536,
    "monitoring_nodes": 2048,
}

LIGHTWEIGHT_LXC_ROLE_RAM_MB: Dict[str, int] = {
    "dds_nodes": 512,
    "ros2_nodes": 1536,
    "gateway_nodes": 1024,
    "monitoring_nodes": 1024,
}

# Odhad rychlosti zápisu dat (MB / min)
PCAP_RATE_MB_PER_MIN: Dict[str, float] = {
    "headers_only": 1.0,       # pouze RTPS/discovery hlavičky (-s 256, bez video payloadu)
    "full_with_video": 60.0,   # plný provoz včetně PLEVID/5G video streamu
}
TELEMETRY_AND_METRICS_MB_PER_MIN = 1.5


def probe_target_resources_ssh(
    mgmt_ip: str,
    ssh_user: str = "root",
    timeout_s: int = 5,
) -> Optional[Dict[str, Any]]:
    """Živě ověří dostupnou RAM, volný disk a počet CPU jader na cílovém uzlu přes SSH."""
    cmd = (
        "export PATH=\"/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH\"; "
        "DISK_KB=$(if command -v pvesm >/dev/null 2>&1; then "
        "pvesm status 2>/dev/null | awk 'NR>1 && $3==\"active\" && ($6+0)>m {m=$6+0} END {printf \"%.0f\", m+0}'; "
        "else df -Pk 2>/dev/null | awk 'NR>1 && $1 ~ \"^/dev/\" && ($4+0)>m {m=$4+0} END {printf \"%.0f\", m+0}'; fi); "
        "[ -z \"$DISK_KB\" ] || [ \"$DISK_KB\" = \"0\" ] && DISK_KB=$(df -Pk / | awk 'NR==2 {print $4}'); "
        "DISK_GB=$(awk -v k=\"$DISK_KB\" 'BEGIN {printf \"%.1f\", (k*1024)/1000000000}'); "
        "echo CPU=$(nproc) "
        "RAM_TOTAL=$(free -m | awk '/^Mem:/ {print $2}') "
        "RAM_AVAIL=$(free -m | awk '/^Mem:/ {print $7}') "
        "DISK_FREE=$DISK_GB"
    )
    try:
        out = subprocess.check_output(
            [
                "ssh",
                "-o",
                "StrictHostKeyChecking=no",
                "-o",
                "BatchMode=yes",
                "-o",
                f"ConnectTimeout={timeout_s}",
                f"{ssh_user}@{mgmt_ip}",
                cmd,
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=timeout_s + 2,
        ).strip()
    except Exception:
        return None

    parsed: Dict[str, Any] = {}
    for token in out.split():
        if "=" in token:
            k, v = token.split("=", 1)
            try:
                parsed[k.lower()] = int(v)
            except ValueError:
                parsed[k.lower()] = v
    if "ram_total" not in parsed:
        return None
    return {
        "cpu_cores": int(parsed.get("cpu", 1)),
        "ram_total_mb": int(parsed.get("ram_total", 0)),
        "ram_available_mb": int(parsed.get("ram_avail", parsed.get("ram_total", 0))),
        "disk_free_gb": float(parsed.get("disk_free", 0.0)),
    }


def estimate_run_capacity(
    topology: List[Dict[str, Any]],
    targets_by_id: Dict[str, Dict[str, Any]],
    duration_planned_s: int,
    pcap_mode: str = "headers_only",
    lightweight_ram: bool = False,
    kadi_free_disk_gb: Optional[float] = None,
    disk_safety_ratio: float = 0.80,
    host_ram_reserve_ratio: float = 0.15,
) -> Dict[str, Any]:
    """Vypočítá kapacitní preflight: RAM, odhadovanou velikost dat, max_safe_duration_s a verdikt.

    Verdikty:
      - OK    : v limitu (<= 75 % max_safe_duration_s a <= 80 % RAM)
      - WARN  : blízko limitu (75–100 % max_safe_duration_s nebo 80–100 % RAM)
      - BLOCK : překračuje volný disk nebo RAM -> test nelze bezpečně spustit
    """
    if kadi_free_disk_gb is None:
        try:
            usage = shutil.disk_usage(Path.cwd())
            kadi_free_disk_gb = round(usage.free / (1024**3), 2)
        except Exception:
            kadi_free_disk_gb = 100.0

    role_ram_table = LIGHTWEIGHT_LXC_ROLE_RAM_MB if lightweight_ram else DEFAULT_LXC_ROLE_RAM_MB
    pcap_rate = PCAP_RATE_MB_PER_MIN.get(pcap_mode, PCAP_RATE_MB_PER_MIN["headers_only"])
    total_rate_mb_per_min = pcap_rate + TELEMETRY_AND_METRICS_MB_PER_MIN

    # Seskupení LXC požadavků podle fyzického Proxmox hostitele
    ram_demand_by_host: Dict[str, int] = {}
    min_target_disk_gb = float(kadi_free_disk_gb)
    reasons: List[str] = []
    host_checks: List[Dict[str, Any]] = []

    for node in topology:
        tid = str(node.get("target_id", ""))
        role = str(node.get("role", "dds_nodes"))
        target = targets_by_id.get(tid)
        if not target:
            reasons.append(f"Cíl '{tid}' pro roli '{role}' není zaregistrován.")
            continue

        disk_free = float(target.get("disk_free_gb", 0.0))
        if disk_free < min_target_disk_gb:
            min_target_disk_gb = disk_free

        if target.get("target_type") == "proxmox_lxc_host":
            req_mb = int(node.get("ram_mb") or role_ram_table.get(role, 1024))
            ram_demand_by_host[tid] = ram_demand_by_host.get(tid, 0) + req_mb
        else:
            # Bare-metal / SBC: kontrolujeme minimální dostupnou RAM 512 MB
            ram_total = int(target.get("ram_total_mb", 0))
            if ram_total < 512:
                reasons.append(f"Fyzický uzel '{tid}' má příliš málo RAM ({ram_total} MB < 512 MB).")

    ram_status = "OK"
    total_ram_required_mb = sum(ram_demand_by_host.values())
    total_ram_available_mb = 0

    for tid, req_mb in ram_demand_by_host.items():
        target = targets_by_id[tid]
        host_ram_total = int(target.get("ram_total_mb", 0))
        usable_ram_mb = int(host_ram_total * (1.0 - host_ram_reserve_ratio))
        total_ram_available_mb += usable_ram_mb
        util_pct = round((req_mb / usable_ram_mb) * 100.0, 1) if usable_ram_mb > 0 else 999.0

        status = "OK"
        if req_mb > usable_ram_mb:
            status = "BLOCK"
            ram_status = "BLOCK"
            reasons.append(
                f"Hostitel '{tid}' nemá dostatek RAM: požadováno {req_mb} MB, využitelných {usable_ram_mb} MB "
                f"(celkem {host_ram_total} MB s rezervou {int(host_ram_reserve_ratio * 100)} %). "
                f"Zkus odlehčený RAM profil nebo přesuň část rolí na jiný stroj."
            )
        elif util_pct > 80.0:
            status = "WARN"
            if ram_status != "BLOCK":
                ram_status = "WARN"
            reasons.append(f"Hostitel '{tid}' bude vytížen na {util_pct} % využitelné RAM.")

        host_checks.append(
            {
                "target_id": tid,
                "ram_required_mb": req_mb,
                "ram_usable_mb": usable_ram_mb,
                "ram_util_pct": util_pct,
                "status": status,
            }
        )

    # Diskový výpočet -> max_safe_duration_s
    effective_disk_gb = max(0.0, min(min_target_disk_gb, float(kadi_free_disk_gb)))
    safe_budget_mb = effective_disk_gb * 1024.0 * disk_safety_ratio
    max_safe_duration_s = int((safe_budget_mb / total_rate_mb_per_min) * 60.0) if total_rate_mb_per_min > 0 else 0
    estimated_size_mb = round((max(1, int(duration_planned_s)) / 60.0) * total_rate_mb_per_min, 2)

    disk_status = "OK"
    if duration_planned_s > max_safe_duration_s:
        disk_status = "BLOCK"
        reasons.append(
            f"Zvolená délka testu ({duration_planned_s} s, odhad {estimated_size_mb} MB) překračuje "
            f"maximální bezpečnou dobu ({max_safe_duration_s} s) pro dostupný disk ({effective_disk_gb:.1f} GB) "
            f"v režimu PCAP '{pcap_mode}'."
        )
    elif max_safe_duration_s > 0 and duration_planned_s > 0.75 * max_safe_duration_s:
        disk_status = "WARN"
        reasons.append(
            f"Test využije více než 75 % bezpečné diskové kapacity ({estimated_size_mb} MB z {safe_budget_mb:.0f} MB)."
        )

    if not topology:
        verdict = "BLOCK"
        reasons.append("Není definován žádný uzel v topologii testu.")
    elif "BLOCK" in (ram_status, disk_status) or any("není zaregistrován" in r for r in reasons):
        verdict = "BLOCK"
    elif "WARN" in (ram_status, disk_status):
        verdict = "WARN"
    else:
        verdict = "OK"

    return {
        "verdict": verdict,
        "pcap_mode": pcap_mode,
        "lightweight_ram": lightweight_ram,
        "rate_mb_per_min": round(total_rate_mb_per_min, 2),
        "estimated_size_mb": estimated_size_mb,
        "effective_free_disk_gb": round(effective_disk_gb, 2),
        "kadi_free_disk_gb": round(float(kadi_free_disk_gb), 2),
        "max_safe_duration_s": max_safe_duration_s,
        "duration_planned_s": int(duration_planned_s),
        "ram_required_mb": total_ram_required_mb,
        "ram_usable_mb": total_ram_available_mb,
        "host_checks": host_checks,
        "reasons": reasons,
    }
