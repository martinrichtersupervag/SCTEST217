"""Unit testy pro SCTEST217 Orchestrátor, kapacitní preflight, heterogenní inventář a Compliance Evaluator."""

from __future__ import annotations

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from sctest217.core_server.app import make_core_handler
from sctest217.orchestrator.capacity import estimate_run_capacity
from sctest217.orchestrator.evaluator import evaluate_compliance_bundle
from sctest217.orchestrator.inventory import render_dynamic_inventory, resolve_topology
from sctest217.orchestrator.runner import TestRunOrchestrator
from sctest217.registry import ProjectRegistry


def _seed_targets(reg: ProjectRegistry) -> None:
    reg.upsert_target(
        target_id="pve-home-233",
        mgmt_ip="192.168.0.233",
        site_profile="home",
        target_type="proxmox_lxc_host",
        arch="amd64",
        cpu_cores=4,
        ram_total_mb=8192,
        disk_total_gb=250.0,
        disk_free_gb=20.0,
    )
    reg.upsert_target(
        target_id="pve-school-r430",
        mgmt_ip="192.168.100.6",
        site_profile="school",
        target_type="proxmox_lxc_host",
        arch="amd64",
        cpu_cores=16,
        ram_total_mb=65536,
        disk_total_gb=1000.0,
        disk_free_gb=600.0,
    )
    reg.upsert_target(
        target_id="rpi5-cam-01",
        mgmt_ip="192.168.0.150",
        site_profile="home",
        target_type="bare_metal_sbc",
        ssh_user="pi",
        dds_ip="192.168.20.51",
        dds_iface="end0",
        arch="arm64",
        cpu_cores=4,
        ram_total_mb=8192,
        disk_total_gb=128.0,
        disk_free_gb=80.0,
    )


def test_capacity_blocks_8gb_home_full_ram_but_allows_lightweight_or_hybrid(tmp_path: Path) -> None:
    reg = ProjectRegistry(tmp_path / "reg.db")
    _seed_targets(reg)
    targets = {t["target_id"]: t for t in reg.list_targets()}

    all_on_home = [
        {"role": "dds_nodes", "target_id": "pve-home-233"},
        {"role": "ros2_nodes", "target_id": "pve-home-233"},
        {"role": "gateway_nodes", "target_id": "pve-home-233"},
        {"role": "monitoring_nodes", "target_id": "pve-home-233"},
    ]
    # 7680 MB požadováno > 85 % z 8192 MB (6963 MB) -> BLOCK
    res_full = estimate_run_capacity(all_on_home, targets, duration_planned_s=600, kadi_free_disk_gb=100.0)
    assert res_full["verdict"] == "BLOCK"
    assert any("RAM" in r for r in res_full["reasons"])

    # Odlehčený profil (4096 MB) -> OK
    res_light = estimate_run_capacity(
        all_on_home, targets, duration_planned_s=600, lightweight_ram=True, kadi_free_disk_gb=100.0
    )
    assert res_light["verdict"] == "OK"
    assert res_light["max_safe_duration_s"] > 600

    # Hybridní topologie: ros2-node na Raspberry Pi, zbytek na pve-home-233 -> OK i bez odlehčení
    hybrid = [
        {"role": "dds_nodes", "target_id": "pve-home-233"},
        {"role": "ros2_nodes", "target_id": "rpi5-cam-01"},
        {"role": "gateway_nodes", "target_id": "pve-home-233"},
        {"role": "monitoring_nodes", "target_id": "pve-home-233"},
    ]
    res_hybrid = estimate_run_capacity(hybrid, targets, duration_planned_s=600, kadi_free_disk_gb=100.0)
    assert res_hybrid["verdict"] == "OK"


def test_capacity_pcap_video_limits_max_duration(tmp_path: Path) -> None:
    reg = ProjectRegistry(tmp_path / "reg.db")
    _seed_targets(reg)
    targets = {t["target_id"]: t for t in reg.list_targets()}
    roles = [
        {"role": "dds_nodes", "target_id": "pve-school-r430"},
        {"role": "ros2_nodes", "target_id": "pve-school-r430"},
        {"role": "gateway_nodes", "target_id": "pve-school-r430"},
        {"role": "monitoring_nodes", "target_id": "pve-school-r430"},
    ]
    pf_headers = estimate_run_capacity(roles, targets, duration_planned_s=86400, pcap_mode="headers_only", kadi_free_disk_gb=50.0)
    pf_video = estimate_run_capacity(roles, targets, duration_planned_s=86400, pcap_mode="full_with_video", kadi_free_disk_gb=50.0)

    assert pf_headers["verdict"] == "OK"
    assert pf_video["verdict"] == "BLOCK"
    assert pf_headers["max_safe_duration_s"] > pf_video["max_safe_duration_s"] * 10


def test_dynamic_inventory_mixed_lxc_and_rpi(tmp_path: Path) -> None:
    reg = ProjectRegistry(tmp_path / "reg.db")
    _seed_targets(reg)
    targets = {t["target_id"]: t for t in reg.list_targets()}
    roles = [
        {"role": "dds_nodes", "target_id": "pve-home-233"},
        {"role": "ros2_nodes", "target_id": "rpi5-cam-01"},
        {"role": "gateway_nodes", "target_id": "pve-home-233"},
        {"role": "monitoring_nodes", "target_id": "pve-home-233"},
    ]
    resolved = resolve_topology(roles, targets, slot_id=2)
    inv = render_dynamic_inventory(resolved, slot_id=2)

    assert "slot_id=2" in inv
    assert "bridge_name=vmbr22" in inv
    assert "subnet_prefix=192.168.22" in inv
    assert "dds-node-s2 ansible_host=192.168.22.11" in inv
    assert "ct_id=221" in inv
    assert "rpi5-cam-01 ansible_host=192.168.0.150 ansible_user=pi node_ip=192.168.20.51 dds_iface=end0 is_lxc=false target_arch=arm64" in inv


def test_orchestrator_dry_run_end_to_end(tmp_path: Path) -> None:
    reg = ProjectRegistry(tmp_path / "reg.db")
    _seed_targets(reg)
    orch = TestRunOrchestrator(registry=reg, work_root=tmp_path / "runs", dry_run=True)

    run = orch.submit_run(
        project_id="5gtestbed",
        title="Compliance smoke test R430",
        operator_username="mrichter",
        role_assignments=[
            {"role": "dds_nodes", "target_id": "pve-school-r430"},
            {"role": "ros2_nodes", "target_id": "pve-school-r430"},
            {"role": "gateway_nodes", "target_id": "pve-school-r430"},
            {"role": "monitoring_nodes", "target_id": "pve-school-r430"},
        ],
        site_profile="school",
        duration_planned_s=60,
        pcap_mode="headers_only",
        qos_expected={"reliability": "RELIABLE", "durability": "TRANSIENT_LOCAL"},
        kadi_free_disk_gb=200.0,
        async_exec=False,
    )

    assert run["state"] == "COMPLETED"
    assert run["compliance_verdict"] == "PASS"
    assert run["kadi_bronze_id"]
    assert run["kadi_silver_id"]

    bundle_dir = tmp_path / "runs" / run["run_id"] / "bundle"
    assert (bundle_dir / "run_manifest.json").exists()
    assert (bundle_dir / "SHA256SUMS.txt").exists()
    assert (bundle_dir / "compliance_report.json").exists()
    assert (bundle_dir / "compliance_report.html").exists()


def test_compliance_evaluator_fails_on_rtps_leak_and_qos_mismatch(tmp_path: Path) -> None:
    bdir = tmp_path / "bundle_fail"
    bdir.mkdir()
    (bdir / "run_manifest.json").write_text(
        json.dumps({"run_id": "run-fail-1", "qos_expected": {"reliability": "RELIABLE"}}),
        encoding="utf-8",
    )
    (bdir / "isolation_audit.json").write_text(
        json.dumps({"isolation_mode": "strict", "dds_external_rtps_observed_total": 3}),
        encoding="utf-8",
    )
    (bdir / "dds_qos_audit.jsonl").write_text(
        json.dumps(
            {
                "event_type": "PUBLICATION_DISCOVERED",
                "topic_name": "robot/telemetry",
                "qos": {"Reliability": {"kind": "BEST_EFFORT"}},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (bdir / "telemetry_raw.jsonl").write_text(
        json.dumps({"seq_num": 1, "latency_ms": 5.0}) + "\n",
        encoding="utf-8",
    )

    res = evaluate_compliance_bundle(bdir)
    assert res["report"]["verdict"] == "FAIL"
    checks = {c["check"]: c["status"] for c in res["report"]["checks"]}
    assert checks["dds_isolation_guard"] == "FAIL"
    assert checks["dds_qos_compliance"] == "FAIL"


def test_core_server_orchestrator_http_endpoints(tmp_path: Path) -> None:
    reg = ProjectRegistry(tmp_path / "reg.db")
    orch = TestRunOrchestrator(registry=reg, work_root=tmp_path / "runs", dry_run=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_core_handler(reg, orchestrator=orch))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        # 1. Registrace cíle přes API
        req = urllib.request.Request(
            f"{base}/api/v1/targets",
            data=json.dumps(
                {
                    "target_id": "pve-school-r430",
                    "mgmt_ip": "192.168.100.6",
                    "site_profile": "school",
                    "ram_total_mb": 65536,
                    "disk_free_gb": 500.0,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 201

        # 2. Preflight check přes API
        pf_req = urllib.request.Request(
            f"{base}/api/v1/preflight",
            data=json.dumps(
                {
                    "duration_planned_s": 120,
                    "pcap_mode": "headers_only",
                    "kadi_free_disk_gb": 100.0,
                    "role_assignments": [{"role": "dds_nodes", "target_id": "pve-school-r430"}],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(pf_req) as resp:
            pf_data = json.loads(resp.read().decode("utf-8"))
            assert pf_data["verdict"] == "OK"

        # 3. Konfigurace prostředí (/api/v1/environments a /config)
        env_req = urllib.request.Request(
            f"{base}/api/v1/environments",
            data=json.dumps(
                {
                    "env_id": "field-5g-van",
                    "name": "Mobilní polní 5G sestava",
                    "mgmt_cidr": "10.50.0.0/24",
                    "internal_dds_base_cidr": "192.168.20.0/24",
                    "connectivity_type": "5g_real",
                    "routing_mode": "router_l2",
                    "isolation_policy": "strict",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(env_req) as resp:
            assert resp.status == 201
            env_data = json.loads(resp.read().decode("utf-8"))
            assert env_data["connectivity_type"] == "5g_real"
            assert env_data["routing_mode"] == "router_l2"

        # 4. HTML stránky /config, /targets a /runs
        with urllib.request.urlopen(f"{base}/config") as resp:
            assert resp.status == 200
            body = resp.read().decode("utf-8")
            assert "field-5g-van" in body
            assert "5G reálné" in body
        with urllib.request.urlopen(f"{base}/targets") as resp:
            assert resp.status == 200
            body = resp.read().decode("utf-8")
            assert "pve-school-r430" in body
            assert "field-5g-van" in body
        with urllib.request.urlopen(f"{base}/runs") as resp:
            assert resp.status == 200
            assert "Orchestrátor" in resp.read().decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()
