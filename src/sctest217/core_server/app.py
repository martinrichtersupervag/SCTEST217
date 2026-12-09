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
from urllib.parse import parse_qs

from sctest217.config import settings
from sctest217.core_server.tutorials import (
    render_tutorial_detail,
    render_tutorials_index,
    resolve_media_file,
)
from sctest217.kadi.user_provisioner import provision_kadi_user, sync_pat_and_seed_projects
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

            if self.path == "/api/v1/users":
                users = [
                    {**u, "kadi_pat": (u["kadi_pat"][:10] + "..." if u.get("kadi_pat") else "")}
                    for u in registry.list_users()
                ]
                self._send_json(200, users)
                return

            if self.path == "/tutorials" or self.path == "/tutorials/" or self.path == "/guide":
                self._send_html(200, render_tutorials_index(settings.kadi_host, settings.zenodo_url))
                return

            if self.path.startswith("/tutorials/media/"):
                fname = self.path.split("/tutorials/media/", 1)[1].split("?", 1)[0]
                resolved = resolve_media_file(fname)
                if not resolved:
                    self._send_json(404, {"error": "Media file not found"})
                    return
                fpath, ctype = resolved
                data = fpath.read_bytes()
                total = len(data)
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    start_s, _, end_s = rng.replace("bytes=", "", 1).partition("-")
                    start = int(start_s) if start_s else 0
                    end = int(end_s) if end_s else total - 1
                    end = min(end, total - 1)
                    chunk = data[start : end + 1]
                    self.send_response(206)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(chunk)
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(total))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(data)
                return

            if self.path.startswith("/tutorials/"):
                mod_id = self.path.split("/tutorials/", 1)[1].strip("/").split("?", 1)[0]
                page = render_tutorial_detail(mod_id, settings.kadi_host, settings.zenodo_url)
                if page:
                    self._send_html(200, page)
                else:
                    self._send_json(404, {"error": "Tutorial module not found"})
                return

            if self.path == "/" or self.path.startswith("/?"):
                projects = registry.list_projects()
                pubs = registry.list_publications()
                users = registry.list_users()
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

                u_rows = "\n".join(
                    f"<tr><td><b>{html.escape(u['username'])}</b></td>"
                    f"<td>{html.escape(u['displayname'])}</td>"
                    f"<td>{html.escape(u['email'])}</td>"
                    f"<td>{u['kadi_user_id'] or '—'}</td>"
                    f"<td>{'Ano' if u['is_sysadmin'] else 'Ne'}</td>"
                    f"<td><code>{html.escape((u['kadi_pat'][:12] + '…') if u.get('kadi_pat') else '—')}</code></td></tr>"
                    for u in users
                ) or "<tr><td colspan='6'>Zatím nejsou založeni žádní uživatelé přes SCTEST217 Core</td></tr>"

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
                .card{{background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;padding:1rem 1.2rem;margin:1.2rem 0;}}
                .form-row{{display:flex;flex-wrap:wrap;gap:10px;align-items:center;}}
                input[type=text],input[type=email],input[type=password]{{padding:7px 10px;border:1px solid #94a3b8;border-radius:5px;min-width:170px;}}
                button{{padding:8px 14px;background:#2563eb;color:#fff;border:none;border-radius:5px;cursor:pointer;font-weight:600;}}
                button:hover{{background:#1d4ed8;}}
                table{{border-collapse:collapse;width:100%;margin-top:0.8rem;margin-bottom:2rem;}}
                th,td{{border:1px solid #cbd5e1;padding:8px 10px;text-align:left;}}
                th{{background:#1e293b;color:#fff;}} code{{background:#f1f5f9;padding:2px 6px;border-radius:4px;}}
                </style></head><body>
                <h1>SCTEST217 – Scientific Testbed (Katedra K217)</h1>
                <div class="links">
                  <a href="/tutorials" style="background:#2563eb;">📚 Výukový portál &amp; Návody K217</a>
                  <a href="{html.escape(settings.kadi_host)}" target="_blank">Kadi4Mat (FAIR RDM)</a>
                  <a href="{html.escape(settings.zenodo_url)}" target="_blank">Lokální Zenodo Sandbox (DOI)</a>
                  <a href="/api/v1/projects">API: Projekty</a>
                  <a href="/api/v1/users">API: Uživatelé</a>
                  <a href="/api/v1/publications">API: DOI Publikace</a>
                </div>

                <h2>Uživatelé K217 &amp; automatické propojení s Kadi4Mat</h2>
                <div class="card">
                  <form method="POST" action="/ui/users" class="form-row">
                    <input type="text" name="username" placeholder="Username (např. mrichter)" required>
                    <input type="text" name="displayname" placeholder="Celé jméno (Martin Richter)" required>
                    <input type="email" name="email" placeholder="E-mail (martin.richter2@unob.cz)" required>
                    <input type="password" name="password" placeholder="Heslo do Kadi4Mat (povinné, min. 8 znaků)" minlength="8" required>
                    <label><input type="checkbox" name="is_sysadmin" value="1"> Sysadmin</label>
                    <button type="submit">Založit / Synchronizovat uživatele + PAT v Kadi4Mat</button>
                  </form>
                  <p style="font-size:0.88em;color:#475569;margin:0.6rem 0 0;">
                    Vytvoří uživatele v Kadi4Mat (pokud ještě neexistuje), automaticky vygeneruje API PAT token,
                    založí FAIR kolekce registrovaných projektů a promítne PAT do jejich LXC kontejnerů (nic se neukládá do Gitu).
                  </p>
                </div>
                <table><thead><tr><th>Username</th><th>Jméno</th><th>E-mail</th><th>Kadi ID</th><th>Sysadmin</th><th>PAT (náhled)</th></tr></thead>
                <tbody>{u_rows}</tbody></table>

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
            raw = self.rfile.read(length).decode("utf-8") if length > 0 else ""

            if self.path == "/ui/users":
                form = parse_qs(raw)
                username = (form.get("username") or [""])[0].strip()
                displayname = (form.get("displayname") or [username])[0].strip()
                email = (form.get("email") or [""])[0].strip()
                password = (form.get("password") or [""])[0]
                is_sysadmin = bool(form.get("is_sysadmin"))
                try:
                    res = provision_kadi_user(
                        username=username,
                        displayname=displayname,
                        email=email,
                        password=password,
                        is_sysadmin=is_sysadmin,
                    )
                    registry.upsert_user(
                        username=res["username"],
                        displayname=res["displayname"],
                        email=res["email"],
                        kadi_user_id=res["kadi_user_id"],
                        is_sysadmin=res["is_sysadmin"],
                        kadi_pat=res["kadi_pat"],
                    )
                    sync = sync_pat_and_seed_projects(res["kadi_pat"], registry.list_projects())
                    if res.get("created_user"):
                        pw_html = "<p>Uživatel byl nově založen v Kadi4Mat se zadaným heslem.</p>"
                    elif res.get("password_updated"):
                        pw_html = "<p>Uživatel už v Kadi4Mat existoval – <b>heslo bylo aktualizováno</b> na nově zadané.</p>"
                    else:
                        pw_html = "<p>Uživatel už v Kadi4Mat existoval – heslo zůstalo beze změny.</p>"
                    page = f"""<!doctype html><html lang="cs"><head><meta charset="utf-8">
                    <title>Uživatel připraven – SCTEST217</title>
                    <style>body{{font-family:system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem;}}
                    code{{background:#f1f5f9;padding:3px 7px;border-radius:4px;}}</style></head><body>
                    <h2>✅ Uživatel <code>{html.escape(res['username'])}</code> je propojen s Kadi4Mat</h2>
                    {pw_html}
                    <p><b>Vygenerovaný Kadi4Mat PAT:</b> <code>{html.escape(res['kadi_pat'])}</code></p>
                    <p><b>FAIR Core Seed:</b> {sync.get('core_seeded')} | <b>Projekty:</b> {', '.join(sync.get('projects_seeded', [])) or '—'} | <b>LXC synchronizováno:</b> {', '.join(sync.get('lxc_synced', [])) or '—'}</p>
                    <p><a href="/">← Zpět na SCTEST217 Dashboard</a></p></body></html>"""
                    self._send_html(200, page)
                except Exception as exc:
                    self._send_html(
                        500,
                        f"<!doctype html><html><body style='font-family:system-ui;max-width:760px;margin:2rem auto;'>"
                        f"<h2>Chyba při zakládání uživatele</h2><pre>{html.escape(str(exc))}</pre>"
                        f"<p><a href='/'>← Zpět</a></p></body></html>",
                    )
                return

            data = json.loads(raw or "{}")

            if self.path == "/api/v1/users":
                if not data.get("username") or not data.get("email"):
                    self._send_json(400, {"error": "Missing username or email"})
                    return
                try:
                    res = provision_kadi_user(
                        username=data["username"],
                        displayname=data.get("displayname", data["username"]),
                        email=data["email"],
                        password=data.get("password", ""),
                        is_sysadmin=bool(data.get("is_sysadmin", False)),
                    )
                    registry.upsert_user(
                        username=res["username"],
                        displayname=res["displayname"],
                        email=res["email"],
                        kadi_user_id=res["kadi_user_id"],
                        is_sysadmin=res["is_sysadmin"],
                        kadi_pat=res["kadi_pat"],
                    )
                    sync = sync_pat_and_seed_projects(res["kadi_pat"], registry.list_projects())
                    self._send_json(201, {**res, "sync": sync})
                except Exception as exc:
                    self._send_json(500, {"error": str(exc)})
                return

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
