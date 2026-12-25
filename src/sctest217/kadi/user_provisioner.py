"""Automatické založení uživatele a vygenerování PAT v Kadi4Mat z SCTEST217 Core.

Spouští se na CT 312 (sctest217-core) a přes interní SSH na CT 311 (sctest217-kadi)
vytvoří nebo najde lokálního uživatele v Kadi4Mat, vygeneruje mu Personal Access Token
(PAT) a volitelně promítne token do projektových LXC kontejnerů.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import shlex
import subprocess
from typing import Any, Dict, List
from urllib.parse import urlparse

from sctest217.config import settings
from sctest217.kadi.client import KadiTestbedClient
from sctest217.kadi.project_seed import seed_core, seed_project


_KADI_REMOTE_SCRIPT = r"""
import json, sys
payload = json.loads(sys.stdin.read())
from kadi.app import create_app
from kadi.ext.db import db
from kadi.lib.api.models import PersonalToken
from kadi.lib.api.utils import get_access_token_scopes
from kadi.modules.accounts.models import LocalIdentity
from kadi.modules.accounts.providers import LocalProvider

app = create_app()
with app.app_context():
    username = payload["username"].strip()
    displayname = payload["displayname"].strip() or username
    email = payload["email"].strip()
    password = payload["password"]
    want_sysadmin = bool(payload.get("is_sysadmin", False))
    token_name = payload.get("token_name", "sctest217-auto")

    ident = LocalIdentity.query.filter_by(username=username).first()
    created_user = False
    password_updated = False
    if ident is None:
        ident = LocalProvider.register(
            displayname=displayname,
            username=username,
            email=email,
            password=password,
        )
        if ident is None:
            raise RuntimeError(f"Nelze založit uživatele '{username}' v Kadi4Mat (zkontroluj email/username).")
        created_user = True
    elif payload.get("password_explicit") and password:
        ident.set_password(password)
        password_updated = True
    user = ident.user
    if want_sysadmin and not user.is_sysadmin:
        user.is_sysadmin = True
        db.session.commit()

    # Smaž případné staré auto-tokeny stejného jména a vygeneruj čerstvý plný PAT
    PersonalToken.query.filter_by(user_id=user.id, name=token_name).delete()
    full_scope = " ".join(
        f"{obj}.{act}"
        for obj, acts in get_access_token_scopes().items()
        for act in acts
    )
    pat_value = PersonalToken.new_token(include_prefix=True)
    PersonalToken.create(user=user, name=token_name, scope=full_scope, token=pat_value)
    db.session.commit()

    print(json.dumps({
        "kadi_user_id": user.id,
        "username": ident.username,
        "displayname": user.displayname,
        "email": ident.email,
        "is_sysadmin": bool(user.is_sysadmin),
        "created_user": created_user,
        "password_updated": password_updated,
        "kadi_pat": pat_value,
    }))
"""


def _kadi_ssh_host() -> str:
    env_host = os.environ.get("SCTEST217_KADI_SSH_HOST", "").strip()
    if env_host:
        return env_host
    parsed = urlparse(settings.kadi_host)
    return parsed.hostname or "192.168.0.240"


def provision_kadi_user(
    username: str,
    displayname: str,
    email: str,
    password: str = "",
    is_sysadmin: bool = False,
    kadi_ssh_host: str | None = None,
) -> Dict[str, Any]:
    """Založí/najde uživatele v Kadi4Mat a vygeneruje mu PAT token."""
    ssh_host = kadi_ssh_host or _kadi_ssh_host()
    password_explicit = bool(password.strip())
    generated_pw = password.strip() or f"K217-{secrets.token_urlsafe(8)}"
    payload = json.dumps(
        {
            "username": username,
            "displayname": displayname or username,
            "email": email,
            "password": generated_pw,
            "password_explicit": password_explicit,
            "is_sysadmin": is_sysadmin,
            "token_name": f"sctest217-{username}",
        }
    )

    b64_script = base64.b64encode(_KADI_REMOTE_SCRIPT.encode("utf-8")).decode("ascii")
    remote_cmd = (
        "cd /opt/kadi/infra && "
        f"docker compose exec -T web python3 -c \"import base64; exec(base64.b64decode('{b64_script}'))\""
    )
    proc = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "ConnectTimeout=10",
            f"root@{ssh_host}",
            remote_cmd,
        ],
        input=payload,
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Kadi4Mat provisioning selhal ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")

    # Poslední JSON řádek ze stdout
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    result = json.loads(lines[-1])
    if result.get("created_user"):
        result["initial_password"] = generated_pw
    return result


def sync_pat_and_seed_projects(pat: str, projects: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Provede FAIR seed v Kadi4Mat a promítne PAT do .env registrovaných Project LXC."""
    summary: Dict[str, Any] = {"core_seeded": False, "projects_seeded": [], "lxc_synced": []}
    client = KadiTestbedClient(host=settings.kadi_host, pat=pat)
    try:
        seed_core(client)
        summary["core_seeded"] = True
    except Exception as exc:
        summary["core_seed_error"] = str(exc)

    for proj in projects:
        pid = proj["project_id"]
        try:
            seed_project(client, pid, title=proj.get("title", pid), description=proj.get("description", ""))
            summary["projects_seeded"].append(pid)
        except Exception:
            pass

        ip = proj.get("ip", "").strip()
        if ip:
            upd = (
                f"if [ -f /opt/sctest217/project/.env ]; then "
                f"sed -i 's/^SCTEST217_KADI_PAT=.*/SCTEST217_KADI_PAT={pat}/' /opt/sctest217/project/.env; "
                f"systemctl restart sctest217-jupyter 2>/dev/null || true; "
                f"fi"
            )
            r = subprocess.run(
                [
                    "ssh",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "StrictHostKeyChecking=no",
                    "-o",
                    "ConnectTimeout=5",
                    f"root@{ip}",
                    upd,
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if r.returncode == 0:
                summary["lxc_synced"].append(f"{pid}@{ip}")

    # Synchronizace PAT do sdíleného JupyterLabu (CT 315: /etc/sctest217/jupyter.env)
    jip = os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244").strip()
    if jip:
        q_pat = shlex.quote(pat)
        upd_shared = (
            f"if [ -f /etc/sctest217/jupyter.env ]; then "
            f"grep -vE '^(SCTEST217_KADI_PAT|KADI_PAT)=' /etc/sctest217/jupyter.env > /etc/sctest217/jupyter.env.tmp || true; "
            f"printf 'SCTEST217_KADI_PAT=%s\\nKADI_PAT=%s\\n' {q_pat} {q_pat} >> /etc/sctest217/jupyter.env.tmp; "
            f"chmod 600 /etc/sctest217/jupyter.env.tmp; "
            f"mv /etc/sctest217/jupyter.env.tmp /etc/sctest217/jupyter.env; "
            f"systemctl restart sctest217-jupyter 2>/dev/null || true; "
            f"fi"
        )
        rj = subprocess.run(
            [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=no",
                "-o",
                "ConnectTimeout=5",
                f"root@{jip}",
                upd_shared,
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if rj.returncode == 0:
            summary["lxc_synced"].append(f"jupyter@{jip}")
    return summary
