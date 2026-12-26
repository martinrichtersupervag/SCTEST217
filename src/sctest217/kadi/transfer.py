"""Offline & online přenos celého projektu SCTEST217 / Kadi4Mat mezi dvěma instancemi.

Umožňuje:
  1. Exportovat celý projekt (hlavičku z SQLite + všechny záznamy, soubory, metadata,
     tagy a lineage vazby z Kadi4Mat + volitelně Jupyter notebooky z CT 315) do jednoho
     přenosného `.zip` balíčku se SHA-256 kontrolními součty (`manifest.json`).
  2. Importovat tento `.zip` balíček na cílové instanci — buď nahráním ze souboru,
     nebo stažením z přímého HTTP/HTTPS odkazu (např. přímý odkaz ke stažení z Úschovna.cz).
  3. Přímý online přenos mezi dvěma běžícími instancemi Kadi4Mat (pokud na sebe vidí v síti).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

import requests

from sctest217.config import settings
from sctest217.kadi.client import KadiTestbedClient
from sctest217.kadi.project_seed import seed_project, slugify
from sctest217.registry import ProjectRegistry

BUNDLE_FORMAT = "sctest217-project-transfer-v1"
DEFAULT_LAYERS = ("00-notebooks", "01-bronze", "02-silver", "03-gold")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _layer_collection_ident(project_slug: str, layer: str) -> str:
    return f"proj-{project_slug}-{layer}"


def _fetch_notebooks_from_jupyter(
    project_id: str,
    jup_host: str,
    jup_port: str,
    jup_token: str,
) -> List[Tuple[str, bytes]]:
    """Stáhne .ipynb notebooky projektu z JupyterLab CT 315 přes REST API (s SSH fallbackem)."""
    results: List[Tuple[str, bytes]] = []
    try:
        r = requests.get(
            f"http://{jup_host}:{jup_port}/api/contents/{project_id}/notebooks",
            params={"token": jup_token},
            timeout=5,
        )
        if r.ok:
            for item in sorted(r.json().get("content") or [], key=lambda x: x.get("name", "")):
                name = str(item.get("name") or "")
                if not name.endswith(".ipynb"):
                    continue
                rf = requests.get(
                    f"http://{jup_host}:{jup_port}/api/contents/{project_id}/notebooks/{name}",
                    params={"token": jup_token},
                    timeout=30,
                )
                if not rf.ok:
                    continue
                content = rf.json().get("content")
                if isinstance(content, dict):
                    raw = json.dumps(content, ensure_ascii=False, indent=1).encode("utf-8")
                    results.append((name, raw))
                elif isinstance(content, str):
                    results.append((name, content.encode("utf-8")))
            if results:
                return results
    except Exception:
        pass

    # SSH fallback
    try:
        out = subprocess.check_output(
            [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3",
                "-o", "StrictHostKeyChecking=no", f"root@{jup_host}",
                f"ls -1 /workspace/{project_id}/notebooks/*.ipynb 2>/dev/null || true",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        for line in sorted(out.splitlines()):
            fname = Path(line.strip()).name
            if not fname.endswith(".ipynb"):
                continue
            raw = subprocess.check_output(
                [
                    "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
                    "-o", "StrictHostKeyChecking=no", f"root@{jup_host}",
                    f"cat '/workspace/{project_id}/notebooks/{fname}'",
                ],
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
            if raw:
                results.append((fname, raw))
    except Exception:
        pass
    return results


def _upload_notebooks_to_jupyter(
    project_id: str,
    notebooks: List[Tuple[str, bytes]],
    jup_host: str,
    jup_port: str,
    jup_token: str,
) -> int:
    """Nahraje .ipynb notebooky do /workspace/<project_id>/notebooks na cílovém JupyterLabu."""
    if not notebooks:
        return 0
    uploaded = 0
    # Zajisti složky přes Jupyter REST API
    for rel_dir in (project_id, f"{project_id}/notebooks"):
        try:
            requests.put(
                f"http://{jup_host}:{jup_port}/api/contents/{rel_dir}",
                params={"token": jup_token},
                json={"type": "directory"},
                timeout=5,
            )
        except Exception:
            pass

    for name, raw in notebooks:
        safe_name = Path(name).name
        if not safe_name.endswith(".ipynb"):
            continue
        ok = False
        try:
            nb_json = json.loads(raw.decode("utf-8"))
            r = requests.put(
                f"http://{jup_host}:{jup_port}/api/contents/{project_id}/notebooks/{safe_name}",
                params={"token": jup_token},
                json={"type": "notebook", "format": "json", "content": nb_json},
                timeout=30,
            )
            ok = r.ok
        except Exception:
            ok = False

        if not ok:
            try:
                subprocess.run(
                    [
                        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
                        "-o", "StrictHostKeyChecking=no", f"root@{jup_host}",
                        f"mkdir -p '/workspace/{project_id}/notebooks' && cat > '/workspace/{project_id}/notebooks/{safe_name}'",
                    ],
                    input=raw,
                    check=True,
                    timeout=30,
                )
                ok = True
            except Exception:
                ok = False

        if ok:
            uploaded += 1
    return uploaded


def export_project_bundle(
    *,
    project: Dict[str, Any],
    output_zip: Path | str,
    kadi_host: Optional[str] = None,
    kadi_pat: Optional[str] = None,
    layers: Sequence[str] = DEFAULT_LAYERS,
    include_notebooks: bool = True,
    jupyter_host: Optional[str] = None,
    jupyter_port: Optional[str] = None,
    jupyter_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Exportuje celý projekt SCTEST217 + Kadi4Mat (+ notebooky) do jednoho .zip archivu."""
    pid = str(project["project_id"])
    slug = slugify(pid)
    host = (kadi_host or settings.kadi_host).rstrip("/")
    pat = kadi_pat or settings.kadi_pat
    hdrs = {"Authorization": f"Bearer {pat}"} if pat else {}

    out_path = Path(output_zip)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    records_meta: List[Dict[str, Any]] = []
    links_meta: List[Dict[str, str]] = []
    notebooks_meta: List[Dict[str, Any]] = []
    checksums: Dict[str, str] = {}
    seen_idents: Dict[int, str] = {}

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. Projdi všechny vybrané medailonové kolekce v Kadi4Mat
        if pat:
            for layer in layers:
                col_ident = _layer_collection_ident(slug, layer)
                rc = requests.get(
                    f"{host}/api/collections/identifier/{col_ident}",
                    headers=hdrs,
                    timeout=15,
                )
                if not rc.ok:
                    continue
                cid = rc.json()["id"]
                rr = requests.get(
                    f"{host}/api/collections/{cid}/records?per_page=100",
                    headers=hdrs,
                    timeout=20,
                )
                if not rr.ok:
                    continue
                for rec in rr.json().get("items") or []:
                    num_id = int(rec["id"])
                    ident = str(rec["identifier"])
                    if num_id in seen_idents:
                        continue
                    seen_idents[num_id] = ident

                    file_entries: List[Dict[str, Any]] = []
                    rf = requests.get(
                        f"{host}/api/records/{num_id}/files?per_page=100",
                        headers=hdrs,
                        timeout=20,
                    )
                    if rf.ok:
                        for fm in rf.json().get("items") or []:
                            fname = Path(str(fm["name"])).name
                            fid = fm["id"]
                            dl = requests.get(
                                f"{host}/api/records/{num_id}/files/{fid}/download",
                                headers=hdrs,
                                timeout=180,
                            )
                            dl.raise_for_status()
                            data_b = dl.content
                            arcname = f"records/{ident}/{fname}"
                            zf.writestr(arcname, data_b)
                            digest = _sha256_bytes(data_b)
                            checksums[arcname] = digest
                            file_entries.append(
                                {"name": fname, "arcname": arcname, "size": len(data_b), "sha256": digest}
                            )

                    records_meta.append(
                        {
                            "identifier": ident,
                            "title": rec.get("title", ident),
                            "type": rec.get("type") or "dataset",
                            "layer": layer,
                            "description": rec.get("plain_description") or rec.get("description") or "",
                            "tags": rec.get("tags") or [],
                            "extras": rec.get("extras") or [],
                            "files": file_entries,
                        }
                    )

            # 2. Načti směrované lineage vazby (out) mezi přenesenými záznamy
            known_idents = set(seen_idents.values())
            for src_num_id, src_ident in seen_idents.items():
                rl = requests.get(
                    f"{host}/api/records/{src_num_id}/records?direction=out&per_page=100",
                    headers=hdrs,
                    timeout=15,
                )
                if not rl.ok:
                    continue
                for lnk in rl.json().get("items") or []:
                    to_ident = (lnk.get("record_to") or {}).get("identifier")
                    lname = str(lnk.get("name") or "is_derived_from")
                    if to_ident and to_ident in known_idents:
                        links_meta.append({"from": src_ident, "to": to_ident, "name": lname})

        # 3. Volitelně přibal Jupyter notebooky z CT 315
        if include_notebooks:
            j_host = jupyter_host or os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244")
            j_port = jupyter_port or os.environ.get("SCTEST217_JUPYTER_PORT", "8888")
            j_tok = jupyter_token or os.environ.get("SCTEST217_JUPYTER_TOKEN", "sctest217")
            nbs = _fetch_notebooks_from_jupyter(pid, j_host, j_port, j_tok)
            for name, raw in nbs:
                arcname = f"notebooks/{name}"
                zf.writestr(arcname, raw)
                digest = _sha256_bytes(raw)
                checksums[arcname] = digest
                notebooks_meta.append({"name": name, "arcname": arcname, "size": len(raw), "sha256": digest})

        manifest = {
            "format": BUNDLE_FORMAT,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "source_kadi_host": host,
            "project": {
                "project_id": pid,
                "title": project.get("title", pid),
                "description": project.get("description", ""),
                "profile": project.get("profile", "external_rdm"),
                "repo_url": project.get("repo_url", ""),
                "repo_ref": project.get("repo_ref", "main"),
                "metadata": project.get("metadata") or {},
                "contract": project.get("contract") or {},
            },
            "layers": list(layers),
            "records": records_meta,
            "links": links_meta,
            "notebooks": notebooks_meta,
            "checksums_sha256": checksums,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    archive_sha = _sha256_bytes(out_path.read_bytes())
    return {
        "archive_path": str(out_path),
        "archive_name": out_path.name,
        "archive_size": out_path.stat().st_size,
        "archive_sha256": archive_sha,
        "records_count": len(records_meta),
        "files_count": len(checksums),
        "links_count": len(links_meta),
        "notebooks_count": len(notebooks_meta),
    }


def verify_bundle_zip(bundle_zip: Path | str) -> Dict[str, Any]:
    """Ověří manifest a SHA-256 kontrolní součty všech souborů v přenosném .zip balíčku."""
    zpath = Path(bundle_zip)
    if not zipfile.is_zipfile(zpath):
        raise ValueError("Soubor není platný ZIP archiv.")
    with zipfile.ZipFile(zpath, "r") as zf:
        if "manifest.json" not in zf.namelist():
            raise ValueError("V ZIP archivu chybí soubor manifest.json (nejde o SCTEST217 transfer balíček).")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        if manifest.get("format") != BUNDLE_FORMAT:
            raise ValueError(f"Nepodporovaný formát balíčku: {manifest.get('format')!r}")
        checksums: Dict[str, str] = manifest.get("checksums_sha256") or {}
        for arcname, expected in checksums.items():
            actual = _sha256_bytes(zf.read(arcname))
            if actual != expected:
                raise ValueError(f"Porušená integrita SHA-256 u souboru '{arcname}'!")
    return manifest


def download_bundle_from_url(url: str, dest_zip: Path | str, timeout: int = 180) -> Path:
    """Stáhne přenosný .zip balíček z přímého HTTP/HTTPS odkazu (např. Úschovna.cz / server).

    Pokud URL vrátí HTML stránku (např. webový mezikrok Úschovny místo přímého souboru),
    vyvolá srozumitelnou chybu s návodem.
    """
    clean_url = (url or "").strip()
    parsed = urlparse(clean_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Zadej platný HTTP/HTTPS odkaz ke stažení balíčku.")

    dest = Path(dest_zip)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(
        clean_url,
        stream=True,
        allow_redirects=True,
        timeout=timeout,
        headers={"User-Agent": "SCTEST217-Transfer/1.0"},
    ) as resp:
        resp.raise_for_status()
        ctype = (resp.headers.get("Content-Type") or "").lower()
        first_chunk = b""
        with dest.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                if not first_chunk:
                    first_chunk = chunk[:16]
                fh.write(chunk)

    # Kontrola, že stažený soubor je opravdu ZIP (PK..) a ne HTML stránka
    if not zipfile.is_zipfile(dest):
        preview = first_chunk.decode("utf-8", errors="ignore").lower()
        if "html" in ctype or preview.startswith(("<!doc", "<html")):
            raise ValueError(
                "Zadaný odkaz vrátil HTML webovou stránku místo .zip souboru. "
                "U Úschovna.cz klikni pravým tlačítkem na tlačítko 'Stáhnout' a zkopíruj přímou URL souboru, "
                "nebo .zip stáhni do prohlížeče a nahraj jej v poli 'Nahrát .zip z počítače'."
            )
        raise ValueError("Stažený soubor z odkazu není platný ZIP archiv.")
    return dest


def import_project_bundle(
    *,
    bundle_zip: Path | str,
    registry: ProjectRegistry,
    target_project_id: Optional[str] = None,
    kadi_host: Optional[str] = None,
    kadi_pat: Optional[str] = None,
    restore_notebooks: bool = True,
    jupyter_host: Optional[str] = None,
    jupyter_port: Optional[str] = None,
    jupyter_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Ověří a naimportuje přenosný .zip balíček do cílového SCTEST217 + Kadi4Mat (+ JupyterLab)."""
    manifest = verify_bundle_zip(bundle_zip)
    proj_info = dict(manifest.get("project") or {})
    src_pid = str(proj_info.get("project_id") or "").strip()
    pid = slugify(target_project_id.strip()) if (target_project_id and target_project_id.strip()) else slugify(src_pid)
    if not pid:
        raise ValueError("V balíčku chybí platné ID projektu.")

    j_host = jupyter_host or os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244")
    j_port = jupyter_port or os.environ.get("SCTEST217_JUPYTER_PORT", "8888")
    j_tok = jupyter_token or os.environ.get("SCTEST217_JUPYTER_TOKEN", "sctest217")
    jup_url = f"https://{j_host}/lab/tree/{pid}?token={j_tok}"

    # 1. Zapiš projekt (vč. publikační hlavičky) do SQLite registru cílového SCTEST217
    registry.upsert_project(
        project_id=pid,
        title=str(proj_info.get("title") or pid),
        description=str(proj_info.get("description") or ""),
        profile=str(proj_info.get("profile") or "external_rdm"),
        root_collection=f"proj-{pid}",
        jupyter_url=jup_url,
        repo_url=str(proj_info.get("repo_url") or ""),
        repo_ref=str(proj_info.get("repo_ref") or "main"),
        contract=proj_info.get("contract") or {},
        metadata=proj_info.get("metadata") or {},
    )

    # 2. Založ medailonové kolekce a nahraj všechny záznamy + soubory + metadata do Kadi4Mat
    imported_records = 0
    imported_files = 0
    imported_links = 0
    kadi_errors: List[str] = []

    pat = kadi_pat or settings.kadi_pat
    if pat:
        dst = KadiTestbedClient(host=kadi_host or settings.kadi_host, pat=pat)
        seed_project(
            dst,
            project_id=pid,
            title=str(proj_info.get("title") or pid),
            description=str(proj_info.get("description") or ""),
        )

        # Pokud se mění project_id při importu, uprav identifikátor záznamů s původním prefixem
        ident_map: Dict[str, str] = {}
        with zipfile.ZipFile(bundle_zip, "r") as zf, tempfile.TemporaryDirectory(prefix="sctest_imp_") as td:
            work = Path(td)
            for rec in manifest.get("records") or []:
                orig_ident = str(rec["identifier"])
                new_ident = (
                    orig_ident.replace(src_pid, pid, 1)
                    if (pid != src_pid and orig_ident.startswith(src_pid))
                    else orig_ident
                )[:50]
                ident_map[orig_ident] = new_ident

                layer = str(rec.get("layer") or "01-bronze")
                col_ident = _layer_collection_ident(pid, layer)
                r_dir = work / new_ident
                r_dir.mkdir(parents=True, exist_ok=True)
                local_files: List[Path] = []
                for fm in rec.get("files") or []:
                    fp = r_dir / Path(str(fm["name"])).name
                    fp.write_bytes(zf.read(str(fm["arcname"])))
                    local_files.append(fp)

                # Uprav tag project:<slug> pokud byl projekt přejmenován
                tags = []
                for tg in rec.get("tags") or []:
                    if pid != src_pid and tg == f"project:{slugify(src_pid)}":
                        tags.append(f"project:{pid}")
                    else:
                        tags.append(tg)

                try:
                    dst.create_or_update_record(
                        identifier=new_ident,
                        title=str(rec.get("title") or new_ident),
                        record_type=str(rec.get("type") or "dataset"),
                        description=str(rec.get("description") or ""),
                        extras=rec.get("extras") or [],
                        tags=tags,
                        files=local_files,
                        collection_identifier=col_ident,
                        allow_file_overwrite=True,
                    )
                    imported_records += 1
                    imported_files += len(local_files)
                except Exception as exc:
                    kadi_errors.append(f"{new_ident}: {exc}")

            # 3. Obnov směrované lineage vazby
            for lnk in manifest.get("links") or []:
                src_i = ident_map.get(str(lnk.get("from", "")))
                dst_i = ident_map.get(str(lnk.get("to", "")))
                if src_i and dst_i:
                    try:
                        dst.link_records(src_i, dst_i, name=str(lnk.get("name") or "is_derived_from"))
                        imported_links += 1
                    except Exception:
                        pass
    else:
        kadi_errors.append("Chybí Kadi4Mat PAT token — projekt byl zaregistrován jen do SQLite.")

    # 4. Volitelně obnov Jupyter notebooky do /workspace/<pid>/notebooks na CT 315
    imported_notebooks = 0
    if restore_notebooks and (manifest.get("notebooks") or []):
        with zipfile.ZipFile(bundle_zip, "r") as zf:
            nbs_raw = [
                (str(nb["name"]), zf.read(str(nb["arcname"])))
                for nb in manifest.get("notebooks") or []
                if str(nb["arcname"]) in zf.namelist()
            ]
        imported_notebooks = _upload_notebooks_to_jupyter(pid, nbs_raw, j_host, j_port, j_tok)

    return {
        "project_id": pid,
        "source_project_id": src_pid,
        "records_imported": imported_records,
        "files_imported": imported_files,
        "links_imported": imported_links,
        "notebooks_imported": imported_notebooks,
        "errors": kadi_errors,
    }


def direct_transfer_project(
    *,
    project: Dict[str, Any],
    src_kadi_host: str,
    src_kadi_pat: str,
    dst_kadi_host: str,
    dst_kadi_pat: str,
    target_project_id: Optional[str] = None,
    layers: Sequence[str] = DEFAULT_LAYERS,
    include_notebooks: bool = False,
) -> Dict[str, Any]:
    """Přímý online přenos projektu mezi dvěma dostupnými instancemi Kadi4Mat."""
    with tempfile.TemporaryDirectory(prefix="sctest_direct_") as td:
        tmp_zip = Path(td) / f"{project['project_id']}_direct.zip"
        tmp_reg = ProjectRegistry(Path(td) / "tmp_registry.sqlite3")
        exp = export_project_bundle(
            project=project,
            output_zip=tmp_zip,
            kadi_host=src_kadi_host,
            kadi_pat=src_kadi_pat,
            layers=layers,
            include_notebooks=include_notebooks,
        )
        imp = import_project_bundle(
            bundle_zip=tmp_zip,
            registry=tmp_reg,
            target_project_id=target_project_id,
            kadi_host=dst_kadi_host,
            kadi_pat=dst_kadi_pat,
            restore_notebooks=False,
        )
    return {**exp, **imp}
