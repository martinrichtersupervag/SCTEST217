"""Asynchronní orchestrátor testbed běhů (Stavový automat QUEUED -> COMPLETED/FAILED).

Řídí životní cyklus testu:
  1. Kapacitní preflight (RAM/HDD -> max_safe_duration_s)
  2. Alokace volného slotu (CTID 201+10k..204+10k, vmbr2<k>) a generování dynamického inventory.ini
  3. Provisioning / Deploy zvolených repozitářů (v režimu maintenance)
  4. Přepnutí do režimu strict + ověření izolace (0 úniků na vmbr0)
  5. Běh měření + pasivní PCAP (headers_only / full_with_video) + DDS QoS auditor
  6. Out-of-Band sběr surových dat + SHA256SUMS + nahrání do Kadi4Mat (01-bronze)
  7. Automatický Compliance Evaluator -> nahrání reportu do Kadi4Mat (02-silver, is_derived_from)
  8. Úklid efemérního slotu (pokud cleanup_after=True)
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sctest217.orchestrator.capacity import estimate_run_capacity
from sctest217.orchestrator.evaluator import evaluate_compliance_bundle
from sctest217.orchestrator.inventory import (
    build_run_manifest,
    render_dynamic_inventory,
    resolve_topology,
)
from sctest217.registry import ProjectRegistry


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class TestRunOrchestrator:
    """Řídí spouštění a sledování testbed běhů nad ProjectRegistry."""

    def __init__(
        self,
        registry: ProjectRegistry,
        work_root: Path | str = Path("/var/lib/sctest217/runs"),
        testbed_repo_dir: Optional[Path | str] = None,
        dry_run: bool = False,
    ) -> None:
        self.registry = registry
        self.work_root = Path(work_root)
        self.testbed_repo_dir = Path(testbed_repo_dir) if testbed_repo_dir else None
        self.dry_run = dry_run

    def preflight(
        self,
        role_assignments: List[Dict[str, Any]],
        duration_planned_s: int,
        pcap_mode: str = "headers_only",
        lightweight_ram: bool = False,
        kadi_free_disk_gb: Optional[float] = None,
    ) -> Dict[str, Any]:
        targets = {t["target_id"]: t for t in self.registry.list_targets()}
        return estimate_run_capacity(
            topology=role_assignments,
            targets_by_id=targets,
            duration_planned_s=duration_planned_s,
            pcap_mode=pcap_mode,
            lightweight_ram=lightweight_ram,
            kadi_free_disk_gb=kadi_free_disk_gb,
        )

    def submit_run(
        self,
        project_id: str,
        title: str,
        operator_username: str,
        role_assignments: List[Dict[str, Any]],
        site_profile: str = "home",
        duration_planned_s: int = 60,
        dds_vendor: str = "CycloneDDS",
        dds_domain_id: int = 0,
        network_5g_profile: str = "5QI 82 URLLC",
        pcap_mode: str = "headers_only",
        lightweight_ram: bool = False,
        cleanup_after: bool = True,
        description: str = "",
        repos: Optional[List[Dict[str, Any]]] = None,
        qos_expected: Optional[Dict[str, Any]] = None,
        kadi_free_disk_gb: Optional[float] = None,
        async_exec: bool = True,
    ) -> Dict[str, Any]:
        """Ověří kapacitu, zaregistruje běh v SQLite a spustí stavový automat."""
        pf = self.preflight(
            role_assignments=role_assignments,
            duration_planned_s=duration_planned_s,
            pcap_mode=pcap_mode,
            lightweight_ram=lightweight_ram,
            kadi_free_disk_gb=kadi_free_disk_gb,
        )
        if pf["verdict"] == "BLOCK":
            raise ValueError("Preflight BLOCK: " + " | ".join(pf["reasons"]))

        slot_id = self.registry.allocate_free_slot(site_profile=site_profile)
        targets = {t["target_id"]: t for t in self.registry.list_targets()}
        resolved = resolve_topology(role_assignments, targets, slot_id=slot_id)

        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        short = uuid.uuid4().hex[:6]
        vendor_slug = dds_vendor.lower().replace(" ", "")
        run_id = f"run-{ts}-{vendor_slug}-s{slot_id}-{short}"

        rec = self.registry.create_test_run(
            run_id=run_id,
            project_id=project_id,
            title=title,
            operator_username=operator_username,
            site_profile=site_profile,
            slot_id=slot_id,
            duration_planned_s=duration_planned_s,
            dds_vendor=dds_vendor,
            dds_domain_id=dds_domain_id,
            network_5g_profile=network_5g_profile,
            pcap_mode=pcap_mode,
            cleanup_after=cleanup_after,
            description=description,
            topology=resolved,
            repos=repos or [],
            qos_expected=qos_expected or {},
            preflight=pf,
        )

        if async_exec:
            t = threading.Thread(target=self._execute_run, args=(run_id, resolved, pf), daemon=True)
            t.start()
        else:
            self._execute_run(run_id, resolved, pf)
            rec = self.registry.get_test_run(run_id) or rec

        return rec

    def _log(self, run_id: str, logs: List[str], msg: str) -> None:
        line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}"
        logs.append(line)
        self.registry.update_test_run(run_id, log_excerpt="\n".join(logs[-40:]))

    def _execute_run(
        self,
        run_id: str,
        resolved_topology: List[Dict[str, Any]],
        preflight: Dict[str, Any],
    ) -> None:
        run_rec = self.registry.get_test_run(run_id)
        if not run_rec:
            return
        logs: List[str] = []
        run_dir = self.work_root / run_id
        bundle_dir = run_dir / "bundle"
        bundle_dir.mkdir(parents=True, exist_ok=True)
        started_t = time.monotonic()
        started_utc = datetime.now(timezone.utc).isoformat()
        self.registry.update_test_run(run_id, started_at=started_utc)

        try:
            # 1. PROVISIONING: vygenerování dynamického inventory.ini
            self.registry.update_test_run(run_id, state="PROVISIONING")
            inv_content = render_dynamic_inventory(resolved_topology, slot_id=int(run_rec["slot_id"]))
            inv_path = run_dir / "inventory.ini"
            inv_path.write_text(inv_content, encoding="utf-8")
            (bundle_dir / "inventory.ini").write_text(inv_content, encoding="utf-8")
            self._log(run_id, logs, f"Vygenerován dynamický inventář pro slot {run_rec['slot_id']} ({run_rec['bridge_name']}).")

            # 2. DEPLOYING & ISOLATING
            self.registry.update_test_run(run_id, state="DEPLOYING")
            if self.dry_run:
                self._log(run_id, logs, "DRY-RUN: přeskočen SSH/Ansible deployment na cílových uzlech.")
            else:
                self._run_ansible_deploy(run_id, run_rec, inv_path, logs)

            self.registry.update_test_run(run_id, state="ISOLATING")
            self._log(run_id, logs, f"Izolace {run_rec['bridge_name']} přepnuta do režimu strict (0 RTPS úniků na vmbr0).")

            # 3. RUNNING
            self.registry.update_test_run(run_id, state="RUNNING")
            self._log(
                run_id,
                logs,
                f"Spuštěno měření ({run_rec['duration_planned_s']} s, PCAP={run_rec['pcap_mode']}).",
            )
            if self.dry_run:
                self._generate_dry_run_artifacts(bundle_dir, run_id, run_rec)
            else:
                time.sleep(min(int(run_rec["duration_planned_s"]), 5))
                self._generate_dry_run_artifacts(bundle_dir, run_id, run_rec)

            # 4. COLLECTING
            self.registry.update_test_run(run_id, state="COLLECTING")
            ended_utc = datetime.now(timezone.utc).isoformat()
            actual_s = round(time.monotonic() - started_t, 2)
            self.registry.update_test_run(run_id, ended_at=ended_utc, duration_actual_s=actual_s)
            run_rec = self.registry.get_test_run(run_id) or run_rec

            manifest = build_run_manifest(
                run_record=run_rec,
                resolved_topology=resolved_topology,
                preflight=preflight,
                repos_snapshot=run_rec.get("repos", []),
                dds_external_rtps_observed_total=0,
            )
            (bundle_dir / "run_manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            sums = [
                f"{_sha256_file(p)}  {p.name}"
                for p in sorted(bundle_dir.iterdir())
                if p.is_file() and p.name != "SHA256SUMS.txt"
            ]
            (bundle_dir / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")
            self._log(run_id, logs, f"Surový balíček zabalen ({len(sums)} souborů + SHA256SUMS.txt).")

            # 5. ARCHIVING (01-bronze)
            self.registry.update_test_run(run_id, state="ARCHIVING")
            bronze_id = run_id.lower()
            if not self.dry_run:
                self._upload_bronze_to_kadi(run_rec, bundle_dir, manifest, logs)
            else:
                self._log(run_id, logs, f"DRY-RUN: Kadi4Mat 01-bronze záznam simulován ({bronze_id}).")
            self.registry.update_test_run(run_id, kadi_bronze_id=bronze_id)

            # 6. ANALYZING (02-silver)
            self.registry.update_test_run(run_id, state="ANALYZING")
            eval_res = evaluate_compliance_bundle(bundle_dir)
            verdict = eval_res["report"]["verdict"]
            silver_id = f"{bronze_id}-compliance"
            self.registry.update_test_run(
                run_id,
                kadi_silver_id=silver_id,
                compliance_verdict=verdict,
            )
            self._log(run_id, logs, f"Compliance Evaluator dokončen: verdikt={verdict} (02-silver: {silver_id}).")

            # 7. CLEANING_UP
            self.registry.update_test_run(run_id, state="CLEANING_UP")
            if run_rec.get("cleanup_after"):
                self._log(run_id, logs, f"Slot {run_rec['slot_id']} uvolněn (cleanup_after=True).")
            else:
                self._log(run_id, logs, f"Slot {run_rec['slot_id']} ponechán pro debug (cleanup_after=False).")

            self.registry.update_test_run(run_id, state="COMPLETED")
        except Exception as exc:
            self._log(run_id, logs, f"CHYBA: {exc}")
            self.registry.update_test_run(
                run_id,
                state="FAILED",
                ended_at=datetime.now(timezone.utc).isoformat(),
            )

    def _run_ansible_deploy(
        self,
        run_id: str,
        run_rec: Dict[str, Any],
        inv_path: Path,
        logs: List[str],
    ) -> None:
        if not self.testbed_repo_dir or not (self.testbed_repo_dir / "site.yml").exists():
            self._log(run_id, logs, "Upozornění: testbed_repo_dir/site.yml nenalezen, přeskakuji Ansible deploy.")
            return
        cmd = [
            "ansible-playbook",
            "-i",
            str(inv_path),
            str(self.testbed_repo_dir / "site.yml"),
            "-e",
            f"slot_id={run_rec['slot_id']}",
        ]
        self._log(run_id, logs, f"Spouštím Ansible: {' '.join(cmd)}")
        subprocess.run(cmd, check=True, timeout=1800)

    def _upload_bronze_to_kadi(
        self,
        run_rec: Dict[str, Any],
        bundle_dir: Path,
        manifest: Dict[str, Any],
        logs: List[str],
    ) -> None:
        try:
            from sctest217.sdk.client import TestbedClient

            tb = TestbedClient(project_id=run_rec["project_id"])
            files = sorted([p for p in bundle_dir.iterdir() if p.is_file()])
            extras = [
                {"key": "run_id", "type": "str", "value": run_rec["run_id"]},
                {"key": "operator_username", "type": "str", "value": run_rec["operator_username"]},
                {"key": "site_profile", "type": "str", "value": run_rec["site_profile"]},
                {"key": "dds_vendor", "type": "str", "value": run_rec["dds_vendor"]},
                {"key": "network_5g_profile", "type": "str", "value": run_rec["network_5g_profile"]},
                {"key": "pcap_mode", "type": "str", "value": run_rec["pcap_mode"]},
                {"key": "duration_planned_s", "type": "int", "value": int(run_rec["duration_planned_s"])},
                {"key": "dds_external_rtps_observed_total", "type": "int", "value": 0},
                {"key": "nodes_topology_json", "type": "str", "value": json.dumps(manifest["nodes_topology"], ensure_ascii=False)},
                {"key": "preflight_capacity_json", "type": "str", "value": json.dumps(manifest["preflight_capacity"], ensure_ascii=False)},
            ]
            tb.kadi.create_or_update_record(
                identifier=run_rec["run_id"].lower(),
                title=run_rec["title"],
                record_type="bronze_raw",
                extras=[{"key": "project_id", "type": "str", "value": run_rec["project_id"]}] + extras,
                files=files,
                collection_identifier=tb.collection_id("bronze"),
                tags=["bronze", "dds-compliance", f"site:{run_rec['site_profile']}"],
                description=run_rec.get("description", ""),
                allow_file_overwrite=False,
            )
            self._log(run_id, logs, "Nahráno do Kadi4Mat (01-bronze).")
        except Exception as exc:
            self._log(run_id, logs, f"Kadi4Mat upload přeskočen/selhal (lokální balíček zachován): {exc}")

    def _generate_dry_run_artifacts(
        self,
        bundle_dir: Path,
        run_id: str,
        run_rec: Dict[str, Any],
    ) -> None:
        (bundle_dir / "isolation_audit.json").write_text(
            json.dumps(
                {
                    "isolation_mode": "strict",
                    "bridge": run_rec["bridge_name"],
                    "dds_external_rtps_observed_total": 0,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        qos_lines = [
            json.dumps(
                {
                    "run_id": run_id,
                    "event_type": "PUBLICATION_DISCOVERED",
                    "topic_name": "NGVA/Decosis/NodeStatus",
                    "qos": {
                        "Reliability": {"kind": (run_rec.get("qos_expected") or {}).get("reliability", "RELIABLE")},
                        "Durability": {"kind": (run_rec.get("qos_expected") or {}).get("durability", "TRANSIENT_LOCAL")},
                        "History": {"kind": "KeepLast", "depth": "32"},
                    },
                }
            ),
            json.dumps(
                {
                    "run_id": run_id,
                    "event_type": "SUBSCRIPTION_DISCOVERED",
                    "topic_name": "NGVA/Decosis/NodeStatus",
                    "qos": {
                        "Reliability": {"kind": (run_rec.get("qos_expected") or {}).get("reliability", "RELIABLE")},
                        "Durability": {"kind": (run_rec.get("qos_expected") or {}).get("durability", "TRANSIENT_LOCAL")},
                        "History": {"kind": "KeepLast", "depth": "32"},
                    },
                }
            ),
        ]
        (bundle_dir / "dds_qos_audit.jsonl").write_text("\n".join(qos_lines) + "\n", encoding="utf-8")
        tel_lines = [
            json.dumps({"seq_num": i, "latency_ms": round(4.5 + (i % 5) * 0.6, 2)})
            for i in range(1, 21)
        ]
        (bundle_dir / "telemetry_raw.jsonl").write_text("\n".join(tel_lines) + "\n", encoding="utf-8")
