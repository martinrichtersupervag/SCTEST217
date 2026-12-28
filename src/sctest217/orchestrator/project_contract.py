"""Nacitani deklarativniho kontraktu testbed projektu (`testbed.yml`) z Git repozitare.

Umoznuje SCTEST217 mapovat libovolny pocet ruznych testovacich projektu
bez jakehokoli pevneho zadrátovani konkretniho testbedu (napr. 5Gtestbed).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import yaml

REQUIRED_PLAYBOOKS = ("provision", "deploy", "run_test", "collect", "teardown")
VALID_WEB_CATEGORIES = {"ui", "control", "telemetry", "platform"}
_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _normalize_web_endpoints(raw_items: Any) -> List[Dict[str, Any]]:
    """Zvaliduje a normalizuje volitelnou sekci `web_endpoints` z `testbed.yml`."""
    if not raw_items:
        return []
    if not isinstance(raw_items, list):
        raise ValueError("Sekce 'web_endpoints' v testbed.yml musí být YAML seznam.")

    seen_ids: set[str] = set()
    normalized: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise ValueError(f"Položka web_endpoints[{idx}] musí být YAML objekt.")
        ep_id = str(item.get("id") or "").strip()
        if not ep_id or not _SLUG_RE.match(ep_id):
            raise ValueError(f"web_endpoints[{idx}].id musí být neprázdný identifikátor [A-Za-z0-9_-]+.")
        if ep_id in seen_ids:
            raise ValueError(f"Duplicitní web_endpoints id '{ep_id}' v testbed.yml.")
        seen_ids.add(ep_id)

        cat = str(item.get("category") or "telemetry").strip().lower()
        if cat not in VALID_WEB_CATEGORIES:
            cat = "telemetry"

        role = str(item.get("role") or "").strip()
        fallback_role = str(item.get("fallback_role") or "").strip()
        target = str(item.get("target") or "").strip()
        external_url = str(item.get("external_url") or "").strip()

        raw_port = item.get("port")
        port = int(raw_port) if raw_port is not None and str(raw_port).strip() != "" else None
        if (role or target == "slot_gateway") and (port is None or not (1 <= port <= 65535)):
            raise ValueError(f"web_endpoints['{ep_id}'] vyžaduje platný TCP port (1..65535).")

        path = str(item.get("path") or "/").strip() or "/"
        if not path.startswith("/"):
            path = "/" + path
        health_path = str(item.get("health_path") or path).strip() or path
        if not health_path.startswith("/"):
            health_path = "/" + health_path
        metrics_path = str(item.get("metrics_path") or "/metrics").strip() or "/metrics"
        if not metrics_path.startswith("/"):
            metrics_path = "/" + metrics_path

        extra_paths: List[Dict[str, str]] = []
        for ep_extra in item.get("extra_paths") or []:
            if isinstance(ep_extra, dict) and ep_extra.get("path"):
                p_str = str(ep_extra["path"]).strip()
                if not p_str.startswith("/"):
                    p_str = "/" + p_str
                extra_paths.append(
                    {
                        "label": str(ep_extra.get("label") or p_str).strip(),
                        "path": p_str,
                    }
                )

        normalized.append(
            {
                "id": ep_id,
                "label": str(item.get("label") or ep_id).strip(),
                "description": str(item.get("description") or "").strip(),
                "category": cat,
                "icon": str(item.get("icon") or "🌐").strip(),
                "role": role,
                "fallback_role": fallback_role,
                "target": target,
                "external_url": external_url,
                "port": port,
                "path": path,
                "health_path": health_path,
                "extra_paths": extra_paths,
                "interactive": bool(item.get("interactive", False)),
                "prometheus_scrape": bool(item.get("prometheus_scrape", False)),
                "prometheus_job": str(item.get("prometheus_job") or ep_id).strip(),
                "metrics_path": metrics_path,
            }
        )
    return normalized


def parse_testbed_manifest(manifest_path: Path) -> Dict[str, Any]:
    """Nacte a zvaliduje `testbed.yml` manifest projektu."""
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Manifest {manifest_path} musí být YAML objekt.")

    entry = raw.get("entry_playbooks") or {}
    missing = [k for k in REQUIRED_PLAYBOOKS if not entry.get(k)]
    if missing:
        raise ValueError(f"V testbed.yml chybí povinné entry_playbooks: {', '.join(missing)}")

    roles = raw.get("roles") or []
    if not roles or not isinstance(roles, list):
        raise ValueError("V testbed.yml musí být definován neprázdný seznam 'roles'.")

    params = raw.get("parameters") or []
    web_endpoints = _normalize_web_endpoints(raw.get("web_endpoints"))
    return {
        "schema_version": str(raw.get("schema_version", "1.0")),
        "project_id": str(raw.get("project_id", "")),
        "title": str(raw.get("title", "")),
        "description": str(raw.get("description", "")),
        "entry_playbooks": {k: str(entry[k]) for k in REQUIRED_PLAYBOOKS},
        "roles": roles,
        "parameters": params,
        "web_endpoints": web_endpoints,
    }


def _default_platform_endpoints() -> List[Dict[str, Any]]:
    return [
        {
            "id": "grafana",
            "label": "Grafana (:3000)",
            "description": "Centrální dashboard Digital Shadow běhu (SCTEST217) předfiltrovaný na aktuální run_id.",
            "category": "platform",
            "icon": "📊",
            "role": "",
            "fallback_role": "",
            "target": "platform_grafana",
            "external_url": "",
            "port": 3000,
            "path": "/",
            "health_path": "/",
            "extra_paths": [],
            "interactive": False,
            "prometheus_scrape": False,
            "prometheus_job": "",
            "metrics_path": "/metrics",
        },
        {
            "id": "prometheus",
            "label": "Prometheus (:9090)",
            "description": "Centrální PromQL dotazovač a přehled scrape targetů (SCTEST217) předfiltrovaný na aktuální run_id.",
            "category": "platform",
            "icon": "🔥",
            "role": "",
            "fallback_role": "",
            "target": "platform_prometheus",
            "external_url": "",
            "port": 9090,
            "path": "/",
            "health_path": "/",
            "extra_paths": [],
            "interactive": False,
            "prometheus_scrape": False,
            "prometheus_job": "",
            "metrics_path": "/metrics",
        },
    ]


def _platform_grafana_url(run_rec: Dict[str, Any], mon_host: str) -> str:
    rid = quote(str(run_rec.get("run_id") or ""), safe="")
    base = f"http://{mon_host}:3000/d/sctest217_runs/sctest217-digital-shadow-runs?var-run_id={rid}"

    def _p(val: str) -> Optional[datetime]:
        if not val:
            return None
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    ms = _p(str(run_rec.get("measuring_started_at") or run_rec.get("started_at") or ""))
    me = _p(str(run_rec.get("ended_at") or ""))
    if ms and me and run_rec.get("state") in ("COMPLETED", "FAILED"):
        f_ms = int((ms.timestamp() - 30) * 1000)
        t_ms = int((me.timestamp() + 30) * 1000)
        return f"{base}&from={f_ms}&to={t_ms}"
    return f"{base}&from=now-5m&to=now&refresh=5s"


def _platform_prometheus_url(run_rec: Dict[str, Any], mon_host: str) -> str:
    rid = str(run_rec.get("run_id") or "")
    expr = quote(f'{{run_id="{rid}"}}', safe="")
    return f"http://{mon_host}:9090/graph?g0.expr={expr}&g0.tab=1"


def resolve_run_web_endpoints(
    contract: Optional[Dict[str, Any]],
    run_rec: Dict[str, Any],
    resolved_topology: Optional[List[Dict[str, Any]]] = None,
    mon_host: str = "",
) -> List[Dict[str, Any]]:
    """Přeloží deklarativní `web_endpoints` z `testbed.yml` na konkrétní IP, SSH porty a URL daného běhu."""
    eff_mon = (mon_host or os.environ.get("SCTEST217_MONITORING_HOST") or "192.168.0.242").strip()
    topo = list(resolved_topology if resolved_topology is not None else (run_rec.get("topology") or []))
    rid = str(run_rec.get("run_id") or "")
    slot_id = int(run_rec.get("slot_id") or 0)
    gateway_ip = f"192.168.{20 + slot_id}.1"
    pve_ip = next((str(n.get("mgmt_ip") or "") for n in topo if n.get("is_lxc") and n.get("mgmt_ip")), "")

    by_role: Dict[str, Dict[str, Any]] = {}
    for n in topo:
        r_name = str(n.get("role") or "").strip()
        if r_name and r_name not in by_role:
            by_role[r_name] = n

    raw_eps = (contract or {}).get("web_endpoints") if isinstance(contract, dict) else None
    eps = _normalize_web_endpoints(raw_eps) if raw_eps else _default_platform_endpoints()

    resolved: List[Dict[str, Any]] = []
    tunnel_idx = 0
    for ep in eps:
        item = dict(ep)
        target = item.get("target") or ""
        role = item.get("role") or ""
        fallback_role = item.get("fallback_role") or ""
        proxy_base = f"/runs/{quote(rid, safe='')}/proxy/{quote(item['id'], safe='')}"

        if target == "platform_grafana":
            item.update(
                {
                    "kind": "platform",
                    "resolved_url": _platform_grafana_url(run_rec, eff_mon),
                    "target_display": f"CT 313 · {eff_mon}:3000",
                    "remote_ip": eff_mon,
                    "remote_port": 3000,
                    "local_proxy_port": None,
                    "embeddable": False,
                }
            )
            resolved.append(item)
            continue

        if target == "platform_prometheus":
            item.update(
                {
                    "kind": "platform",
                    "resolved_url": _platform_prometheus_url(run_rec, eff_mon),
                    "target_display": f"CT 313 · {eff_mon}:9090",
                    "remote_ip": eff_mon,
                    "remote_port": 9090,
                    "local_proxy_port": None,
                    "embeddable": False,
                    "extra_links": [
                        {"label": "PromQL ({run_id})", "url": _platform_prometheus_url(run_rec, eff_mon)},
                        {"label": "Scrape Targets", "url": f"http://{eff_mon}:9090/targets"},
                    ],
                }
            )
            resolved.append(item)
            continue

        if item.get("external_url"):
            tpl = item["external_url"]
            url_val = tpl.replace("{run_id}", quote(rid, safe="")).replace("{slot_id}", str(slot_id)).replace("{mon_host}", eff_mon)
            for r_k, n_v in by_role.items():
                url_val = url_val.replace(f"{{node_ip:{r_k}}}", str(n_v.get("node_ip") or ""))
            item.update(
                {
                    "kind": "external",
                    "resolved_url": url_val,
                    "target_display": url_val,
                    "remote_ip": "",
                    "remote_port": item.get("port"),
                    "local_proxy_port": None,
                    "embeddable": False,
                }
            )
            resolved.append(item)
            continue

        node_obj: Optional[Dict[str, Any]] = None
        remote_ip = ""
        node_label = ""
        needs_ssh_tunnel = False

        if target == "slot_gateway":
            remote_ip = gateway_ip
            node_label = f"vmbr{20 + slot_id}-gw"
            needs_ssh_tunnel = bool(pve_ip)
        else:
            node_obj = by_role.get(role) if role else None
            if node_obj is None and fallback_role:
                node_obj = by_role.get(fallback_role)
            if node_obj is not None:
                remote_ip = str(node_obj.get("node_ip") or node_obj.get("ansible_host") or "").strip()
                node_label = str(node_obj.get("hostname") or node_obj.get("role") or role).strip()
                needs_ssh_tunnel = bool(node_obj.get("is_lxc") and pve_ip)
            else:
                # Fallback pro případy, kdy topologie ještě nebyla alokována
                remote_ip = f"192.168.{20 + slot_id}.14"
                node_label = role or fallback_role or "slot-node"
                needs_ssh_tunnel = bool(pve_ip)

        rport = int(item.get("port") or 80)
        if needs_ssh_tunnel:
            lport = 29100 + slot_id * 50 + tunnel_idx
            tunnel_idx += 1
            kind = "tunnel"
        else:
            lport = None
            kind = "direct_internal"

        raw_path = item["path"]
        is_metrics_or_json = raw_path in ("/metrics", "/status", "/health") and not item.get("interactive")
        open_url = f"{proxy_base}{raw_path}"
        pretty_url = f"{open_url}{('&' if '?' in open_url else '?')}view=pretty" if is_metrics_or_json else open_url

        extra_links: List[Dict[str, str]] = []
        for ex in item.get("extra_paths") or []:
            ep_p = ex["path"]
            ep_u = f"{proxy_base}{ep_p}"
            if ep_p in ("/metrics", "/status", "/health") and not item.get("interactive"):
                extra_links.append({"label": ex["label"], "url": f"{ep_u}?view=pretty"})
                extra_links.append({"label": f"{ex['label']} (raw)", "url": ep_u})
            else:
                extra_links.append({"label": ex["label"], "url": ep_u})
        if is_metrics_or_json and not extra_links:
            extra_links.append({"label": f"Raw {raw_path}", "url": open_url})

        item.update(
            {
                "kind": kind,
                "node_hostname": node_label,
                "remote_ip": remote_ip,
                "remote_port": rport,
                "local_proxy_port": lport,
                "proxy_prefix": proxy_base,
                "resolved_url": pretty_url,
                "raw_url": open_url,
                "target_display": f"{node_label} · {remote_ip}:{rport}",
                "embeddable": True,
                "extra_links": extra_links,
            }
        )
        resolved.append(item)
    return resolved


def _git_url_candidates(repo_url: str) -> List[str]:
    """Vrátí kandidáty URL pro git operace (při selhání SSH git@github.com:... automaticky zkusí HTTPS)."""
    url = str(repo_url or "").strip()
    if not url:
        return []
    out = [url]
    if url.startswith("git@") and ":" in url:
        host_part, path_part = url[4:].split(":", 1)
        https_url = f"https://{host_part}/{path_part.lstrip('/')}"
        if https_url not in out:
            out.append(https_url)
    elif url.startswith("ssh://git@"):
        rest = url[len("ssh://git@") :]
        if "/" in rest:
            https_url = f"https://{rest}"
            if https_url not in out:
                out.append(https_url)
    return out


def _git_env() -> Dict[str, str]:
    import os
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=6")
    return env


def list_repo_branches(repo_url: str, timeout_s: int = 5) -> List[str]:
    """Vrátí seznam existujících Git větví (`refs/heads/*`) pro dané repo URL (lokální i vzdálené)."""
    for cand in _git_url_candidates(repo_url):
        try:
            res = subprocess.run(
                ["git", "ls-remote", "--heads", cand],
                capture_output=True,
                text=True,
                env=_git_env(),
                timeout=timeout_s,
            )
            if res.returncode == 0:
                branches: List[str] = []
                for line in (res.stdout or "").splitlines():
                    parts = line.split("\t", 1)
                    if len(parts) == 2 and parts[1].startswith("refs/heads/"):
                        branches.append(parts[1][len("refs/heads/") :].strip())
                return sorted(set(b for b in branches if b))
        except Exception:
            continue
    return []


def clone_or_update_repo(
    repo_url: str,
    dest_dir: Path,
    repo_ref: str = "",
    timeout_s: int = 120,
) -> Dict[str, Any]:
    """Naklonuje nebo aktualizuje Git repozitar projektu do `dest_dir` a vrati commit SHA."""
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    candidates = _git_url_candidates(repo_url)
    if not candidates:
        raise ValueError("Chybí URL Git repozitáře.")

    env = _git_env()
    last_err = ""
    eff_url = candidates[0]
    cloned = False

    for cand in candidates:
        if dest_dir.exists():
            shutil.rmtree(dest_dir)
        cmd = ["git", "clone", "--depth", "1"]
        if repo_ref:
            cmd.extend(["--branch", repo_ref])
        cmd.extend([cand, str(dest_dir)])
        res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout_s)
        if res.returncode == 0:
            eff_url = cand
            cloned = True
            break
        last_err = (res.stderr or res.stdout or "").strip()
        # Fallback pokud repo_ref je commit SHA (nelze s --branch)
        if repo_ref:
            if dest_dir.exists():
                shutil.rmtree(dest_dir)
            full_res = subprocess.run(
                ["git", "clone", cand, str(dest_dir)],
                capture_output=True,
                text=True,
                env=env,
                timeout=timeout_s,
            )
            if full_res.returncode == 0:
                co_res = subprocess.run(
                    ["git", "-C", str(dest_dir), "checkout", repo_ref],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                )
                if co_res.returncode == 0:
                    eff_url = cand
                    cloned = True
                    break
                last_err = (co_res.stderr or co_res.stdout or "").strip()
            else:
                last_err = (full_res.stderr or full_res.stdout or "").strip()

    if not cloned:
        raise RuntimeError(f"Nelze naklonovat repozitář '{repo_url}': {last_err[-300:]}")

    sha = subprocess.check_output(
        ["git", "-C", str(dest_dir), "rev-parse", "HEAD"],
        text=True,
        timeout=10,
    ).strip()
    branch = subprocess.check_output(
        ["git", "-C", str(dest_dir), "rev-parse", "--abbrev-ref", "HEAD"],
        text=True,
        timeout=10,
    ).strip()

    manifest_path = dest_dir / "testbed.yml"
    contract: Optional[Dict[str, Any]] = None
    if manifest_path.exists():
        contract = parse_testbed_manifest(manifest_path)

    return {
        "repo_url": eff_url,
        "branch": branch,
        "commit_sha": sha,
        "path": str(dest_dir),
        "has_contract": contract is not None,
        "contract": contract,
    }


def extract_role_ids(contract: Optional[Dict[str, Any]]) -> List[str]:
    if not contract:
        return ["dds_nodes", "ros2_nodes", "gateway_nodes", "monitoring_nodes"]
    return [str(r["id"]) for r in contract.get("roles", []) if isinstance(r, dict) and r.get("id")]
