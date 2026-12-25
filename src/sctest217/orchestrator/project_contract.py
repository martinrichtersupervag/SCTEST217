"""Nacitani deklarativniho kontraktu testbed projektu (`testbed.yml`) z Git repozitare.

Umoznuje SCTEST217 mapovat libovolny pocet ruznych testovacich projektu
bez jakehokoli pevneho zadrátovani konkretniho testbedu (napr. 5Gtestbed).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

REQUIRED_PLAYBOOKS = ("provision", "deploy", "run_test", "collect", "teardown")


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
    return {
        "schema_version": str(raw.get("schema_version", "1.0")),
        "project_id": str(raw.get("project_id", "")),
        "title": str(raw.get("title", "")),
        "description": str(raw.get("description", "")),
        "entry_playbooks": {k: str(entry[k]) for k in REQUIRED_PLAYBOOKS},
        "roles": roles,
        "parameters": params,
    }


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
