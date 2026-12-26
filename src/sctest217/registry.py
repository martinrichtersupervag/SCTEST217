"""SQLite Multi-Project Registry pro SCTEST217 Core.

Sleduje všechny vědecké projekty připojené k testbedu, jejich LXC instance
a testovací publikace (DOI) v lokálním Zenodo Sandboxu.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


class ProjectRegistry:
    """Lehká SQLite databáze projektů a publikační historie (DOI)."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    profile TEXT DEFAULT 'generic',
                    root_collection TEXT NOT NULL,
                    ctid INTEGER,
                    ip TEXT DEFAULT '',
                    jupyter_url TEXT DEFAULT '',
                    repo_url TEXT DEFAULT '',
                    repo_ref TEXT DEFAULT '',
                    contract_json TEXT DEFAULT '{}',
                    metadata_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS publications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    deposition_id TEXT NOT NULL,
                    doi TEXT NOT NULL,
                    title TEXT NOT NULL,
                    layer TEXT DEFAULT 'SILVER',
                    zenodo_url TEXT DEFAULT '',
                    rocrate_sha256 TEXT DEFAULT '',
                    published_at TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id)
                );

                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    displayname TEXT NOT NULL,
                    email TEXT NOT NULL,
                    kadi_user_id INTEGER,
                    is_sysadmin INTEGER DEFAULT 0,
                    kadi_pat TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS environments (
                    env_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    mgmt_cidr TEXT DEFAULT '',
                    internal_dds_base_cidr TEXT DEFAULT '192.168.20.0/24',
                    connectivity_type TEXT DEFAULT 'ethernet',
                    routing_mode TEXT DEFAULT 'router_nat',
                    isolation_policy TEXT DEFAULT 'strict',
                    links_json TEXT DEFAULT '[]',
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS compute_targets (
                    target_id TEXT PRIMARY KEY,
                    site_profile TEXT DEFAULT 'home',
                    target_type TEXT NOT NULL DEFAULT 'proxmox_lxc_host',
                    mgmt_ip TEXT NOT NULL,
                    ssh_user TEXT DEFAULT 'root',
                    ssh_port INTEGER DEFAULT 22,
                    ssh_status TEXT DEFAULT 'UNCONFIGURED',
                    ssh_checked_at TEXT DEFAULT '',
                    os_info TEXT DEFAULT '',
                    dds_ip TEXT DEFAULT '',
                    dds_iface TEXT DEFAULT 'eth0',
                    arch TEXT DEFAULT 'amd64',
                    cpu_cores INTEGER DEFAULT 4,
                    ram_total_mb INTEGER DEFAULT 8192,
                    disk_total_gb REAL DEFAULT 250.0,
                    disk_free_gb REAL DEFAULT 100.0,
                    capabilities_json TEXT DEFAULT '[]',
                    notes TEXT DEFAULT '',
                    is_active INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS test_runs (
                    run_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    operator_username TEXT NOT NULL,
                    site_profile TEXT DEFAULT 'home',
                    slot_id INTEGER DEFAULT 0,
                    bridge_name TEXT DEFAULT 'vmbr20',
                    state TEXT NOT NULL DEFAULT 'QUEUED',
                    duration_planned_s INTEGER DEFAULT 60,
                    duration_actual_s REAL DEFAULT 0.0,
                    dds_vendor TEXT DEFAULT 'CycloneDDS',
                    dds_domain_id INTEGER DEFAULT 0,
                    network_5g_profile TEXT DEFAULT '5QI 82 URLLC',
                    pcap_mode TEXT DEFAULT 'headers_only',
                    cleanup_after INTEGER DEFAULT 1,
                    teardown_policy TEXT DEFAULT 'destroy_nodes',
                    repo_url TEXT DEFAULT '',
                    repo_ref TEXT DEFAULT '',
                    parent_run_id TEXT DEFAULT '',
                    project_params_json TEXT DEFAULT '{}',
                    topology_json TEXT DEFAULT '[]',
                    repos_json TEXT DEFAULT '[]',
                    qos_expected_json TEXT DEFAULT '{}',
                    preflight_json TEXT DEFAULT '{}',
                    kadi_bronze_id TEXT DEFAULT '',
                    kadi_silver_id TEXT DEFAULT '',
                    compliance_verdict TEXT DEFAULT '',
                    log_excerpt TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    started_at TEXT DEFAULT '',
                    ended_at TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Zpetne kompatibilni migrace pro existujici SQLite databaze
            migrations = [
                ("projects", "repo_ref", "TEXT DEFAULT ''"),
                ("projects", "contract_json", "TEXT DEFAULT '{}'"),
                ("compute_targets", "ssh_port", "INTEGER DEFAULT 22"),
                ("compute_targets", "ssh_status", "TEXT DEFAULT 'UNCONFIGURED'"),
                ("compute_targets", "ssh_checked_at", "TEXT DEFAULT ''"),
                ("compute_targets", "os_info", "TEXT DEFAULT ''"),
                ("test_runs", "teardown_policy", "TEXT DEFAULT 'destroy_nodes'"),
                ("test_runs", "repo_url", "TEXT DEFAULT ''"),
                ("test_runs", "repo_ref", "TEXT DEFAULT ''"),
                ("test_runs", "parent_run_id", "TEXT DEFAULT ''"),
                ("test_runs", "project_params_json", "TEXT DEFAULT '{}'"),
                ("test_runs", "scheduled_at", "TEXT DEFAULT ''"),
                ("test_runs", "measuring_started_at", "TEXT DEFAULT ''"),
                ("publications", "upload_type", "TEXT DEFAULT 'dataset'"),
                ("publications", "version", "TEXT DEFAULT '1.0'"),
                ("publications", "authors", "TEXT DEFAULT ''"),
                ("publications", "affiliation", "TEXT DEFAULT ''"),
                ("publications", "license_id", "TEXT DEFAULT 'CC-BY-4.0'"),
                ("publications", "year", "TEXT DEFAULT ''"),
                ("publications", "publisher", "TEXT DEFAULT 'Zenodo'"),
                ("publications", "bibtex_key", "TEXT DEFAULT ''"),
                ("publications", "archive_path", "TEXT DEFAULT ''"),
                ("publications", "manifest_json", "TEXT DEFAULT '{}'"),
            ]
            for table, col, ddl in migrations:
                existing = {
                    r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
                if col not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def upsert_project(
        self,
        project_id: str,
        title: str,
        description: str = "",
        profile: str = "generic",
        root_collection: Optional[str] = None,
        ctid: Optional[int] = None,
        ip: str = "",
        jupyter_url: str = "",
        repo_url: str = "",
        repo_ref: str = "",
        contract: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        root_col = root_collection or f"proj-{project_id.lower()}"
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        contract_json = json.dumps(contract or {}, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO projects (
                    project_id, title, description, profile, root_collection,
                    ctid, ip, jupyter_url, repo_url, repo_ref, contract_json,
                    metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    title=excluded.title,
                    description=excluded.description,
                    profile=excluded.profile,
                    root_collection=excluded.root_collection,
                    ctid=COALESCE(excluded.ctid, projects.ctid),
                    ip=CASE WHEN excluded.ip != '' THEN excluded.ip ELSE projects.ip END,
                    jupyter_url=CASE WHEN excluded.jupyter_url != '' THEN excluded.jupyter_url ELSE projects.jupyter_url END,
                    repo_url=CASE WHEN excluded.repo_url != '' THEN excluded.repo_url ELSE projects.repo_url END,
                    repo_ref=CASE WHEN excluded.repo_ref != '' THEN excluded.repo_ref ELSE projects.repo_ref END,
                    contract_json=CASE WHEN excluded.contract_json != '{}' THEN excluded.contract_json ELSE projects.contract_json END,
                    metadata_json=CASE WHEN excluded.metadata_json != '{}' THEN excluded.metadata_json ELSE projects.metadata_json END,
                    updated_at=excluded.updated_at
                """,
                (
                    project_id,
                    title,
                    description,
                    profile,
                    root_col,
                    ctid,
                    ip,
                    jupyter_url,
                    repo_url,
                    repo_ref,
                    contract_json,
                    meta_json,
                    now,
                    now,
                ),
            )
        return self.get_project(project_id)  # type: ignore[return-value]

    def get_project(self, project_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
        d["contract"] = json.loads(d.pop("contract_json") or "{}")
        return d

    def list_projects(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
            d["contract"] = json.loads(d.pop("contract_json") or "{}")
            out.append(d)
        return out

    def update_project_metadata(
        self,
        project_id: str,
        metadata_updates: Dict[str, Any],
        title: Optional[str] = None,
        description: Optional[str] = None,
        repo_url: Optional[str] = None,
        repo_ref: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        proj = self.get_project(project_id)
        if not proj:
            return None
        merged = dict(proj.get("metadata") or {})
        merged.update(metadata_updates)
        now = datetime.now(timezone.utc).isoformat()
        new_title = title.strip() if (title is not None and title.strip()) else proj["title"]
        new_desc = description if description is not None else proj.get("description", "")
        new_repo = repo_url.strip() if repo_url is not None else proj.get("repo_url", "")
        new_ref = repo_ref.strip() if repo_ref is not None else proj.get("repo_ref", "")
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE projects
                SET title = ?, description = ?, repo_url = ?, repo_ref = ?,
                    metadata_json = ?, updated_at = ?
                WHERE project_id = ?
                """,
                (
                    new_title,
                    new_desc,
                    new_repo,
                    new_ref,
                    json.dumps(merged, ensure_ascii=False),
                    now,
                    project_id,
                ),
            )
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
            return cur.rowcount > 0

    def _hydrate_publication(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["manifest"] = json.loads(d.pop("manifest_json", "{}") or "{}")
        return d

    def record_publication(
        self,
        project_id: str,
        deposition_id: str,
        doi: str,
        title: str,
        layer: str = "SILVER",
        zenodo_url: str = "",
        rocrate_sha256: str = "",
        upload_type: str = "dataset",
        version: str = "1.0",
        authors: str = "",
        affiliation: str = "",
        license_id: str = "CC-BY-4.0",
        year: str = "",
        publisher: str = "Zenodo",
        bibtex_key: str = "",
        archive_path: str = "",
        manifest: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        pub_year = year or str(datetime.now(timezone.utc).year)
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO publications (
                    project_id, deposition_id, doi, title, layer, zenodo_url, rocrate_sha256,
                    upload_type, version, authors, affiliation, license_id, year, publisher,
                    bibtex_key, archive_path, manifest_json, published_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    str(deposition_id),
                    doi,
                    title,
                    layer,
                    zenodo_url,
                    rocrate_sha256,
                    upload_type,
                    version,
                    authors,
                    affiliation,
                    license_id,
                    pub_year,
                    publisher,
                    bibtex_key,
                    archive_path,
                    json.dumps(manifest or {}, ensure_ascii=False),
                    now,
                ),
            )
            pub_id = cur.lastrowid
            row = conn.execute("SELECT * FROM publications WHERE id = ?", (pub_id,)).fetchone()
        return self._hydrate_publication(row)

    def get_publication(self, pub_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM publications WHERE id = ?", (int(pub_id),)).fetchone()
        return self._hydrate_publication(row) if row else None

    def list_publications(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM publications WHERE project_id = ? ORDER BY published_at DESC",
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM publications ORDER BY published_at DESC"
                ).fetchall()
        return [self._hydrate_publication(r) for r in rows]

    def upsert_user(
        self,
        username: str,
        displayname: str,
        email: str,
        kadi_user_id: Optional[int] = None,
        is_sysadmin: bool = False,
        kadi_pat: str = "",
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (
                    username, displayname, email, kadi_user_id, is_sysadmin, kadi_pat, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(username) DO UPDATE SET
                    displayname=excluded.displayname,
                    email=excluded.email,
                    kadi_user_id=COALESCE(excluded.kadi_user_id, users.kadi_user_id),
                    is_sysadmin=excluded.is_sysadmin,
                    kadi_pat=CASE WHEN excluded.kadi_pat != '' THEN excluded.kadi_pat ELSE users.kadi_pat END,
                    updated_at=excluded.updated_at
                """,
                (username, displayname, email, kadi_user_id, int(is_sysadmin), kadi_pat, now, now),
            )
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row)

    def list_users(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    # --- Environments / HW sestavy & zpusob sitoveho zapojeni (/config) ---

    def upsert_environment(
        self,
        env_id: str,
        name: str,
        description: str = "",
        mgmt_cidr: str = "",
        internal_dds_base_cidr: str = "192.168.20.0/24",
        connectivity_type: str = "ethernet",
        routing_mode: str = "router_nat",
        isolation_policy: str = "strict",
        links: Optional[List[Dict[str, Any]]] = None,
        notes: str = "",
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        links_json = json.dumps(links or [], ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO environments (
                    env_id, name, description, mgmt_cidr, internal_dds_base_cidr,
                    connectivity_type, routing_mode, isolation_policy, links_json,
                    notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(env_id) DO UPDATE SET
                    name=excluded.name,
                    description=excluded.description,
                    mgmt_cidr=excluded.mgmt_cidr,
                    internal_dds_base_cidr=excluded.internal_dds_base_cidr,
                    connectivity_type=excluded.connectivity_type,
                    routing_mode=excluded.routing_mode,
                    isolation_policy=excluded.isolation_policy,
                    links_json=excluded.links_json,
                    notes=excluded.notes,
                    updated_at=excluded.updated_at
                """,
                (
                    env_id,
                    name,
                    description,
                    mgmt_cidr,
                    internal_dds_base_cidr,
                    connectivity_type,
                    routing_mode,
                    isolation_policy,
                    links_json,
                    notes,
                    now,
                    now,
                ),
            )
        return self.get_environment(env_id)  # type: ignore[return-value]

    def get_environment(self, env_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM environments WHERE env_id = ?", (env_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["links"] = json.loads(d.pop("links_json") or "[]")
        return d

    def list_environments(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM environments ORDER BY env_id ASC").fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["links"] = json.loads(d.pop("links_json") or "[]")
            out.append(d)
        return out

    def delete_environment(self, env_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM environments WHERE env_id = ?", (env_id,))
            return cur.rowcount > 0

    # --- Compute Targets (Proxmox hostitele, Raspberry Pi, Banana Pi, workstationy) ---

    def upsert_target(
        self,
        target_id: str,
        mgmt_ip: str,
        site_profile: str = "home",
        target_type: str = "proxmox_lxc_host",
        ssh_user: str = "root",
        ssh_port: int = 22,
        ssh_status: str = "UNCONFIGURED",
        ssh_checked_at: str = "",
        os_info: str = "",
        dds_ip: str = "",
        dds_iface: str = "eth0",
        arch: str = "amd64",
        cpu_cores: int = 4,
        ram_total_mb: int = 8192,
        disk_total_gb: float = 250.0,
        disk_free_gb: float = 100.0,
        capabilities: Optional[List[str]] = None,
        notes: str = "",
        is_active: bool = True,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        caps_json = json.dumps(capabilities or [], ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO compute_targets (
                    target_id, site_profile, target_type, mgmt_ip, ssh_user,
                    ssh_port, ssh_status, ssh_checked_at, os_info,
                    dds_ip, dds_iface, arch, cpu_cores, ram_total_mb,
                    disk_total_gb, disk_free_gb, capabilities_json, notes,
                    is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(target_id) DO UPDATE SET
                    site_profile=excluded.site_profile,
                    target_type=excluded.target_type,
                    mgmt_ip=excluded.mgmt_ip,
                    ssh_user=excluded.ssh_user,
                    ssh_port=excluded.ssh_port,
                    ssh_status=CASE WHEN excluded.ssh_status != 'UNCONFIGURED' THEN excluded.ssh_status ELSE compute_targets.ssh_status END,
                    ssh_checked_at=CASE WHEN excluded.ssh_checked_at != '' THEN excluded.ssh_checked_at ELSE compute_targets.ssh_checked_at END,
                    os_info=CASE WHEN excluded.os_info != '' THEN excluded.os_info ELSE compute_targets.os_info END,
                    dds_ip=excluded.dds_ip,
                    dds_iface=excluded.dds_iface,
                    arch=excluded.arch,
                    cpu_cores=excluded.cpu_cores,
                    ram_total_mb=excluded.ram_total_mb,
                    disk_total_gb=excluded.disk_total_gb,
                    disk_free_gb=excluded.disk_free_gb,
                    capabilities_json=excluded.capabilities_json,
                    notes=excluded.notes,
                    is_active=excluded.is_active,
                    updated_at=excluded.updated_at
                """,
                (
                    target_id,
                    site_profile,
                    target_type,
                    mgmt_ip,
                    ssh_user,
                    int(ssh_port),
                    ssh_status,
                    ssh_checked_at,
                    os_info,
                    dds_ip,
                    dds_iface,
                    arch,
                    int(cpu_cores),
                    int(ram_total_mb),
                    float(disk_total_gb),
                    float(disk_free_gb),
                    caps_json,
                    notes,
                    int(is_active),
                    now,
                    now,
                ),
            )
        return self.get_target(target_id)  # type: ignore[return-value]

    def get_target(self, target_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM compute_targets WHERE target_id = ?", (target_id,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["capabilities"] = json.loads(d.pop("capabilities_json") or "[]")
        d["is_active"] = bool(d["is_active"])
        return d

    def list_targets(self, site_profile: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if site_profile:
                rows = conn.execute(
                    "SELECT * FROM compute_targets WHERE site_profile = ? ORDER BY target_id ASC",
                    (site_profile,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM compute_targets ORDER BY site_profile ASC, target_id ASC"
                ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["capabilities"] = json.loads(d.pop("capabilities_json") or "[]")
            d["is_active"] = bool(d["is_active"])
            out.append(d)
        return out

    def delete_target(self, target_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM compute_targets WHERE target_id = ?", (target_id,))
            return cur.rowcount > 0

    # --- Test Runs & Slot Allocation ---

    def list_active_runs(self) -> List[Dict[str, Any]]:
        active_states = ("QUEUED", "PROVISIONING", "DEPLOYING", "ISOLATING", "RUNNING", "COLLECTING", "ARCHIVING", "ANALYZING", "CLEANING_UP")
        placeholders = ",".join("?" for _ in active_states)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM test_runs WHERE state IN ({placeholders}) ORDER BY created_at DESC",
                active_states,
            ).fetchall()
        return [self._hydrate_run(r) for r in rows]

    def allocate_free_slot(
        self,
        site_profile: str = "home",
        max_slots: int = 9,
        target_ids: Optional[List[str]] = None,
    ) -> int:
        """Najde první volný slot (0..max_slots-1), který není používán aktivním testem na daném hostiteli."""
        active_runs = self.list_active_runs()
        used: set[int] = set()
        target_set = set(target_ids or [])
        for r in active_runs:
            run_targets = {str(n.get("target_id", "")) for n in r.get("topology", [])}
            if target_set and (run_targets & target_set):
                used.add(int(r["slot_id"]))
            elif not target_set and r.get("site_profile") == site_profile:
                used.add(int(r["slot_id"]))
        for slot in range(max_slots):
            if slot not in used:
                return slot
        raise RuntimeError(f"Žádný volný testbed slot (0..{max_slots - 1}) v lokalitě '{site_profile}'.")

    def create_test_run(
        self,
        run_id: str,
        project_id: str,
        title: str,
        operator_username: str,
        site_profile: str = "home",
        slot_id: int = 0,
        duration_planned_s: int = 60,
        dds_vendor: str = "CycloneDDS",
        dds_domain_id: int = 0,
        network_5g_profile: str = "5QI 82 URLLC",
        pcap_mode: str = "headers_only",
        cleanup_after: bool = True,
        teardown_policy: str = "destroy_nodes",
        repo_url: str = "",
        repo_ref: str = "",
        parent_run_id: str = "",
        project_params: Optional[Dict[str, Any]] = None,
        description: str = "",
        topology: Optional[List[Dict[str, Any]]] = None,
        repos: Optional[List[Dict[str, Any]]] = None,
        qos_expected: Optional[Dict[str, Any]] = None,
        preflight: Optional[Dict[str, Any]] = None,
        scheduled_at: str = "",
        initial_state: str = "QUEUED",
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        bridge_name = f"vmbr{20 + int(slot_id)}"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO test_runs (
                    run_id, project_id, title, description, operator_username,
                    site_profile, slot_id, bridge_name, state, duration_planned_s,
                    dds_vendor, dds_domain_id, network_5g_profile, pcap_mode,
                    cleanup_after, teardown_policy, repo_url, repo_ref,
                    parent_run_id, project_params_json, topology_json, repos_json,
                    qos_expected_json, preflight_json, scheduled_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    project_id,
                    title,
                    description,
                    operator_username,
                    site_profile,
                    int(slot_id),
                    bridge_name,
                    initial_state,
                    int(duration_planned_s),
                    dds_vendor,
                    int(dds_domain_id),
                    network_5g_profile,
                    pcap_mode,
                    int(cleanup_after),
                    teardown_policy,
                    repo_url,
                    repo_ref,
                    parent_run_id,
                    json.dumps(project_params or {}, ensure_ascii=False),
                    json.dumps(topology or [], ensure_ascii=False),
                    json.dumps(repos or [], ensure_ascii=False),
                    json.dumps(qos_expected or {}, ensure_ascii=False),
                    json.dumps(preflight or {}, ensure_ascii=False),
                    scheduled_at,
                    now,
                    now,
                ),
            )
        return self.get_test_run(run_id)  # type: ignore[return-value]

    def list_scheduled_runs(self) -> List[Dict[str, Any]]:
        """Vrátí běhy čekající ve frontě plánovače (stav SCHEDULED), seřazené podle času."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM test_runs WHERE state = 'SCHEDULED' ORDER BY COALESCE(NULLIF(scheduled_at, ''), created_at) ASC, created_at ASC"
            ).fetchall()
        return [self._hydrate_run(r) for r in rows]

    def update_test_run(self, run_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        allowed = {
            "state",
            "slot_id",
            "bridge_name",
            "topology_json",
            "duration_actual_s",
            "kadi_bronze_id",
            "kadi_silver_id",
            "compliance_verdict",
            "log_excerpt",
            "started_at",
            "measuring_started_at",
            "ended_at",
            "preflight_json",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_test_run(run_id)
        updates["updated_at"] = datetime.now(timezone.utc).isoformat()
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [run_id]
        with self._connect() as conn:
            conn.execute(f"UPDATE test_runs SET {set_clause} WHERE run_id = ?", values)
        return self.get_test_run(run_id)

    def _hydrate_run(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["cleanup_after"] = bool(d["cleanup_after"])
        d["project_params"] = json.loads(d.pop("project_params_json", "{}") or "{}")
        d["topology"] = json.loads(d.pop("topology_json") or "[]")
        d["repos"] = json.loads(d.pop("repos_json") or "[]")
        d["qos_expected"] = json.loads(d.pop("qos_expected_json") or "{}")
        d["preflight"] = json.loads(d.pop("preflight_json") or "{}")
        return d

    def get_test_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM test_runs WHERE run_id = ?", (run_id,)).fetchone()
        return self._hydrate_run(row) if row else None

    def list_test_runs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM test_runs ORDER BY created_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [self._hydrate_run(r) for r in rows]
