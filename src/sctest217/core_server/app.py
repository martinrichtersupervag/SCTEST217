"""SCTEST217 Core Web Dashboard & REST API (:8501).

Lehký centrální server pro správu připojených projektů, přehled jejich LXC instancí,
odkazů na Kadi4Mat / JupyterLab a historii testovacích DOI publikací ze Zenodo Sandboxu.
"""

from __future__ import annotations

import html
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from sctest217.config import settings
from sctest217.registry import ProjectRegistry


def make_core_handler(registry: ProjectRegistry):
    class CoreHandler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, code: int, page: str) -> None:
            body = page.encode("utf-8")
            self.send_response(code)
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
                self._send_json(
                    200,
                    {
                        "status": "UP",
                        "service": "sctest217-core",
                        "projects_count": len(registry.list_projects()),
                        "publications_count": len(registry.list_publications()),
                    },
                )
                return

            if self.path == "/api/v1/projects":
                self._send_json(200, registry.list_projects())
                return

            if self.path == "/api/v1/publications":
                self._send_json(200, registry.list_publications())
                return

            if self.path == "/":
                projects = registry.list_projects()
                pubs = registry.list_publications()
                p_rows_list = []
                for p in projects:
                    j_link = (
                        f'<a href="{html.escape(p["jupyter_url"])}" target="_blank">JupyterLab</a>'
                        if p["jupyter_url"]
                        else "—"
                    )
                    p_rows_list.append(
                        f"<tr><td><b>{html.escape(p['project_id'])}</b></td>"
                        f"<td>{html.escape(p['title'])}</td>"
                        f"<td><code>{html.escape(p['root_collection'])}</code></td>"
                        f"<td>{p['ctid'] or '—'}</td>"
                        f"<td>{html.escape(p['ip'] or '—')}</td>"
                        f"<td>{j_link}</td></tr>"
                    )
                p_rows = "\n".join(p_rows_list) or "<tr><td colspan='6'>Zatím nejsou registrovány žádné projekty</td></tr>"

                pub_rows = "\n".join(
                    f"<tr><td><b>{html.escape(pub['project_id'])}</b></td>"
                    f"<td>{html.escape(pub['title'])}</td>"
                    f"<td><code>{html.escape(pub['doi'])}</code></td>"
                    f"<td>{html.escape(pub['layer'])}</td>"
                    f"<td>{html.escape(pub['published_at'][:19])}</td></tr>"
                    for pub in pubs
                ) or "<tr><td colspan='5'>Zatím žádné testovací DOI publikace</td></tr>"

                page = f"""<!doctype html><html lang="cs"><head><meta charset="utf-8">
                <title>SCTEST217 – Scientific Testbed K217</title>
                <style>
                body{{font-family:system-ui,sans-serif;max-width:1150px;margin:2rem auto;padding:0 1rem;color:#0f172a;}}
                .links a{{display:inline-block;margin-right:1rem;padding:8px 14px;background:#0f172a;color:#fff;text-decoration:none;border-radius:6px;}}
                table{{border-collapse:collapse;width:100%;margin-top:1rem;margin-bottom:2rem;}}
                th,td{{border:1px solid #cbd5e1;padding:8px 10px;text-align:left;}}
                th{{background:#1e293b;color:#fff;}} code{{background:#f1f5f9;padding:2px 6px;border-radius:4px;}}
                </style></head><body>
                <h1>SCTEST217 – Scientific Testbed (Katedra K217)</h1>
                <div class="links">
                  <a href="{html.escape(settings.kadi_host)}" target="_blank">Kadi4Mat (FAIR RDM)</a>
                  <a href="{html.escape(settings.zenodo_url)}" target="_blank">Lokální Zenodo Sandbox (DOI)</a>
                  <a href="/api/v1/projects">API: Projekty</a>
                  <a href="/api/v1/publications">API: DOI Publikace</a>
                </div>
                <h2>Registrované vědecké projekty</h2>
                <table><thead><tr><th>ID projektu</th><th>Název</th><th>Kadi4Mat kolekce</th><th>LXC CTID</th><th>IP</th><th>Prostředí</th></tr></thead>
                <tbody>{p_rows}</tbody></table>
                <h2>Testovací publikace (Zenodo Sandbox DOI)</h2>
                <table><thead><tr><th>Projekt</th><th>Název publikace</th><th>Přidělené DOI</th><th>Vrstva</th><th>Datum</th></tr></thead>
                <tbody>{pub_rows}</tbody></table>
                </body></html>"""
                self._send_html(200, page)
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            data = json.loads(raw or "{}")

            if self.path == "/api/v1/projects":
                if not data.get("project_id"):
                    self._send_json(400, {"error": "Missing project_id"})
                    return
                rec = registry.upsert_project(
                    project_id=data["project_id"],
                    title=data.get("title", data["project_id"]),
                    description=data.get("description", ""),
                    profile=data.get("profile", "generic"),
                    root_collection=data.get("root_collection"),
                    ctid=data.get("ctid"),
                    ip=data.get("ip", ""),
                    jupyter_url=data.get("jupyter_url", ""),
                    repo_url=data.get("repo_url", ""),
                    metadata=data.get("metadata"),
                )
                self._send_json(201, rec)
                return

            if self.path == "/api/v1/publications":
                if not data.get("project_id") or not data.get("doi"):
                    self._send_json(400, {"error": "Missing project_id or doi"})
                    return
                pub = registry.record_publication(
                    project_id=data["project_id"],
                    deposition_id=str(data.get("deposition_id", "")),
                    doi=data["doi"],
                    title=data.get("title", "Dataset"),
                    layer=data.get("layer", "SILVER"),
                    zenodo_url=data.get("zenodo_url", ""),
                    rocrate_sha256=data.get("rocrate_sha256", ""),
                )
                self._send_json(201, pub)
                return

            self._send_json(404, {"error": "Not found"})

        def do_DELETE(self) -> None:
            if self.path.startswith("/api/v1/projects/"):
                pid = self.path.split("/api/v1/projects/", 1)[1].strip("/")
                ok = registry.delete_project(pid)
                self._send_json(200 if ok else 404, {"deleted": ok, "project_id": pid})
                return
            self._send_json(404, {"error": "Not found"})

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    return CoreHandler


def main() -> None:
    port = int(os.environ.get("SCTEST217_CORE_PORT", str(settings.core_port)))
    db_path = Path(os.environ.get("SCTEST217_STATE_DB", str(settings.state_db_path)))
    registry = ProjectRegistry(db_path)
    server = ThreadingHTTPServer(("0.0.0.0", port), make_core_handler(registry))
    server.daemon_threads = True
    print(f"SCTEST217 Core listening on 0.0.0.0:{port} (db: {db_path})")
    server.serve_forever()


if __name__ == "__main__":
    main()
