#!/usr/bin/env python3
"""Daily dependency & Git mirror synchronizer for SCTEST217 Forgejo (CT 314).

Supports two idempotent operations:
  1. --ensure-mirror : Ensure a Forgejo Pull Mirror (24h interval) exists for the
                       user-configured primary Git repository (e.g. GitHub).
  2. --sync-pypi     : Download Python wheels/sdists from a requirements file and
                       upload any missing packages to Forgejo's PyPI Package Registry.

Environment variables:
  FORGEJO_URL         Base URL (default: http://192.168.0.243:3000)
  FORGEJO_OWNER       User/org owning mirrors & PyPI registry (default: mrichter)
  FORGEJO_TOKEN       Personal Access Token (with repo + package write scopes)
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
import zipfile
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse


def derive_repo_name(upstream_url: str) -> str:
    """Derive bare repository name from HTTPS/SSH Git URL."""
    path = urlparse(upstream_url).path if "://" in upstream_url else upstream_url.split(":", 1)[-1]
    name = path.rstrip("/").rsplit("/", 1)[-1]
    if name.endswith(".git"):
        name = name[:-4]
    return name


def build_mirror_payload(upstream_url: str, repo_name: str, interval: str = "24h") -> Dict[str, object]:
    """Build Forgejo /api/v1/repos/migrate payload for a daily pull mirror."""
    return {
        "clone_addr": upstream_url,
        "repo_name": repo_name,
        "mirror": True,
        "mirror_interval": interval,
        "service": "git",
        "private": False,
        "wiki": False,
        "issues": False,
        "labels": False,
        "milestones": False,
        "pull_requests": False,
        "releases": False,
    }


def _api_request(
    method: str,
    url: str,
    token: str = "",
    json_body: Optional[dict] = None,
    timeout: int = 30,
) -> Tuple[int, str]:
    headers: Dict[str, str] = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"token {token}"
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def ensure_pull_mirror(
    forgejo_url: str,
    owner: str,
    upstream_url: str,
    token: str = "",
    repo_name: str = "",
    interval: str = "24h",
    dry_run: bool = False,
) -> Dict[str, object]:
    base = forgejo_url.rstrip("/")
    name = repo_name or derive_repo_name(upstream_url)
    mirror_url = f"{base}/{owner}/{name}.git"
    if dry_run:
        return {"status": "dry_run", "repo_name": name, "mirror_url": mirror_url, "upstream_url": upstream_url}

    code, _body = _api_request("GET", f"{base}/api/v1/repos/{owner}/{name}", token=token)
    if code == 200:
        sync_code, _ = _api_request("POST", f"{base}/api/v1/repos/{owner}/{name}/mirror-sync", token=token)
        return {
            "status": "synced" if sync_code in (200, 202, 204) else f"exists_sync_{sync_code}",
            "repo_name": name,
            "mirror_url": mirror_url,
            "upstream_url": upstream_url,
        }

    payload = build_mirror_payload(upstream_url, name, interval=interval)
    m_code, m_body = _api_request("POST", f"{base}/api/v1/repos/migrate", token=token, json_body=payload, timeout=120)
    if m_code in (200, 201):
        return {"status": "created", "repo_name": name, "mirror_url": mirror_url, "upstream_url": upstream_url}
    raise RuntimeError(f"Forgejo migrate failed ({m_code}): {m_body[:300]}")


def _extract_pkg_name_version(file_path: Path) -> Tuple[str, str]:
    """Read Name and Version from a wheel's .dist-info/METADATA (or fallback to filename)."""
    if file_path.suffix == ".whl":
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                for member in zf.namelist():
                    if member.endswith(".dist-info/METADATA"):
                        name = ""
                        version = ""
                        for line in zf.read(member).decode("utf-8", errors="replace").splitlines():
                            if line.startswith("Name:") and not name:
                                name = line.split(":", 1)[1].strip()
                            elif line.startswith("Version:") and not version:
                                version = line.split(":", 1)[1].strip()
                            if name and version:
                                return name, version
        except Exception:
            pass
    stem = file_path.name.split("-", 2)
    return (stem[0], stem[1] if len(stem) > 1 else "0.0.0")


def _upload_pypi_file(forgejo_url: str, owner: str, token: str, file_path: Path) -> Tuple[int, str]:
    """Upload one wheel or sdist file to Forgejo's PyPI registry using multipart/form-data."""
    raw = file_path.read_bytes()
    sha256_hex = hashlib.sha256(raw).hexdigest()
    pkg_name, pkg_version = _extract_pkg_name_version(file_path)
    boundary = f"----sctest217-{uuid.uuid4().hex}"
    ctype = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    def _field(k: str, v: str) -> bytes:
        return (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n"
        ).encode("utf-8")

    parts = [
        _field(":action", "file_upload"),
        _field("protocol_version", "1"),
        _field("name", pkg_name),
        _field("version", pkg_version),
        _field("filetype", "bdist_wheel" if file_path.suffix == ".whl" else "sdist"),
        _field("sha256_digest", sha256_hex),
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="content"; filename="{file_path.name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n"
        ).encode("utf-8"),
        raw,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    body = b"".join(parts)
    auth = base64.b64encode(f"{owner}:{token}".encode("utf-8")).decode("ascii")
    url = f"{forgejo_url.rstrip('/')}/api/packages/{owner}/pypi"
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Basic {auth}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def sync_pypi_from_requirements(
    forgejo_url: str,
    owner: str,
    token: str,
    requirements_file: Path,
    python_versions: Tuple[str, ...] = ("3.10", "3.11"),
    platforms: Tuple[str, ...] = ("manylinux_2_17_x86_64", "manylinux2014_x86_64"),
    dry_run: bool = False,
) -> Dict[str, object]:
    if not requirements_file.is_file():
        raise FileNotFoundError(f"Requirements file not found: {requirements_file}")
    if dry_run:
        return {
            "status": "dry_run",
            "requirements": str(requirements_file),
            "python_versions": list(python_versions),
            "platforms": list(platforms),
            "pypi_index_url": f"{forgejo_url.rstrip('/')}/api/packages/{owner}/pypi/simple/",
        }

    uploaded: List[str] = []
    skipped: List[str] = []
    failed: List[str] = []

    with tempfile.TemporaryDirectory(prefix="sctest_wheelhouse_") as tmp:
        for pyver in python_versions:
            cmd = [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--dest",
                tmp,
                "--only-binary=:all:",
                "--python-version",
                pyver,
                "--implementation",
                "cp",
                "--retries",
                "5",
                "--timeout",
                "30",
            ]
            for plat in platforms:
                cmd.extend(["--platform", plat])
            cmd.extend(["-r", str(requirements_file)])
            subprocess.run(cmd, check=True)
        files = sorted(Path(tmp).iterdir())
        for fpath in files:
            if not fpath.is_file():
                continue
            code, body = _upload_pypi_file(forgejo_url, owner, token, fpath)
            if code in (200, 201):
                uploaded.append(fpath.name)
            elif code == 409 or (code == 400 and "already exists" in body.lower()):
                # Package version already exists in Forgejo PyPI registry
                skipped.append(fpath.name)
            else:
                failed.append(f"{fpath.name} ({code}: {body[:120]})")

    if failed:
        raise RuntimeError("Some PyPI uploads failed: " + "; ".join(failed))
    return {
        "status": "ok",
        "uploaded": uploaded,
        "skipped_existing": skipped,
        "pypi_index_url": f"{forgejo_url.rstrip('/')}/api/packages/{owner}/pypi/simple/",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily Forgejo Git mirror & PyPI registry synchronizer")
    parser.add_argument("--forgejo-url", default=os.environ.get("FORGEJO_URL", "http://192.168.0.243:3000"))
    parser.add_argument("--owner", default=os.environ.get("FORGEJO_OWNER", "mrichter"))
    parser.add_argument("--token", default=os.environ.get("FORGEJO_TOKEN", ""))
    parser.add_argument("--ensure-mirror", default="", help="Upstream Git URL to pull-mirror into Forgejo")
    parser.add_argument("--repo-name", default="", help="Optional target repo name in Forgejo")
    parser.add_argument("--mirror-interval", default="24h")
    parser.add_argument("--sync-pypi", default="", help="Path to requirements-*.txt to mirror into Forgejo PyPI")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    results: Dict[str, object] = {}
    if args.ensure_mirror:
        results["mirror"] = ensure_pull_mirror(
            forgejo_url=args.forgejo_url,
            owner=args.owner,
            upstream_url=args.ensure_mirror,
            token=args.token,
            repo_name=args.repo_name,
            interval=args.mirror_interval,
            dry_run=args.dry_run,
        )
    if args.sync_pypi:
        results["pypi"] = sync_pypi_from_requirements(
            forgejo_url=args.forgejo_url,
            owner=args.owner,
            token=args.token,
            requirements_file=Path(args.sync_pypi),
            dry_run=args.dry_run,
        )
    if not results:
        parser.error("Specify --ensure-mirror and/or --sync-pypi")
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
