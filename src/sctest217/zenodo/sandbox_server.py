"""Lokální Zenodo Sandbox / InvenioRDM Mock API Server (:8095) pro SCTEST217.

Umožňuje realisticky testovat kompletní FAIR publikační workflow bez rizika
znečištění produkčního Zenoda:
- založení draftu (`POST /api/deposit/depositions`) s předrezervací DOI,
- nahrání datových souborů / RO-Crate archivu (`POST /api/deposit/depositions/<id>/files`),
- validaci FAIR metadat a přidělení testovacího DOI (`POST /api/deposit/depositions/<id>/actions/publish`),
- perzistentní uložení záznamů i souborů na disk + přehledné Web UI na `/`.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional


def _slug(val: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", val.strip().lower()).strip("-") or "k217"


class ZenodoSandboxStore:
    """Perzistentní souborové úložiště pro lokální Zenodo Sandbox."""

    def __init__(self, data_dir: Path | str) -> None:
        self.data_dir = Path(data_dir)
        self.files_dir = self.data_dir / "files"
        self.db_file = self.data_dir / "depositions.json"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self._depositions: Dict[str, Dict[str, Any]] = self._load()

    def _load(self) -> Dict[str, Dict[str, Any]]:
        if self.db_file.is_file():
            try:
                return json.loads(self.db_file.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save(self) -> None:
        self.db_file.write_text(
            json.dumps(self._depositions, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def list_depositions(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        items = list(self._depositions.values())
        if project_id:
            items = [r for r in items if r.get("metadata", {}).get("project_id") == project_id]
        return sorted(items, key=lambda r: r.get("id", 0), reverse=True)

    def get_deposition(self, dep_id: str) -> Optional[Dict[str, Any]]:
        return self._depositions.get(str(dep_id))

    def create_deposition(self, metadata: Dict[str, Any]) -> Dict[str, Any]:
        next_id = max((int(k) for k in self._depositions.keys()), default=1000) + 1
        dep_id = str(next_id)
        project_slug = _slug(str(metadata.get("project_id", "k217")))
        short_hash = uuid.uuid4().hex[:6]
        prereserved_doi = f"10.5072/zenodo.k217.{project_slug}.{dep_id}.{short_hash}"

        meta_clean = {
            "title": metadata.get("title", ""),
            "upload_type": metadata.get("upload_type", "dataset"),
            "version": metadata.get("version", "1.0"),
            "description": metadata.get("description", ""),
            "creators": metadata.get("creators") or [{"name": "Department K217", "affiliation": "UNOB"}],
            "license": metadata.get("license", "CC-BY-4.0"),
            "layer": metadata.get("layer", "SILVER"),
            "project_id": metadata.get("project_id", "generic"),
            "keywords": metadata.get("keywords", ["SCTEST217", "K217", "FAIR"]),
            "qudt_sosa_iris": metadata.get("qudt_sosa_iris", []),
            "lineage_records": metadata.get("lineage_records", []),
        }
        rec = {
            "id": next_id,
            "state": "unsubmitted",
            "submitted": False,
            "created": datetime.now(timezone.utc).isoformat(),
            "metadata": meta_clean,
            "prereserved_doi": {"doi": prereserved_doi, "recid": next_id},
            "doi": "",
            "files": [],
        }
        self._depositions[dep_id] = rec
        self._save()
        return rec

    def add_file(self, dep_id: str, filename: str, content: bytes) -> Dict[str, Any]:
        rec = self._depositions.get(str(dep_id))
        if not rec:
            raise KeyError(f"Deposition {dep_id} neexistuje")
        if rec["submitted"]:
            raise ValueError("Publikovaný záznam je neměnný (FAIR immutability).")

        safe_name = Path(filename).name
        target_dir = self.files_dir / str(dep_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / safe_name
        target_path.write_bytes(content)

        sha256 = hashlib.sha256(content).hexdigest()
        f_entry = {
            "id": uuid.uuid4().hex[:12],
            "filename": safe_name,
            "filesize": len(content),
            "checksum": f"sha256:{sha256}",
        }
        rec["files"] = [f for f in rec["files"] if f["filename"] != safe_name] + [f_entry]
        self._save()
        return f_entry

    def publish_deposition(self, dep_id: str) -> Dict[str, Any]:
        rec = self._depositions.get(str(dep_id))
        if not rec:
            raise KeyError(f"Deposition {dep_id} neexistuje")
        meta = rec["metadata"]
        if not str(meta.get("title", "")).strip():
            raise ValueError("Chybí povinné FAIR metadata: title")
        if not meta.get("creators"):
            raise ValueError("Chybí povinné FAIR metadata: creators")

        rec["state"] = "done"
        rec["submitted"] = True
        rec["doi"] = rec["prereserved_doi"]["doi"]
        rec["published_at"] = datetime.now(timezone.utc).isoformat()
        self._save()
        return rec


def make_handler(store: ZenodoSandboxStore):
    class ZenodoSandboxHandler(BaseHTTPRequestHandler):
        def _send_json(self, status_code: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, status_code: int, html_text: str) -> None:
            body = html_text.encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Connection", "close")
                self.end_headers()
                return
            if self.path.startswith("/health"):
                deps = store.list_depositions()
                self._send_json(
                    200,
                    {
                        "status": "UP",
                        "service": "sctest217-zenodo-sandbox",
                        "depositions_total": len(deps),
                        "published_doi_count": sum(1 for d in deps if d.get("submitted")),
                    },
                )
                return

            if self.path == "/" or self.path.startswith("/records"):
                deps = store.list_depositions()
                rows = []
                for d in deps:
                    m = d["metadata"]
                    doi_str = d["doi"] or f"(draft) {d['prereserved_doi']['doi']}"
                    files_str = ", ".join(f"{f['filename']} ({f['filesize']} B)" for f in d.get("files", [])) or "—"
                    rows.append(
                        f"<tr><td>{d['id']}</td><td><b>{html.escape(m.get('project_id',''))}</b></td>"
                        f"<td>{html.escape(m.get('title',''))}</td>"
                        f"<td><code>{html.escape(doi_str)}</code></td>"
                        f"<td>{html.escape(d['state'])}</td><td>{html.escape(files_str)}</td></tr>"
                    )
                table_html = "\n".join(rows) or "<tr><td colspan='6'>Zatím žádné publikace</td></tr>"
                page = f"""<!doctype html><html lang="cs"><head><meta charset="utf-8">
                <title>SCTEST217 – Lokální Zenodo Sandbox (DOI)</title>
                <style>body{{font-family:system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;}}
                table{{border-collapse:collapse;width:100%;}} th,td{{border:1px solid #ddd;padding:8px;text-align:left;}}
                th{{background:#1e293b;color:#fff;}} code{{background:#f1f5f9;padding:2px 6px;border-radius:4px;}}</style>
                </head><body><h1>SCTEST217 – Lokální Zenodo Sandbox (Testovací DOI)</h1>
                <p>API endpoint: <code>/api/deposit/depositions</code> | Stav: <code>/health</code></p>
                <table><thead><tr><th>ID</th><th>Projekt</th><th>Název</th><th>DOI</th><th>Stav</th><th>Soubory</th></tr></thead>
                <tbody>{table_html}</tbody></table></body></html>"""
                self._send_html(200, page)
                return

            if self.path.startswith("/api/deposit/depositions"):
                parts = self.path.strip("/").split("/")
                if len(parts) == 4:
                    rec = store.get_deposition(parts[3])
                    if rec:
                        self._send_json(200, rec)
                    else:
                        self._send_json(404, {"error": "Not found"})
                    return
                self._send_json(200, store.list_depositions())
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b""
            parts = self.path.strip("/").split("/")

            # 1. Založení draftu
            if self.path == "/api/deposit/depositions":
                data = json.loads(raw.decode("utf-8") or "{}")
                rec = store.create_deposition(data.get("metadata", {}))
                self._send_json(201, rec)
                return

            # 2. Upload souboru: POST /api/deposit/depositions/<id>/files?filename=...
            if len(parts) >= 5 and parts[0:3] == ["api", "deposit", "depositions"] and parts[4].startswith("files"):
                dep_id = parts[3]
                fname = self.headers.get("X-Filename", "dataset.bin")
                if "filename=" in self.path:
                    fname = self.path.split("filename=", 1)[1].split("&", 1)[0]
                try:
                    f_entry = store.add_file(dep_id, fname, raw)
                    self._send_json(201, f_entry)
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            # 3. Publikace a přidělení testovacího DOI
            if self.path.endswith("/actions/publish") and len(parts) >= 6:
                dep_id = parts[3]
                try:
                    rec = store.publish_deposition(dep_id)
                    self._send_json(202, rec)
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            self._send_json(404, {"error": "Not found"})

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    return ZenodoSandboxHandler


def main() -> None:
    port = int(os.environ.get("SCTEST217_ZENODO_PORT", "8095"))
    data_dir = Path(os.environ.get("SCTEST217_ZENODO_DATA_DIR", "/opt/sctest217/data/zenodo_sandbox"))
    store = ZenodoSandboxStore(data_dir)
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(store))
    server.daemon_threads = True
    print(f"SCTEST217 Local Zenodo Sandbox listening on 0.0.0.0:{port} (storage: {data_dir})")
    server.serve_forever()


if __name__ == "__main__":
    main()
