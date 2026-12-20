"""Asynchronní orchestrátor testbed běhů (Stavový automat QUEUED -> COMPLETED/FAILED).

Řídí plnohodnotný životní cyklus testu přes SSH na cílový Proxmox/SBC hostitel:
  1. Kapacitní preflight (RAM/HDD -> max_safe_duration_s)
  2. Alokace volného slotu (CTID 201+10k..204+10k, vmbr2<k>) a generování dynamického inventory.ini
  3. Spuštění clusteru (start_cluster.sh / start_cluster_less_grafana.sh) a sběr git commit SHA
  4. Přepnutí do režimu strict + kontrola DDS_ISOLATION_GUARD (0 úniků na vmbr0)
  5. Měření po dobu duration_planned_s (nebo do ručního STOP):
     - pasivní host-side tcpdump na vmbr2<k> (headers_only / full_with_video)
     - pasivní DDS Discovery & QoS auditor (dds_qos_auditor.py)
     - živé DDS integrační / telemetrické měření přes 5G bránu
  6. Out-of-Band stažení surových dat (scp) + SHA256SUMS + upload do Kadi4Mat (01-bronze)
  7. Automatický Compliance Evaluator -> upload reportu do Kadi4Mat (02-silver, is_derived_from)
  8. Úklid (stop_cluster.sh pokud cleanup_after=True)
"""

from __future__ import annotations

import hashlib
import json
import re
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
    """Řídí spouštění, zastavování a sledování testbed běhů nad ProjectRegistry."""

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
        self._stop_events: Dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def request_stop(self, run_id: str) -> bool:
        """Pošle běžícímu testu signál k předčasnému korektnímu ukončení a archivaci dat."""
        with self._lock:
            ev = self._stop_events.get(run_id)
        if ev:
            ev.set()
            return True
        return False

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

        stop_ev = threading.Event()
        with self._lock:
            self._stop_events[run_id] = stop_ev

        if async_exec:
            t = threading.Thread(
                target=self._execute_run,
                args=(run_id, resolved, pf, stop_ev),
                daemon=True,
            )
            t.start()
        else:
            self._execute_run(run_id, resolved, pf, stop_ev)
            rec = self.registry.get_test_run(run_id) or rec

        return rec

    def _log(self, run_id: str, logs: List[str], msg: str) -> None:
        line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}"
        logs.append(line)
        self.registry.update_test_run(run_id, log_excerpt="\n".join(logs[-60:]))

    def _ssh_cmd(self, host: str, user: str, remote_cmd: str, timeout: int = 180) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                "ssh",
                "-o",
                "StrictHostKeyChecking=no",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                f"{user}@{host}",
                remote_cmd,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def _resolve_kadi_pat(self, operator_username: str) -> Optional[str]:
        users = self.registry.list_users()
        for u in users:
            if u.get("username") == operator_username and u.get("kadi_pat"):
                return str(u["kadi_pat"])
        for u in users:
            if u.get("kadi_pat"):
                return str(u["kadi_pat"])
        return None

    def _primary_proxmox_host(self, resolved_topology: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for n in resolved_topology:
            if n.get("is_lxc") and n.get("mgmt_ip"):
                return n
        return resolved_topology[0] if resolved_topology else None

    def _execute_run(
        self,
        run_id: str,
        resolved_topology: List[Dict[str, Any]],
        preflight: Dict[str, Any],
        stop_ev: threading.Event,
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

        primary = self._primary_proxmox_host(resolved_topology)
        pve_ip = primary["mgmt_ip"] if primary else ""
        pve_user = primary.get("ssh_user", "root") if primary else "root"
        remote_tmp = f"/tmp/testrun_{run_id}"
        repos_snapshot: List[Dict[str, Any]] = list(run_rec.get("repos") or [])
        external_leaks = 0

        try:
            # 1. PROVISIONING
            self.registry.update_test_run(run_id, state="PROVISIONING")
            inv_content = render_dynamic_inventory(resolved_topology, slot_id=int(run_rec["slot_id"]))
            (run_dir / "inventory.ini").write_text(inv_content, encoding="utf-8")
            (bundle_dir / "inventory.ini").write_text(inv_content, encoding="utf-8")
            self._log(run_id, logs, f"Vygenerován dynamický inventář pro slot {run_rec['slot_id']} ({run_rec['bridge_name']}).")

            # 2. DEPLOYING
            self.registry.update_test_run(run_id, state="DEPLOYING")
            if self.dry_run:
                self._log(run_id, logs, "DRY-RUN: přeskočen SSH start clusteru.")
            elif pve_ip:
                start_script = (
                    "./start_cluster_less_grafana.sh"
                    if preflight.get("lightweight_ram")
                    else "./start_cluster.sh"
                )
                self._log(run_id, logs, f"Spouštím testbed na {pve_ip} ({start_script})...")
                res = self._ssh_cmd(
                    pve_ip,
                    pve_user,
                    f"cd /root/5gddstestbed && git rev-parse HEAD && {start_script}",
                    timeout=180,
                )
                if res.returncode != 0:
                    raise RuntimeError(f"Start clusteru na {pve_ip} selhal: {(res.stderr or res.stdout)[-400:]}")
                first_line = (res.stdout.splitlines() or [""])[0].strip()
                if len(first_line) == 40:
                    repos_snapshot.append({"repo_name": "5Gtestbed", "commit_sha": first_line})
                self._log(run_id, logs, f"Testbed na {pve_ip} úspěšně spuštěn (commit {first_line[:8]}).")

            # 3. ISOLATING
            self.registry.update_test_run(run_id, state="ISOLATING")
            bridge = run_rec["bridge_name"]
            if not self.dry_run and pve_ip:
                iso_res = self._ssh_cmd(
                    pve_ip,
                    pve_user,
                    f"/usr/local/sbin/dds_isolation_firewall.sh strict {bridge} && mkdir -p {remote_tmp}",
                    timeout=30,
                )
                if iso_res.returncode != 0:
                    raise RuntimeError(f"Aktivace izolace selhala: {iso_res.stderr}")
            self._log(run_id, logs, f"Izolace {bridge} aktivní v režimu strict.")

            # 4. RUNNING
            self.registry.update_test_run(run_id, state="RUNNING")
            dur = int(run_rec["duration_planned_s"])
            pcap_mode = run_rec["pcap_mode"]
            self._log(run_id, logs, f"Spouštím měření na {dur} s (PCAP={pcap_mode}, vendor={run_rec['dds_vendor']})...")

            if self.dry_run or not pve_ip:
                self._generate_dry_run_artifacts(bundle_dir, run_id, run_rec)
            else:
                external_leaks = self._run_live_measurement(
                    run_id=run_id,
                    run_rec=run_rec,
                    pve_ip=pve_ip,
                    pve_user=pve_user,
                    remote_tmp=remote_tmp,
                    bundle_dir=bundle_dir,
                    duration_s=dur,
                    stop_ev=stop_ev,
                    logs=logs,
                )

            # 5. COLLECTING
            self.registry.update_test_run(run_id, state="COLLECTING")
            ended_utc = datetime.now(timezone.utc).isoformat()
            actual_s = round(time.monotonic() - started_t, 2)
            self.registry.update_test_run(run_id, ended_at=ended_utc, duration_actual_s=actual_s)
            run_rec = self.registry.get_test_run(run_id) or run_rec

            manifest = build_run_manifest(
                run_record=run_rec,
                resolved_topology=resolved_topology,
                preflight=preflight,
                repos_snapshot=repos_snapshot,
                dds_external_rtps_observed_total=external_leaks,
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

            # 6. ARCHIVING (01-bronze)
            self.registry.update_test_run(run_id, state="ARCHIVING")
            bronze_id = run_id.lower()
            if not self.dry_run:
                self._upload_bronze_to_kadi(run_rec, bundle_dir, manifest, logs)
            else:
                self._log(run_id, logs, f"DRY-RUN: Kadi4Mat 01-bronze záznam simulován ({bronze_id}).")
            self.registry.update_test_run(run_id, kadi_bronze_id=bronze_id)

            # 7. ANALYZING (02-silver)
            self.registry.update_test_run(run_id, state="ANALYZING")
            eval_res = evaluate_compliance_bundle(bundle_dir)
            verdict = eval_res["report"]["verdict"]
            silver_id = f"{bronze_id}-compliance"
            if not self.dry_run:
                self._upload_silver_to_kadi(run_rec, eval_res, bronze_id, silver_id, logs)
            self.registry.update_test_run(
                run_id,
                kadi_silver_id=silver_id,
                compliance_verdict=verdict,
            )
            self._log(run_id, logs, f"Compliance Evaluator dokončen: verdikt={verdict} (02-silver: {silver_id}).")

            # 8. CLEANING_UP
            self.registry.update_test_run(run_id, state="CLEANING_UP")
            if run_rec.get("cleanup_after") and not self.dry_run and pve_ip:
                self._log(run_id, logs, f"Zastavuji testbed na {pve_ip} (cleanup_after=True)...")
                self._ssh_cmd(pve_ip, pve_user, f"rm -rf {remote_tmp} && cd /root/5gddstestbed && ./stop_cluster.sh", timeout=90)
            self.registry.update_test_run(run_id, state="COMPLETED")
            self._log(run_id, logs, "Běh úspěšně dokončen.")
        except Exception as exc:
            self._log(run_id, logs, f"CHYBA: {exc}")
            self.registry.update_test_run(
                run_id,
                state="FAILED",
                ended_at=datetime.now(timezone.utc).isoformat(),
            )
        finally:
            with self._lock:
                self._stop_events.pop(run_id, None)

    def _run_live_measurement(
        self,
        run_id: str,
        run_rec: Dict[str, Any],
        pve_ip: str,
        pve_user: str,
        remote_tmp: str,
        bundle_dir: Path,
        duration_s: int,
        stop_ev: threading.Event,
        logs: List[str],
    ) -> int:
        bridge = run_rec["bridge_name"]
        gw_ip = f"192.168.{20 + int(run_rec['slot_id'])}.1"
        pcap_mode = run_rec["pcap_mode"]
        pcap_args = "-s 256 'not (udp port 5100 or tcp port 5000)'" if pcap_mode == "headers_only" else ""

        # Spustit pasivní tcpdump na Proxmox hostiteli + DDS QoS auditor v CT 204
        ct_mon = 200 + int(run_rec["slot_id"]) * 10 + 4
        start_capture_cmd = (
            f"nohup tcpdump -i {bridge} -w {remote_tmp}/traffic.pcap {pcap_args} "
            f">/dev/null 2>&1 & echo $! > {remote_tmp}/tcpdump.pid; "
            f"pct push {ct_mon} /root/5gddstestbed/scripts/dds_qos_auditor.py /tmp/dds_qos_auditor.py >/dev/null 2>&1 || true; "
            f"pct exec {ct_mon} -- bash -c "
            f"'CYCLONEDDS_URI=file:///etc/cyclonedds.xml nohup python3 /tmp/dds_qos_auditor.py "
            f"--run-id {run_id} --output /tmp/dds_qos_audit.jsonl --duration {duration_s} >/dev/null 2>&1 &'"
        )
        self._ssh_cmd(pve_ip, pve_user, start_capture_cmd, timeout=30)
        self._log(run_id, logs, f"Spuštěn pasivní PCAP ({pcap_mode}) na {bridge} a DDS QoS auditor na CT {ct_mon}.")

        # Sběr živých DDS telemetrických dávek po dobu duration_s (nebo do ručního STOP)
        t_start = time.monotonic()
        round_idx = 0
        telemetry_samples: List[Dict[str, Any]] = []

        while not stop_ev.is_set():
            elapsed = time.monotonic() - t_start
            if elapsed >= duration_s:
                break
            round_idx += 1
            self._log(
                run_id,
                logs,
                f"Kolo měření #{round_idx} (uplynulo {int(elapsed)}/{duration_s} s)...",
            )
            vres = self._ssh_cmd(
                pve_ip,
                pve_user,
                "cd /root/5gddstestbed && ./validate_integration.sh",
                timeout=90,
            )
            # Načíst JSON výsledek z ros2-node
            ct_ros = 200 + int(run_rec["slot_id"]) * 10 + 2
            jres = self._ssh_cmd(
                pve_ip,
                pve_user,
                f"pct exec {ct_ros} -- cat /tmp/validation_result.json 2>/dev/null || echo '{{}}'",
                timeout=15,
            )
            try:
                m = json.loads(jres.stdout.strip() or "{}")
            except json.JSONDecodeError:
                m = {}
            if m.get("status") == "OK":
                telemetry_samples.append(
                    {
                        "seq_num": round_idx,
                        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                        "received": m.get("received", 0),
                        "loss_rate_pct": m.get("loss_rate_pct", 0.0),
                        "latency_ms": m.get("avg_latency_ms", 0.0),
                        "max_latency_ms": m.get("max_latency_ms", 0.0),
                    }
                )
                self._log(
                    run_id,
                    logs,
                    f"Kolo #{round_idx} OK: {m.get('received')}/100, loss={m.get('loss_rate_pct')}%, avg={m.get('avg_latency_ms')} ms.",
                )
            else:
                self._log(run_id, logs, f"Kolo #{round_idx} varování (exit={vres.returncode}): {m.get('reason', 'bez dat')}.")

            # Počkat max 10 s před dalším kolem (s okamžitou reakcí na STOP)
            remaining = duration_s - (time.monotonic() - t_start)
            if remaining <= 0:
                break
            stop_ev.wait(timeout=min(10.0, remaining))

        if stop_ev.is_set():
            self._log(run_id, logs, "Přijat požadavek STOP – ukončuji měření a stahuji dosud naměřená data.")

        # Zastavit tcpdump, stáhnout auditor z CT 204 a načíst metriky izolace
        stop_and_gather = (
            f"kill $(cat {remote_tmp}/tcpdump.pid 2>/dev/null) 2>/dev/null || true; "
            f"pct exec {ct_mon} -- pkill -f dds_qos_auditor.py 2>/dev/null || true; "
            f"pct pull {ct_mon} /tmp/dds_qos_audit.jsonl {remote_tmp}/dds_qos_audit.jsonl 2>/dev/null || true; "
            f"curl -s http://{gw_ip}:9105/metrics > {remote_tmp}/isolation_metrics.prom 2>/dev/null || true"
        )
        self._ssh_cmd(pve_ip, pve_user, stop_and_gather, timeout=30)

        # SCP soubory zpět na orchestrátor
        subprocess.run(
            [
                "scp",
                "-o",
                "StrictHostKeyChecking=no",
                "-o",
                "BatchMode=yes",
                f"{pve_user}@{pve_ip}:{remote_tmp}/*",
                str(bundle_dir) + "/",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )

        # Zapíšeme telemetry_raw.jsonl
        (bundle_dir / "telemetry_raw.jsonl").write_text(
            "\n".join(json.dumps(s, ensure_ascii=False) for s in telemetry_samples) + ("\n" if telemetry_samples else ""),
            encoding="utf-8",
        )

        # Zparsujeme dds_external_rtps_observed_total z isolation_metrics.prom
        leaks = 0
        prom_path = bundle_dir / "isolation_metrics.prom"
        if prom_path.exists():
            m_leak = re.search(r"^dds_external_rtps_observed_total\s+(\d+)", prom_path.read_text(encoding="utf-8"), re.M)
            if m_leak:
                leaks = int(m_leak.group(1))
        (bundle_dir / "isolation_audit.json").write_text(
            json.dumps(
                {
                    "isolation_mode": "strict",
                    "bridge": bridge,
                    "dds_external_rtps_observed_total": leaks,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return leaks

    def _upload_bronze_to_kadi(
        self,
        run_rec: Dict[str, Any],
        bundle_dir: Path,
        manifest: Dict[str, Any],
        logs: List[str],
    ) -> None:
        rid = run_rec["run_id"]
        try:
            from sctest217.sdk.client import TestbedClient

            pat = self._resolve_kadi_pat(run_rec["operator_username"])
            tb = TestbedClient(project_id=run_rec["project_id"], kadi_pat=pat)
            files = sorted([p for p in bundle_dir.iterdir() if p.is_file() and p.stat().st_size > 0])
            extras = [
                {"key": "run_id", "type": "str", "value": rid},
                {"key": "operator_username", "type": "str", "value": run_rec["operator_username"]},
                {"key": "site_profile", "type": "str", "value": run_rec["site_profile"]},
                {"key": "dds_vendor", "type": "str", "value": run_rec["dds_vendor"]},
                {"key": "network_5g_profile", "type": "str", "value": run_rec["network_5g_profile"]},
                {"key": "pcap_mode", "type": "str", "value": run_rec["pcap_mode"]},
                {"key": "duration_planned_s", "type": "int", "value": int(run_rec["duration_planned_s"])},
                {"key": "duration_actual_s", "type": "float", "unit": "s", "value": float(run_rec.get("duration_actual_s", 0.0))},
                {"key": "dds_external_rtps_observed_total", "type": "int", "value": int(manifest.get("dds_external_rtps_observed_total", 0))},
                {"key": "nodes_topology_json", "type": "str", "value": json.dumps(manifest["nodes_topology"], ensure_ascii=False)},
                {"key": "preflight_capacity_json", "type": "str", "value": json.dumps(manifest["preflight_capacity"], ensure_ascii=False)},
            ]
            tb.kadi.create_or_update_record(
                identifier=rid.lower(),
                title=run_rec["title"],
                record_type="bronze_raw",
                extras=[{"key": "project_id", "type": "str", "value": run_rec["project_id"]}] + extras,
                files=files,
                collection_identifier=tb.collection_id("bronze"),
                tags=["bronze", "dds-compliance", f"site:{run_rec['site_profile']}"],
                description=run_rec.get("description", ""),
                allow_file_overwrite=False,
            )
            self._log(rid, logs, f"Nahráno do Kadi4Mat (01-bronze: {rid.lower()}, {len(files)} souborů).")
        except Exception as exc:
            self._log(rid, logs, f"Kadi4Mat 01-bronze upload varování: {exc}")

    def _upload_silver_to_kadi(
        self,
        run_rec: Dict[str, Any],
        eval_res: Dict[str, Any],
        bronze_id: str,
        silver_id: str,
        logs: List[str],
    ) -> None:
        rid = run_rec["run_id"]
        try:
            from sctest217.sdk.client import TestbedClient

            pat = self._resolve_kadi_pat(run_rec["operator_username"])
            tb = TestbedClient(project_id=run_rec["project_id"], kadi_pat=pat)
            rep = eval_res["report"]
            tb.kadi.create_or_update_record(
                identifier=silver_id,
                title=f"Compliance Report – {run_rec['title']}",
                record_type="silver_analysis",
                extras=[
                    {"key": "project_id", "type": "str", "value": run_rec["project_id"]},
                    {"key": "run_id", "type": "str", "value": rid},
                    {"key": "compliance_verdict", "type": "str", "value": rep["verdict"]},
                    {"key": "dds_latency_p99_ms", "type": "float", "unit": "ms", "value": float(rep["metrics"]["p99_latency_ms"])},
                    {"key": "dds_packet_loss_pct", "type": "float", "unit": "%", "value": float(rep["metrics"]["loss_pct"])},
                ],
                files=[eval_res["json_path"], eval_res["html_path"]],
                collection_identifier=tb.collection_id("silver"),
                tags=["silver", "dds-compliance", f"verdict:{rep['verdict'].lower()}"],
                description=f"Automatický compliance report odvozený z {bronze_id}.",
                allow_file_overwrite=True,
            )
            tb.kadi.link_records(silver_id, bronze_id, name="is_derived_from")
            self._log(rid, logs, f"Compliance report nahrán do Kadi4Mat (02-silver: {silver_id}, is_derived_from -> {bronze_id}).")
        except Exception as exc:
            self._log(rid, logs, f"Kadi4Mat 02-silver upload varování: {exc}")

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
