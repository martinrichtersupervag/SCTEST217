"""SCTEST217 Core Web Dashboard & REST API (:8501).

Lehký centrální server pro správu připojených projektů, přehled jejich LXC instancí,
odkazů na Kadi4Mat / JupyterLab a historii testovacích DOI publikací ze Zenodo Sandboxu.
"""

from __future__ import annotations

import html
import json
import os
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from sctest217.config import settings
from sctest217.core_server.orchestrator_ui import (
    render_config_page,
    render_run_log_page,
    render_runs_history_page,
    render_runs_page,
    render_targets_page,
)
from sctest217.core_server.pages import (
    export_project_runs,
    render_compare_page,
    render_dashboard_page,
    render_project_detail_page,
    render_users_page,
)
from sctest217.core_server.publish_pages import (
    assemble_and_optionally_publish,
    extract_header_from_form,
    increment_version,
    list_project_jupyter_notebooks,
    list_project_kadi_records,
    render_publish_page,
)
from sctest217.core_server.rdm_pages import (
    jupyter_project_url,
    render_jupyter_analysis_panel,
    render_new_project_page,
    render_upload_dataset_page,
)
from sctest217.core_server.service_proxy import (
    probe_run_services,
    proxy_http_request,
    render_run_services_hub,
)
from sctest217.core_server.transfer_pages import render_transfer_page
from sctest217.core_server.tutorials import (
    render_tutorial_detail,
    render_tutorials_index,
    resolve_media_file,
)
from sctest217.kadi.user_provisioner import provision_kadi_user, sync_pat_and_seed_projects
from sctest217.orchestrator.runner import TestRunOrchestrator
from sctest217.orchestrator.ssh_bootstrap import (
    bootstrap_target_ssh,
    get_public_key,
    probe_target_ssh,
)
from sctest217.registry import ProjectRegistry


def make_core_handler(
    registry: ProjectRegistry,
    orchestrator: TestRunOrchestrator | None = None,
    zenodo_url: str | None = None,
):
    orch = orchestrator or TestRunOrchestrator(
        registry=registry,
        work_root=Path(os.environ.get("SCTEST217_RUNS_DIR", "/var/lib/sctest217/runs")),
        testbed_repo_dir=os.environ.get("SCTEST217_TESTBED_DIR"),
        dry_run=os.environ.get("SCTEST217_ORCH_DRY_RUN", "0") == "1",
    )
    orch.start_scheduler()
    eff_zenodo_url = (zenodo_url or os.environ.get("SCTEST217_ZENODO_URL") or settings.zenodo_url).rstrip("/")
    pubs_archive_dir = registry.db_path.parent / "publications"

    class CoreHandler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _send_redirect(self, location: str) -> None:
            self.send_response(303)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()

        def _send_html(self, code: int, page: str) -> None:
            body = page.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _try_handle_run_proxy(self, method: str, req_body: bytes = b"") -> bool:
            parsed = urlparse(self.path)
            if not (parsed.path.startswith("/runs/") and "/proxy/" in parsed.path):
                return False
            tail = parsed.path[len("/runs/") :]
            rid_part, _, after_proxy = tail.partition("/proxy/")
            rid = unquote(rid_part.strip("/"))
            ep_id, sep, rest_sub = after_proxy.partition("/")
            ep_id = unquote(ep_id.strip())
            if not rid or not ep_id:
                self._send_json(400, {"error": "Invalid proxy path"})
                return True
            run = registry.get_test_run(rid)
            if not run:
                self._send_json(404, {"error": f"Run '{rid}' not found"})
                return True
            endpoints = orch.get_run_web_endpoints(run)
            ep = next((e for e in endpoints if e.get("id") == ep_id), None)
            if not ep:
                self._send_json(404, {"error": f"Service endpoint '{ep_id}' is not defined in testbed.yml"})
                return True
            if ep.get("kind") in ("platform", "external"):
                self._send_redirect(str(ep.get("resolved_url") or "/runs"))
                return True
            proxy_prefix = f"/runs/{quote(rid, safe='')}/proxy/{quote(ep_id, safe='')}"
            if not sep and (ep.get("path") or "/") == "/" and method.upper() in ("GET", "HEAD"):
                redir = f"{proxy_prefix}/" + (f"?{parsed.query}" if parsed.query else "")
                self._send_redirect(redir)
                return True
            subpath = ("/" + rest_sub) if sep else (ep.get("path") or "/")
            is_live = (
                str(run.get("state") or "") in {"ISOLATING", "RUNNING", "COLLECTING"}
                and (ep.get("kind") != "tunnel" or orch.has_open_tunnel(rid))
            )
            status, out_hdrs, out_body = proxy_http_request(
                endpoint=ep,
                method=method,
                subpath=subpath,
                query_string=parsed.query,
                req_headers=list(self.headers.items()),
                req_body=req_body,
                proxy_prefix=proxy_prefix,
                is_run_active=is_live,
            )
            self.send_response(status)
            for hk, hv in out_hdrs:
                self.send_header(hk, hv)
            self.send_header("Content-Length", str(len(out_body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if method.upper() != "HEAD":
                self.wfile.write(out_body)
            return True

        def do_HEAD(self) -> None:
            if self._try_handle_run_proxy("HEAD"):
                return
            self.send_response(404)
            self.send_header("Connection", "close")
            self.end_headers()

        def do_GET(self) -> None:
            if self._try_handle_run_proxy("GET"):
                return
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

            if self.path == "/api/v1/environments":
                self._send_json(200, registry.list_environments())
                return

            if self.path.startswith("/api/v1/targets/") and self.path.endswith("/bootstrap"):
                tid = self.path[len("/api/v1/targets/") : -len("/bootstrap")].strip("/")
                t = registry.get_target(tid)
                if not t:
                    self._send_json(404, {"error": "Target not found"})
                    return
                try:
                    res = bootstrap_target_ssh(
                        mgmt_ip=t["mgmt_ip"],
                        password=str(data.get("password", "")),
                        ssh_user=t.get("ssh_user", "root"),
                        ssh_port=int(t.get("ssh_port", 22) or 22),
                    )
                    now = datetime.now(timezone.utc).isoformat()
                    if res.get("ok"):
                        registry.upsert_target(
                            target_id=tid,
                            mgmt_ip=t["mgmt_ip"],
                            site_profile=t["site_profile"],
                            target_type=res.get("target_type", t["target_type"]),
                            ssh_user=t.get("ssh_user", "root"),
                            ssh_port=int(t.get("ssh_port", 22) or 22),
                            ssh_status="READY",
                            ssh_checked_at=now,
                            os_info=res.get("os_info", ""),
                            dds_ip=t.get("dds_ip", ""),
                            dds_iface=res.get("dds_iface") or t.get("dds_iface", "eth0"),
                            arch=res.get("arch", t["arch"]),
                            cpu_cores=int(res.get("cpu_cores", t["cpu_cores"])),
                            ram_total_mb=int(res.get("ram_total_mb") or t["ram_total_mb"]),
                            disk_total_gb=float(res.get("disk_total_gb") or t.get("disk_total_gb", 250.0)),
                            disk_free_gb=float(res.get("disk_free_gb") or t["disk_free_gb"]),
                        )
                    self._send_json(200 if res.get("ok") else 400, res)
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if self.path.startswith("/api/v1/targets/") and self.path.endswith("/probe"):
                tid = self.path[len("/api/v1/targets/") : -len("/probe")].strip("/")
                t = registry.get_target(tid)
                if not t:
                    self._send_json(404, {"error": "Target not found"})
                    return
                res = probe_target_ssh(
                    mgmt_ip=t["mgmt_ip"],
                    ssh_user=t.get("ssh_user", "root"),
                    ssh_port=int(t.get("ssh_port", 22) or 22),
                )
                now = datetime.now(timezone.utc).isoformat()
                if res.get("ok"):
                    registry.upsert_target(
                        target_id=tid,
                        mgmt_ip=t["mgmt_ip"],
                        site_profile=t["site_profile"],
                        target_type=res.get("target_type", t["target_type"]),
                        ssh_user=t.get("ssh_user", "root"),
                        ssh_port=int(t.get("ssh_port", 22) or 22),
                        ssh_status="READY",
                        ssh_checked_at=now,
                        os_info=res.get("os_info", ""),
                        dds_ip=t.get("dds_ip", ""),
                        dds_iface=t.get("dds_iface", "eth0"),
                        arch=res.get("arch", t["arch"]),
                        cpu_cores=int(res.get("cpu_cores", t["cpu_cores"])),
                        ram_total_mb=int(res.get("ram_total_mb") or t["ram_total_mb"]),
                        disk_total_gb=float(t.get("disk_total_gb", 250.0)),
                        disk_free_gb=float(res.get("disk_free_gb") or t["disk_free_gb"]),
                    )
                self._send_json(200 if res.get("ok") else 400, res)
                return

            if self.path == "/api/v1/targets":
                self._send_json(200, registry.list_targets())
                return

            if self.path.startswith("/api/v1/runs/") and self.path.endswith("/stop"):
                rid = self.path[len("/api/v1/runs/") : -len("/stop")].strip("/")
                ok = orch.request_stop(rid)
                self._send_json(200 if ok else 404, {"stopped": ok, "run_id": rid})
                return

            if self.path.startswith("/api/v1/runs/") and urlparse(self.path).path.endswith("/services/status"):
                p_only = urlparse(self.path).path
                rid = unquote(p_only[len("/api/v1/runs/") : -len("/services/status")].strip("/"))
                run = registry.get_test_run(rid)
                if not run:
                    self._send_json(404, {"error": "Run not found"})
                    return
                eps = orch.get_run_web_endpoints(run)
                statuses = probe_run_services(run, eps, is_tunnel_open=orch.has_open_tunnel(rid))
                self._send_json(200, {"run_id": rid, "run_state": run.get("state"), "services": statuses})
                return

            if self.path.startswith("/api/v1/runs/") and urlparse(self.path).path.endswith("/services"):
                p_only = urlparse(self.path).path
                rid = unquote(p_only[len("/api/v1/runs/") : -len("/services")].strip("/"))
                run = registry.get_test_run(rid)
                if not run:
                    self._send_json(404, {"error": "Run not found"})
                    return
                self._send_json(
                    200,
                    {"run_id": rid, "run_state": run.get("state"), "endpoints": orch.get_run_web_endpoints(run)},
                )
                return

            if self.path == "/api/v1/runs":
                self._send_json(200, registry.list_test_runs())
                return

            if self.path.startswith("/api/v1/runs/"):
                rid = self.path.split("/api/v1/runs/", 1)[1].strip("/")
                run = registry.get_test_run(rid)
                self._send_json(200 if run else 404, run or {"error": "Run not found"})
                return

            if self.path == "/config" or self.path.startswith("/config?"):
                q = parse_qs(urlparse(self.path).query)
                edit_id = (q.get("edit") or [""])[0].strip()
                edit_env = registry.get_environment(edit_id) if edit_id else None
                self._send_html(
                    200,
                    render_config_page(
                        environments=registry.list_environments(),
                        targets=registry.list_targets(),
                        edit_env=edit_env,
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                    ),
                )
                return

            if self.path == "/api/v1/ssh/pubkey":
                self._send_json(200, {"public_key": get_public_key()})
                return

            if self.path == "/targets" or self.path.startswith("/targets?"):
                try:
                    pk = get_public_key()
                except Exception:
                    pk = ""
                self._send_html(
                    200,
                    render_targets_page(
                        targets=registry.list_targets(),
                        environments=registry.list_environments(),
                        orchestrator_pubkey=pk,
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                    ),
                )
                return

            if self.path == "/runs/history" or self.path.startswith("/runs/history?"):
                self._send_html(200, render_runs_history_page(registry.list_test_runs()))
                return

            if self.path.startswith("/runs/") and urlparse(self.path).path.endswith("/services"):
                p_only = urlparse(self.path).path
                rid = unquote(p_only[len("/runs/") : -len("/services")].strip("/"))
                run = registry.get_test_run(rid)
                if not run:
                    self._send_json(404, {"error": "Run not found"})
                    return
                eps = orch.get_run_web_endpoints(run)
                self._send_html(
                    200,
                    render_run_services_hub(
                        run=run,
                        endpoints=eps,
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                    ),
                )
                return

            if self.path.startswith("/runs/") and self.path.endswith("/log"):
                rid = self.path[len("/runs/") : -len("/log")].strip("/")
                run = registry.get_test_run(rid)
                if not run:
                    self._send_json(404, {"error": "Run not found"})
                    return
                bdir = orch.work_root / rid / "bundle"
                self._send_html(200, render_run_log_page(run, bundle_dir=bdir))
                return

            if self.path.startswith("/api/v1/repo/branches"):
                from sctest217.orchestrator.project_contract import list_repo_branches

                q = parse_qs(urlparse(self.path).query)
                url = (q.get("url") or [""])[0].strip()
                if not url:
                    projs = registry.list_projects()
                    url = next((str(p.get("repo_url") or "").strip() for p in projs if p.get("repo_url")), "")
                self._send_json(200, {"url": url, "branches": list_repo_branches(url)})
                return

            if self.path == "/runs" or self.path.startswith("/runs?"):
                q = parse_qs(urlparse(self.path).query)
                clone_id = (q.get("clone") or [""])[0].strip()
                msg = (q.get("msg") or [""])[0].strip()
                clone_run = registry.get_test_run(clone_id) if clone_id else None
                self._send_html(
                    200,
                    render_runs_page(
                        runs=registry.list_test_runs(),
                        targets=registry.list_targets(),
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                        environments=registry.list_environments(),
                        clone_run=clone_run,
                        message=msg,
                    ),
                )
                return

            if self.path == "/tutorials" or self.path == "/tutorials/" or self.path == "/guide":
                self._send_html(
                    200,
                    render_tutorials_index(
                        settings.kadi_host,
                        settings.zenodo_url,
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                    ),
                )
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
                page = render_tutorial_detail(
                    mod_id,
                    settings.kadi_host,
                    settings.zenodo_url,
                    projects=registry.list_projects(),
                    users=registry.list_users(),
                )
                if page:
                    self._send_html(200, page)
                else:
                    self._send_json(404, {"error": "Tutorial module not found"})
                return

            if self.path == "/users" or self.path.startswith("/users?"):
                q = parse_qs(urlparse(self.path).query)
                msg = (q.get("msg") or [""])[0].strip()
                self._send_html(
                    200,
                    render_users_page(
                        users=registry.list_users(),
                        projects=registry.list_projects(),
                        toast_message=msg,
                    ),
                )
                return

            if self.path == "/transfer" or self.path.startswith("/transfer?"):
                q = parse_qs(urlparse(self.path).query)
                msg = (q.get("msg") or [""])[0].strip()
                req_pid = (q.get("project") or [""])[0].strip()
                all_projects = registry.list_projects()
                all_users = registry.list_users()

                cookie_pid = ""
                raw_cookie = self.headers.get("Cookie", "")
                for chunk in raw_cookie.split(";"):
                    k_v = chunk.strip().split("=", 1)
                    if len(k_v) == 2 and k_v[0].strip() == "sctest_project":
                        cookie_pid = unquote(k_v[1].strip())
                        break

                eff_pid = req_pid or cookie_pid
                sel_proj = registry.get_project(eff_pid) if eff_pid else None
                if not sel_proj and all_projects:
                    sel_proj = all_projects[0]
                sel_pid = str(sel_proj["project_id"]) if sel_proj else ""
                active_pat = next((u.get("kadi_pat") for u in all_users if u.get("kadi_pat")), None)

                kadi_counts = {"00-notebooks": 0, "01-bronze": 0, "02-silver": 0, "03-gold": 0}
                if sel_pid:
                    by_l = list_project_kadi_records(sel_pid, kadi_pat=active_pat)
                    kadi_counts["01-bronze"] = len(by_l.get("bronze") or [])
                    kadi_counts["02-silver"] = len(by_l.get("silver") or [])
                    kadi_counts["03-gold"] = len(by_l.get("gold") or [])
                    try:
                        import requests as _req
                        host = settings.kadi_host.rstrip("/")
                        hdrs = {"Authorization": f"Bearer {active_pat}"} if active_pat else {}
                        rc = _req.get(f"{host}/api/collections/identifier/proj-{sel_pid}-00-notebooks", headers=hdrs, timeout=5)
                        if rc.ok:
                            rr = _req.get(f"{host}/api/collections/{rc.json()['id']}/records?per_page=100", headers=hdrs, timeout=5)
                            if rr.ok:
                                kadi_counts["00-notebooks"] = len(rr.json().get("items") or [])
                    except Exception:
                        pass
                nb_count = len(list_project_jupyter_notebooks(sel_pid)) if sel_pid else 0

                self._send_html(
                    200,
                    render_transfer_page(
                        selected_project=sel_proj,
                        projects=all_projects,
                        users=all_users,
                        kadi_counts=kadi_counts,
                        notebooks_count=nb_count,
                        toast_message=msg,
                    ),
                )
                return

            if self.path.startswith("/publish/download/"):
                raw_id = urlparse(self.path).path[len("/publish/download/") :].strip("/")
                if not raw_id.isdigit():
                    self._send_json(400, {"error": "Invalid publication id"})
                    return
                pub = registry.get_publication(int(raw_id))
                if not pub or not pub.get("archive_path") or not Path(str(pub["archive_path"])).is_file():
                    self._send_json(404, {"error": "Archived RO-Crate package not found"})
                    return
                apath = Path(str(pub["archive_path"]))
                data_b = apath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", f'attachment; filename="{apath.name}"')
                self.send_header("Content-Length", str(len(data_b)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data_b)
                return

            if self.path == "/publish" or self.path.startswith("/publish?"):
                q = parse_qs(urlparse(self.path).query)
                msg = (q.get("msg") or [""])[0].strip()
                req_pid = (q.get("project") or [""])[0].strip()
                req_pub_id = (q.get("pub_id") or [""])[0].strip()
                all_projects = registry.list_projects()
                all_users = registry.list_users()

                # Pokud není ?project= v URL, vezmi aktivní projekt z pravého horního menu (cookie sctest_project)
                cookie_pid = ""
                raw_cookie = self.headers.get("Cookie", "")
                for chunk in raw_cookie.split(";"):
                    k_v = chunk.strip().split("=", 1)
                    if len(k_v) == 2 and k_v[0].strip() == "sctest_project":
                        cookie_pid = unquote(k_v[1].strip())
                        break

                eff_pid = req_pid or cookie_pid
                sel_proj = registry.get_project(eff_pid) if eff_pid else None
                if not sel_proj and all_projects:
                    sel_proj = all_projects[0]
                sel_pid = str(sel_proj["project_id"]) if sel_proj else ""
                active_pat = next((u.get("kadi_pat") for u in all_users if u.get("kadi_pat")), None)
                kadi_by_layer = list_project_kadi_records(sel_pid, kadi_pat=active_pat) if sel_pid else {"gold": [], "silver": [], "bronze": []}
                nbs_info = list_project_jupyter_notebooks(sel_pid) if sel_pid else []
                highlighted = registry.get_publication(int(req_pub_id)) if req_pub_id.isdigit() else None

                kadi_raw = os.environ.get("SCTEST217_KADI_HOST", settings.kadi_host).rstrip("/")
                kadi_ip = kadi_raw.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
                zen_pub_url = f"https://{kadi_ip}:8443"

                self._send_html(
                    200,
                    render_publish_page(
                        selected_project=sel_proj,
                        projects=all_projects,
                        users=all_users,
                        kadi_records_by_layer=kadi_by_layer,
                        notebooks=nbs_info,
                        publications=registry.list_publications(),
                        highlighted_pub=highlighted,
                        zenodo_public_url=zen_pub_url,
                        toast_message=msg,
                    ),
                )
                return

            if self.path == "/compare" or self.path.startswith("/compare?"):
                q = parse_qs(urlparse(self.path).query)
                selected = [x.strip() for x in (q.get("runs") or []) if x.strip()]
                self._send_html(
                    200,
                    render_compare_page(
                        runs=registry.list_test_runs(limit=100),
                        selected_ids=selected,
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                        runs_root=orch.work_root,
                    ),
                )
                return

            if self.path == "/projects/new" or self.path.startswith("/projects/new?"):
                q = parse_qs(urlparse(self.path).query)
                msg = (q.get("msg") or [""])[0].strip()
                self._send_html(
                    200,
                    render_new_project_page(
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                        toast_message=msg,
                    ),
                )
                return

            if self.path.startswith("/projects/") and urlparse(self.path).path.endswith("/upload"):
                parsed = urlparse(self.path)
                pid = parsed.path[len("/projects/") : -len("/upload")].strip("/")
                project = registry.get_project(pid)
                if not project:
                    self._send_json(404, {"error": f"Project '{pid}' not found"})
                    return
                q = parse_qs(parsed.query)
                msg = (q.get("msg") or [""])[0].strip()
                self._send_html(
                    200,
                    render_upload_dataset_page(
                        project=project,
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                        toast_message=msg,
                    ),
                )
                return

            if self.path.startswith("/projects/"):
                parsed = urlparse(self.path)
                pid = parsed.path[len("/projects/") :].strip("/")
                project = registry.get_project(pid)
                if not project:
                    self._send_json(404, {"error": f"Project '{pid}' not found"})
                    return
                q = parse_qs(parsed.query)
                msg = (q.get("msg") or [""])[0].strip()
                f_ref = (q.get("repo_ref") or [""])[0].strip()
                f_5g = (q.get("profile") or [""])[0].strip()
                f_verdict = (q.get("verdict") or [""])[0].strip()
                exp_fmt = (q.get("export") or [""])[0].strip().lower()
                all_runs = registry.list_test_runs(limit=200)
                if exp_fmt in ("csv", "md"):
                    proj_runs = [
                        r for r in all_runs
                        if r.get("project_id") == pid
                        and (not f_ref or str(r.get("repo_ref") or "") == f_ref)
                        and (not f_5g or str(r.get("network_5g_profile") or "") == f_5g)
                        and (not f_verdict or str(r.get("compliance_verdict") or "") == f_verdict)
                    ]
                    payload, ctype = export_project_runs(pid, proj_runs, orch.work_root, fmt=exp_fmt)
                    body_bytes = payload.encode("utf-8")
                    ext = "md" if exp_fmt == "md" else "csv"
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Disposition", f'attachment; filename="{pid}_runs.{ext}"')
                    self.send_header("Content-Length", str(len(body_bytes)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body_bytes)
                    return
                # Načti notebooky z CT 315 a Kadi4Mat záznamy projektu pro panel analýz
                nbs = [x["name"] for x in list_project_jupyter_notebooks(pid)]
                b_recs: list[dict[str, Any]] = []
                s_recs: list[dict[str, Any]] = []
                try:
                    from sctest217.sdk.client import TestbedClient
                    active_pat = next((u.get("kadi_pat") for u in registry.list_users() if u.get("kadi_pat")), None)
                    tb = TestbedClient(project_id=pid, kadi_pat=active_pat) if active_pat else TestbedClient(project_id=pid)
                    b_recs = tb.list_records(layer="bronze", per_page=50)
                    s_recs = tb.list_records(layer="silver", per_page=50)
                except Exception:
                    pass
                j_panel = render_jupyter_analysis_panel(project, nbs, b_recs, s_recs)
                self._send_html(
                    200,
                    render_project_detail_page(
                        project=project,
                        runs=all_runs,
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                        runs_root=orch.work_root,
                        filters={"repo_ref": f_ref, "profile": f_5g, "verdict": f_verdict},
                        toast_message=msg,
                        jupyter_panel_html=j_panel,
                    ),
                )
                return

            if self.path == "/" or self.path.startswith("/?"):
                q = parse_qs(urlparse(self.path).query)
                msg = (q.get("msg") or [""])[0].strip()
                self._send_html(
                    200,
                    render_dashboard_page(
                        projects=registry.list_projects(),
                        runs=registry.list_test_runs(limit=100),
                        pubs=registry.list_publications(),
                        users=registry.list_users(),
                        kadi_host=settings.kadi_host,
                        zenodo_url=settings.zenodo_url,
                        toast_message=msg,
                    ),
                )
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_bytes = self.rfile.read(length) if length > 0 else b""
            if self._try_handle_run_proxy("POST", raw_bytes):
                return

            if self.path == "/ui/transfer/export":
                form = parse_qs(raw_bytes.decode("utf-8", errors="replace"))
                pid = ((form.get("project_id") or [""])[0] or "").strip()
                proj = registry.get_project(pid)
                if not proj:
                    self._send_redirect("/transfer?msg=" + quote("Vyber platný projekt k exportu."))
                    return
                layers = [x.strip() for x in (form.get("layers") or []) if x.strip()] or ["00-notebooks", "01-bronze", "02-silver", "03-gold"]
                inc_nbs = bool(form.get("include_notebooks"))
                active_pat = next((u.get("kadi_pat") for u in registry.list_users() if u.get("kadi_pat")), None)
                try:
                    import tempfile
                    from sctest217.kadi.transfer import export_project_bundle

                    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                    with tempfile.TemporaryDirectory(prefix="sctest_exp_") as td:
                        out_zip = Path(td) / f"{pid}_transfer_{ts}.zip"
                        info = export_project_bundle(
                            project=proj,
                            output_zip=out_zip,
                            kadi_host=settings.kadi_host,
                            kadi_pat=active_pat or settings.kadi_pat,
                            layers=layers,
                            include_notebooks=inc_nbs,
                        )
                        data_b = out_zip.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", f'attachment; filename="{info["archive_name"]}"')
                    self.send_header("Content-Length", str(len(data_b)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(data_b)
                except Exception as exc:
                    self._send_redirect(f"/transfer?project={quote(pid)}&msg=" + quote(f"Chyba exportu: {exc}"))
                return

            if self.path == "/ui/transfer/import":
                import tempfile
                from email import policy as _ep
                from email.parser import BytesParser
                from sctest217.kadi.transfer import download_bundle_from_url, import_project_bundle

                ctype = self.headers.get("Content-Type", "")
                fields: dict[str, list[str]] = {}
                uploaded_zip: bytes | None = None
                if "multipart/form-data" in ctype.lower():
                    msg_obj = BytesParser(policy=_ep.default).parsebytes(
                        f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + raw_bytes
                    )
                    for part in msg_obj.iter_parts():
                        name = part.get_param("name", header="Content-Disposition")
                        fname = part.get_filename()
                        if not name:
                            continue
                        payload = part.get_payload(decode=True) or b""
                        if fname and payload:
                            uploaded_zip = payload
                        else:
                            fields.setdefault(name, []).append(payload.decode("utf-8", errors="replace"))
                else:
                    fields = parse_qs(raw_bytes.decode("utf-8", errors="replace"))

                bundle_url = ((fields.get("bundle_url") or [""])[0] or "").strip()
                target_pid = ((fields.get("target_project_id") or [""])[0] or "").strip() or None
                restore_nbs = bool(fields.get("restore_notebooks"))
                active_pat = next((u.get("kadi_pat") for u in registry.list_users() if u.get("kadi_pat")), None)

                try:
                    with tempfile.TemporaryDirectory(prefix="sctest_imp_ui_") as td:
                        zpath = Path(td) / "incoming.zip"
                        if uploaded_zip:
                            zpath.write_bytes(uploaded_zip)
                        elif bundle_url:
                            download_bundle_from_url(bundle_url, zpath)
                        else:
                            raise ValueError("Zadej odkaz ke stažení (např. z Úschovna.cz) nebo nahraj .zip soubor.")

                        res = import_project_bundle(
                            bundle_zip=zpath,
                            registry=registry,
                            target_project_id=target_pid,
                            kadi_host=settings.kadi_host,
                            kadi_pat=active_pat or settings.kadi_pat,
                            restore_notebooks=restore_nbs,
                        )
                    warn = f" (varování: {len(res['errors'])})" if res["errors"] else ""
                    msg = (
                        f"Projekt '{res['project_id']}' naimportován: "
                        f"{res['records_imported']} záznamů, {res['files_imported']} souborů, "
                        f"{res['links_imported']} vazeb, {res['notebooks_imported']} notebooků{warn}."
                    )
                    self._send_redirect(f"/projects/{quote(res['project_id'])}?msg=" + quote(msg))
                except Exception as exc:
                    self._send_redirect("/transfer?msg=" + quote(f"Chyba importu: {exc}"))
                return

            if self.path == "/ui/transfer/direct":
                form = parse_qs(raw_bytes.decode("utf-8", errors="replace"))
                pid = ((form.get("project_id") or [""])[0] or "").strip()
                dst_host = ((form.get("dst_kadi_host") or [""])[0] or "").strip()
                dst_pat = ((form.get("dst_kadi_pat") or [""])[0] or "").strip()
                target_pid = ((form.get("target_project_id") or [""])[0] or "").strip() or None
                proj = registry.get_project(pid)
                if not proj or not dst_host or not dst_pat:
                    self._send_redirect(f"/transfer?project={quote(pid)}&msg=" + quote("Vyplň projekt, URL cílového Kadi4Mat a PAT token."))
                    return
                active_pat = next((u.get("kadi_pat") for u in registry.list_users() if u.get("kadi_pat")), None)
                try:
                    from sctest217.kadi.transfer import direct_transfer_project

                    res = direct_transfer_project(
                        project=proj,
                        src_kadi_host=settings.kadi_host,
                        src_kadi_pat=active_pat or settings.kadi_pat,
                        dst_kadi_host=dst_host,
                        dst_kadi_pat=dst_pat,
                        target_project_id=target_pid,
                    )
                    msg = (
                        f"Online přenos '{pid}' -> {dst_host} dokončen: "
                        f"{res['records_imported']} záznamů, {res['files_imported']} souborů, {res['links_imported']} vazeb."
                    )
                    self._send_redirect(f"/transfer?project={quote(pid)}&msg=" + quote(msg))
                except Exception as exc:
                    self._send_redirect(f"/transfer?project={quote(pid)}&msg=" + quote(f"Chyba online přenosu: {exc}"))
                return

            if self.path == "/ui/publish":
                ctype = self.headers.get("Content-Type", "")
                fields: dict[str, list[str]] = {}
                extra_uploads: list[tuple[str, bytes]] = []
                if "multipart/form-data" in ctype.lower():
                    from email import policy as _ep
                    from email.parser import BytesParser

                    msg_obj = BytesParser(policy=_ep.default).parsebytes(
                        f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + raw_bytes
                    )
                    for part in msg_obj.iter_parts():
                        name = part.get_param("name", header="Content-Disposition")
                        fname = part.get_filename()
                        if not name:
                            continue
                        payload = part.get_payload(decode=True) or b""
                        if fname:
                            if payload:
                                extra_uploads.append((Path(fname).name, payload))
                        else:
                            fields.setdefault(name, []).append(payload.decode("utf-8", errors="replace"))
                else:
                    fields = parse_qs(raw_bytes.decode("utf-8", errors="replace"))

                def _pf(k: str, d: str = "") -> str:
                    return ((fields.get(k) or [d])[0] or "").strip()

                pid = _pf("project_id")
                action = _pf("action", "publish_zenodo")
                if not pid or not registry.get_project(pid):
                    self._send_redirect("/publish?msg=" + quote("Vyber platný projekt."))
                    return

                hdr_meta = extract_header_from_form(fields, project_id=pid)
                used_version = hdr_meta["version"]
                bump_mode = hdr_meta.get("version_bump", "0.1")
                git_repo_url = _pf("git_repo_url")
                git_repo_ref = _pf("git_repo_ref", "main") or "main"

                title = hdr_meta["publication_title"] or f"{pid} Dataset"
                upload_type = hdr_meta["upload_type"]
                layer = (_pf("layer", "GOLD") or "GOLD").upper()
                kadi_recs = [x.strip() for x in (fields.get("kadi_records") or []) if x.strip()]
                nbs_sel = [x.strip() for x in (fields.get("notebooks") or []) if x.strip()]
                exp_html = bool(fields.get("export_notebooks_html"))
                inc_git = bool(fields.get("include_git_code"))
                active_pat = next((u.get("kadi_pat") for u in registry.list_users() if u.get("kadi_pat")), None)

                try:
                    res = assemble_and_optionally_publish(
                        project_id=pid,
                        title=title,
                        description=hdr_meta["publication_description"],
                        authors=hdr_meta["authors"],
                        affiliation=hdr_meta["affiliation"],
                        orcid=hdr_meta["orcid"],
                        version=used_version,
                        year=hdr_meta["year"],
                        publisher=hdr_meta["publisher"],
                        license_id=hdr_meta["license_id"],
                        keywords_raw=hdr_meta["keywords"],
                        bibtex_key=hdr_meta["bibtex_key"],
                        layer=layer,
                        upload_type=upload_type,
                        kadi_records=kadi_recs,
                        notebooks=nbs_sel,
                        export_notebooks_html=exp_html,
                        include_git_code=inc_git,
                        git_repo_url=git_repo_url,
                        git_repo_ref=git_repo_ref,
                        extra_uploads=extra_uploads,
                        output_dir=pubs_archive_dir,
                        publish_to_zenodo=(action != "export_only"),
                        kadi_pat=active_pat,
                        zenodo_url=eff_zenodo_url,
                    )
                    # Auto-inkrement verze v hlavičce projektu pro příští export/publikaci (+0.1 nebo +1)
                    next_version = increment_version(used_version, bump_mode)
                    if fields.get("save_project_header"):
                        saved_hdr = dict(hdr_meta)
                        saved_hdr["version"] = next_version
                        registry.update_project_metadata(
                            project_id=pid,
                            metadata_updates=saved_hdr,
                            repo_url=git_repo_url if git_repo_url else None,
                            repo_ref=git_repo_ref if git_repo_url else None,
                        )
                    elif bump_mode != "none":
                        registry.update_project_metadata(
                            project_id=pid,
                            metadata_updates={"version": next_version, "version_bump": bump_mode},
                        )

                    if action == "export_only":
                        apath = Path(res["archive_path"])
                        data_b = apath.read_bytes()
                        try:
                            apath.unlink()
                        except Exception:
                            pass
                        self.send_response(200)
                        self.send_header("Content-Type", "application/zip")
                        self.send_header("Content-Disposition", f'attachment; filename="{res["archive_name"]}"')
                        self.send_header("Content-Length", str(len(data_b)))
                        self.send_header("Connection", "close")
                        self.end_headers()
                        self.wfile.write(data_b)
                        return

                    pub_rec = registry.record_publication(
                        project_id=pid,
                        deposition_id=res["deposition_id"],
                        doi=res["doi"],
                        title=title,
                        layer=layer,
                        zenodo_url=res["zenodo_url"],
                        rocrate_sha256=res["archive_sha256"],
                        upload_type=upload_type,
                        version=used_version,
                        authors=hdr_meta["authors"],
                        affiliation=hdr_meta["affiliation"],
                        license_id=hdr_meta["license_id"],
                        year=hdr_meta["year"],
                        publisher=hdr_meta["publisher"],
                        bibtex_key=res["bibtex_key"],
                        archive_path=res["archive_path"],
                        manifest={
                            "kadi_records": kadi_recs,
                            "notebooks": nbs_sel,
                            "git_repo_url": git_repo_url if inc_git else "",
                            "git_repo_ref": git_repo_ref if inc_git else "",
                            "git_commit_sha": res["git_commit_sha"],
                            "bundled_arcnames": res["bundled_arcnames"],
                            "files_count": res["files_count"],
                        },
                    )
                    self._send_redirect(
                        f"/publish?project={quote(pid)}&pub_id={int(pub_rec['id'])}&msg="
                        + quote(f"Publikováno do lokálního Zenodo (v{used_version}, příští verze v{next_version})! DOI: {res['doi']}")
                    )
                except Exception as exc:
                    self._send_redirect(f"/publish?project={quote(pid)}&msg=" + quote(f"Chyba publikace/exportu: {exc}"))
                return

            if self.path.startswith("/ui/projects/") and self.path.endswith("/upload"):
                pid = self.path[len("/ui/projects/") : -len("/upload")].strip("/")
                project = registry.get_project(pid)
                if not project:
                    self._send_json(404, {"error": f"Project '{pid}' not found"})
                    return
                try:
                    import hashlib
                    import tempfile
                    from email import policy as _ep
                    from email.parser import BytesParser
                    from sctest217.kadi.project_seed import slugify as _slugify
                    from sctest217.sdk.client import TestbedClient

                    ctype = self.headers.get("Content-Type", "")
                    msg_obj = BytesParser(policy=_ep.default).parsebytes(
                        f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + raw_bytes
                    )
                    fields: dict[str, list[str]] = {}
                    uploads: list[tuple[str, bytes]] = []
                    for part in msg_obj.iter_parts():
                        name = part.get_param("name", header="Content-Disposition")
                        fname = part.get_filename()
                        if not name:
                            continue
                        payload = part.get_payload(decode=True) or b""
                        if fname:
                            uploads.append((Path(fname).name, payload))
                        else:
                            fields.setdefault(name, []).append(payload.decode("utf-8", errors="replace"))

                    def _f(k: str, d: str = "") -> str:
                        return (fields.get(k) or [d])[0].strip()

                    title = _f("title", f"{pid} dataset")
                    layer = _f("layer", "bronze").lower()
                    if layer not in ("bronze", "silver"):
                        layer = "bronze"
                    ident = _f("identifier") or _slugify(f"{pid}-{layer}-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}")[:50]
                    is_valid = bool(fields.get("is_valid"))
                    extras: list[dict[str, Any]] = [
                        {"key": "operator", "type": "str", "value": _f("operator_username", "mrichter")},
                        {"key": "is_valid", "type": "bool", "value": is_valid},
                    ]
                    if _f("sensor_model"):
                        extras.append({"key": "sensor_model", "type": "str", "value": _f("sensor_model")})
                    if _f("sampling_rate_hz"):
                        extras.append({"key": "sampling_rate_hz", "type": "float", "value": float(_f("sampling_rate_hz")), "unit": "Hz"})
                    if _f("temperature_c"):
                        extras.append({"key": "temperature_c", "type": "float", "value": float(_f("temperature_c")), "unit": "°C"})
                    if not is_valid and _f("invalid_reason"):
                        extras.append({"key": "invalid_reason", "type": "str", "value": _f("invalid_reason")})
                    if _f("extra_json"):
                        extra_parsed = json.loads(_f("extra_json"))
                        if isinstance(extra_parsed, list):
                            extras.extend(extra_parsed)
                    tags = [t.strip() for t in _f("tags").split(",") if t.strip()]

                    with tempfile.TemporaryDirectory(prefix="sctest_up_") as td:
                        tdir = Path(td)
                        saved_files: list[Path] = []
                        sums: list[str] = []
                        for fname, data_b in uploads:
                            fp = tdir / fname
                            fp.write_bytes(data_b)
                            saved_files.append(fp)
                            sums.append(f"{hashlib.sha256(data_b).hexdigest()}  {fname}")
                        if sums:
                            sum_file = tdir / "SHA256SUMS.txt"
                            sum_file.write_text("\n".join(sums) + "\n", encoding="utf-8")
                            saved_files.append(sum_file)
                        roc = {
                            "@context": "https://w3id.org/ro/crate/1.1/context",
                            "@graph": [
                                {"@id": "ro-crate-metadata.json", "@type": "CreativeWork", "about": {"@id": "./"}},
                                {
                                    "@id": "./",
                                    "@type": "Dataset",
                                    "name": title,
                                    "description": _f("description"),
                                    "author": _f("operator_username", "mrichter"),
                                    "dateCreated": datetime.now(timezone.utc).isoformat(),
                                    "hasPart": [{"@id": f.name} for f in saved_files],
                                },
                            ],
                        }
                        roc_file = tdir / "ro-crate-metadata.json"
                        roc_file.write_text(json.dumps(roc, indent=2, ensure_ascii=False), encoding="utf-8")
                        saved_files.append(roc_file)

                        active_pat = next((u.get("kadi_pat") for u in registry.list_users() if u.get("kadi_pat")), None)
                        tb = TestbedClient(project_id=pid, kadi_pat=active_pat) if active_pat else TestbedClient(project_id=pid)
                        if layer == "silver":
                            tb.save_silver(files=saved_files, identifier=ident, title=title, extras=extras, tags=tags, description=_f("description"))
                        else:
                            tb.upload_bronze(files=saved_files, identifier=ident, title=title, extras=extras, tags=tags, description=_f("description"))

                    self._send_redirect(f"/projects/{quote(pid)}?msg={quote(f'Nahráno do Kadi4Mat ({layer}): {ident} ({len(uploads)} souborů + SHA256 + RO-Crate).')}")
                except Exception as exc:
                    self._send_redirect(f"/projects/{quote(pid)}/upload?msg={quote(f'Chyba uploadu: {exc}')}")
                return

            raw = raw_bytes.decode("utf-8")

            if self.path == "/ui/projects/new":
                form = parse_qs(raw)
                pid = (form.get("project_id") or [""])[0].strip().lower()
                title = (form.get("title") or [pid])[0].strip()
                profile = (form.get("profile") or ["external_rdm"])[0].strip()
                desc = (form.get("description") or [""])[0].strip()
                repo_url = (form.get("repo_url") or [""])[0].strip()
                repo_ref = (form.get("repo_ref") or ["main"])[0].strip()
                if not pid:
                    self._send_redirect("/projects/new?msg=" + quote("Chybí ID projektu."))
                    return
                hdr_meta = extract_header_from_form(form, project_id=pid)
                if not hdr_meta.get("publication_title"):
                    hdr_meta["publication_title"] = title
                registry.upsert_project(
                    project_id=pid,
                    title=title,
                    description=desc,
                    profile=profile,
                    jupyter_url=jupyter_project_url(pid),
                    repo_url=repo_url,
                    repo_ref=repo_ref,
                    metadata=hdr_meta,
                )
                notes = [f"Projekt '{pid}' zaregistrován."]
                if form.get("seed_kadi"):
                    try:
                        from sctest217.kadi.client import KadiTestbedClient
                        from sctest217.kadi.project_seed import seed_project
                        active_pat = next((u.get("kadi_pat") for u in registry.list_users() if u.get("kadi_pat")), None)
                        kc = KadiTestbedClient(pat=active_pat) if active_pat else KadiTestbedClient()
                        seed_project(kc, project_id=pid, title=title, description=desc)
                        notes.append("Kadi4Mat kolekce založeny.")
                    except Exception as exc:
                        notes.append(f"Kadi seed varování: {exc}")
                if form.get("init_workspace"):
                    try:
                        import subprocess as _sp
                        jip = os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244")
                        _sp.run(
                            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", "-o", "StrictHostKeyChecking=no", f"root@{jip}", f"mkdir -p /workspace/{pid}/notebooks /workspace/{pid}/data"],
                            timeout=6, check=False, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
                        )
                        notes.append("JupyterLab složka připravena.")
                    except Exception:
                        pass
                self._send_redirect(f"/projects/{quote(pid)}?msg={quote(' '.join(notes))}")
                return

            if self.path.startswith("/ui/projects/") and self.path.endswith("/metadata"):
                pid = self.path[len("/ui/projects/") : -len("/metadata")].strip("/")
                if not registry.get_project(pid):
                    self._send_json(404, {"error": f"Project '{pid}' not found"})
                    return
                form = parse_qs(raw)
                hdr_meta = extract_header_from_form(form, project_id=pid)
                repo_url = (form.get("repo_url") or [""])[0].strip()
                repo_ref = (form.get("repo_ref") or ["main"])[0].strip()
                registry.update_project_metadata(
                    project_id=pid,
                    metadata_updates=hdr_meta,
                    repo_url=repo_url,
                    repo_ref=repo_ref,
                )
                self._send_redirect(f"/projects/{quote(pid)}?msg=" + quote(f"Publikační hlavička projektu '{pid}' uložena."))
                return

            if self.path.startswith("/ui/projects/") and self.path.endswith("/analyze"):
                pid = self.path[len("/ui/projects/") : -len("/analyze")].strip("/")
                form = parse_qs(raw)
                nb_name = Path((form.get("notebook_path") or [""])[0].strip()).name
                out_layer = (form.get("output_layer") or ["silver"])[0].strip().lower()
                out_title = (form.get("output_title") or [f"{pid} analysis"])[0].strip()
                out_id = (form.get("output_identifier") or [""])[0].strip() or f"{pid}-{out_layer[:4]}-{datetime.now(timezone.utc).strftime('%m%d%H%M%S')}"[:50]
                in_recs = [x.strip() for x in (form.get("input_records") or []) if x.strip()]
                params_raw = (form.get("params_json") or ["{}"])[0].strip() or "{}"
                if not nb_name.endswith(".ipynb"):
                    self._send_redirect(f"/projects/{quote(pid)}?msg={quote('Vyber platný .ipynb notebook.')}")
                    return
                try:
                    import subprocess as _sp
                    params = json.loads(params_raw)
                    if not isinstance(params, dict):
                        params = {}
                    params.update({
                        "PROJECT_ID": pid,
                        "INPUT_RECORDS": in_recs,
                        "OUTPUT_LAYER": out_layer,
                        "OUTPUT_IDENTIFIER": out_id,
                        "OUTPUT_TITLE": out_title,
                    })
                    jip = os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244")
                    remote_py = (
                        f"set -e; cd /workspace/{pid}; "
                        f"OUT_NB=notebooks/executed_{out_id}_{nb_name}; "
                        f"/opt/sctest217/.venv/bin/papermill 'notebooks/{nb_name}' \"$OUT_NB\" "
                        f"-p PROJECT_ID '{pid}' -p OUTPUT_LAYER '{out_layer}' -p OUTPUT_IDENTIFIER '{out_id}' "
                        f"|| /opt/sctest217/.venv/bin/jupyter nbconvert --to notebook --execute --output \"$OUT_NB\" 'notebooks/{nb_name}'; "
                        f"/opt/sctest217/.venv/bin/python -c \""
                        f"from sctest217 import TestbedClient; "
                        f"tb = TestbedClient(project_id='{pid}'); "
                        f"fn = tb.save_gold if '{out_layer}'=='gold' else tb.save_silver; "
                        f"fn(identifier='{out_id}', title={json.dumps(out_title)}, derived_from={json.dumps(in_recs)}, notebook_path='$OUT_NB')"
                        f"\""
                    )
                    res = _sp.run(
                        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=no", f"root@{jip}", remote_py],
                        capture_output=True, text=True, timeout=300,
                    )
                    if res.returncode == 0:
                        self._send_redirect(f"/projects/{quote(pid)}?msg={quote(f'Analýza dokončena a uložena do {out_layer}: {out_id} (+ executed .ipynb & .html).')}")
                    else:
                        err = (res.stderr or res.stdout or "neznámá chyba")[-260:]
                        self._send_redirect(f"/projects/{quote(pid)}?msg={quote(f'Analýza selhala: {err}')}")
                except Exception as exc:
                    self._send_redirect(f"/projects/{quote(pid)}?msg={quote(f'Chyba spuštění analýzy: {exc}')}")
                return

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

            if self.path == "/ui/config":
                form = parse_qs(raw)
                eid = (form.get("env_id") or [""])[0].strip()
                ename = (form.get("name") or [""])[0].strip()
                if not eid or not ename:
                    self._send_html(
                        400,
                        render_config_page(
                            registry.list_environments(),
                            registry.list_targets(),
                            message="Chybí ID prostředí nebo název sestavy.",
                            projects=registry.list_projects(),
                            users=registry.list_users(),
                        ),
                    )
                    return
                mgmt_cidr_clean = (form.get("mgmt_cidr") or [""])[0].strip().replace("./", "/")
                dds_cidr_clean = ((form.get("internal_dds_base_cidr") or ["192.168.20.0/24"])[0].strip() or "192.168.20.0/24").replace("./", "/")
                registry.upsert_environment(
                    env_id=eid,
                    name=ename,
                    description=(form.get("description") or [""])[0].strip(),
                    mgmt_cidr=mgmt_cidr_clean,
                    internal_dds_base_cidr=dds_cidr_clean,
                    connectivity_type=(form.get("connectivity_type") or ["ethernet"])[0],
                    routing_mode=(form.get("routing_mode") or ["router_nat"])[0],
                    isolation_policy=(form.get("isolation_policy") or ["strict"])[0],
                    notes=(form.get("notes") or [""])[0].strip(),
                )
                self._send_html(
                    200,
                    render_config_page(
                        registry.list_environments(),
                        registry.list_targets(),
                        message=f"Konfigurace prostředí '{eid}' byla uložena.",
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                    ),
                )
                return

            if self.path.startswith("/ui/config/") and self.path.endswith("/delete"):
                eid = self.path[len("/ui/config/") : -len("/delete")].strip("/")
                ok = registry.delete_environment(eid)
                msg = f"Prostředí '{eid}' smazáno." if ok else f"Prostředí '{eid}' nenalezeno."
                self._send_html(
                    200,
                    render_config_page(
                        registry.list_environments(),
                        registry.list_targets(),
                        message=msg,
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                    ),
                )
                return

            if self.path.startswith("/ui/targets/") and self.path.endswith("/bootstrap"):
                tid = self.path[len("/ui/targets/") : -len("/bootstrap")].strip("/")
                form = parse_qs(raw)
                pw = (form.get("password") or [""])[0]
                t = registry.get_target(tid)
                msg = ""
                if not t:
                    msg = f"Uzel '{tid}' nenalezen."
                else:
                    try:
                        res = bootstrap_target_ssh(
                            mgmt_ip=t["mgmt_ip"],
                            password=pw,
                            ssh_user=t.get("ssh_user", "root"),
                            ssh_port=int(t.get("ssh_port", 22) or 22),
                        )
                        now = datetime.now(timezone.utc).isoformat()
                        if res.get("ok"):
                            registry.upsert_target(
                                target_id=tid,
                                mgmt_ip=t["mgmt_ip"],
                                site_profile=t["site_profile"],
                                target_type=res.get("target_type", t["target_type"]),
                                ssh_user=t.get("ssh_user", "root"),
                                ssh_port=int(t.get("ssh_port", 22) or 22),
                                ssh_status="READY",
                                ssh_checked_at=now,
                                os_info=res.get("os_info", ""),
                                dds_ip=t.get("dds_ip", ""),
                                dds_iface=res.get("dds_iface") or t.get("dds_iface", "eth0"),
                                arch=res.get("arch", t["arch"]),
                                cpu_cores=int(res.get("cpu_cores", t["cpu_cores"])),
                                ram_total_mb=int(res.get("ram_total_mb") or t["ram_total_mb"]),
                                disk_total_gb=float(res.get("disk_total_gb") or t.get("disk_total_gb", 250.0)),
                                disk_free_gb=float(res.get("disk_free_gb") or t["disk_free_gb"]),
                            )
                            msg = f"✅ SSH klíč nahrán na '{tid}' ({t['mgmt_ip']}), detekován typ={res.get('target_type')}, RAM={res.get('ram_total_mb')} MB."
                        else:
                            registry.upsert_target(
                                target_id=tid,
                                mgmt_ip=t["mgmt_ip"],
                                site_profile=t["site_profile"],
                                target_type=t["target_type"],
                                ssh_user=t.get("ssh_user", "root"),
                                ssh_port=int(t.get("ssh_port", 22) or 22),
                                ssh_status=res.get("ssh_status", "ERROR"),
                                ssh_checked_at=now,
                            )
                            msg = f"❌ Nahrání SSH klíče na '{tid}' selhalo: {res.get('error', '')}"
                    except Exception as exc:
                        msg = f"❌ Chyba SSH bootstrapu: {exc}"
                try:
                    pk = get_public_key()
                except Exception:
                    pk = ""
                self._send_html(
                    200,
                    render_targets_page(
                        targets=registry.list_targets(),
                        environments=registry.list_environments(),
                        orchestrator_pubkey=pk,
                        message=msg,
                    ),
                )
                return

            if self.path.startswith("/ui/targets/") and self.path.endswith("/probe"):
                tid = self.path[len("/ui/targets/") : -len("/probe")].strip("/")
                t = registry.get_target(tid)
                msg = ""
                if not t:
                    msg = f"Uzel '{tid}' nenalezen."
                else:
                    res = probe_target_ssh(
                        mgmt_ip=t["mgmt_ip"],
                        ssh_user=t.get("ssh_user", "root"),
                        ssh_port=int(t.get("ssh_port", 22) or 22),
                    )
                    now = datetime.now(timezone.utc).isoformat()
                    if res.get("ok"):
                        registry.upsert_target(
                            target_id=tid,
                            mgmt_ip=t["mgmt_ip"],
                            site_profile=t["site_profile"],
                            target_type=res.get("target_type", t["target_type"]),
                            ssh_user=t.get("ssh_user", "root"),
                            ssh_port=int(t.get("ssh_port", 22) or 22),
                            ssh_status="READY",
                            ssh_checked_at=now,
                            os_info=res.get("os_info", ""),
                            dds_ip=t.get("dds_ip", ""),
                            dds_iface=res.get("dds_iface") or t.get("dds_iface", "eth0"),
                            arch=res.get("arch", t["arch"]),
                            cpu_cores=int(res.get("cpu_cores", t["cpu_cores"])),
                            ram_total_mb=int(res.get("ram_total_mb") or t["ram_total_mb"]),
                            disk_total_gb=float(res.get("disk_total_gb") or t.get("disk_total_gb", 250.0)),
                            disk_free_gb=float(res.get("disk_free_gb") or t["disk_free_gb"]),
                        )
                        msg = f"✅ SSH OK na '{tid}': {res.get('os_info')} ({res.get('cpu_cores')} vCPU, {res.get('ram_total_mb')} MB RAM, {res.get('disk_free_gb')} GB free)."
                    else:
                        registry.upsert_target(
                            target_id=tid,
                            mgmt_ip=t["mgmt_ip"],
                            site_profile=t["site_profile"],
                            target_type=t["target_type"],
                            ssh_user=t.get("ssh_user", "root"),
                            ssh_port=int(t.get("ssh_port", 22) or 22),
                            ssh_status="ERROR",
                            ssh_checked_at=now,
                        )
                        msg = f"❌ SSH spojení na '{tid}' selhalo: {res.get('error', '')}"
                try:
                    pk = get_public_key()
                except Exception:
                    pk = ""
                self._send_html(
                    200,
                    render_targets_page(
                        targets=registry.list_targets(),
                        environments=registry.list_environments(),
                        orchestrator_pubkey=pk,
                        message=msg,
                    ),
                )
                return

            if self.path == "/ui/targets":
                import re as _re
                form = parse_qs(raw)
                raw_tid = (form.get("target_id") or [""])[0].strip()
                mgmt_ip = (form.get("mgmt_ip") or [""])[0].strip()
                pw = (form.get("password") or [""])[0]
                ssh_user = (form.get("ssh_user") or ["root"])[0].strip() or "root"
                ssh_port = int((form.get("ssh_port") or ["22"])[0] or 22)
                site_profile = (form.get("site_profile") or ["home"])[0]
                manual_type = (form.get("target_type") or [""])[0].strip()
                manual_iface = (form.get("dds_iface") or [""])[0].strip()
                manual_cpu = (form.get("cpu_cores") or [""])[0].strip()
                manual_ram = (form.get("ram_total_mb") or [""])[0].strip()
                manual_disk = (form.get("disk_free_gb") or [""])[0].strip()
                if not mgmt_ip:
                    self._send_html(400, render_targets_page(registry.list_targets(), registry.list_environments(), message="Chybí Management IP adresa.", projects=registry.list_projects(), users=registry.list_users()))
                    return

                probe_res: Dict[str, Any] = {}
                try:
                    if pw:
                        probe_res = bootstrap_target_ssh(mgmt_ip=mgmt_ip, password=pw, ssh_user=ssh_user, ssh_port=ssh_port)
                    else:
                        probe_res = probe_target_ssh(mgmt_ip=mgmt_ip, ssh_user=ssh_user, ssh_port=ssh_port)
                except Exception as exc:
                    probe_res = {"ok": False, "ssh_status": "ERROR", "error": str(exc)}

                now = datetime.now(timezone.utc).isoformat()
                det_host = _re.sub(r"[^a-zA-Z0-9_-]+", "-", str(probe_res.get("hostname") or "").strip()).strip("-")
                tid = raw_tid or det_host or f"node-{mgmt_ip.replace('.', '-').replace(':', '-')}"

                if probe_res.get("ok"):
                    t_type = manual_type or str(probe_res.get("target_type") or "proxmox_lxc_host")
                    iface = manual_iface or str(probe_res.get("dds_iface") or "eth0")
                    arch = str(probe_res.get("arch") or (form.get("arch") or ["amd64"])[0])
                    cores = int(manual_cpu) if manual_cpu else int(probe_res.get("cpu_cores") or 4)
                    ram_mb = int(manual_ram) if manual_ram else int(probe_res.get("ram_total_mb") or 8192)
                    disk_tot = float(probe_res.get("disk_total_gb") or 250.0)
                    disk_free = float(manual_disk) if manual_disk else float(probe_res.get("disk_free_gb") or 100.0)
                    registry.upsert_target(
                        target_id=tid,
                        mgmt_ip=mgmt_ip,
                        site_profile=site_profile,
                        target_type=t_type,
                        ssh_user=ssh_user,
                        ssh_port=ssh_port,
                        ssh_status="READY",
                        ssh_checked_at=now,
                        os_info=str(probe_res.get("os_info") or ""),
                        dds_ip=(form.get("dds_ip") or [""])[0].strip(),
                        dds_iface=iface,
                        arch=arch,
                        cpu_cores=cores,
                        ram_total_mb=ram_mb,
                        disk_total_gb=disk_tot,
                        disk_free_gb=disk_free,
                    )
                    msg = f"✅ Uzel '{tid}' ({mgmt_ip}) připojen a autodetekován: {t_type}, {arch}, {cores} CPU, {ram_mb} MB RAM, {disk_free} GB volno ({iface})."
                else:
                    registry.upsert_target(
                        target_id=tid,
                        mgmt_ip=mgmt_ip,
                        site_profile=site_profile,
                        target_type=manual_type or "proxmox_lxc_host",
                        ssh_user=ssh_user,
                        ssh_port=ssh_port,
                        ssh_status=str(probe_res.get("ssh_status") or "UNCONFIGURED"),
                        ssh_checked_at=now,
                        dds_ip=(form.get("dds_ip") or [""])[0].strip(),
                        dds_iface=manual_iface or "eth0",
                        arch=(form.get("arch") or ["amd64"])[0],
                        cpu_cores=int(manual_cpu or 4),
                        ram_total_mb=int(manual_ram or 8192),
                        disk_free_gb=float(manual_disk or 100.0),
                    )
                    err_txt = str(probe_res.get("error") or "SSH klíč zatím není nahrán")
                    msg = f"⚠️ Uzel '{tid}' ({mgmt_ip}) uložen, ale autodetekce přes SSH zatím neprošla ({err_txt[:140]}). Použij 🔑 Nahrát klíč u řádku."

                try:
                    pk = get_public_key()
                except Exception:
                    pk = ""
                self._send_html(
                    200,
                    render_targets_page(
                        targets=registry.list_targets(),
                        environments=registry.list_environments(),
                        orchestrator_pubkey=pk,
                        message=msg,
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                    ),
                )
                return

            if self.path.startswith("/ui/runs/") and self.path.endswith("/stop"):
                rid = self.path[len("/ui/runs/") : -len("/stop")].strip("/")
                ok = orch.request_stop(rid)
                msg = f"Odeslán požadavek STOP pro běh '{rid}'." if ok else f"Běh '{rid}' již neběží."
                self._send_redirect(f"/runs?msg={quote(msg)}")
                return

            if self.path == "/ui/runs":
                form = parse_qs(raw)
                role_assignments = []
                for role in ("dds_nodes", "ros2_nodes", "gateway_nodes", "monitoring_nodes"):
                    tid = (form.get(f"target_{role}") or [""])[0].strip()
                    if tid:
                        role_assignments.append({"role": role, "target_id": tid})
                try:
                    policy = (form.get("teardown_policy") or ["destroy_nodes"])[0]
                    repeat_count = max(1, min(100, int((form.get("repeat_count") or ["1"])[0] or 1)))
                    scheduled_raw = (form.get("scheduled_at") or [""])[0].strip()
                    scheduled_iso = ""
                    if scheduled_raw:
                        try:
                            local_dt = datetime.fromisoformat(scheduled_raw)
                            if local_dt.tzinfo is None:
                                local_dt = local_dt.astimezone()
                            scheduled_iso = local_dt.astimezone(timezone.utc).isoformat()
                        except ValueError:
                            scheduled_iso = ""
                    created = orch.submit_batch(
                        repeat_count=repeat_count,
                        scheduled_at=scheduled_iso,
                        allow_parallel=bool(form.get("allow_parallel")),
                        project_id=(form.get("project_id") or ["5gtestbed"])[0],
                        title=(form.get("title") or ["DDS Compliance Run"])[0].strip(),
                        operator_username=(form.get("operator_username") or ["mrichter"])[0],
                        role_assignments=role_assignments,
                        site_profile=(form.get("site_profile") or ["home"])[0],
                        duration_planned_s=int((form.get("duration_planned_s") or ["60"])[0]),
                        dds_vendor=(form.get("dds_vendor") or ["CycloneDDS"])[0],
                        network_5g_profile=(form.get("network_5g_profile") or ["5QI 82 URLLC"])[0],
                        pcap_mode=(form.get("pcap_mode") or ["headers_only"])[0],
                        lightweight_ram=bool(form.get("lightweight_ram")),
                        cleanup_after=(policy == "destroy_nodes"),
                        teardown_policy=policy,
                        repo_url=(form.get("repo_url") or [""])[0].strip(),
                        repo_ref=(form.get("repo_ref") or [""])[0].strip(),
                        parent_run_id=(form.get("parent_run_id") or [""])[0].strip(),
                        description=(form.get("description") or [""])[0].strip(),
                        qos_expected={
                            "reliability": (form.get("qos_reliability") or ["RELIABLE"])[0],
                            "durability": (form.get("qos_durability") or ["TRANSIENT_LOCAL"])[0],
                        },
                    )
                    if len(created) > 1:
                        msg = f"Zařazeno {len(created)} opakovaných běhů do fronty FIFO (první: {created[0]['run_id']})."
                    else:
                        rec = created[0]
                        if scheduled_iso:
                            st_note = f"naplánován na {scheduled_raw}"
                        elif rec.get("state") == "SCHEDULED":
                            st_note = "zařazen do fronty FIFO – spustí se automaticky po dokončení běžícího testu"
                        else:
                            st_note = f"spuštěn (slot {rec['slot_id']}, {rec['bridge_name']})"
                        msg = f"Běh '{rec['run_id']}' {st_note}."
                    self._send_redirect(f"/runs?msg={quote(msg)}")
                    return
                except Exception as exc:
                    msg = f"Nelze spustit test: {exc}"
                    code = 400
                self._send_html(
                    code,
                    render_runs_page(
                        runs=registry.list_test_runs(),
                        targets=registry.list_targets(),
                        projects=registry.list_projects(),
                        users=registry.list_users(),
                        environments=registry.list_environments(),
                        message=msg,
                    ),
                )
                return

            data = json.loads(raw or "{}")

            if self.path == "/api/v1/environments":
                if not data.get("env_id") or not data.get("name"):
                    self._send_json(400, {"error": "Missing env_id or name"})
                    return
                rec = registry.upsert_environment(
                    env_id=data["env_id"],
                    name=data["name"],
                    description=data.get("description", ""),
                    mgmt_cidr=data.get("mgmt_cidr", ""),
                    internal_dds_base_cidr=data.get("internal_dds_base_cidr", "192.168.20.0/24"),
                    connectivity_type=data.get("connectivity_type", "ethernet"),
                    routing_mode=data.get("routing_mode", "router_nat"),
                    isolation_policy=data.get("isolation_policy", "strict"),
                    links=data.get("links"),
                    notes=data.get("notes", ""),
                )
                self._send_json(201, rec)
                return

            if self.path.startswith("/api/v1/targets/") and self.path.endswith("/bootstrap"):
                tid = self.path[len("/api/v1/targets/") : -len("/bootstrap")].strip("/")
                t = registry.get_target(tid)
                if not t:
                    self._send_json(404, {"error": "Target not found"})
                    return
                try:
                    res = bootstrap_target_ssh(
                        mgmt_ip=t["mgmt_ip"],
                        password=str(data.get("password", "")),
                        ssh_user=t.get("ssh_user", "root"),
                        ssh_port=int(t.get("ssh_port", 22) or 22),
                    )
                    now = datetime.now(timezone.utc).isoformat()
                    if res.get("ok"):
                        registry.upsert_target(
                            target_id=tid,
                            mgmt_ip=t["mgmt_ip"],
                            site_profile=t["site_profile"],
                            target_type=res.get("target_type", t["target_type"]),
                            ssh_user=t.get("ssh_user", "root"),
                            ssh_port=int(t.get("ssh_port", 22) or 22),
                            ssh_status="READY",
                            ssh_checked_at=now,
                            os_info=res.get("os_info", ""),
                            dds_ip=t.get("dds_ip", ""),
                            dds_iface=res.get("dds_iface") or t.get("dds_iface", "eth0"),
                            arch=res.get("arch", t["arch"]),
                            cpu_cores=int(res.get("cpu_cores", t["cpu_cores"])),
                            ram_total_mb=int(res.get("ram_total_mb") or t["ram_total_mb"]),
                            disk_total_gb=float(res.get("disk_total_gb") or t.get("disk_total_gb", 250.0)),
                            disk_free_gb=float(res.get("disk_free_gb") or t["disk_free_gb"]),
                        )
                    self._send_json(200 if res.get("ok") else 400, res)
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if self.path.startswith("/api/v1/targets/") and self.path.endswith("/probe"):
                tid = self.path[len("/api/v1/targets/") : -len("/probe")].strip("/")
                t = registry.get_target(tid)
                if not t:
                    self._send_json(404, {"error": "Target not found"})
                    return
                res = probe_target_ssh(
                    mgmt_ip=t["mgmt_ip"],
                    ssh_user=t.get("ssh_user", "root"),
                    ssh_port=int(t.get("ssh_port", 22) or 22),
                )
                now = datetime.now(timezone.utc).isoformat()
                if res.get("ok"):
                    registry.upsert_target(
                        target_id=tid,
                        mgmt_ip=t["mgmt_ip"],
                        site_profile=t["site_profile"],
                        target_type=res.get("target_type", t["target_type"]),
                        ssh_user=t.get("ssh_user", "root"),
                        ssh_port=int(t.get("ssh_port", 22) or 22),
                        ssh_status="READY",
                        ssh_checked_at=now,
                        os_info=res.get("os_info", ""),
                        dds_ip=t.get("dds_ip", ""),
                        dds_iface=t.get("dds_iface", "eth0"),
                        arch=res.get("arch", t["arch"]),
                        cpu_cores=int(res.get("cpu_cores", t["cpu_cores"])),
                        ram_total_mb=int(res.get("ram_total_mb") or t["ram_total_mb"]),
                        disk_total_gb=float(t.get("disk_total_gb", 250.0)),
                        disk_free_gb=float(res.get("disk_free_gb") or t["disk_free_gb"]),
                    )
                self._send_json(200 if res.get("ok") else 400, res)
                return

            if self.path == "/api/v1/targets":
                if not data.get("target_id") or not data.get("mgmt_ip"):
                    self._send_json(400, {"error": "Missing target_id or mgmt_ip"})
                    return
                rec = registry.upsert_target(
                    target_id=data["target_id"],
                    mgmt_ip=data["mgmt_ip"],
                    site_profile=data.get("site_profile", "home"),
                    target_type=data.get("target_type", "proxmox_lxc_host"),
                    ssh_user=data.get("ssh_user", "root"),
                    dds_ip=data.get("dds_ip", ""),
                    dds_iface=data.get("dds_iface", "eth0"),
                    arch=data.get("arch", "amd64"),
                    cpu_cores=int(data.get("cpu_cores", 4)),
                    ram_total_mb=int(data.get("ram_total_mb", 8192)),
                    disk_total_gb=float(data.get("disk_total_gb", 250.0)),
                    disk_free_gb=float(data.get("disk_free_gb", 100.0)),
                    capabilities=data.get("capabilities"),
                    notes=data.get("notes", ""),
                )
                self._send_json(201, rec)
                return

            if self.path == "/api/v1/preflight":
                pf = orch.preflight(
                    role_assignments=data.get("role_assignments", []),
                    duration_planned_s=int(data.get("duration_planned_s", 60)),
                    pcap_mode=data.get("pcap_mode", "headers_only"),
                    lightweight_ram=bool(data.get("lightweight_ram", False)),
                    kadi_free_disk_gb=data.get("kadi_free_disk_gb"),
                )
                self._send_json(200, pf)
                return

            if self.path.startswith("/api/v1/runs/") and self.path.endswith("/stop"):
                rid = self.path[len("/api/v1/runs/") : -len("/stop")].strip("/")
                ok = orch.request_stop(rid)
                self._send_json(200 if ok else 404, {"stopped": ok, "run_id": rid})
                return

            if self.path.startswith("/api/v1/runs/") and self.path.endswith("/clone"):
                rid = self.path[len("/api/v1/runs/") : -len("/clone")].strip("/")
                try:
                    rec = orch.clone_run(
                        source_run_id=rid,
                        new_title=str(data.get("title", "")).strip(),
                        operator_username=data.get("operator_username"),
                        async_exec=bool(data.get("async_exec", True)),
                    )
                    self._send_json(201, rec)
                except KeyError as exc:
                    self._send_json(404, {"error": str(exc)})
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if self.path == "/api/v1/runs":
                if not data.get("project_id") or not data.get("title"):
                    self._send_json(400, {"error": "Missing project_id or title"})
                    return
                try:
                    if bool(data.get("async_exec", True)):
                        rec = orch.submit_batch(
                            repeat_count=int(data.get("repeat_count", 1) or 1),
                            scheduled_at=str(data.get("scheduled_at", "")),
                            allow_parallel=bool(data.get("allow_parallel", False)),
                            project_id=data["project_id"],
                            title=data["title"],
                            operator_username=data.get("operator_username", "mrichter"),
                            role_assignments=data.get("role_assignments", []),
                            site_profile=data.get("site_profile", "home"),
                            duration_planned_s=int(data.get("duration_planned_s", 60)),
                            dds_vendor=data.get("dds_vendor", "CycloneDDS"),
                            dds_domain_id=int(data.get("dds_domain_id", 0)),
                            network_5g_profile=data.get("network_5g_profile", "5QI 82 URLLC"),
                            pcap_mode=data.get("pcap_mode", "headers_only"),
                            lightweight_ram=bool(data.get("lightweight_ram", False)),
                            cleanup_after=bool(data.get("cleanup_after", True)),
                            teardown_policy=str(data.get("teardown_policy", "")),
                            repo_url=str(data.get("repo_url", "")),
                            repo_ref=str(data.get("repo_ref", "")),
                            parent_run_id=str(data.get("parent_run_id", "")),
                            project_params=data.get("project_params"),
                            description=data.get("description", ""),
                            repos=data.get("repos"),
                            qos_expected=data.get("qos_expected"),
                            kadi_free_disk_gb=data.get("kadi_free_disk_gb"),
                        )[0]
                    else:
                        rec = orch.submit_run(
                            project_id=data["project_id"],
                            title=data["title"],
                            operator_username=data.get("operator_username", "mrichter"),
                            role_assignments=data.get("role_assignments", []),
                            site_profile=data.get("site_profile", "home"),
                            duration_planned_s=int(data.get("duration_planned_s", 60)),
                            dds_vendor=data.get("dds_vendor", "CycloneDDS"),
                            dds_domain_id=int(data.get("dds_domain_id", 0)),
                            network_5g_profile=data.get("network_5g_profile", "5QI 82 URLLC"),
                            pcap_mode=data.get("pcap_mode", "headers_only"),
                            lightweight_ram=bool(data.get("lightweight_ram", False)),
                            cleanup_after=bool(data.get("cleanup_after", True)),
                            teardown_policy=str(data.get("teardown_policy", "")),
                            repo_url=str(data.get("repo_url", "")),
                            repo_ref=str(data.get("repo_ref", "")),
                            parent_run_id=str(data.get("parent_run_id", "")),
                            project_params=data.get("project_params"),
                            description=data.get("description", ""),
                            repos=data.get("repos"),
                            qos_expected=data.get("qos_expected"),
                            kadi_free_disk_gb=data.get("kadi_free_disk_gb"),
                            async_exec=False,
                        )
                    self._send_json(201, rec)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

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
                    repo_ref=data.get("repo_ref", ""),
                    contract=data.get("contract"),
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

        def do_PUT(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_bytes = self.rfile.read(length) if length > 0 else b""
            if self._try_handle_run_proxy("PUT", raw_bytes):
                return
            self._send_json(404, {"error": "Not found"})

        def do_DELETE(self) -> None:
            if self._try_handle_run_proxy("DELETE"):
                return
            if self.path.startswith("/api/v1/projects/"):
                pid = self.path.split("/api/v1/projects/", 1)[1].strip("/")
                ok = registry.delete_project(pid)
                self._send_json(200 if ok else 404, {"deleted": ok, "project_id": pid})
                return
            if self.path.startswith("/api/v1/environments/"):
                eid = self.path.split("/api/v1/environments/", 1)[1].strip("/")
                ok = registry.delete_environment(eid)
                self._send_json(200 if ok else 404, {"deleted": ok, "env_id": eid})
                return
            if self.path.startswith("/api/v1/targets/"):
                tid = self.path.split("/api/v1/targets/", 1)[1].strip("/")
                ok = registry.delete_target(tid)
                self._send_json(200 if ok else 404, {"deleted": ok, "target_id": tid})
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
