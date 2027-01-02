"""Univerzální multi-projektový Ansible orchestrátor testbed běhů.

Podporuje libovolný testbed projekt implementující standardní kontrakt:
  - `testbed.yml` (manifest rolí a parametrů projektu)
  - `ansible/{provision,deploy,run_test,collect,teardown}.yml`

Stavový automat běhu:
  QUEUED -> PROVISIONING -> DEPLOYING -> ISOLATING -> RUNNING
         -> COLLECTING -> ARCHIVING (01-bronze) -> ANALYZING (02-silver)
         -> CLEANING_UP (destroy_nodes | stop_services | keep_running) -> COMPLETED/FAILED
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from urllib.parse import urlparse

from sctest217.config import settings
from sctest217.orchestrator.capacity import estimate_run_capacity
from sctest217.orchestrator.evaluator import evaluate_compliance_bundle
from sctest217.orchestrator.inventory import (
    build_run_manifest,
    render_dynamic_inventory,
    resolve_topology,
)
from sctest217.orchestrator.project_contract import (
    clone_or_update_repo,
    parse_testbed_manifest,
    resolve_run_web_endpoints,
)
from sctest217.orchestrator.ssh_bootstrap import ensure_orchestrator_keypair
from sctest217.registry import ProjectRegistry
from sctest217.rocrate.manager import write_rocrate_metadata_json


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _derive_repo_name(upstream_url: str) -> str:
    path = urlparse(upstream_url).path if "://" in upstream_url else upstream_url.split(":", 1)[-1]
    name = path.rstrip("/").rsplit("/", 1)[-1]
    return name[:-4] if name.endswith(".git") else name


class TestRunOrchestrator:
    """Řídí spouštění, klonování, zastavování a sledování běhů nad ProjectRegistry."""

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
        self._prom_tunnels: Dict[str, List[subprocess.Popen]] = {}
        self._prom_watchdog_stops: Dict[str, threading.Event] = {}
        self._active_web_endpoints: Dict[str, List[Dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._sched_started = False

    def has_open_tunnel(self, run_id: str) -> bool:
        """Zjistí, zda pro daný běh právě běží aktivní SSH tunel (nebo jde o dry-run)."""
        if self.dry_run:
            return True
        with self._lock:
            procs = list(self._prom_tunnels.get(run_id, []))
        return bool(procs) and all(p.poll() is None for p in procs)

    def _find_contract_for_run(self, run_rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        rid = str(run_rec.get("run_id") or "")
        run_dir = self.work_root / rid
        contract_snap = run_dir / "bundle" / "web_endpoints_contract.json"
        if contract_snap.is_file():
            try:
                return json.loads(contract_snap.read_text(encoding="utf-8"))
            except Exception:
                pass
        repo_manifest = run_dir / "repo" / "testbed.yml"
        if repo_manifest.is_file():
            try:
                return parse_testbed_manifest(repo_manifest)
            except Exception:
                pass
        proj = self.registry.get_project(str(run_rec.get("project_id") or ""))
        if proj and isinstance(proj.get("contract"), dict) and proj["contract"].get("web_endpoints"):
            return proj["contract"]
        if self.testbed_repo_dir and (self.testbed_repo_dir / "testbed.yml").is_file():
            try:
                c = parse_testbed_manifest(self.testbed_repo_dir / "testbed.yml")
                if not c.get("project_id") or c.get("project_id") == run_rec.get("project_id"):
                    return c
            except Exception:
                pass
        return proj.get("contract") if (proj and isinstance(proj.get("contract"), dict)) else None

    def get_run_web_endpoints(self, run_rec: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Vrátí dynamicky vyhodnocené `web_endpoints` pro daný běh (živé nebo z archivu testbed.yml)."""
        rid = str(run_rec.get("run_id") or "")
        contract = self._find_contract_for_run(run_rec)
        fresh = resolve_run_web_endpoints(contract, run_rec, run_rec.get("topology") or [])
        with self._lock:
            live_list = list(self._active_web_endpoints.get(rid, []))
        if not live_list:
            return fresh
        live_by_id = {str(e.get("id")): e for e in live_list}
        merged: List[Dict[str, Any]] = []
        for item in fresh:
            live = live_by_id.get(str(item.get("id")))
            if live and item.get("kind") in ("tunnel", "direct_internal"):
                item = {
                    **item,
                    "kind": live.get("kind", item["kind"]),
                    "local_proxy_port": live.get("local_proxy_port"),
                    "remote_ip": live.get("remote_ip", item.get("remote_ip")),
                    "remote_port": live.get("remote_port", item.get("remote_port")),
                    "target_display": live.get("target_display", item.get("target_display")),
                }
            merged.append(item)
        return merged

    def reconcile_orphaned_runs(self) -> int:
        """Označit osiřelé aktivní běhy (po restartu služby bez živého vlákna) jako FAILED a uvolnit sloty."""
        reconciled = 0
        try:
            active_runs = self.registry.list_active_runs()
        except Exception:
            return 0
        for rec in active_runs:
            rid = str(rec.get("run_id") or "").strip()
            if not rid:
                continue
            with self._lock:
                has_live_thread = rid in self._stop_events
            if has_live_thread:
                continue
            ts_now = datetime.now(timezone.utc).strftime("%H:%M:%S")
            prev_state = str(rec.get("state") or "RUNNING")
            prev_log = str(rec.get("log_excerpt") or "").strip()
            note = (
                f"[{ts_now}] Osiřelý běh po restartu služby sctest217-core "
                f"(předchozí stav: {prev_state}) – automaticky ukončen jako FAILED a slot uvolněn."
            )
            new_log = (prev_log + "\n" if prev_log else "") + note
            self.registry.update_test_run(
                rid,
                state="FAILED",
                ended_at=datetime.now(timezone.utc).isoformat(),
                log_excerpt=new_log,
            )
            if not self.dry_run:
                try:
                    self._sync_prometheus_target(rec, rec.get("topology", []), active=False, logs=[])
                except Exception:
                    pass
            reconciled += 1
        return reconciled

    def start_scheduler(self) -> None:
        """Spustí jednoduchou na pozadí běžící FIFO frontu pro plánované a opakované běhy."""
        with self._lock:
            if self._sched_started:
                return
            self._sched_started = True
        recovered = self.reconcile_orphaned_runs()
        if recovered:
            print(f"[SCTEST217] Reconciled {recovered} orphaned active run(s) -> FAILED.", flush=True)
        t = threading.Thread(target=self._scheduler_loop, daemon=True)
        t.start()

    def _scheduler_loop(self) -> None:
        while True:
            try:
                now_utc = datetime.now(timezone.utc)
                active_runs = self.registry.list_active_runs()
                busy_targets = {
                    str(n.get("target_id", ""))
                    for r in active_runs
                    for n in r.get("topology", [])
                }
                targets_map = {t["target_id"]: t for t in self.registry.list_targets()}
                for cand in self.registry.list_scheduled_runs():
                    sched_str = str(cand.get("scheduled_at") or "").strip()
                    if sched_str:
                        try:
                            sched_dt = datetime.fromisoformat(sched_str.replace("Z", "+00:00"))
                            if sched_dt.tzinfo is None:
                                sched_dt = sched_dt.replace(tzinfo=timezone.utc)
                            if sched_dt > now_utc:
                                continue
                        except ValueError:
                            pass
                    cand_targets = {str(n.get("target_id", "")) for n in cand.get("topology", []) if n.get("target_id")}
                    # Spustit sekvenčně (FIFO), jakmile jsou cílové stroje volné
                    if cand_targets & busy_targets:
                        continue
                    rid = cand["run_id"]
                    role_assignments = [
                        {"role": n["role"], "target_id": n["target_id"]}
                        for n in cand.get("topology", [])
                        if n.get("role") and n.get("target_id")
                    ]
                    slot_id = self.registry.allocate_free_slot(
                        site_profile=cand.get("site_profile", "home"),
                        target_ids=list(cand_targets),
                    )
                    resolved = (
                        resolve_topology(role_assignments, targets_map, slot_id=slot_id)
                        if role_assignments
                        else cand.get("topology", [])
                    )
                    stop_ev = threading.Event()
                    with self._lock:
                        self._stop_events[rid] = stop_ev
                    self.registry.update_test_run(
                        rid,
                        state="QUEUED",
                        slot_id=slot_id,
                        bridge_name=f"vmbr{20 + int(slot_id)}",
                        topology_json=json.dumps(resolved, ensure_ascii=False),
                    )
                    busy_targets |= cand_targets
                    t = threading.Thread(
                        target=self._execute_run,
                        args=(rid, resolved, cand.get("preflight", {}), stop_ev),
                        daemon=True,
                    )
                    t.start()
            except Exception:
                pass
            time.sleep(2.0)

    def _are_targets_busy(self, target_ids: List[str]) -> bool:
        """Zjistí, zda na některém z cílových strojů právě běží aktivní test."""
        wanted = {str(t) for t in target_ids if t}
        if not wanted:
            return False
        for r in self.registry.list_active_runs():
            used = {str(n.get("target_id", "")) for n in r.get("topology", []) if n.get("target_id")}
            if wanted & used:
                return True
        return False

    def _warm_state_path(self, slot_id: int) -> Path:
        return self.work_root / f".warm_slot_{int(slot_id)}.json"

    def _read_warm_state(self, slot_id: int) -> Optional[Dict[str, Any]]:
        p = self._warm_state_path(slot_id)
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _write_warm_state(self, slot_id: int, project_id: str, commit_sha: str, repo_url: str) -> None:
        p = self._warm_state_path(slot_id)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                json.dumps(
                    {
                        "slot_id": int(slot_id),
                        "project_id": project_id,
                        "commit_sha": commit_sha,
                        "repo_url": repo_url,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _clear_warm_state(self, slot_id: int) -> None:
        try:
            self._warm_state_path(slot_id).unlink(missing_ok=True)
        except Exception:
            pass

    def _effective_repo_url(self, primary_url: str) -> str:
        """If local Forgejo mirror is enabled, clone from LAN mirror while preserving user's primary URL."""
        if not primary_url or not getattr(settings, "forgejo_mirror_enabled", False):
            return primary_url
        fj_base = str(getattr(settings, "forgejo_url", "") or "").rstrip("/")
        fj_owner = str(getattr(settings, "forgejo_owner", "mrichter") or "mrichter")
        if not fj_base or primary_url.startswith(fj_base):
            return primary_url
        name = _derive_repo_name(primary_url)
        return f"{fj_base}/{fj_owner}/{name}.git" if name else primary_url

    def submit_batch(
        self,
        repeat_count: int = 1,
        scheduled_at: str = "",
        allow_parallel: bool = False,
        execution_mode: str = "auto",
        **kwargs: Any,
    ) -> List[Dict[str, Any]]:
        """Zařadí 1 až N běhů. Pokud cílový stroj již běží a není povolen paralelní slot, čeká ve frontě FIFO.

        Pro dávková opakování (repeat_count > 1) je při execution_mode='auto' (výchozí) nebo 'warm'
        automaticky aktivován warm režim:
          - 1. běh:   cold (provision + deploy) -> stop_services
          - 2..N-1:   warm (přeskočí provision + deploy) -> stop_services
          - N. běh:   warm (přeskočí provision + deploy) -> destroy_nodes (dle finální teardown_policy)
        """
        count = max(1, min(100, int(repeat_count or 1)))
        base_title = str(kwargs.pop("title", "Test"))
        target_ids = [str(r["target_id"]) for r in (kwargs.get("role_assignments") or []) if r.get("target_id")]
        targets_busy = self._are_targets_busy(target_ids)
        if count == 1 and not scheduled_at and (allow_parallel or not targets_busy):
            return [self.submit_run(title=base_title, **kwargs)]

        self.start_scheduler()
        pf = self.preflight(
            role_assignments=kwargs.get("role_assignments", []),
            duration_planned_s=int(kwargs.get("duration_planned_s", 60)),
            pcap_mode=str(kwargs.get("pcap_mode", "headers_only")),
            lightweight_ram=bool(kwargs.get("lightweight_ram", False)),
            kadi_free_disk_gb=kwargs.get("kadi_free_disk_gb"),
        )
        if pf["verdict"] == "BLOCK":
            raise ValueError("Preflight BLOCK: " + " | ".join(pf["reasons"]))

        final_policy = str(kwargs.get("teardown_policy") or ("destroy_nodes" if kwargs.get("cleanup_after", True) else "stop_services"))
        req_mode = (execution_mode or "auto").strip().lower()
        use_warm_batch = count > 1 and req_mode in ("auto", "warm")
        base_params = dict(kwargs.get("project_params") or {})

        proj = self.registry.get_project(str(kwargs["project_id"]))
        eff_repo_url = str(kwargs.get("repo_url") or (proj.get("repo_url", "") if proj else ""))
        eff_repo_ref = str(kwargs.get("repo_ref") or (proj.get("repo_ref", "") if proj else ""))
        targets = {t["target_id"]: t for t in self.registry.list_targets()}
        resolved = resolve_topology(kwargs.get("role_assignments", []), targets, slot_id=0)
        vendor_slug = str(kwargs.get("dds_vendor", "CycloneDDS")).lower().replace(" ", "")

        created: List[Dict[str, Any]] = []
        for idx in range(1, count + 1):
            ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            short = uuid.uuid4().hex[:6]
            run_id = f"run-{ts}-{vendor_slug}-q{idx}-{short}"
            run_title = f"{base_title} #{idx}/{count}" if count > 1 else base_title
            run_params = dict(base_params)
            if use_warm_batch:
                run_mode = "cold" if idx == 1 else "warm"
                run_policy = final_policy if idx == count else ("keep_running" if final_policy == "keep_running" else "stop_services")
            else:
                run_mode = "warm" if req_mode == "warm" else "cold"
                run_policy = final_policy
            run_params["execution_mode"] = run_mode
            rec = self.registry.create_test_run(
                run_id=run_id,
                project_id=str(kwargs["project_id"]),
                title=run_title,
                operator_username=str(kwargs.get("operator_username", "mrichter")),
                site_profile=str(kwargs.get("site_profile", "home")),
                slot_id=0,
                duration_planned_s=int(kwargs.get("duration_planned_s", 60)),
                dds_vendor=str(kwargs.get("dds_vendor", "CycloneDDS")),
                dds_domain_id=int(kwargs.get("dds_domain_id", 0)),
                network_5g_profile=str(kwargs.get("network_5g_profile", "5QI 82 URLLC")),
                pcap_mode=str(kwargs.get("pcap_mode", "headers_only")),
                cleanup_after=(run_policy == "destroy_nodes"),
                teardown_policy=run_policy,
                repo_url=eff_repo_url,
                repo_ref=eff_repo_ref,
                parent_run_id=str(kwargs.get("parent_run_id", "")),
                project_params=run_params,
                description=str(kwargs.get("description", "")),
                topology=resolved,
                repos=kwargs.get("repos") or [],
                qos_expected=kwargs.get("qos_expected") or {},
                preflight=pf,
                scheduled_at=scheduled_at,
                initial_state="SCHEDULED",
            )
            if targets_busy and not scheduled_at:
                ts_now = datetime.now(timezone.utc).strftime("%H:%M:%S")
                self.registry.update_test_run(
                    run_id,
                    log_excerpt=f"[{ts_now}] Cílový stroj je vytížen běžícím testem – zařazeno do fronty FIFO (spustí se automaticky po dokončení předchozího běhu).",
                )
            created.append(self.registry.get_test_run(run_id) or rec)
        return created

    def request_stop(self, run_id: str) -> bool:
        with self._lock:
            ev = self._stop_events.get(run_id)
        if ev:
            ev.set()
            return True
        rec = self.registry.get_test_run(run_id)
        if not rec:
            return False
        state = str(rec.get("state") or "")
        if state == "SCHEDULED":
            ts_now = datetime.now(timezone.utc).strftime("%H:%M:%S")
            prev_log = (rec.get("log_excerpt") or "").strip()
            new_log = (prev_log + "\n" if prev_log else "") + f"[{ts_now}] Zrušeno operátorem ve frontě před spuštěním."
            self.registry.update_test_run(
                run_id,
                state="FAILED",
                ended_at=datetime.now(timezone.utc).isoformat(),
                log_excerpt=new_log,
            )
            return True
        if state not in ("COMPLETED", "FAILED"):
            ts_now = datetime.now(timezone.utc).strftime("%H:%M:%S")
            prev_log = (rec.get("log_excerpt") or "").strip()
            new_log = (
                (prev_log + "\n" if prev_log else "")
                + f"[{ts_now}] Osiřelý běh (bez živého vlákna, stav {state}) zastaven operátorem a slot uvolněn."
            )
            self.registry.update_test_run(
                run_id,
                state="FAILED",
                ended_at=datetime.now(timezone.utc).isoformat(),
                log_excerpt=new_log,
            )
            if not self.dry_run:
                try:
                    self._sync_prometheus_target(rec, rec.get("topology", []), active=False, logs=[])
                except Exception:
                    pass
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
        teardown_policy: str = "",
        repo_url: str = "",
        repo_ref: str = "",
        parent_run_id: str = "",
        project_params: Optional[Dict[str, Any]] = None,
        description: str = "",
        repos: Optional[List[Dict[str, Any]]] = None,
        qos_expected: Optional[Dict[str, Any]] = None,
        kadi_free_disk_gb: Optional[float] = None,
        async_exec: bool = True,
    ) -> Dict[str, Any]:
        pf = self.preflight(
            role_assignments=role_assignments,
            duration_planned_s=duration_planned_s,
            pcap_mode=pcap_mode,
            lightweight_ram=lightweight_ram,
            kadi_free_disk_gb=kadi_free_disk_gb,
        )
        if pf["verdict"] == "BLOCK":
            raise ValueError("Preflight BLOCK: " + " | ".join(pf["reasons"]))

        policy = teardown_policy or ("destroy_nodes" if cleanup_after else "stop_services")
        if policy not in ("destroy_nodes", "stop_services", "keep_running"):
            policy = "destroy_nodes"

        proj = self.registry.get_project(project_id)
        eff_repo_url = repo_url or (proj.get("repo_url", "") if proj else "")
        eff_repo_ref = repo_ref or (proj.get("repo_ref", "") if proj else "")

        target_ids = [str(r["target_id"]) for r in role_assignments if r.get("target_id")]
        slot_id = self.registry.allocate_free_slot(
            site_profile=site_profile,
            target_ids=target_ids,
        )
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
            cleanup_after=(policy == "destroy_nodes"),
            teardown_policy=policy,
            repo_url=eff_repo_url,
            repo_ref=eff_repo_ref,
            parent_run_id=parent_run_id,
            project_params=project_params or {},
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

    def clone_run(
        self,
        source_run_id: str,
        new_title: str,
        operator_username: Optional[str] = None,
        async_exec: bool = True,
    ) -> Dict[str, Any]:
        """Zopakuje existující běh s novým názvem a identickou uloženou konfigurací."""
        src = self.registry.get_test_run(source_run_id)
        if not src:
            raise KeyError(f"Zdrojový běh '{source_run_id}' neexistuje.")
        role_assignments = [
            {"role": n["role"], "target_id": n["target_id"]}
            for n in src.get("topology", [])
            if n.get("role") and n.get("target_id")
        ]
        pf_src = src.get("preflight") or {}
        return self.submit_run(
            project_id=src["project_id"],
            title=new_title or f"{src['title']} (opakování)",
            operator_username=operator_username or src["operator_username"],
            role_assignments=role_assignments,
            site_profile=src.get("site_profile", "home"),
            duration_planned_s=int(src.get("duration_planned_s", 60)),
            dds_vendor=src.get("dds_vendor", "CycloneDDS"),
            dds_domain_id=int(src.get("dds_domain_id", 0)),
            network_5g_profile=src.get("network_5g_profile", "5QI 82 URLLC"),
            pcap_mode=src.get("pcap_mode", "headers_only"),
            lightweight_ram=bool(pf_src.get("lightweight_ram", False)),
            teardown_policy=src.get("teardown_policy", "destroy_nodes"),
            repo_url=src.get("repo_url", ""),
            repo_ref=src.get("repo_ref", ""),
            parent_run_id=source_run_id,
            project_params=src.get("project_params", {}),
            description=src.get("description", ""),
            qos_expected=src.get("qos_expected", {}),
            async_exec=async_exec,
        )

    def _log(self, run_id: str, logs: List[str], msg: str) -> None:
        line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}"
        logs.append(line)
        self.registry.update_test_run(run_id, log_excerpt="\n".join(logs[-80:]))

    def _resolve_kadi_pat(self, operator_username: str) -> Optional[str]:
        users = self.registry.list_users()
        for u in users:
            if u.get("username") == operator_username and u.get("kadi_pat"):
                return str(u["kadi_pat"])
        for u in users:
            if u.get("kadi_pat"):
                return str(u["kadi_pat"])
        return None

    def _run_playbook(
        self,
        run_id: str,
        label: str,
        playbook_path: Path,
        inv_path: Path,
        vars_path: Path,
        logs: List[str],
        bundle_dir: Path,
        timeout_s: int = 900,
        stop_ev: Optional[threading.Event] = None,
    ) -> None:
        if stop_ev is not None and stop_ev.is_set() and not label.startswith("teardown"):
            raise RuntimeError("Běh byl zastaven operátorem (STOP).")
        cmd = [
            "ansible-playbook",
            "-i",
            str(inv_path),
            str(playbook_path),
            "-e",
            f"@{vars_path}",
        ]
        env = dict(os.environ)
        env["ANSIBLE_HOST_KEY_CHECKING"] = "False"
        env["ANSIBLE_STDOUT_CALLBACK"] = "default"
        env["ANSIBLE_NOCOLOR"] = "1"
        env["ANSIBLE_SSH_RETRIES"] = "3"
        self._log(run_id, logs, f"Ansible [{label}]: {playbook_path.name}")
        log_file = bundle_dir / f"ansible_{label}.log"
        deadline = time.monotonic() + timeout_s
        with log_file.open("w", encoding="utf-8") as fh:
            proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, text=True, env=env)
            while proc.poll() is None:
                if stop_ev is not None and stop_ev.is_set() and not label.startswith("teardown"):
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    raise RuntimeError(f"Playbook {playbook_path.name} přerušen operátorem (STOP).")
                if time.monotonic() > deadline:
                    proc.kill()
                    raise RuntimeError(f"Playbook {playbook_path.name} překročil timeout ({timeout_s} s).")
                time.sleep(0.5)
        full_text = log_file.read_text(encoding="utf-8", errors="replace") if log_file.exists() else ""
        recap_lines = [l for l in full_text.splitlines() if "PLAY RECAP" in l or "failed=" in l or "fatal:" in l]
        if recap_lines:
            self._log(run_id, logs, f"Ansible [{label}] výsledek: " + " | ".join(recap_lines[-2:])[:220])
        if proc.returncode != 0:
            tail = full_text[-400:]
            raise RuntimeError(f"Playbook {playbook_path.name} selhal (rc={proc.returncode}): {tail}")

    def _save_contract_snapshot(self, run_rec: Dict[str, Any], bundle_dir: Path, contract: Optional[Dict[str, Any]]) -> None:
        if not isinstance(contract, dict):
            return
        try:
            bundle_dir.mkdir(parents=True, exist_ok=True)
            (bundle_dir / "web_endpoints_contract.json").write_text(
                json.dumps({"web_endpoints": contract.get("web_endpoints") or []}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            proj = self.registry.get_project(str(run_rec.get("project_id") or ""))
            if proj:
                self.registry.upsert_project(
                    project_id=proj["project_id"],
                    title=proj["title"],
                    description=proj.get("description", ""),
                    profile=proj.get("profile", "ansible_testbed"),
                    root_collection=proj.get("root_collection"),
                    ctid=proj.get("ctid"),
                    ip=proj.get("ip", ""),
                    jupyter_url=proj.get("jupyter_url", ""),
                    repo_url=proj.get("repo_url", ""),
                    repo_ref=proj.get("repo_ref", ""),
                    contract=contract,
                    metadata=proj.get("metadata"),
                )
        except Exception:
            pass

    def _prepare_project_repo(
        self,
        run_id: str,
        run_rec: Dict[str, Any],
        run_dir: Path,
        logs: List[str],
    ) -> tuple[Optional[Path], Optional[Dict[str, Any]], List[Dict[str, Any]]]:
        repo_url = run_rec.get("repo_url", "")
        repo_ref = run_rec.get("repo_ref", "")
        checkout_dir = run_dir / "repo"

        if repo_url:
            clone_url = self._effective_repo_url(repo_url)
            if clone_url != repo_url:
                self._log(run_id, logs, f"Klonuji z lokálního Forgejo mirroru: {clone_url} (primární: {repo_url})")
            else:
                self._log(run_id, logs, f"Klonuji repozitář projektu: {clone_url} ({repo_ref or 'default'})")
            info = clone_or_update_repo(clone_url, checkout_dir, repo_ref=repo_ref)
            self._log(run_id, logs, f"Repozitář připraven: commit {info['commit_sha'][:8]}, testbed.yml={info['has_contract']}.")
            return (
                checkout_dir,
                info["contract"],
                [{
                    "repo_name": run_rec["project_id"],
                    "git_url": info["repo_url"],
                    "upstream_url": repo_url,
                    "branch": info["branch"],
                    "commit_sha": info["commit_sha"],
                }],
            )

        if self.testbed_repo_dir and (self.testbed_repo_dir / "testbed.yml").exists():
            contract = parse_testbed_manifest(self.testbed_repo_dir / "testbed.yml")
            return self.testbed_repo_dir, contract, [{"repo_name": self.testbed_repo_dir.name, "path": str(self.testbed_repo_dir)}]

        return None, None, []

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

        repo_path: Optional[Path] = None
        contract: Optional[Dict[str, Any]] = None
        inv_path = run_dir / "inventory.ini"
        vars_path = run_dir / "run_vars.json"
        external_leaks = 0
        repos_snapshot: List[Dict[str, Any]] = list(run_rec.get("repos") or [])
        policy = run_rec.get("teardown_policy") or ("destroy_nodes" if run_rec.get("cleanup_after") else "stop_services")

        try:
            # 0. Příprava SSH klíče a dynamického inventáře
            priv_key = ""
            if not self.dry_run:
                kp = ensure_orchestrator_keypair()
                priv_key = kp["private_key_path"]

            inv_content = render_dynamic_inventory(
                resolved_topology,
                slot_id=int(run_rec["slot_id"]),
                ssh_private_key_path=priv_key,
                use_proxy_jump=not self.dry_run,
            )
            inv_path.write_text(inv_content, encoding="utf-8")
            (bundle_dir / "inventory.ini").write_text(inv_content, encoding="utf-8")

            qos_exp = run_rec.get("qos_expected") or {}
            proj_params = run_rec.get("project_params") or {}
            execution_mode = str(proj_params.get("execution_mode") or "cold").strip().lower()
            reused_warm_slot = False
            run_vars = {
                "run_id": run_id,
                "project_id": run_rec["project_id"],
                "slot_id": int(run_rec["slot_id"]),
                "bridge_name": run_rec["bridge_name"],
                "subnet_prefix": f"192.168.{20 + int(run_rec['slot_id'])}",
                "gateway_ip": f"192.168.{20 + int(run_rec['slot_id'])}.1",
                "duration_planned_s": int(run_rec["duration_planned_s"]),
                "dds_vendor": run_rec["dds_vendor"],
                "dds_domain_id": int(run_rec.get("dds_domain_id", 0)),
                "network_5g_profile": run_rec["network_5g_profile"],
                "pcap_mode": run_rec["pcap_mode"],
                "qos_reliability": str(qos_exp.get("reliability") or "RELIABLE").upper(),
                "qos_durability": str(qos_exp.get("durability") or "TRANSIENT_LOCAL").upper(),
                "lightweight_ram": bool(preflight.get("lightweight_ram", False)),
                "teardown_policy": policy,
                "execution_mode": execution_mode,
                "pip_index_url": str(getattr(settings, "pip_index_url", "") or ""),
                "offline_mode": bool(getattr(settings, "offline_mode", False)),
                "remote_run_tmp": f"/tmp/sctest_run_{run_id}",
                "run_bundle_dir": str(bundle_dir),
                "proxmox_host_group": "proxmox_hosts",
                **proj_params,
            }
            vars_path.write_text(json.dumps(run_vars, ensure_ascii=False, indent=2), encoding="utf-8")
            (bundle_dir / "run_vars.json").write_text(vars_path.read_text(encoding="utf-8"), encoding="utf-8")

            # 1. PROVISIONING
            self.registry.update_test_run(run_id, state="PROVISIONING")
            self._log(run_id, logs, f"Vygenerován inventář pro slot {run_rec['slot_id']} ({run_rec['bridge_name']}), teardown={policy}.")

            if self.dry_run:
                contract = self._find_contract_for_run(run_rec)
                self._save_contract_snapshot(run_rec, bundle_dir, contract)
                self._log(run_id, logs, "DRY-RUN: přeskočen Git clone a Ansible playbooky.")
            else:
                if not shutil.which("ansible-playbook"):
                    raise RuntimeError("Na serveru SCTEST217 chybí 'ansible-playbook'.")
                repo_path, contract, snap = self._prepare_project_repo(run_id, run_rec, run_dir, logs)
                self._save_contract_snapshot(run_rec, bundle_dir, contract)
                repos_snapshot.extend(snap)
                if snap:
                    run_vars["testbed_repo_url"] = str(snap[0].get("git_url") or "")
                    run_vars["testbed_repo_ref"] = str(snap[0].get("commit_sha") or snap[0].get("branch") or "")
                    vars_path.write_text(json.dumps(run_vars, ensure_ascii=False, indent=2), encoding="utf-8")
                    (bundle_dir / "run_vars.json").write_text(vars_path.read_text(encoding="utf-8"), encoding="utf-8")
                if not repo_path or not contract:
                    raise RuntimeError(
                        "Projekt nemá nakonfigurovaný testbed.yml kontrakt (ani repo_url s testbed.yml)."
                    )
                # Přibalit lehký snapshot zdrojových kódů (bez .git historie) do 01-bronze pro 100% reprodukovatelnost
                snap_archive = bundle_dir / "source_snapshot.tar.gz"
                try:
                    if (repo_path / ".git").exists():
                        subprocess.run(
                            ["git", "-C", str(repo_path), "archive", "--format=tar.gz", "-o", str(snap_archive), "HEAD"],
                            check=True,
                            capture_output=True,
                            timeout=30,
                        )
                        self._log(run_id, logs, f"Zdrojový snapshot uložen ({snap_archive.name}, {snap_archive.stat().st_size} B).")
                except Exception as exc:
                    self._log(run_id, logs, f"Source snapshot varování: {exc}")
                pb = contract["entry_playbooks"]
                cur_sha = str(snap[0].get("commit_sha") or "") if snap else ""
                warm_state = self._read_warm_state(int(run_rec["slot_id"])) if execution_mode == "warm" else None
                if (
                    execution_mode == "warm"
                    and warm_state is not None
                    and warm_state.get("project_id") == run_rec["project_id"]
                    and warm_state.get("commit_sha") == cur_sha
                ):
                    reused_warm_slot = True
                    self._log(
                        run_id,
                        logs,
                        f"WARM REUSE: slot {run_rec['slot_id']} již má nasazený commit {cur_sha[:8]} – přeskakuji provision.yml a deploy.yml.",
                    )
                else:
                    if execution_mode == "warm":
                        self._log(
                            run_id,
                            logs,
                            f"WARM fallback -> COLD (slot {run_rec['slot_id']} není připraven nebo se změnil commit SHA).",
                        )
                    self._run_playbook(run_id, "provision", repo_path / pb["provision"], inv_path, vars_path, logs, bundle_dir, timeout_s=600, stop_ev=stop_ev)

                    # 2. DEPLOYING
                    self.registry.update_test_run(run_id, state="DEPLOYING")
                    self._run_playbook(run_id, "deploy", repo_path / pb["deploy"], inv_path, vars_path, logs, bundle_dir, timeout_s=1200, stop_ev=stop_ev)

            # 3. ISOLATING
            self.registry.update_test_run(run_id, state="ISOLATING")
            self._log(run_id, logs, f"Izolace {run_rec['bridge_name']} uzamčena v režimu strict.")

            # 4. RUNNING (teprve zde začíná odpočet měřeného času!)
            self.registry.update_test_run(
                run_id,
                state="RUNNING",
                measuring_started_at=datetime.now(timezone.utc).isoformat(),
            )
            if not self.dry_run:
                self._sync_prometheus_target(run_rec, resolved_topology, active=True, logs=logs, contract=contract)
            if self.dry_run:
                self._generate_dry_run_artifacts(bundle_dir, run_id, run_rec)
            else:
                assert repo_path is not None and contract is not None
                pb = contract["entry_playbooks"]
                self._run_playbook(run_id, "run_test", repo_path / pb["run_test"], inv_path, vars_path, logs, bundle_dir, timeout_s=max(300, int(run_rec["duration_planned_s"]) + 300), stop_ev=stop_ev)

            # 5. COLLECTING
            self.registry.update_test_run(run_id, state="COLLECTING")
            if not self.dry_run and repo_path and contract:
                pb = contract["entry_playbooks"]
                self._run_playbook(run_id, "collect", repo_path / pb["collect"], inv_path, vars_path, logs, bundle_dir, timeout_s=300, stop_ev=stop_ev)

            iso_file = bundle_dir / "isolation_audit.json"
            clock_source = "host_monotonic_utc"
            time_sync_offset_ms: Optional[float] = None
            if iso_file.exists():
                try:
                    iso_data = json.loads(iso_file.read_text(encoding="utf-8"))
                    external_leaks = int(iso_data.get("dds_external_rtps_observed_total", 0))
                    clock_source = str(iso_data.get("clock_source") or "host_monotonic_utc")
                    if iso_data.get("time_sync_offset_ms") is not None:
                        time_sync_offset_ms = float(iso_data["time_sync_offset_ms"])
                except Exception:
                    external_leaks = 0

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
                clock_source=clock_source,
                time_sync_offset_ms=time_sync_offset_ms,
            )
            manifest["teardown_policy"] = policy
            manifest["execution_mode"] = execution_mode
            manifest["reused_warm_slot"] = reused_warm_slot
            manifest["pip_index_url"] = run_vars.get("pip_index_url", "")
            manifest["parent_run_id"] = run_rec.get("parent_run_id", "")
            manifest["project_params"] = run_rec.get("project_params", {})
            (bundle_dir / "run_manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            write_rocrate_metadata_json(
                bundle_dir=bundle_dir,
                project_id=run_rec["project_id"],
                title=run_rec["title"],
                description=run_rec.get("description", ""),
                extra_metadata={
                    "run_id": run_id,
                    "operator_username": run_rec["operator_username"],
                    "site_profile": run_rec["site_profile"],
                    "iso23247_role": "digital_shadow",
                    "repos_snapshot": repos_snapshot,
                    "data_quality": manifest.get("data_quality", {}),
                },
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
                self._log(run_id, logs, f"DRY-RUN: Kadi4Mat 01-bronze simulován ({bronze_id}).")
            self.registry.update_test_run(run_id, kadi_bronze_id=bronze_id)

            # 7. ANALYZING (02-silver)
            self.registry.update_test_run(run_id, state="ANALYZING")
            eval_res = evaluate_compliance_bundle(bundle_dir)
            verdict = eval_res["report"]["verdict"]
            # Kadi4Mat omezuje identifier na 50 znaků – zkrácená přípona '-silv' se nikdy neořízne
            silver_id = f"{bronze_id}-silv"[:50]
            if not self.dry_run:
                self._upload_silver_to_kadi(run_rec, eval_res, bronze_id, silver_id, logs)
            self.registry.update_test_run(
                run_id,
                kadi_silver_id=silver_id,
                compliance_verdict=verdict,
            )
            self._log(run_id, logs, f"Compliance Evaluator dokončen: verdikt={verdict} (02-silver: {silver_id}).")

            # 8. CLEANING_UP (dle teardown_policy)
            self.registry.update_test_run(run_id, state="CLEANING_UP")
            if not self.dry_run:
                self._sync_prometheus_target(run_rec, resolved_topology, active=False, logs=logs)
            if not self.dry_run and repo_path and contract:
                pb = contract["entry_playbooks"]
                self._run_playbook(run_id, "teardown", repo_path / pb["teardown"], inv_path, vars_path, logs, bundle_dir, timeout_s=300)
                cur_sha = str(repos_snapshot[0].get("commit_sha") or "") if repos_snapshot else ""
                if policy in ("stop_services", "keep_running") and cur_sha:
                    self._write_warm_state(
                        int(run_rec["slot_id"]),
                        run_rec["project_id"],
                        cur_sha,
                        str(repos_snapshot[0].get("git_url") or ""),
                    )
                else:
                    self._clear_warm_state(int(run_rec["slot_id"]))
            self._log(run_id, logs, f"Úklid dokončen (teardown_policy={policy}).")
            self.registry.update_test_run(run_id, state="COMPLETED")
        except Exception as exc:
            self._log(run_id, logs, f"CHYBA: {exc}")
            # Pokus o úklid při selhání pokud policy == destroy_nodes
            if not self.dry_run and repo_path and contract and policy == "destroy_nodes":
                try:
                    pb = contract["entry_playbooks"]
                    self._run_playbook(run_id, "teardown_on_fail", repo_path / pb["teardown"], inv_path, vars_path, logs, bundle_dir, timeout_s=180)
                    self._clear_warm_state(int(run_rec["slot_id"]))
                except Exception:
                    pass
            self.registry.update_test_run(
                run_id,
                state="FAILED",
                ended_at=datetime.now(timezone.utc).isoformat(),
            )
        finally:
            if not self.dry_run:
                self._sync_prometheus_target(run_rec, resolved_topology, active=False, logs=logs)
            with self._lock:
                self._stop_events.pop(run_id, None)

    def _close_prom_tunnels(self, run_id: str) -> None:
        with self._lock:
            wd_stop = self._prom_watchdog_stops.pop(run_id, None)
            procs = self._prom_tunnels.pop(run_id, [])
            self._active_web_endpoints.pop(run_id, None)
        if wd_stop is not None:
            wd_stop.set()
        for proc in procs:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _spawn_prom_tunnel_pair(
        self,
        tunnel_opts: List[str],
        l_args: List[str],
        r_args: List[str],
        pve_ip: str,
        mon_host: str,
    ) -> Optional[tuple[subprocess.Popen, subprocess.Popen]]:
        """Otevře dvojici read-only SSH tunelů (-L na PVE, -R na monitoring host)."""
        p_local = subprocess.Popen(
            ["ssh"] + tunnel_opts + l_args + [f"root@{pve_ip}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        p_remote = subprocess.Popen(
            ["ssh"] + tunnel_opts + r_args + [f"root@{mon_host}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.5)
        if p_local.poll() is not None or p_remote.poll() is not None:
            for proc in (p_local, p_remote):
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            return None
        return p_local, p_remote

    def _start_prom_tunnel_watchdog(
        self,
        rid: str,
        tunnel_opts: List[str],
        l_args: List[str],
        r_args: List[str],
        pve_ip: str,
        mon_host: str,
        logs: List[str],
        check_interval_s: float = 10.0,
    ) -> threading.Event:
        """Watchdog vlákno: při výpadku SSH tunelu během dlouhého běhu ho automaticky obnoví."""
        stop_ev = threading.Event()
        with self._lock:
            prev = self._prom_watchdog_stops.pop(rid, None)
            if prev is not None:
                prev.set()
            self._prom_watchdog_stops[rid] = stop_ev

        def _watch() -> None:
            backoff_s = 5.0
            while not stop_ev.wait(check_interval_s):
                with self._lock:
                    procs = list(self._prom_tunnels.get(rid, []))
                if not procs or any(p.poll() is not None for p in procs):
                    codes = [p.poll() for p in procs]
                    self._log(
                        rid,
                        logs,
                        f"Prometheus SSH tunel přerušen (rc={codes}) – zkouším obnovit (backoff {int(backoff_s)} s)...",
                    )
                    for p in procs:
                        try:
                            if p.poll() is None:
                                p.terminate()
                                p.wait(timeout=2)
                        except Exception:
                            try:
                                p.kill()
                            except Exception:
                                pass
                    if stop_ev.is_set():
                        return
                    pair = self._spawn_prom_tunnel_pair(tunnel_opts, l_args, r_args, pve_ip, mon_host)
                    if pair is not None:
                        with self._lock:
                            if stop_ev.is_set():
                                for p in pair:
                                    try:
                                        p.terminate()
                                    except Exception:
                                        pass
                                return
                            self._prom_tunnels[rid] = list(pair)
                        backoff_s = 5.0
                        self._log(rid, logs, f"Prometheus SSH tunel obnoven ({pve_ip} <-> {mon_host}).")
                    else:
                        if stop_ev.wait(backoff_s):
                            return
                        backoff_s = min(30.0, backoff_s * 2.0)

        t = threading.Thread(target=_watch, name=f"prom-wd-{rid[-8:]}", daemon=True)
        t.start()
        return stop_ev

    def _sync_prometheus_target(
        self,
        run_rec: Dict[str, Any],
        resolved_topology: List[Dict[str, Any]],
        active: bool,
        logs: List[str],
        contract: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Zaregistruje nebo odregistruje file_sd target v centralizovaném Prometheu (CT 313).

        Exporter `dds-isolation-guard` zůstává z bezpečnostních důvodů (izolace DDS)
        navázaný výhradně na interní adresu `192.168.<20+slot>.1:9105`. Metriky jsou
        proto čteny přes dočasný read-only SSH loopback tunel:
          CT 313 (127.0.0.1:<port>) <-[SSH -R]- CT 312 (127.0.0.1:<port>) -[SSH -L]-> PVE (192.168.<20+slot>.1:9105)
        """
        mon_host = os.environ.get("SCTEST217_MONITORING_HOST", "192.168.0.242")
        rid = run_rec["run_id"]
        target_file = f"/etc/prometheus/targets/{rid}.json"
        if not active:
            self._close_prom_tunnels(rid)
            try:
                kp = ensure_orchestrator_keypair()
                ssh_base = [
                    "ssh",
                    "-i",
                    kp["private_key_path"],
                    "-o",
                    "StrictHostKeyChecking=no",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=4",
                    f"root@{mon_host}",
                ]
                subprocess.run(ssh_base + [f"rm -f {target_file}"], capture_output=True, timeout=8)
            except Exception:
                pass
            return

        try:
            self._close_prom_tunnels(rid)
            kp = ensure_orchestrator_keypair()
            common_opts = [
                "-i",
                kp["private_key_path"],
                "-o",
                "StrictHostKeyChecking=no",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=4",
            ]
            tunnel_opts = common_opts + [
                "-N",
                "-o",
                "ExitOnForwardFailure=yes",
                "-o",
                "TCPKeepAlive=yes",
                "-o",
                "ServerAliveInterval=15",
                "-o",
                "ServerAliveCountMax=3",
            ]
            pve_ip = next((n["mgmt_ip"] for n in resolved_topology if n.get("is_lxc") and n.get("mgmt_ip")), "")
            eff_contract = contract if contract is not None else self._find_contract_for_run(run_rec)
            web_eps = resolve_run_web_endpoints(eff_contract, run_rec, resolved_topology, mon_host=mon_host)
            with self._lock:
                self._active_web_endpoints[rid] = web_eps
            try:
                bdir = self.work_root / rid / "bundle"
                bdir.mkdir(parents=True, exist_ok=True)
                (bdir / "web_endpoints.json").write_text(
                    json.dumps(web_eps, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception:
                pass
            if not pve_ip:
                return
            slot_id = int(run_rec.get("slot_id", 0))
            base_port = 19105 + slot_id * 30
            exporter_ip = f"192.168.{20 + slot_id}.1"

            # Sestavení všech read-only forwardů přes jediné dvě SSH relace (izolace + discovery + node_exporter + web_endpoints s prometheus_scrape)
            forwards: List[tuple[int, str, int, Dict[str, str]]] = [
                (
                    base_port,
                    exporter_ip,
                    9105,
                    {
                        "job": "dds_isolation_guard",
                        "exporter_endpoint": f"{exporter_ip}:9105",
                    },
                )
            ]
            node_idx = 0
            for node in resolved_topology:
                n_ip = str(node.get("node_ip") or "").strip()
                n_host = str(node.get("hostname") or node.get("role") or f"node-{node_idx}").strip()
                if not n_ip:
                    continue
                if node.get("role") == "monitoring_nodes":
                    forwards.append(
                        (
                            base_port + 1,
                            n_ip,
                            9106,
                            {
                                "job": "dds_discovery_exporter",
                                "node": n_host,
                                "exporter_endpoint": f"{n_ip}:9106",
                            },
                        )
                    )
                forwards.append(
                    (
                        base_port + 5 + node_idx,
                        n_ip,
                        9100,
                        {
                            "job": "node_exporter",
                            "node": n_host,
                            "exporter_endpoint": f"{n_ip}:9100",
                        },
                    )
                )
                node_idx += 1

            seen_scrape = {(rip, rport) for _lp, rip, rport, _lbl in forwards}
            extra_scrape_idx = 0
            for ep in web_eps:
                if not ep.get("prometheus_scrape"):
                    continue
                rip = str(ep.get("remote_ip") or "").strip()
                rport = int(ep.get("remote_port") or 0)
                if not rip or not rport or (rip, rport) in seen_scrape:
                    continue
                seen_scrape.add((rip, rport))
                lbls: Dict[str, str] = {
                    "job": str(ep.get("prometheus_job") or ep["id"]),
                    "exporter_endpoint": f"{rip}:{rport}",
                }
                if ep.get("node_hostname"):
                    lbls["node"] = str(ep["node_hostname"])
                m_path = str(ep.get("metrics_path") or "/metrics")
                if m_path != "/metrics":
                    lbls["__metrics_path__"] = m_path
                forwards.append((base_port + 15 + extra_scrape_idx, rip, rport, lbls))
                extra_scrape_idx += 1

            l_args: List[str] = []
            r_args: List[str] = []
            for lport, remote_ip, remote_port, _labels in forwards:
                l_args += ["-L", f"127.0.0.1:{lport}:{remote_ip}:{remote_port}"]
                r_args += ["-R", f"127.0.0.1:{lport}:127.0.0.1:{lport}"]

            # Lokální SSH forwardy pro dynamický rozcestník webových stránek (zůstávají pouze na 127.0.0.1 CT 312)
            web_tunnel_cnt = 0
            for ep in web_eps:
                if ep.get("kind") == "tunnel" and ep.get("local_proxy_port") and ep.get("remote_ip") and ep.get("remote_port"):
                    l_args += ["-L", f"127.0.0.1:{int(ep['local_proxy_port'])}:{ep['remote_ip']}:{int(ep['remote_port'])}"]
                    web_tunnel_cnt += 1

            pair = self._spawn_prom_tunnel_pair(tunnel_opts, l_args, r_args, pve_ip, mon_host)
            if pair is None:
                self._close_prom_tunnels(rid)
                self._log(
                    rid,
                    logs,
                    f"Prometheus SSH tunel selhal při inicializaci ({exporter_ip}:9105).",
                )
                return
            with self._lock:
                self._prom_tunnels[rid] = list(pair)

            common_labels = {
                "run_id": rid,
                "project_id": str(run_rec["project_id"]),
                "site_profile": str(run_rec["site_profile"]),
                "dds_vendor": str(run_rec["dds_vendor"]),
            }
            payload = [
                {
                    "targets": [f"127.0.0.1:{lport}"],
                    "labels": {**common_labels, **extra_labels},
                }
                for lport, _rip, _rport, extra_labels in forwards
            ]
            subprocess.run(
                ["ssh"] + common_opts + [f"root@{mon_host}", f"mkdir -p /etc/prometheus/targets && cat > {target_file}"],
                input=json.dumps(payload, indent=2),
                text=True,
                capture_output=True,
                timeout=8,
            )
            self._start_prom_tunnel_watchdog(
                rid=rid,
                tunnel_opts=tunnel_opts,
                l_args=l_args,
                r_args=r_args,
                pve_ip=pve_ip,
                mon_host=mon_host,
                logs=logs,
            )
            self._log(
                rid,
                logs,
                f"Prometheus targety ({len(payload)}×) a web proxy tunely ({web_tunnel_cnt}×) aktivní na {mon_host} (watchdog zapnut).",
            )
        except Exception as exc:
            self._close_prom_tunnels(rid)
            self._log(rid, logs, f"Prometheus file_sd přeskočen: {exc}")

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
            if not pat:
                self._log(rid, logs, "Kadi4Mat 01-bronze přeskočen: není založen žádný uživatel s PAT tokenem.")
                return
            tb = TestbedClient(project_id=run_rec["project_id"], kadi_pat=pat)
            files = sorted([p for p in bundle_dir.iterdir() if p.is_file() and p.stat().st_size > 0])
            extras = [
                {"key": "run_id", "type": "str", "value": rid},
                {"key": "operator_username", "type": "str", "value": run_rec["operator_username"]},
                {"key": "site_profile", "type": "str", "value": run_rec["site_profile"]},
                {"key": "dds_vendor", "type": "str", "value": run_rec["dds_vendor"]},
                {"key": "network_5g_profile", "type": "str", "value": run_rec["network_5g_profile"]},
                {"key": "pcap_mode", "type": "str", "value": run_rec["pcap_mode"]},
                {"key": "teardown_policy", "type": "str", "value": manifest.get("teardown_policy", "destroy_nodes")},
                {"key": "parent_run_id", "type": "str", "value": manifest.get("parent_run_id", "")},
                {"key": "duration_planned_s", "type": "int", "value": int(run_rec["duration_planned_s"])},
                {"key": "duration_actual_s", "type": "float", "unit": "s", "value": float(run_rec.get("duration_actual_s", 0.0))},
                {"key": "dds_external_rtps_observed_total", "type": "int", "value": int(manifest.get("dds_external_rtps_observed_total", 0))},
                {"key": "nodes_topology_json", "type": "str", "value": json.dumps(manifest["nodes_topology"], ensure_ascii=False)},
                {"key": "repos_snapshot_json", "type": "str", "value": json.dumps(manifest.get("repos_snapshot", []), ensure_ascii=False)},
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
            if not pat:
                return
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
                description=f"Automated compliance report derived from {bronze_id}.",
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
