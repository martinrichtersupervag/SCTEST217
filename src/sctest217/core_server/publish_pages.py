"""Automatizovaná publikace do Zenodo (DOI) a elektronický RO-Crate 1.1 export:
  - Hlavička publikačních a citačních metadat projektu (při zakládání i na detailu projektu)
  - /publish                (3-krokový automatizovaný průvodce: parametry -> výběr dat/notebooků/kódu -> DOI / ZIP export)
  - /publish/download/<id>  (Stažení archivovaného RO-Crate .rocrate.zip balíčku)
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from sctest217.core_server.ui_layout import render_shell
from sctest217.rocrate.manager import build_rocrate_zip, verify_rocrate_zip
from sctest217.zenodo.publisher import ZenodoPublisher

LICENSE_CHOICES = [
    ("CC-BY-4.0", "CC-BY-4.0 (Creative Commons Attribution 4.0 – doporučeno pro data)"),
    ("CC0-1.0", "CC0-1.0 (Public Domain Dedication)"),
    ("CC-BY-SA-4.0", "CC-BY-SA-4.0 (Attribution-ShareAlike 4.0)"),
    ("MIT", "MIT License (doporučeno pro open-source kód)"),
    ("Apache-2.0", "Apache-2.0 License (kód a software)"),
    ("GPL-3.0-only", "GNU GPL v3.0"),
]

UPLOAD_TYPE_CHOICES = [
    ("dataset", "📊 Datová sada (Dataset – měření Gold / Silver)"),
    ("workflow", "🔬 Výsledky & celé Jupyter notebooky (.ipynb + .html reporty)"),
    ("software", "🐙 Zdrojový kód / Git repozitář (GitHub / Forgejo snapshot)"),
    ("combined", "📦 Kompletní vědecký balíček (Data + Notebooky + Zdrojový kód)"),
]


def _format_author_surname_first(display_name: str) -> str:
    """Převede 'Martin Richter' na 'Richter, Martin' (pokud ještě neobsahuje čárku)."""
    clean = display_name.strip()
    if not clean or "," in clean:
        return clean or "Richter, Martin"
    parts = clean.split()
    if len(parts) >= 2:
        return f"{parts[-1]}, {' '.join(parts[:-1])}"
    return clean


def _slug_ascii(text: str) -> str:
    trans = str.maketrans(
        "áčďéěíňóřšťúůýžÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ",
        "acdeeinorstuuyzACDEEINORSTUUYZ",
    )
    s = text.translate(trans).lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_") or "author"


def default_bibtex_key(authors: str, year: str, project_id: str) -> str:
    first_author = (authors.split(";")[0] if authors else "richter").split(",")[0].strip()
    surname = _slug_ascii(first_author)
    yr = re.sub(r"[^0-9]", "", year or "")[:4] or str(datetime.now(timezone.utc).year)
    pid = _slug_ascii(project_id or "dataset")
    return f"{surname}_{yr}_{pid}"


def project_publication_header(
    project: Optional[Dict[str, Any]],
    users: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, str]:
    """Sestaví kompletní publikační hlavičku projektu (s chytrými výchozími hodnotami)."""
    proj = project or {}
    meta = dict(proj.get("metadata") or {})
    pid = str(proj.get("project_id") or "")
    raw_title = str(proj.get("title") or pid or "")

    default_author = "Richter, Martin"
    if users:
        first_u = users[0]
        if first_u.get("displayname"):
            default_author = _format_author_surname_first(str(first_u["displayname"]))

    year_now = str(datetime.now(timezone.utc).year)
    authors = str(meta.get("authors") or default_author).strip()
    year = str(meta.get("year") or year_now).strip()
    version = str(meta.get("version") or "1.0").strip()
    pub_title = str(meta.get("publication_title") or raw_title).strip()
    affiliation = str(meta.get("affiliation") or "UNOB – K217").strip()
    orcid = str(meta.get("orcid") or "").strip()
    license_id = str(meta.get("license_id") or "CC-BY-4.0").strip()
    publisher = str(meta.get("publisher") or "Zenodo").strip()
    default_kw = f"SCTEST217, K217, {pid}, FAIR" if pid else "SCTEST217, K217, FAIR"
    keywords = str(meta.get("keywords") or default_kw).strip()
    bib_key = str(meta.get("bibtex_key") or "").strip() or (
        default_bibtex_key(authors, year, pid) if pid else ""
    )
    repo_url = str(proj.get("repo_url") or meta.get("repo_url") or "").strip()
    repo_ref = str(proj.get("repo_ref") or meta.get("repo_ref") or "main").strip() or "main"
    description = str(meta.get("publication_description") or proj.get("description") or "").strip()

    return {
        "project_id": pid,
        "publication_title": pub_title,
        "authors": authors,
        "affiliation": affiliation,
        "orcid": orcid,
        "version": version,
        "year": year,
        "license_id": license_id,
        "publisher": publisher,
        "keywords": keywords,
        "bibtex_key": bib_key,
        "repo_url": repo_url,
        "repo_ref": repo_ref,
        "description": description,
    }


def extract_header_from_form(form: Dict[str, List[str]], project_id: str = "") -> Dict[str, str]:
    """Načte publikační hlavičku z POST formuláře (/projects/new, /projects/<id>/metadata nebo /publish)."""
    def _g(k: str, default: str = "") -> str:
        return ((form.get(k) or [default])[0] or "").strip()

    authors = _g("pub_authors", "Richter, Martin")
    year = _g("pub_year", str(datetime.now(timezone.utc).year))
    bib_key = _g("pub_bibtex_key") or (default_bibtex_key(authors, year, project_id) if project_id else "")
    return {
        "publication_title": _g("pub_title"),
        "authors": authors,
        "affiliation": _g("pub_affiliation", "UNOB – K217"),
        "orcid": _g("pub_orcid"),
        "version": _g("pub_version", "1.0") or "1.0",
        "year": year,
        "license_id": _g("pub_license", "CC-BY-4.0") or "CC-BY-4.0",
        "publisher": _g("pub_publisher", "Zenodo") or "Zenodo",
        "keywords": _g("pub_keywords"),
        "bibtex_key": bib_key,
        "publication_description": _g("pub_description"),
    }


def parse_creators(authors_raw: str, affiliation: str = "", orcid: str = "") -> List[Dict[str, str]]:
    """Rozparsuje autory oddělené ';' do struktury Zenodo creators."""
    items = [a.strip() for a in (authors_raw or "").split(";") if a.strip()]
    if not items:
        items = ["Richter, Martin"]
    out: List[Dict[str, str]] = []
    for idx, name in enumerate(items):
        entry: Dict[str, str] = {"name": name}
        if affiliation:
            entry["affiliation"] = affiliation
        if idx == 0 and orcid:
            entry["orcid"] = orcid
        out.append(entry)
    return out


def build_citations(
    *,
    project_id: str,
    title: str,
    authors: str,
    year: str,
    version: str,
    publisher: str,
    license_id: str,
    doi: str,
    bibtex_key: str = "",
    upload_type: str = "dataset",
    repo_url: str = "",
    git_commit_sha: str = "",
) -> Dict[str, str]:
    """Vygeneruje Data/Code Availability Statement, BibTeX (@dataset/@software) a CITATION.cff."""
    key = bibtex_key.strip() or default_bibtex_key(authors, year, project_id)
    bib_authors = " and ".join(a.strip() for a in (authors or "Richter, Martin").split(";") if a.strip())
    bib_title = title.replace(" – ", " -- ").replace(" — ", " -- ")
    entry_type = "software" if upload_type == "software" else "dataset"
    doi_clean = doi.strip() or f"10.5072/zenodo.k217.{project_id}-v{version}"
    doi_url = f"https://doi.org/{doi_clean}"

    data_stmt = (
        f"The datasets generated and analyzed during this study are available in {publisher} "
        f"at {doi_url} ({license_id})."
    )
    code_stmt = ""
    if repo_url or upload_type in ("software", "combined", "workflow"):
        clean_repo = repo_url[:-4] if repo_url.endswith(".git") else repo_url
        sha_part = f", commit SHA: {git_commit_sha[:7]}" if git_commit_sha else ""
        url_part = f" at {clean_repo}" if clean_repo else f" in {publisher} at {doi_url}"
        code_stmt = (
            f"The analysis notebooks and evaluation source code (v{version}{sha_part}) "
            f"are publicly available{url_part}."
        )

    bibtex = (
        f"@{entry_type}{{{key},\n"
        f"  author    = {{{bib_authors}}},\n"
        f"  title     = {{{bib_title}}},\n"
        f"  year      = {{{year}}},\n"
        f"  publisher = {{{publisher}}},\n"
        f"  version   = {{{version}}},\n"
        f"  doi       = {{{doi_clean}}}\n"
        f"}}"
    )

    cff_authors = []
    for raw_a in [x.strip() for x in (authors or "Richter, Martin").split(";") if x.strip()]:
        if "," in raw_a:
            fam, giv = [p.strip() for p in raw_a.split(",", 1)]
        else:
            parts = raw_a.split()
            fam = parts[-1] if parts else raw_a
            giv = " ".join(parts[:-1])
        cff_authors.append(f"  - family-names: \"{fam}\"\n    given-names: \"{giv}\"")
    cff_repo = f"repository-code: \"{repo_url}\"\n" if repo_url else ""
    cff = (
        "cff-version: 1.2.0\n"
        "message: \"If you use this dataset or software, please cite it as below.\"\n"
        f"type: {'software' if entry_type == 'software' else 'dataset'}\n"
        f"title: \"{title}\"\n"
        f"version: \"{version}\"\n"
        f"doi: \"{doi_clean}\"\n"
        f"date-released: \"{datetime.now(timezone.utc).strftime('%Y-%m-%d')}\"\n"
        f"license: \"{license_id}\"\n"
        f"{cff_repo}"
        "authors:\n" + "\n".join(cff_authors) + "\n"
    )

    return {
        "bibtex_key": key,
        "bibtex": bibtex,
        "data_availability": data_stmt,
        "code_availability": code_stmt,
        "citation_cff": cff,
    }


def render_project_header_fields_html(hdr: Dict[str, str]) -> str:
    """ HTML pole publikační hlavičky (sdílená pro /projects/new, /projects/<id> i /publish)."""
    lic_opts = "".join(
        f'<option value="{html.escape(k)}"{" selected" if k == hdr["license_id"] else ""}>{html.escape(lbl)}</option>'
        for k, lbl in LICENSE_CHOICES
    )
    return f"""
    <div class="grid">
      <label>Autor / Autoři (<code>Příjmení, Jméno</code>; více oddělte <code>;</code>)
        <input type="text" name="pub_authors" id="pubAuthors" value="{html.escape(hdr['authors'])}" placeholder="Richter, Martin">
      </label>
      <label>Pracoviště / Afiliace
        <input type="text" name="pub_affiliation" id="pubAffiliation" value="{html.escape(hdr['affiliation'])}" placeholder="UNOB – K217">
      </label>
      <label>ORCID autora (volitelné)
        <input type="text" name="pub_orcid" id="pubOrcid" value="{html.escape(hdr['orcid'])}" placeholder="0000-0002-1825-0097">
      </label>
      <label>Publikační název (anglicky – pro Zenodo DOI &amp; BibTeX)
        <input type="text" name="pub_title" id="pubTitle" value="{html.escape(hdr['publication_title'])}" placeholder="např. Icaros48 – Optical Fiber Temperature Response Dataset">
      </label>
      <label>Verze (<code>version</code>)
        <input type="text" name="pub_version" id="pubVersion" value="{html.escape(hdr['version'])}" placeholder="1.0">
      </label>
      <label>Rok publikace (<code>year</code>)
        <input type="text" name="pub_year" id="pubYear" value="{html.escape(hdr['year'])}" placeholder="2026">
      </label>
      <label>Vydavatel (<code>publisher</code>)
        <input type="text" name="pub_publisher" id="pubPublisher" value="{html.escape(hdr['publisher'])}" placeholder="Zenodo">
      </label>
      <label>Licence (FAIR / Open Access)
        <select name="pub_license" id="pubLicense">{lic_opts}</select>
      </label>
      <label>BibTeX citační klíč (<code>@dataset{{klíč,...}}</code>)
        <input type="text" name="pub_bibtex_key" id="pubBibtexKey" value="{html.escape(hdr['bibtex_key'])}" placeholder="richter_2026_icaros48">
      </label>
      <label>Klíčová slova (oddělená čárkou)
        <input type="text" name="pub_keywords" id="pubKeywords" value="{html.escape(hdr['keywords'])}" placeholder="SCTEST217, K217, optical fiber, FAIR">
      </label>
    </div>
    <label style="margin-top:8px;">Publikační abstrakt / popis pro Zenodo (volitelné)
      <textarea name="pub_description" id="pubDescription" rows="2" placeholder="Stručný anglický popis datasetu, metodiky a obsahu balíčku pro Zenodo...">{html.escape(hdr['description'])}</textarea>
    </label>
    """


def render_project_header_card(
    project: Dict[str, Any],
    users: List[Dict[str, Any]],
) -> str:
    """Rozbalovací karta na /projects/<id> pro úpravu publikační hlavičky projektu + přímý skok na /publish."""
    pid = html.escape(str(project["project_id"]))
    hdr = project_publication_header(project, users)
    fields_html = render_project_header_fields_html(hdr)
    has_saved = bool((project.get("metadata") or {}).get("authors") or (project.get("metadata") or {}).get("publication_title"))
    badge_txt = "vyplněno v hlavičce" if has_saved else "výchozí hodnoty (klikni pro uložení)"
    badge_cls = "badge-COMPLETED" if has_saved else "badge-QUEUED"

    return f"""
    <details class="card" style="border-left:4px solid #6366f1;margin-top:1rem;">
      <summary style="cursor:pointer;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;font-weight:700;color:#1e1b4b;">
        <span>📋 Hlavička projektu &amp; Publikační metadata (Zenodo DOI / RO-Crate / BibTeX)
          <span class="badge {badge_cls}" style="margin-left:6px;">{badge_txt}</span>
        </span>
        <a class="btn small" href="/publish?project={pid}" onclick="event.stopPropagation();">🔖 Přejít na Publikaci &amp; Export →</a>
      </summary>
      <p style="font-size:0.83rem;color:#475569;margin:0.6rem 0 0.8rem;">
        Tyto údaje tvoří trvalou hlavičku projektu <code>{pid}</code>. Automaticky se předvyplňují při každém
        exportu RO-Crate nebo publikaci do Zenodo (kde je pak už jen zkontrolujete).
      </p>
      <form method="POST" action="/ui/projects/{pid}/metadata">
        {fields_html}
        <div class="grid" style="margin-top:8px;">
          <label>URL Git repozitáře projektu (GitHub / Forgejo – pro archivaci kódu)
            <input type="text" name="repo_url" value="{html.escape(hdr['repo_url'])}" placeholder="např. https://github.com/martinrichtersupervag/{pid}.git">
          </label>
          <label>Výchozí větev / release tag
            <input type="text" name="repo_ref" value="{html.escape(hdr['repo_ref'])}" placeholder="main / devel / v1.0.0">
          </label>
        </div>
        <div style="margin-top:10px;display:flex;gap:10px;flex-wrap:wrap;">
          <button type="submit">💾 Uložit hlavičku projektu</button>
          <a class="btn secondary" href="/publish?project={pid}">🔖 Otevřít průvodce publikací do Zenodo</a>
        </div>
      </form>
    </details>
    """


# ==============================================================================
# Zjišťování dostupných zdrojů projektu (Kadi4Mat záznamy + Jupyter notebooky)
# ==============================================================================

def list_project_jupyter_notebooks(project_id: str) -> List[Dict[str, Any]]:
    """Vrátí seznam .ipynb notebooků projektu z CT 315 přes Jupyter REST API (s SSH fallbackem)."""
    jip = os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244")
    jport = os.environ.get("SCTEST217_JUPYTER_PORT", "8888")
    token = os.environ.get("SCTEST217_JUPYTER_TOKEN", "sctest217")
    items_out: List[Dict[str, Any]] = []
    try:
        r = requests.get(
            f"http://{jip}:{jport}/api/contents/{project_id}/notebooks",
            params={"token": token},
            timeout=4,
        )
        if r.ok:
            for item in sorted(r.json().get("content") or [], key=lambda x: x.get("name", "")):
                name = str(item.get("name") or "")
                if name.endswith(".ipynb"):
                    items_out.append(
                        {
                            "name": name,
                            "size_kb": round(int(item.get("size") or 0) / 1024.0, 1),
                            "last_modified": str(item.get("last_modified") or "")[:16].replace("T", " "),
                        }
                    )
            if items_out:
                return items_out
    except Exception:
        pass

    # Fallback přes SSH
    try:
        out_nb = subprocess.check_output(
            [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=2", "-o", "StrictHostKeyChecking=no",
                f"root@{jip}", f"ls -1 /workspace/{project_id}/notebooks/*.ipynb 2>/dev/null || true",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=4,
        )
        for line in sorted(out_nb.splitlines()):
            if line.strip().endswith(".ipynb"):
                items_out.append({"name": Path(line.strip()).name, "size_kb": 0.0, "last_modified": ""})
    except Exception:
        pass
    return items_out


def list_project_kadi_records(project_id: str, kadi_pat: Optional[str] = None) -> Dict[str, List[Dict[str, Any]]]:
    """Načte záznamy projektu rozdělené podle vrstev gold / silver / bronze."""
    out: Dict[str, List[Dict[str, Any]]] = {"gold": [], "silver": [], "bronze": []}
    if not project_id:
        return out
    try:
        from sctest217.sdk.client import TestbedClient

        tb = TestbedClient(project_id=project_id, kadi_pat=kadi_pat) if kadi_pat else TestbedClient(project_id=project_id)
        for layer in ("gold", "silver", "bronze"):
            try:
                out[layer] = tb.list_records(layer=layer, per_page=50)
            except Exception:
                out[layer] = []
    except Exception:
        pass
    return out


# ==============================================================================
# Elektronické sestavení RO-Crate 1.1 balíčku (Data + Notebooky + Git kód)
# ==============================================================================

def _fetch_jupyter_notebooks_to_dir(
    project_id: str,
    notebook_names: List[str],
    dest_dir: Path,
    export_html: bool = True,
) -> List[Tuple[Path, str]]:
    """Stáhne vybrané .ipynb z CT 315 (a volitelně vyrenderuje čitelné .html reporty)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    jip = os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244")
    jport = os.environ.get("SCTEST217_JUPYTER_PORT", "8888")
    token = os.environ.get("SCTEST217_JUPYTER_TOKEN", "sctest217")
    collected: List[Tuple[Path, str]] = []

    for raw_name in notebook_names:
        safe_name = Path(raw_name).name
        if not safe_name.endswith(".ipynb"):
            continue
        local_nb = dest_dir / safe_name
        fetched = False

        # 1. Primárně přes JupyterLab REST Contents API
        try:
            r = requests.get(
                f"http://{jip}:{jport}/api/contents/{project_id}/notebooks/{safe_name}",
                params={"token": token},
                timeout=20,
            )
            if r.ok:
                data = r.json()
                content = data.get("content")
                if isinstance(content, dict):
                    local_nb.write_text(json.dumps(content, ensure_ascii=False, indent=1), encoding="utf-8")
                    fetched = True
                elif isinstance(content, str):
                    local_nb.write_text(content, encoding="utf-8")
                    fetched = True
        except Exception:
            pass

        # 2. Fallback přes SSH cat
        if not fetched:
            try:
                raw_nb = subprocess.check_output(
                    [
                        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", "-o", "StrictHostKeyChecking=no",
                        f"root@{jip}", f"cat '/workspace/{project_id}/notebooks/{safe_name}'",
                    ],
                    timeout=15,
                )
                if raw_nb:
                    local_nb.write_bytes(raw_nb)
                    fetched = True
            except Exception:
                pass

        if fetched and local_nb.is_file():
            collected.append((local_nb, f"notebooks/{safe_name}"))
            if export_html:
                html_path = local_nb.with_suffix(".html")
                rendered = False
                # Zkus lokální nbconvert, případně na CT 315 přes SSH
                for cmd in (
                    ["jupyter", "nbconvert", "--to", "html", "--output", html_path.name, "--output-dir", str(dest_dir), str(local_nb)],
                    ["python3", "-m", "nbconvert", "--to", "html", "--output", html_path.name, "--output-dir", str(dest_dir), str(local_nb)],
                    ["python", "-m", "nbconvert", "--to", "html", "--output", html_path.name, "--output-dir", str(dest_dir), str(local_nb)],
                ):
                    if shutil.which(cmd[0]):
                        try:
                            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
                            rendered = html_path.is_file()
                            if rendered:
                                break
                        except Exception:
                            pass
                if not rendered:
                    try:
                        raw_html = subprocess.check_output(
                            [
                                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", "-o", "StrictHostKeyChecking=no",
                                f"root@{jip}",
                                f"/opt/sctest217/.venv/bin/jupyter nbconvert --to html --stdout '/workspace/{project_id}/notebooks/{safe_name}'",
                            ],
                            stderr=subprocess.DEVNULL,
                            timeout=90,
                        )
                        if raw_html:
                            html_path.write_bytes(raw_html)
                            rendered = True
                    except Exception:
                        pass
                if rendered and html_path.is_file():
                    collected.append((html_path, f"notebooks/{html_path.name}"))

    return collected


def _snapshot_git_repository(
    repo_url: str,
    repo_ref: str,
    dest_dir: Path,
) -> Tuple[List[Tuple[Path, str]], str]:
    """Naklonuje čistý snapshot kódu z GitHubu / Forgejo a zabalí jej bez .git metadat."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    clone_dir = dest_dir / "repo_clone"
    clean_url = repo_url.strip()
    ref = (repo_ref or "").strip()

    # Zkus rychlý mělký klon větve/tagu; pokud je ref konkrétní commit SHA, udělej plný klon + checkout
    cloned = False
    if ref:
        res = subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", ref, clean_url, str(clone_dir)],
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        cloned = res.returncode == 0
    if not cloned:
        if clone_dir.exists():
            shutil.rmtree(clone_dir, ignore_errors=True)
        res2 = subprocess.run(
            ["git", "clone", clean_url, str(clone_dir)],
            capture_output=True,
            text=True,
            timeout=180,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if res2.returncode != 0:
            err_msg = (res2.stderr or res2.stdout or "git clone selhal").strip()[-240:]
            raise RuntimeError(f"Nelze stáhnout Git repozitář '{clean_url}': {err_msg}")
        if ref:
            co = subprocess.run(
                ["git", "-C", str(clone_dir), "checkout", ref],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if co.returncode != 0:
                err_co = (co.stderr or co.stdout or "").strip()[-200:]
                raise RuntimeError(f"Větev/tag/commit '{ref}' v repozitáři '{clean_url}' nenalezen: {err_co}")

    sha = subprocess.check_output(
        ["git", "-C", str(clone_dir), "rev-parse", "HEAD"],
        text=True,
        timeout=15,
    ).strip()

    repo_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", Path(clean_url.rstrip("/")).stem) or "repository"
    short_sha = sha[:7] if sha else "head"
    code_zip = dest_dir / f"{repo_name}-{short_sha}.zip"

    file_count = 0
    with zipfile.ZipFile(code_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(clone_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(clone_dir)
            if ".git" in rel.parts:
                continue
            zf.write(p, arcname=f"{repo_name}-{short_sha}/{rel.as_posix()}")
            file_count += 1

    prov = {
        "repo_url": clean_url,
        "requested_ref": ref or "HEAD",
        "resolved_commit_sha": sha,
        "files_archived": file_count,
        "archived_at": datetime.now(timezone.utc).isoformat(),
    }
    prov_file = dest_dir / "GIT_PROVENANCE.json"
    prov_file.write_text(json.dumps(prov, ensure_ascii=False, indent=2), encoding="utf-8")

    return [
        (code_zip, f"code/{code_zip.name}"),
        (prov_file, "code/GIT_PROVENANCE.json"),
    ], sha


def assemble_and_optionally_publish(
    *,
    project_id: str,
    title: str,
    description: str,
    authors: str,
    affiliation: str,
    orcid: str,
    version: str,
    year: str,
    publisher: str,
    license_id: str,
    keywords_raw: str,
    bibtex_key: str,
    layer: str,
    upload_type: str,
    kadi_records: List[str],
    notebooks: List[str],
    export_notebooks_html: bool,
    include_git_code: bool,
    git_repo_url: str,
    git_repo_ref: str,
    extra_uploads: List[Tuple[str, bytes]],
    output_dir: Path,
    publish_to_zenodo: bool,
    kadi_pat: Optional[str] = None,
    zenodo_url: Optional[str] = None,
    zenodo_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Sestaví a ověří RO-Crate 1.1 archiv (data + notebooky + Git kód + citace) a volitelně publikuje DOI."""
    output_dir.mkdir(parents=True, exist_ok=True)
    creators = parse_creators(authors, affiliation=affiliation, orcid=orcid)
    keywords = [k.strip() for k in (keywords_raw or "").split(",") if k.strip()] or ["SCTEST217", "K217", project_id]

    with tempfile.TemporaryDirectory(prefix=f"sctest_pub_{project_id}_") as td:
        work = Path(td)
        staged: List[Tuple[Path, str]] = []
        git_sha = ""

        # 1. Datové sady z Kadi4Mat
        if kadi_records:
            from sctest217.sdk.client import TestbedClient

            tb = TestbedClient(project_id=project_id, kadi_pat=kadi_pat) if kadi_pat else TestbedClient(project_id=project_id)
            for rec_id in kadi_records:
                rid = rec_id.strip()
                if not rid:
                    continue
                rec_dir = tb.fetch_record(rid, dest_dir=work / "kadi" / rid)
                for fp in sorted(rec_dir.rglob("*")):
                    if fp.is_file():
                        rel = fp.relative_to(rec_dir).as_posix()
                        staged.append((fp, f"datasets/{rid}/{rel}"))

        # 2. Výsledky a celé Jupyter notebooky (+ .html reporty)
        if notebooks:
            nb_staged = _fetch_jupyter_notebooks_to_dir(
                project_id=project_id,
                notebook_names=notebooks,
                dest_dir=work / "notebooks",
                export_html=export_notebooks_html,
            )
            staged.extend(nb_staged)

        # 3. Zdrojový kód z GitHubu / Forgejo
        if include_git_code and git_repo_url.strip():
            git_staged, git_sha = _snapshot_git_repository(
                repo_url=git_repo_url.strip(),
                repo_ref=git_repo_ref.strip(),
                dest_dir=work / "git",
            )
            staged.extend(git_staged)

        # 4. Případné ručně přiložené soubory z prohlížeče
        if extra_uploads:
            up_dir = work / "extra"
            up_dir.mkdir(parents=True, exist_ok=True)
            for fname, payload in extra_uploads:
                safe_fn = Path(fname).name
                if not safe_fn:
                    continue
                fp = up_dir / safe_fn
                fp.write_bytes(payload)
                staged.append((fp, f"attachments/{safe_fn}"))

        if not staged:
            raise ValueError(
                "Nebyl vybrán žádný obsah k zabalení (označ alespoň 1 Kadi4Mat záznam, Jupyter notebook, Git repozitář nebo přilož soubor)."
            )

        # Předběžné citace do archivu (před přidělením finálního DOI použijeme předběžné / po publikaci přepíšeme v DB)
        prelim_cit = build_citations(
            project_id=project_id,
            title=title,
            authors=authors,
            year=year,
            version=version,
            publisher=publisher,
            license_id=license_id,
            doi="",
            bibtex_key=bibtex_key,
            upload_type=upload_type,
            repo_url=git_repo_url if include_git_code else "",
            git_commit_sha=git_sha,
        )
        cit_dir = work / "citations"
        cit_dir.mkdir(parents=True, exist_ok=True)
        bib_f = cit_dir / "CITATION.bib"
        bib_f.write_text(prelim_cit["bibtex"] + "\n", encoding="utf-8")
        cff_f = cit_dir / "CITATION.cff"
        cff_f.write_text(prelim_cit["citation_cff"], encoding="utf-8")
        avail_lines = [prelim_cit["data_availability"]]
        if prelim_cit["code_availability"]:
            avail_lines.append(prelim_cit["code_availability"])
        avail_f = cit_dir / "AVAILABILITY_STATEMENT.txt"
        avail_f.write_text("\n\n".join(avail_lines) + "\n", encoding="utf-8")

        staged.extend([
            (bib_f, "CITATION.bib"),
            (cff_f, "CITATION.cff"),
            (avail_f, "AVAILABILITY_STATEMENT.txt"),
        ])

        ver_slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", version) or "1.0"
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        archive_name = f"{project_id}_v{ver_slug}_{upload_type}_{ts}.rocrate.zip"
        archive_path = output_dir / archive_name

        extra_meta = {
            "upload_type": upload_type,
            "layer": layer,
            "year": year,
            "publisher": publisher,
            "bibtex_key": prelim_cit["bibtex_key"],
            "kadi_records": kadi_records,
            "notebooks": notebooks,
            "git_repo_url": git_repo_url if include_git_code else "",
            "git_repo_ref": git_repo_ref if include_git_code else "",
            "git_commit_sha": git_sha,
        }

        crate_info = build_rocrate_zip(
            project_id=project_id,
            title=title,
            files=staged,
            output_zip=archive_path,
            description=description,
            license_id=license_id,
            extra_metadata=extra_meta,
            version=version,
            creators=creators,
            keywords=keywords,
        )
        ver_info = verify_rocrate_zip(archive_path)

        doi = ""
        dep_id = ""
        zenodo_rec_url = ""
        if publish_to_zenodo:
            zp = ZenodoPublisher(base_url=zenodo_url, token=zenodo_token)
            pub_resp = zp.publish_dataset(
                project_id=project_id,
                title=title,
                description=description,
                files=[archive_path],
                creators=creators,
                layer=layer,
                license_id=license_id,
                keywords=keywords,
                upload_type=upload_type,
                version=version,
                lineage_records=kadi_records,
            )
            doi = str(pub_resp.get("doi") or "")
            dep_id = str(pub_resp.get("id") or "")
            zenodo_rec_url = f"{zp.base_url}/records/{dep_id}"

        final_cit = build_citations(
            project_id=project_id,
            title=title,
            authors=authors,
            year=year,
            version=version,
            publisher=publisher,
            license_id=license_id,
            doi=doi,
            bibtex_key=bibtex_key,
            upload_type=upload_type,
            repo_url=git_repo_url if include_git_code else "",
            git_commit_sha=git_sha,
        )

        return {
            "archive_path": str(archive_path),
            "archive_name": archive_name,
            "archive_sha256": crate_info["archive_sha256"],
            "files_count": crate_info["files_count"],
            "verified": ver_info["valid"],
            "bundled_arcnames": [arc for _, arc in staged],
            "git_commit_sha": git_sha,
            "doi": doi,
            "deposition_id": dep_id,
            "zenodo_url": zenodo_rec_url,
            **final_cit,
        }


# ==============================================================================
# HTML Stránka /publish (Automatizovaná publikace do Zenodo & RO-Crate export)
# ==============================================================================

def render_publish_page(
    *,
    selected_project: Optional[Dict[str, Any]],
    projects: List[Dict[str, Any]],
    users: List[Dict[str, Any]],
    kadi_records_by_layer: Dict[str, List[Dict[str, Any]]],
    notebooks: List[Dict[str, Any]],
    publications: List[Dict[str, Any]],
    highlighted_pub: Optional[Dict[str, Any]] = None,
    zenodo_public_url: str = "",
    toast_message: str = "",
) -> str:
    """3-krokový automatizovaný průvodce publikací do Zenodo a exportem RO-Crate 1.1."""
    pid = str(selected_project["project_id"]) if selected_project else ""
    hdr = project_publication_header(selected_project, users)

    proj_opts = "".join(
        f'<option value="{html.escape(str(p["project_id"]))}"{" selected" if str(p["project_id"]) == pid else ""}>'
        f'{html.escape(str(p["project_id"]))} – {html.escape(str(p.get("title", "")))}</option>'
        for p in projects
    ) or '<option value="">(nejprve zaregistrujte projekt)</option>'

    # --- Banner s hotovou publikací a citací (Data/Code Availability + BibTeX jako na obrázku) ---
    result_banner = ""
    if highlighted_pub:
        hp = highlighted_pub
        man = hp.get("manifest") or {}
        cit = build_citations(
            project_id=str(hp.get("project_id", pid)),
            title=str(hp.get("title", "")),
            authors=str(hp.get("authors") or hdr["authors"]),
            year=str(hp.get("year") or hdr["year"]),
            version=str(hp.get("version") or "1.0"),
            publisher=str(hp.get("publisher") or "Zenodo"),
            license_id=str(hp.get("license_id") or "CC-BY-4.0"),
            doi=str(hp.get("doi", "")),
            bibtex_key=str(hp.get("bibtex_key") or ""),
            upload_type=str(hp.get("upload_type") or "dataset"),
            repo_url=str(man.get("git_repo_url") or ""),
            git_commit_sha=str(man.get("git_commit_sha") or ""),
        )
        dl_btn = (
            f'<a class="btn" href="/publish/download/{int(hp["id"])}">⬇ Stáhnout zabalený RO-Crate (.rocrate.zip)</a>'
            if hp.get("archive_path") and Path(str(hp["archive_path"])).is_file()
            else ""
        )
        zen_btn = (
            f'<a class="btn secondary" href="{html.escape(zenodo_public_url or hp.get("zenodo_url",""))}" target="_blank">↗ Otevřít v Zenodo Sandboxu</a>'
            if (zenodo_public_url or hp.get("zenodo_url"))
            else ""
        )
        avail_block = cit["data_availability"] + (
            "\n\n" + cit["code_availability"] if cit["code_availability"] else ""
        )
        bundled_list = ", ".join(f"<code>{html.escape(x)}</code>" for x in (man.get("bundled_arcnames") or [])[:12])
        if len(man.get("bundled_arcnames") or []) > 12:
            bundled_list += f" … (+{len(man['bundled_arcnames']) - 12} dalších)"

        result_banner = f"""
        <div class="card" style="border-left:5px solid #059669;background:#f0fdf4;">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:10px;">
            <div>
              <span class="badge badge-COMPLETED">PUBLIKOVÁNO · DOI PŘIDĚLENO</span>
              <h2 style="margin:6px 0 4px;">🔖 {html.escape(str(hp.get('title','')))} (v{html.escape(str(hp.get('version','1.0')))})</h2>
              <div style="font-size:0.86rem;color:#1e293b;">
                <b>DOI:</b> <code style="font-size:0.95rem;background:#dcfce7;color:#166534;">{html.escape(str(hp.get('doi','')))}</code> ·
                <b>SHA-256:</b> <code>{html.escape(str(hp.get('rocrate_sha256',''))[:20])}…</code> ·
                <b>Typ:</b> <code>{html.escape(str(hp.get('upload_type','dataset')))}</code>
              </div>
              {f'<div style="font-size:0.8rem;color:#475569;margin-top:4px;">Zabalený obsah: {bundled_list}</div>' if bundled_list else ''}
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              {dl_btn}
              {zen_btn}
            </div>
          </div>

          <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(380px,1fr));margin-top:0.9rem;">
            <div>
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
                <b style="font-size:0.84rem;color:#14532d;">Data / Code Availability Statement (do článku):</b>
                <button type="button" class="small secondary" onclick="navigator.clipboard.writeText(document.getElementById('resAvail').innerText)">📋 Kopírovat</button>
              </div>
              <pre id="resAvail" style="background:#0f172a;color:#e2e8f0;padding:0.85rem;border-radius:8px;white-space:pre-wrap;font-size:0.82rem;margin:0;">{html.escape(avail_block)}</pre>
            </div>
            <div>
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
                <b style="font-size:0.84rem;color:#14532d;">BibTeX citace (do literatury článku):</b>
                <button type="button" class="small secondary" onclick="navigator.clipboard.writeText(document.getElementById('resBib').innerText)">📋 Kopírovat</button>
              </div>
              <pre id="resBib" style="background:#0f172a;color:#e2e8f0;padding:0.85rem;border-radius:8px;overflow-x:auto;font-size:0.82rem;margin:0;">{html.escape(cit['bibtex'])}</pre>
            </div>
          </div>
        </div>
        """

    # --- Kadi4Mat záznamy k zabalení ---
    rec_boxes: List[str] = []
    badge_styles = {
        "gold": ("#fef08a", "#854d0e", "🥇 gold"),
        "silver": ("#e0f2fe", "#075985", "🥈 silver"),
        "bronze": ("#fef3c7", "#92400e", "🥉 bronze"),
    }
    gold_exists = bool(kadi_records_by_layer.get("gold"))
    for lyr in ("gold", "silver", "bronze"):
        bg, fg, lbl = badge_styles[lyr]
        for rec in kadi_records_by_layer.get(lyr) or []:
            rid = html.escape(str(rec.get("identifier", "")))
            ttl = html.escape(str(rec.get("title", ""))[:52])
            checked = " checked" if (lyr == "gold" and gold_exists) else ""
            rec_boxes.append(
                f'<label style="flex-direction:row;align-items:center;font-weight:500;font-size:0.83rem;gap:6px;padding:4px 6px;border-radius:5px;background:#f8fafc;">'
                f'<input type="checkbox" name="kadi_records" value="{rid}" data-rec-layer="{lyr}"{checked}>'
                f'<span class="badge" style="background:{bg};color:{fg};">{lbl}</span>'
                f'<code>{rid}</code> <span style="color:#334155;">{ttl}</span></label>'
            )
    kadi_html = (
        '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(320px,1fr));max-height:210px;overflow:auto;padding:8px;border:1px solid #cbd5e1;border-radius:6px;background:#fff;">'
        + "".join(rec_boxes)
        + "</div>"
        if rec_boxes
        else '<div style="font-size:0.84rem;color:#64748b;padding:8px;border:1px dashed #cbd5e1;border-radius:6px;">V Kadi4Mat zatím nejsou záznamy pro tento projekt (nebo není synchronizován PAT token).</div>'
    )

    # --- Jupyter notebooky k zabalení ---
    nb_boxes: List[str] = []
    for nb in notebooks:
        nb_name = html.escape(str(nb["name"]))
        sz = f" ({nb['size_kb']} kB)" if nb.get("size_kb") else ""
        nb_boxes.append(
            f'<label style="flex-direction:row;align-items:center;font-weight:500;font-size:0.83rem;gap:6px;padding:4px 6px;border-radius:5px;background:#f8fafc;">'
            f'<input type="checkbox" name="notebooks" value="{nb_name}" class="nb-chk">'
            f'📓 <code>{nb_name}</code><span style="color:#64748b;font-size:0.78rem;">{html.escape(sz)}</span></label>'
        )
    nb_html = (
        '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr));max-height:190px;overflow:auto;padding:8px;border:1px solid #cbd5e1;border-radius:6px;background:#fff;">'
        + "".join(nb_boxes)
        + "</div>"
        if nb_boxes
        else f'<div style="font-size:0.84rem;color:#64748b;padding:8px;border:1px dashed #cbd5e1;border-radius:6px;">Ve složce <code>/workspace/{html.escape(pid)}/notebooks</code> na CT 315 zatím nejsou žádné <code>.ipynb</code> notebooky.</div>'
    )

    ut_opts = "".join(
        f'<option value="{html.escape(k)}">{html.escape(lbl)}</option>' for k, lbl in UPLOAD_TYPE_CHOICES
    )
    default_layer = "GOLD" if gold_exists else "SILVER"
    layer_opts = "".join(
        f'<option value="{k}"{" selected" if k == default_layer else ""}>{lbl}</option>'
        for k, lbl in [
            ("GOLD", "🥇 GOLD – Finální ověřený dataset / výsledky (Conclusion)"),
            ("SILVER", "🥈 SILVER – Zpracovaná / analyzovaná data (Results)"),
            ("BRONZE", "🥉 BRONZE – Surová primární měření"),
        ]
    )
    header_fields_html = render_project_header_fields_html(hdr)

    # --- Tabulka historie publikací ---
    hist_rows: List[str] = []
    for pub in publications:
        pub_id = int(pub["id"])
        p_pid = html.escape(str(pub.get("project_id", "")))
        has_zip = bool(pub.get("archive_path") and Path(str(pub["archive_path"])).is_file())
        dl_link = (
            f'<a class="btn small secondary" href="/publish/download/{pub_id}">⬇ .rocrate.zip</a>'
            if has_zip
            else ""
        )
        hist_rows.append(
            f"<tr>"
            f"<td><b>{p_pid}</b><br><small>v{html.escape(str(pub.get('version') or '1.0'))} · <code>{html.escape(str(pub.get('upload_type') or 'dataset'))}</code></small></td>"
            f"<td><b>{html.escape(str(pub.get('title', '')))}</b><br><small>{html.escape(str(pub.get('authors') or ''))}</small></td>"
            f"<td><code>{html.escape(str(pub.get('doi', '')))}</code></td>"
            f"<td><span class='badge badge-COMPLETED'>{html.escape(str(pub.get('layer', 'SILVER')))}</span><br><small><code>{html.escape(str(pub.get('license_id') or 'CC-BY-4.0'))}</code></small></td>"
            f"<td><small>{html.escape(str(pub.get('published_at', ''))[:16].replace('T', ' '))}</small></td>"
            f"<td style='white-space:nowrap;'><a class='btn small' href='/publish?project={p_pid}&amp;pub_id={pub_id}'>📋 Citace &amp; BibTeX</a> {dl_link}</td>"
            f"</tr>"
        )
    hist_table = "".join(hist_rows) or "<tr><td colspan='6'>Zatím nebyly vytvořeny žádné DOI publikace.</td></tr>"

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
      <div>
        <h1 style="margin-bottom:2px;">🔖 Automatizovaná publikace do Zenodo (DOI) &amp; RO-Crate 1.1 export</h1>
        <div style="font-size:0.86rem;color:#475569;">
          Elektronicky zabalí <b>datové sady z Kadi4Mat</b>, <b>celé vyhodnocené Jupyter notebooky (.ipynb + .html)</b>
          i <b>zdrojový kód z GitHubu / Forgejo</b> se SHA-256 součty, publikuje DOI a vygeneruje hotový <b>BibTeX</b>.
        </div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        <label style="flex-direction:row;align-items:center;gap:6px;background:#fff;padding:6px 10px;border:1px solid #cbd5e1;border-radius:8px;">
          <span>📁 Projekt:</span>
          <select onchange="if(this.value) window.location.href='/publish?project='+encodeURIComponent(this.value);">
            {proj_opts}
          </select>
        </label>
        {f'<a class="btn secondary" href="/projects/{html.escape(pid)}">← Detail projektu {html.escape(pid)}</a>' if pid else ''}
      </div>
    </div>

    {result_banner}

    <div class="card" style="margin-top:1rem;">
      <form method="POST" action="/ui/publish" enctype="multipart/form-data" id="publishForm">
        <input type="hidden" name="project_id" value="{html.escape(pid)}">

        <fieldset>
          <legend><span class="step-num">1</span> Publikační a citační parametry (převzato z hlavičky projektu – k editaci)</legend>
          <div class="grid" style="margin-bottom:10px;">
            <label>Co publikujete / exportujete (Typ balíčku)
              <select name="upload_type" id="pubUploadType" onchange="updateLiveCitationPreview();">{ut_opts}</select>
            </label>
            <label>Medailonová vrstva
              <select name="layer">{layer_opts}</select>
            </label>
          </div>
          {header_fields_html}
          <div style="margin-top:10px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
            <label style="flex-direction:row;align-items:center;font-weight:500;">
              <input type="checkbox" name="save_project_header" value="1" checked>
              💾 Uložit případné úpravy těchto parametrů zpět do hlavičky projektu <code>{html.escape(pid or '—')}</code>
            </label>
          </div>

          <details style="margin-top:10px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px 12px;">
            <summary style="cursor:pointer;font-weight:600;font-size:0.84rem;color:#0f4c4a;">👁️ Živý náhled generovaného BibTeX &amp; Data Availability Statement</summary>
            <pre id="liveBibPreview" style="background:#0f172a;color:#e2e8f0;padding:0.8rem;border-radius:6px;font-size:0.8rem;margin:8px 0 0;overflow-x:auto;"></pre>
          </details>
        </fieldset>

        <fieldset>
          <legend><span class="step-num">2</span> Obsah balíčku RO-Crate 1.1 (Data z Kadi4Mat · Celé notebooky · Kód z GitHubu/Forgejo)</legend>

          <div style="margin-bottom:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:5px;flex-wrap:wrap;gap:6px;">
              <b style="font-size:0.86rem;color:#1e293b;">📦 A) Datové sady z Kadi4Mat (<code>datasets/&lt;record_id&gt;/</code>):</b>
              <div style="display:flex;gap:6px;">
                <button type="button" class="small secondary" onclick="toggleLayerChecks('gold', true)">Vybrat Gold</button>
                <button type="button" class="small secondary" onclick="toggleLayerChecks('silver', true)">Vybrat Silver</button>
                <button type="button" class="small secondary" onclick="toggleLayerChecks('', false)">Zrušit výběr dat</button>
              </div>
            </div>
            {kadi_html}
          </div>

          <div style="margin-bottom:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:5px;flex-wrap:wrap;gap:6px;">
              <b style="font-size:0.86rem;color:#1e293b;">🔬 B) Výsledky a celé Jupyter notebooky z CT 315 (<code>notebooks/*.ipynb</code>):</b>
              <div style="display:flex;gap:6px;">
                <button type="button" class="small secondary" onclick="document.querySelectorAll('.nb-chk').forEach(c=>c.checked=true)">Vybrat všechny notebooky</button>
                <button type="button" class="small secondary" onclick="document.querySelectorAll('.nb-chk').forEach(c=>c.checked=false)">Zrušit výběr</button>
              </div>
            </div>
            {nb_html}
            <label style="flex-direction:row;align-items:center;font-weight:500;margin-top:6px;font-size:0.83rem;">
              <input type="checkbox" name="export_notebooks_html" value="1" checked>
              Automaticky vyrenderovat a přiložit i čitelné <code>.html</code> reporty vybraných notebooků (<code>nbconvert</code>)
            </label>
          </div>

          <div style="margin-bottom:12px;padding:10px 12px;border:1px solid #cbd5e1;border-radius:6px;background:#fff;">
            <label style="flex-direction:row;align-items:center;font-weight:700;font-size:0.86rem;color:#1e293b;margin-bottom:8px;">
              <input type="checkbox" name="include_git_code" id="incGitCode" value="1" {"checked" if hdr["repo_url"] else ""} onchange="updateLiveCitationPreview();">
              🐙 C) Automaticky stáhnout a zabalit zdrojový kód z GitHubu / Forgejo (<code>code/&lt;repo&gt;-&lt;sha&gt;.zip</code> + <code>GIT_PROVENANCE.json</code>)
            </label>
            <div class="grid">
              <label>URL Git repozitáře (GitHub.com / Forgejo / GitLab)
                <input type="text" name="git_repo_url" id="pubRepoUrl" value="{html.escape(hdr['repo_url'])}"
                       placeholder="např. https://github.com/martinrichtersupervag/{html.escape(pid or 'icaros48')}.git"
                       oninput="updateLiveCitationPreview();">
              </label>
              <label>Větev, release tag nebo commit SHA
                <input type="text" name="git_repo_ref" value="{html.escape(hdr['repo_ref'])}" placeholder="main / devel / v1.0.0">
              </label>
            </div>
          </div>

          <div>
            <label>📎 D) Volitelně přiložit další lokální soubory z počítače (např. PDF reporty, tabulky, vlastní .zip)
              <input type="file" name="extra_files" multiple>
            </label>
          </div>
        </fieldset>

        <fieldset style="background:#f0fdfa;border-color:#5eead4;">
          <legend><span class="step-num">3</span> Elektronické zabalení (SHA-256 + RO-Crate 1.1 + CITATION.bib/.cff) a publikace</legend>
          <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:center;">
            <button type="submit" name="action" value="publish_zenodo" {'disabled' if not pid else ''}>
              🚀 Zabalit RO-Crate + Publikovat do Zenodo (získat DOI &amp; BibTeX)
            </button>
            <button type="submit" name="action" value="export_only" class="secondary" {'disabled' if not pid else ''}>
              ⬇ Pouze elektronicky zabalit a stáhnout RO-Crate (.rocrate.zip)
            </button>
          </div>
          <div style="font-size:0.8rem;color:#115e59;margin-top:6px;">
            Oba režimy vytvoří kryptograficky ověřený <code>.rocrate.zip</code> se soubory <code>ro-crate-metadata.json</code>,
            <code>CITATION.bib</code>, <code>CITATION.cff</code> a <code>AVAILABILITY_STATEMENT.txt</code>.
          </div>
        </fieldset>
      </form>
    </div>

    <h2 id="history">📜 Historie DOI publikací &amp; archiv RO-Crate balíčků</h2>
    <table>
      <thead><tr><th>Projekt / Verze</th><th>Název &amp; Autoři</th><th>Přidělené DOI</th><th>Vrstva / Licence</th><th>Publikováno</th><th>Akce</th></tr></thead>
      <tbody>{hist_table}</tbody>
    </table>

    <script>
    function toggleLayerChecks(layer, state) {{
      document.querySelectorAll('input[name="kadi_records"]').forEach(chk => {{
        if (!layer || chk.getAttribute('data-rec-layer') === layer) chk.checked = state;
      }});
    }}
    function updateLiveCitationPreview() {{
      const pid = {json.dumps(pid or "project")};
      const title = (document.getElementById('pubTitle')?.value || pid).replace(/ – /g, ' -- ');
      const rawAuth = document.getElementById('pubAuthors')?.value || 'Richter, Martin';
      const auth = rawAuth.split(';').map(s => s.trim()).filter(Boolean).join(' and ');
      const year = document.getElementById('pubYear')?.value || '2026';
      const ver = document.getElementById('pubVersion')?.value || '1.0';
      const pub = document.getElementById('pubPublisher')?.value || 'Zenodo';
      const lic = document.getElementById('pubLicense')?.value || 'CC-BY-4.0';
      const key = document.getElementById('pubBibtexKey')?.value || ('author_' + year + '_' + pid);
      const ut = document.getElementById('pubUploadType')?.value || 'dataset';
      const etype = (ut === 'software') ? 'software' : 'dataset';
      const doi = '10.5072/zenodo.k217.' + pid + '-v' + ver;
      const incGit = document.getElementById('incGitCode')?.checked;
      const repo = (document.getElementById('pubRepoUrl')?.value || '').replace(/\\.git$/, '');

      let txt = '# --- Data Availability Statement (do článku) ---\\n';
      txt += '# The datasets generated and analyzed during this study are available in ' + pub + '\\n';
      txt += '# at https://doi.org/' + doi + ' (' + lic + ').\\n';
      if (incGit && repo) {{
        txt += '# The analysis notebooks and source code (v' + ver + ') are available at ' + repo + '.\\n';
      }}
      txt += '\\n# --- BibTeX ---\\n';
      txt += '@' + etype + '{{' + key + ',\\n';
      txt += '  author    = {{' + auth + '}},\\n';
      txt += '  title     = {{' + title + '}},\\n';
      txt += '  year      = {{' + year + '}},\\n';
      txt += '  publisher = {{' + pub + '}},\\n';
      txt += '  version   = {{' + ver + '}},\\n';
      txt += '  doi       = {{' + doi + '}}\\n}}';
      const el = document.getElementById('liveBibPreview');
      if (el) el.textContent = txt;
    }}
    ['pubTitle','pubAuthors','pubYear','pubVersion','pubPublisher','pubLicense','pubBibtexKey'].forEach(id => {{
      const el = document.getElementById(id);
      if (el) el.addEventListener('input', updateLiveCitationPreview);
      if (el) el.addEventListener('change', updateLiveCitationPreview);
    }});
    updateLiveCitationPreview();
    </script>
    """
    return render_shell("Publikace & Export", body, projects=projects, users=users, toast_message=toast_message)
