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
    assert "rpi5-cam-01 ansible_host=192.168.0.150 ansible_user=pi ansible_port=22 node_ip=192.168.20.51 dds_iface=end0 is_lxc=false target_arch=arm64" in inv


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
    assert (bundle_dir / "ro-crate-metadata.json").exists()
    assert (bundle_dir / "SHA256SUMS.txt").exists()
    assert (bundle_dir / "compliance_report.json").exists()
    assert (bundle_dir / "compliance_report.html").exists()

    manifest_data = json.loads((bundle_dir / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest_data["iso23247_role"] == "digital_shadow"
    assert manifest_data["data_quality"]["pcap_mode"] == "headers_only"
    assert manifest_data["data_quality"]["evaluator_version"] == "1.0.0"

    rocrate_data = json.loads((bundle_dir / "ro-crate-metadata.json").read_text(encoding="utf-8"))
    assert rocrate_data["@context"] == "https://w3id.org/ro/crate/1.1/context"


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
            body_runs = resp.read().decode("utf-8")
            assert "Spustit test" in body_runs
            assert "SCTEST217 · K217" in body_runs
        with urllib.request.urlopen(f"{base}/users") as resp:
            assert resp.status == 200
            assert "Operátoři" in resp.read().decode("utf-8")
        with urllib.request.urlopen(f"{base}/compare") as resp:
            assert resp.status == 200
            assert "Porovnání běhů" in resp.read().decode("utf-8")

        # 5. Spuštění a klonování (opakování) běhu s novým názvem
        run_req = urllib.request.Request(
            f"{base}/api/v1/runs",
            data=json.dumps(
                {
                    "project_id": "5gtestbed",
                    "title": "Run Alpha",
                    "operator_username": "mrichter",
                    "site_profile": "school",
                    "duration_planned_s": 60,
                    "teardown_policy": "destroy_nodes",
                    "kadi_free_disk_gb": 100.0,
                    "role_assignments": [{"role": "dds_nodes", "target_id": "pve-school-r430"}],
                    "async_exec": False,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(run_req) as resp:
            assert resp.status == 201
            r1 = json.loads(resp.read().decode("utf-8"))
            assert r1["teardown_policy"] == "destroy_nodes"
            assert r1["state"] == "COMPLETED"

        clone_req = urllib.request.Request(
            f"{base}/api/v1/runs/{r1['run_id']}/clone",
            data=json.dumps({"title": "Run Beta (clone)", "async_exec": False}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(clone_req) as resp:
            assert resp.status == 201
            r2 = json.loads(resp.read().decode("utf-8"))
            assert r2["title"] == "Run Beta (clone)"
            assert r2["parent_run_id"] == r1["run_id"]
            assert r2["site_profile"] == r1["site_profile"]
            assert r2["teardown_policy"] == r1["teardown_policy"]
    finally:
        server.shutdown()
        server.server_close()


def test_parse_testbed_manifest_and_proxyjump_inventory(tmp_path: Path) -> None:
    from sctest217.orchestrator.project_contract import parse_testbed_manifest

    manifest_file = tmp_path / "testbed.yml"
    manifest_file.write_text(
        """
project_id: "sample_tb"
title: "Sample Testbed"
entry_playbooks:
  provision: "ansible/provision.yml"
  deploy: "ansible/deploy.yml"
  run_test: "ansible/run_test.yml"
  collect: "ansible/collect.yml"
  teardown: "ansible/teardown.yml"
roles:
  - id: "dds_nodes"
    ram_mb: 512
""",
        encoding="utf-8",
    )
    contract = parse_testbed_manifest(manifest_file)
    assert contract["project_id"] == "sample_tb"
    assert contract["entry_playbooks"]["teardown"] == "ansible/teardown.yml"

    inv = render_dynamic_inventory(
        [
            {
                "role": "dds_nodes",
                "hostname": "dds-node",
                "target_id": "pve-1",
                "is_lxc": True,
                "mgmt_ip": "192.168.0.233",
                "ansible_host": "192.168.20.11",
                "node_ip": "192.168.20.11",
                "ct_id": 201,
                "dds_iface": "eth0",
                "ssh_user": "root",
                "ssh_port": 22,
                "arch": "amd64",
            }
        ],
        slot_id=0,
        ssh_private_key_path="/root/.ssh/id_ed25519",
        use_proxy_jump=True,
    )
    assert "[proxmox_hosts]" in inv
    assert "pve-1 ansible_host=192.168.0.233" in inv
    assert "ProxyCommand=" in inv


def test_submit_batch_repeat_and_schedule(tmp_path: Path) -> None:
    reg = ProjectRegistry(tmp_path / "reg.db")
    _seed_targets(reg)
    orch = TestRunOrchestrator(registry=reg, work_root=tmp_path / "runs", dry_run=True)

    runs = orch.submit_batch(
        repeat_count=3,
        scheduled_at="2099-01-01T00:00:00+00:00",
        project_id="5gtestbed",
        title="Batch Test",
        operator_username="mrichter",
        role_assignments=[{"role": "dds_nodes", "target_id": "pve-school-r430"}],
        site_profile="school",
        duration_planned_s=120,
        kadi_free_disk_gb=100.0,
    )
    assert len(runs) == 3
    assert [r["title"] for r in runs] == ["Batch Test #1/3", "Batch Test #2/3", "Batch Test #3/3"]
    assert all(r["state"] == "SCHEDULED" for r in runs)
    assert len(reg.list_scheduled_runs()) == 3


def test_fifo_queue_waits_when_target_is_busy(tmp_path: Path) -> None:
    reg = ProjectRegistry(tmp_path / "reg.db")
    _seed_targets(reg)
    orch = TestRunOrchestrator(registry=reg, work_root=tmp_path / "runs", dry_run=True)

    # Simulujeme již běžící test na pve-school-r430
    reg.create_test_run(
        run_id="run-busy-1",
        project_id="5gtestbed",
        title="Active Run",
        operator_username="mrichter",
        site_profile="school",
        slot_id=0,
        topology=[{"role": "dds_nodes", "target_id": "pve-school-r430"}],
        initial_state="RUNNING",
    )

    # Další test na stejném stroji bez allow_parallel musí jít do fronty SCHEDULED (FIFO)
    queued = orch.submit_batch(
        repeat_count=1,
        allow_parallel=False,
        project_id="5gtestbed",
        title="Second Run (FIFO)",
        operator_username="mrichter",
        role_assignments=[{"role": "dds_nodes", "target_id": "pve-school-r430"}],
        site_profile="school",
        duration_planned_s=60,
        kadi_free_disk_gb=100.0,
    )
    assert len(queued) == 1
    assert queued[0]["state"] == "SCHEDULED"
    assert "FIFO" in (queued[0].get("log_excerpt") or "")

    # Lze jej ve frontě i zrušit přes request_stop
    assert orch.request_stop(queued[0]["run_id"]) is True
    cancelled = reg.get_test_run(queued[0]["run_id"])
    assert cancelled is not None and cancelled["state"] == "FAILED"



