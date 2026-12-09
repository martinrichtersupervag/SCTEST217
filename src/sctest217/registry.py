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
                """
            )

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
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        root_col = root_collection or f"proj-{project_id.lower()}"
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO projects (
                    project_id, title, description, profile, root_collection,
                    ctid, ip, jupyter_url, repo_url, metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    title=excluded.title,
                    description=excluded.description,
                    profile=excluded.profile,
                    root_collection=excluded.root_collection,
                    ctid=COALESCE(excluded.ctid, projects.ctid),
                    ip=CASE WHEN excluded.ip != '' THEN excluded.ip ELSE projects.ip END,
                    jupyter_url=CASE WHEN excluded.jupyter_url != '' THEN excluded.jupyter_url ELSE projects.jupyter_url END,
                    repo_url=CASE WHEN excluded.repo_url != '' THEN excluded.repo_url ELSE projects.repo_url END,
                    metadata_json=excluded.metadata_json,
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
        return d

    def list_projects(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
            out.append(d)
        return out

    def delete_project(self, project_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
            return cur.rowcount > 0

    def record_publication(
        self,
        project_id: str,
        deposition_id: str,
        doi: str,
        title: str,
        layer: str = "SILVER",
        zenodo_url: str = "",
        rocrate_sha256: str = "",
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO publications (
                    project_id, deposition_id, doi, title, layer, zenodo_url, rocrate_sha256, published_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, str(deposition_id), doi, title, layer, zenodo_url, rocrate_sha256, now),
            )
            pub_id = cur.lastrowid
            row = conn.execute("SELECT * FROM publications WHERE id = ?", (pub_id,)).fetchone()
        return dict(row)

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
        return [dict(r) for r in rows]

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
