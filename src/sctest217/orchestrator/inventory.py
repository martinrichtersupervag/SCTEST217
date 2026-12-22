"""Dynamický generátor Ansible inventory.ini a run_manifest.json pro heterogenní uzly.

Podporuje libovolnou kombinaci Proxmox LXC slotů (dynamické CTID a vmbr2<k>)
a fyzických strojů (Raspberry Pi, Banana Pi, workstation, server).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

ROLE_IP_OFFSET: Dict[str, int] = {
    "dds_nodes": 11,
    "ros2_nodes": 12,
    "gateway_nodes": 13,
    "monitoring_nodes": 14,
}

ROLE_CT_OFFSET: Dict[str, int] = {
    "dds_nodes": 1,
    "ros2_nodes": 2,
    "gateway_nodes": 3,
    "monitoring_nodes": 4,
}

ROLE_DEFAULT_HOST: Dict[str, str] = {
    "dds_nodes": "dds-node",
    "ros2_nodes": "ros2-node",
    "gateway_nodes": "gateway-node",
    "monitoring_nodes": "monitor-node",
}


def resolve_topology(
    role_assignments: List[Dict[str, Any]],
    targets_by_id: Dict[str, Dict[str, Any]],
    slot_id: int = 0,
) -> List[Dict[str, Any]]:
    """Vyhodnotí konkrétní IP, CTID, rozhraní a HW parametry pro každou roli v běhu."""
    subnet_prefix = f"192.168.{20 + int(slot_id)}"
    ct_base = 200 + int(slot_id) * 10
    suffix = f"-s{slot_id}" if int(slot_id) > 0 else ""

    resolved: List[Dict[str, Any]] = []
    for idx, item in enumerate(role_assignments):
        role = str(item["role"])
        tid = str(item["target_id"])
        target = targets_by_id.get(tid, {})
        is_lxc = target.get("target_type", "proxmox_lxc_host") == "proxmox_lxc_host"

        ip_off = ROLE_IP_OFFSET.get(role, 20 + idx)
        ct_off = ROLE_CT_OFFSET.get(role, 5 + idx)
        base_name = ROLE_DEFAULT_HOST.get(role, f"node-{idx}")

        if is_lxc:
            node_ip = f"{subnet_prefix}.{ip_off}"
            ansible_host = node_ip
            ct_id = ct_base + ct_off
            hostname = f"{base_name}{suffix}"
            dds_iface = "eth0"
        else:
            node_ip = target.get("dds_ip") or target.get("mgmt_ip", "")
            ansible_host = target.get("mgmt_ip", node_ip)
            ct_id = None
            hostname = tid
            dds_iface = target.get("dds_iface") or "eth0"

        resolved.append(
            {
                "role": role,
                "hostname": hostname,
                "target_id": tid,
                "target_type": target.get("target_type", "proxmox_lxc_host"),
                "is_lxc": is_lxc,
                "mgmt_ip": target.get("mgmt_ip", ""),
                "ansible_host": ansible_host,
                "node_ip": node_ip,
                "ct_id": ct_id,
                "dds_iface": dds_iface,
                "ssh_user": target.get("ssh_user", "root"),
                "ssh_port": int(target.get("ssh_port", 22) or 22),
                "arch": target.get("arch", "amd64"),
                "cpu_cores": target.get("cpu_cores", 0),
                "ram_mb": item.get("ram_mb") or target.get("ram_total_mb", 0),
                "disk_free_gb": target.get("disk_free_gb", 0.0),
            }
        )
    return resolved


def render_dynamic_inventory(
    resolved_topology: List[Dict[str, Any]],
    slot_id: int = 0,
    ssh_private_key_path: str = "",
    use_proxy_jump: bool = False,
) -> str:
    """Vygeneruje obsah Ansible inventory.ini pro daný běh (včetně [proxmox_hosts] a ProxyJump)."""
    subnet_prefix = f"192.168.{20 + int(slot_id)}"
    bridge_name = f"vmbr{20 + int(slot_id)}"
    gateway_ip = f"{subnet_prefix}.1"

    key_arg = f" -i {ssh_private_key_path}" if ssh_private_key_path else ""
    lines = [
        "[all:vars]",
        f"ansible_ssh_common_args='-o StrictHostKeyChecking=no -o ForwardAgent=yes{key_arg}'",
        "ansible_python_interpreter=/usr/bin/python3",
        f"slot_id={int(slot_id)}",
        f"bridge_name={bridge_name}",
        f"subnet_prefix={subnet_prefix}",
        f"gateway_ip={gateway_ip}",
        "",
    ]

    # Skupina [proxmox_hosts] pro vzdálené spouštění provision/deploy/teardown z SCTEST217
    pve_hosts: Dict[str, Dict[str, Any]] = {}
    for node in resolved_topology:
        if node.get("is_lxc") and node.get("mgmt_ip"):
            pve_hosts[node["target_id"]] = node
    if pve_hosts:
        lines.append("[proxmox_hosts]")
        for tid, pve in pve_hosts.items():
            lines.append(
                f"{tid} ansible_host={pve['mgmt_ip']} ansible_user={pve.get('ssh_user', 'root')} "
                f"ansible_port={int(pve.get('ssh_port', 22) or 22)}"
            )
        lines.append("")

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for node in resolved_topology:
        grouped.setdefault(node["role"], []).append(node)

    for group, nodes in grouped.items():
        lines.append(f"[{group}]")
        for n in nodes:
            parts = [
                f"{n['hostname']}",
                f"ansible_host={n['ansible_host']}",
                f"ansible_user={n['ssh_user']}",
                f"ansible_port={int(n.get('ssh_port', 22) or 22)}",
                f"node_ip={n['node_ip']}",
                f"dds_iface={n['dds_iface']}",
                f"is_lxc={'true' if n['is_lxc'] else 'false'}",
                f"target_arch={n['arch']}",
            ]
            if n["ct_id"] is not None:
                parts.append(f"ct_id={n['ct_id']}")
            if use_proxy_jump and n["is_lxc"] and n.get("mgmt_ip"):
                p_user = n.get("ssh_user", "root")
                p_port = int(n.get("ssh_port", 22) or 22)
                pj = f"-o ProxyCommand=\"ssh -o StrictHostKeyChecking=no{key_arg} -p {p_port} -W %h:%p {p_user}@{n['mgmt_ip']}\""
                parts.append(f"ansible_ssh_common_args='-o StrictHostKeyChecking=no{key_arg} {pj}'")
            lines.append(" ".join(parts))
        lines.append("")

    return "\n".join(lines)


def build_run_manifest(
    run_record: Dict[str, Any],
    resolved_topology: List[Dict[str, Any]],
    preflight: Dict[str, Any],
    repos_snapshot: List[Dict[str, Any]],
    dds_external_rtps_observed_total: int = 0,
    clock_source: str = "host_monotonic_utc",
    time_sync_offset_ms: Optional[float] = None,
) -> Dict[str, Any]:
    """Sestaví kompletní zmrazený manifest běhu pro archivaci do Kadi4Mat (01-bronze)."""
    pcap_mode = str(run_record.get("pcap_mode", "headers_only"))
    pcap_bpf = "not (udp port 5100 or tcp port 5000)" if pcap_mode == "headers_only" else "none (full)"
    return {
        "schema_version": "1.1.0",
        "iso23247_role": "digital_shadow",
        "run_id": run_record["run_id"],
        "project_id": run_record["project_id"],
        "title": run_record["title"],
        "description": run_record.get("description", ""),
        "operator_username": run_record["operator_username"],
        "site_profile": run_record.get("site_profile", "home"),
        "slot_id": int(run_record.get("slot_id", 0)),
        "bridge_name": run_record.get("bridge_name", "vmbr20"),
        "started_at_utc": run_record.get("started_at") or datetime.now(timezone.utc).isoformat(),
        "ended_at_utc": run_record.get("ended_at") or datetime.now(timezone.utc).isoformat(),
        "duration_planned_s": int(run_record.get("duration_planned_s", 60)),
        "duration_actual_s": float(run_record.get("duration_actual_s", 0.0)),
        "dds_vendor": run_record.get("dds_vendor", "CycloneDDS"),
        "dds_domain_id": int(run_record.get("dds_domain_id", 0)),
        "network_5g_profile": run_record.get("network_5g_profile", "5QI 82 URLLC"),
        "pcap_mode": pcap_mode,
        "isolation_mode": "strict",
        "dds_external_rtps_observed_total": int(dds_external_rtps_observed_total),
        "data_quality": {
            "clock_source": clock_source,
            "time_sync_offset_ms": time_sync_offset_ms,
            "pcap_mode": pcap_mode,
            "pcap_bpf_filter": pcap_bpf,
            "pcap_snaplen": 256 if pcap_mode == "headers_only" else 0,
            "isolation_mode": "strict",
            "external_rtps_leaks": int(dds_external_rtps_observed_total),
            "evaluator_version": "1.0.0",
        },
        "nodes_topology": resolved_topology,
        "repos_snapshot": repos_snapshot,
        "qos_expected": run_record.get("qos_expected", {}),
        "preflight_capacity": preflight,
    }
