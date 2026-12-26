"""Automatizovaná publikace do lokálního Zenodo Sandboxu (DOI) a elektronický RO-Crate 1.1 export:
  - Hlavička publikačních a citačních metadat projektu (při zakládání i na detailu projektu)
  - /publish                (3-krokový automatizovaný průvodce navázaný na aktivní projekt v horní liště)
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

# Spojený výběr typu exportu a odpovídající FAIR licence (upload_type|license_id, popisek)
EXPORT_LICENSE_PRESETS: List[Tuple[str, str]] = [
    ("dataset|CC-BY-4.0", "📊 Datová sada (Dataset) — FAIR licence CC-BY-4.0 (doporučeno pro data)"),
    ("dataset|CC0-1.0", "📊 Datová sada (Dataset) — FAIR licence CC0-1.0 (volné dílo / Public Domain)"),
    ("dataset|CC-BY-SA-4.0", "📊 Datová sada (Dataset) — FAIR licence CC-BY-SA-4.0 (ShareAlike)"),
    ("workflow|CC-BY-4.0", "🔬 Výsledky & Jupyter notebooky (.ipynb + .html) — FAIR licence CC-BY-4.0"),
    ("software|MIT", "🐙 Celý repozitář / Zdrojový kód (GitHub / Forgejo) — licence MIT"),
    ("software|Apache-2.0", "🐙 Celý repozitář / Zdrojový kód (GitHub / Forgejo) — licence Apache-2.0"),
    ("software|GPL-3.0-only", "🐙 Celý repozitář / Zdrojový kód (GitHub / Forgejo) — licence GPL-3.0"),
    ("combined|CC-BY-4.0 + MIT", "📦 Kompletní vědecký balíček (Data + Notebooky + Repozitář) — duální CC-BY-4.0 + MIT"),
]

VERSION_BUMP_CHOICES: List[Tuple[str, str]] = [
    ("0.1", "Auto +0.1 po každém exportu/publikaci (1.0 → 1.1 → 1.2)"),
    ("1", "Auto +1.0 po každém exportu/publikaci (1.0 → 2.0 → 3.0)"),
    ("none", "Neměnit automaticky (ponechat ruční verzi)"),
]


def increment_version(version: str, step: str = "0.1") -> str:
    """Navýší řetězec verze o +0.1 (minor) nebo +1 (major) bez chyb plovoucí řádové čárky."""
    raw = (version or "1.0").strip().lstrip("vV") or "1.0"
    if step == "none":
        return raw
    parts = re.findall(r"\d+", raw)
    if not parts:
        return "1.1" if step == "0.1" else "2.0"
    nums = [int(p) for p in parts]
    if step == "1":
        nums[0] += 1
        if len(nums) == 1:
            return str(nums[0])
        for i in range(1, len(nums)):
            nums[i] = 0
        return ".".join(str(x) for x in nums)
    # Výchozí step == "0.1" (minor bump)
    if len(nums) == 1:
        return f"{nums[0]}.1"
    nums[1] += 1
    for i in range(2, len(nums)):
        nums[i] = 0
    return ".".join(str(x) for x in nums)


def resolve_next_version(
    stored_version: str,
    project_publications: List[Dict[str, Any]],
    step: str = "0.1",
) -> str:
    """Zajistí, že předvyplněná verze nekoliduje s již publikovanou verzí daného projektu."""
    ver = (stored_version or "1.0").strip() or "1.0"
    used = {str(p.get("version") or "").strip().lstrip("vV") for p in project_publications}
    eff_step = "0.1" if step == "none" else step
    guard = 0
    while ver.lstrip("vV") in used and guard < 200:
        ver = increment_version(ver, eff_step)
        guard += 1
    return ver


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


def _resolve_preset(upload_type: str, license_id: str) -> str:
    ut = (upload_type or "dataset").strip() or "dataset"
    lic = (license_id or "CC-BY-4.0").strip() or "CC-BY-4.0"
    combo = f"{ut}|{lic}"
    known = {k for k, _ in EXPORT_LICENSE_PRESETS}
    if combo in known:
        return combo
    # Najdi nejbližší preset podle typu nebo licence
    for k, _ in EXPORT_LICENSE_PRESETS:
        if k.startswith(f"{ut}|"):
            return k
    return "dataset|CC-BY-4.0"


def project_publication_header(
    project: Optional[Dict[str, Any]],
    users: Optional[List[Dict[str, Any]]] = None,
    project_publications: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, str]:
    """Sestaví kompletní publikační hlavičku projektu (s chytrými výchozími hodnotami a auto-verzí)."""
    proj = project or {}
    meta = dict(proj.get("metadata") or {})
    pid = str(proj.get("project_id") or "")
    raw_title = str(proj.get("title") or pid or "")
    is_tb = str(proj.get("profile") or "").strip().lower() == "ansible_testbed"

    default_author = "Richter, Martin"
    if users:
        first_u = users[0]
        if first_u.get("displayname"):
            default_author = _format_author_surname_first(str(first_u["displayname"]))

    year_now = str(datetime.now(timezone.utc).year)
    authors = str(meta.get("authors") or default_author).strip()
    year = str(meta.get("year") or year_now).strip()
    version_bump = str(meta.get("version_bump") or "0.1").strip() or "0.1"
    raw_version = str(meta.get("version") or "1.0").strip() or "1.0"
    version = (
        resolve_next_version(raw_version, project_publications, step=version_bump)
        if project_publications
        else raw_version
    )
    pub_title = str(meta.get("publication_title") or raw_title).strip()
    affiliation = str(meta.get("affiliation") or "UNOB – K217").strip()
    orcid = str(meta.get("orcid") or "").strip()
    upload_type = str(meta.get("upload_type") or ("combined" if is_tb else "dataset")).strip()
    default_lic = "CC-BY-4.0 + MIT" if upload_type == "combined" else ("MIT" if upload_type == "software" else "CC-BY-4.0")
    license_id = str(meta.get("license_id") or default_lic).strip()
    export_preset = _resolve_preset(upload_type, license_id)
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
        "version_bump": version_bump,
        "year": year,
        "upload_type": export_preset.split("|", 1)[0],
        "license_id": export_preset.split("|", 1)[1],
        "export_preset": export_preset,
        "publisher": publisher,
        "keywords": keywords,
        "bibtex_key": bib_key,
        "repo_url": repo_url,
        "repo_ref": repo_ref,
        "description": description,
    }


def extract_header_from_form(form: Dict[str, List[str]], project_id: str = "") -> Dict[str, str]:
    """Načte publikační hlavičku z POST formuláře (podporuje spojený export_preset i samostatná pole)."""
    def _g(k: str, default: str = "") -> str:
        return ((form.get(k) or [default])[0] or "").strip()

    preset = _g("export_preset")
    if "|" in preset:
        upload_type, license_id = [p.strip() for p in preset.split("|", 1)]
    else:
        upload_type = _g("upload_type", "dataset") or "dataset"
        default_lic = "CC-BY-4.0 + MIT" if upload_type == "combined" else ("MIT" if upload_type == "software" else "CC-BY-4.0")
        license_id = _g("pub_license", default_lic) or default_lic

    authors = _g("pub_authors", "Richter, Martin")
    year = _g("pub_year", str(datetime.now(timezone.utc).year))
    bib_key = _g("pub_bibtex_key") or (default_bibtex_key(authors, year, project_id) if project_id else "")
    version_bump = _g("version_bump", "0.1") or "0.1"
    if version_bump not in ("0.1", "1", "none"):
        version_bump = "0.1"

    return {
        "publication_title": _g("pub_title"),
        "authors": authors,
        "affiliation": _g("pub_affiliation", "UNOB – K217"),
        "orcid": _g("pub_orcid"),
        "version": _g("pub_version", "1.0") or "1.0",
        "version_bump": version_bump,
        "year": year,
        "upload_type": upload_type,
        "license_id": license_id,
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


def render_project_header_fields_html(hdr: Dict[str, str], include_layer_select: bool = False, default_layer: str = "GOLD") -> str:
    """HTML pole publikační hlavičky (spojený výběr typu exportu & FAIR licence + auto-inkrement verze)."""
    preset_opts = "".join(
        f'<option value="{html.escape(k)}"{" selected" if k == hdr["export_preset"] else ""}>{html.escape(lbl)}</option>'
        for k, lbl in EXPORT_LICENSE_PRESETS
    )
    bump_opts = "".join(
        f'<option value="{html.escape(k)}"{" selected" if k == hdr.get("version_bump", "0.1") else ""}>{html.escape(lbl)}</option>'
        for k, lbl in VERSION_BUMP_CHOICES
    )
    layer_block = ""
    if include_layer_select:
        layer_opts = "".join(
            f'<option value="{k}"{" selected" if k == default_layer else ""}>{lbl}</option>'
            for k, lbl in [
                ("GOLD", "🥇 GOLD – Finální ověřený dataset / výsledky (Conclusion)"),
                ("SILVER", "🥈 SILVER – Zpracovaná / analyzovaná data (Results)"),
                ("BRONZE", "🥉 BRONZE – Surová primární měření"),
            ]
        )
        layer_block = f"<label><span>Medailonová vrstva</span><select name='layer' id='pubLayerSelect'>{layer_opts}</select></label>"

    return f"""
    <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(310px,1fr));margin-bottom:10px;">
      <label><span>Typ exportu &amp; spojená FAIR licence</span>
        <select name="export_preset" id="pubExportPreset" onchange="if(window.onExportPresetChange) onExportPresetChange(this.value);">
          {preset_opts}
        </select>
      </label>
      {layer_block}
    </div>
    <div class="grid">
      <label><span>Autor / Autoři (<code>Příjmení, Jméno</code>; více oddělte <code>;</code>)</span>
        <input type="text" name="pub_authors" id="pubAuthors" value="{html.escape(hdr['authors'])}" placeholder="Richter, Martin">
      </label>
      <label><span>Pracoviště / Afiliace</span>
        <input type="text" name="pub_affiliation" id="pubAffiliation" value="{html.escape(hdr['affiliation'])}" placeholder="UNOB – K217">
      </label>
      <label><span>ORCID autora (volitelné)</span>
        <input type="text" name="pub_orcid" id="pubOrcid" value="{html.escape(hdr['orcid'])}" placeholder="0000-0002-1825-0097">
      </label>
      <label><span>Publikační název (anglicky – pro DOI &amp; BibTeX)</span>
        <input type="text" name="pub_title" id="pubTitle" value="{html.escape(hdr['publication_title'])}" placeholder="např. Icaros48 – Optical Fiber Temperature Response Dataset">
      </label>
      <label><span>Verze (<code>version</code>)</span>
        <input type="text" name="pub_version" id="pubVersion" value="{html.escape(hdr['version'])}" placeholder="1.0">
      </label>
      <label><span>Automatické číslování verze</span>
        <select name="version_bump" id="pubVersionBump">{bump_opts}</select>
      </label>
      <label><span>Rok publikace (<code>year</code>)</span>
        <input type="text" name="pub_year" id="pubYear" value="{html.escape(hdr['year'])}" placeholder="2026">
      </label>
      <label><span>Vydavatel do citace BibTeX (<code>publisher</code>)</span>
        <input type="text" name="pub_publisher" id="pubPublisher" value="{html.escape(hdr['publisher'])}" placeholder="Zenodo">
      </label>
      <label><span>BibTeX citační klíč (<code>@dataset{{klíč,...}}</code>)</span>
        <input type="text" name="pub_bibtex_key" id="pubBibtexKey" value="{html.escape(hdr['bibtex_key'])}" placeholder="richter_2026_icaros48">
      </label>
      <label><span>Klíčová slova (oddělená čárkou)</span>
        <input type="text" name="pub_keywords" id="pubKeywords" value="{html.escape(hdr['keywords'])}" placeholder="SCTEST217, K217, optical fiber, FAIR">
      </label>
    </div>
    <label style="margin-top:8px;"><span>Publikační abstrakt / popis pro lokální Zenodo Sandbox (volitelné)</span>
      <textarea name="pub_description" id="pubDescription" rows="2" placeholder="Stručný anglický popis datasetu, metodiky a obsahu balíčku...">{html.escape(hdr['description'])}</textarea>
    </label>
    """


def render_project_header_card(
    project: Dict[str, Any],
    users: List[Dict[str, Any]],
) -> str:
    """Rozbalovací karta na /projects/<id> pro úpravu publikační hlavičky projektu + přímý skok na /publish."""
    pid = html.escape(str(project["project_id"]))
    hdr = project_publication_header(project, users)
    fields_html = render_project_header_fields_html(hdr, include_layer_select=False)
    has_saved = bool((project.get("metadata") or {}).get("authors") or (project.get("metadata") or {}).get("publication_title"))
    badge_txt = "vyplněno v hlavičce" if has_saved else "výchozí hodnoty (klikni pro uložení)"
    badge_cls = "badge-COMPLETED" if has_saved else "badge-QUEUED"

    return f"""
    <details id="projHeaderDetails" class="card" style="border-left:4px solid #6366f1;margin-top:1rem;">
      <summary id="projHeaderSummary" style="cursor:pointer;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;font-weight:700;color:#1e1b4b;">
        <span>📋 Hlavička projektu &amp; Publikační metadata (Lokální Zenodo DOI / RO-Crate / BibTeX)
          <span class="badge {badge_cls}" style="margin-left:6px;">{badge_txt}</span>
        </span>
        <a class="btn small" href="/publish?project={pid}" onclick="event.stopPropagation();">🔖 Přejít na Publikaci &amp; Export →</a>
      </summary>
      <p style="font-size:0.83rem;color:#475569;margin:0.6rem 0 0.8rem;">
        Tyto údaje tvoří trvalou hlavičku projektu <code>{pid}</code>. Automaticky se předvyplňují při každém
        exportu RO-Crate nebo publikaci do lokálního Zenodo Sandboxu (kde se verze po exportu sama navýší).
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
          <a class="btn secondary" href="/publish?project={pid}">🔖 Otevřít průvodce publikací do lokálního Zenodo</a>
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
    """Načte záznamy projektu rozdělené podle vrstev gold / silver / bronze (z kolekcí i tagů)."""
    out: Dict[str, List[Dict[str, Any]]] = {"gold": [], "silver": [], "bronze": []}
    if not project_id:
        return out
    try:
        from sctest217.sdk.client import TestbedClient

        tb = TestbedClient(project_id=project_id, kadi_pat=kadi_pat) if kadi_pat else TestbedClient(project_id=project_id)
        hdrs = tb._headers()
        host = tb.kadi.host
        for layer in ("gold", "silver", "bronze"):
            seen: Dict[str, Dict[str, Any]] = {}
            # 1. Primárně načti všechny záznamy přímo z medailonové kolekce (např. proj-icaros48-03-gold)
            try:
                col_ident = tb.collection_id(layer)
                rc = requests.get(
                    f"{host}/api/collections/identifier/{col_ident}",
                    headers=hdrs,
                    timeout=8,
                )
                if rc.ok:
                    cid = rc.json().get("id")
                    rr = requests.get(
                        f"{host}/api/collections/{cid}/records?per_page=100",
                        headers=hdrs,
                        timeout=10,
                    )
                    if rr.ok:
                        for item in rr.json().get("items") or []:
                            ident = str(item.get("identifier") or "")
                            if ident:
                                seen[ident] = {
                                    "id": item.get("id"),
                                    "identifier": ident,
                                    "title": item.get("title", ""),
                                    "type": item.get("type", ""),
                                    "tags": item.get("tags", []),
                                }
            except Exception:
                pass
            # 2. Doplň případné záznamy označené tagy project:<slug> + <layer> mimo kolekci
            try:
                for item in tb.list_records(layer=layer, per_page=100):
                    ident = str(item.get("identifier") or "")
                    if ident and ident not in seen:
                        seen[ident] = item
            except Exception:
                pass
            out[layer] = list(seen.values())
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
# HTML Stránka /publish (navázaná na aktivní projekt z horního menu)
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
    """3-krokový automatizovaný průvodce publikací do lokálního Zenodo Sandboxu a exportem RO-Crate 1.1."""
    pid = str(selected_project["project_id"]) if selected_project else ""
    ptitle = str((selected_project or {}).get("title") or pid)
    proj_pubs = [p for p in publications if str(p.get("project_id")) == pid]
    hdr = project_publication_header(selected_project, users, project_publications=proj_pubs)

    # --- Banner s hotovou publikací a citací (Data/Code Availability + BibTeX) ---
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
            f'<a class="btn secondary" href="{html.escape(zenodo_public_url or hp.get("zenodo_url",""))}" target="_blank">↗ Otevřít v lokálním Zenodo Sandboxu</a>'
            if (zenodo_public_url or hp.get("zenodo_url"))
            else ""
        )
        avail_block = cit["data_availability"] + (
            "\n\n" + cit["code_availability"] if cit["code_availability"] else ""
        )
        bundled_list = ", ".join(f"<code>{html.escape(x)}</code>" for x in (man.get("bundled_arcnames") or [])[:12])
        if len(man.get("bundled_arcnames") or []) > 12:
            bundled_list += f" … (+{len(man['bundled_arcnames']) - 12} dalších)"
        bundled_div = f'<div style="font-size:0.8rem;color:#475569;margin-top:4px;">Zabalený obsah: {bundled_list}</div>' if bundled_list else ""

        result_banner = f"""
        <div id="pubResultBanner" class="card" style="border-left:5px solid #059669;background:#f0fdf4;">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:10px;">
            <div>
              <span class="badge badge-COMPLETED">PUBLIKOVÁNO V LOKÁLNÍM ZENODO · TESTOVACÍ DOI PŘIDĚLENO</span>
              <h2 style="margin:6px 0 4px;">🔖 {html.escape(str(hp.get('title','')))} (v{html.escape(str(hp.get('version','1.0')))})</h2>
              <div style="font-size:0.86rem;color:#1e293b;">
                <b>Testovací DOI:</b> <code style="font-size:0.95rem;background:#dcfce7;color:#166534;">{html.escape(str(hp.get('doi','')))}</code> ·
                <b>Licence:</b> <code>{html.escape(str(hp.get('license_id','CC-BY-4.0')))}</code> ·
                <b>SHA-256:</b> <code>{html.escape(str(hp.get('rocrate_sha256',''))[:20])}…</code>
              </div>
              {bundled_div}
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
    gold_cnt = len(kadi_records_by_layer.get("gold") or [])
    silver_cnt = len(kadi_records_by_layer.get("silver") or [])
    bronze_cnt = len(kadi_records_by_layer.get("bronze") or [])
    gold_exists = gold_cnt > 0
    for lyr in ("gold", "silver", "bronze"):
        bg, fg, lbl = badge_styles[lyr]
        for rec in kadi_records_by_layer.get(lyr) or []:
            rid = html.escape(str(rec.get("identifier", "")))
            ttl = html.escape(str(rec.get("title", ""))[:52])
            checked = " checked" if (lyr == "gold" and gold_exists) else ""
            rec_boxes.append(
                f'<label style="flex-direction:row;align-items:center;font-weight:500;font-size:0.83rem;gap:6px;padding:5px 8px;border-radius:5px;background:#f8fafc;border:1px solid #e2e8f0;">'
                f'<input type="checkbox" name="kadi_records" value="{rid}" data-rec-layer="{lyr}"{checked}>'
                f'<span class="badge" style="background:{bg};color:{fg};">{lbl}</span>'
                f'<code>{rid}</code> <span style="color:#334155;">{ttl}</span></label>'
            )
    empty_layers_note = ""
    missing_layers = [lbl for cnt, lbl in ((gold_cnt, "03-gold"), (silver_cnt, "02-silver")) if cnt == 0]
    if missing_layers and rec_boxes:
        empty_layers_note = (
            f'<div style="font-size:0.79rem;color:#64748b;margin-top:5px;">'
            f'ℹ️ Vrstva {", ".join(f"<code>{m}</code>" for m in missing_layers)} zatím v Kadi4Mat neobsahuje žádný záznam '
            f'(výsledky do ní uložíš z Jupyter notebooku se <code>SAVE_TO_KADI = True</code> nebo z detailu projektu).'
            f'</div>'
        )
    kadi_html = (
        '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(340px,1fr));max-height:220px;overflow-y:auto;padding:8px;border:1px solid #cbd5e1;border-radius:6px;background:#fff;">'
        + "".join(rec_boxes)
        + "</div>"
        + empty_layers_note
        if rec_boxes
        else '<div style="font-size:0.84rem;color:#64748b;padding:8px;border:1px dashed #cbd5e1;border-radius:6px;">V Kadi4Mat zatím nejsou záznamy pro tento projekt (nebo není synchronizován PAT token).</div>'
    )

    # --- Jupyter notebooky k zabalení ---
    nb_boxes: List[str] = []
    for nb in notebooks:
        nb_name = html.escape(str(nb["name"]))
        sz = f" ({nb['size_kb']} kB)" if nb.get("size_kb") else ""
        nb_boxes.append(
            f'<label style="flex-direction:row;align-items:center;font-weight:500;font-size:0.83rem;gap:6px;padding:5px 8px;border-radius:5px;background:#f8fafc;border:1px solid #e2e8f0;word-break:break-word;">'
            f'<input type="checkbox" name="notebooks" value="{nb_name}" class="nb-chk">'
            f'<span>📓 <code>{nb_name}</code><span style="color:#64748b;font-size:0.78rem;">{html.escape(sz)}</span></span></label>'
        )
    nb_html = (
        '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(360px,1fr));max-height:210px;overflow-y:auto;padding:8px;border:1px solid #cbd5e1;border-radius:6px;background:#fff;">'
        + "".join(nb_boxes)
        + "</div>"
        if nb_boxes
        else f'<div style="font-size:0.84rem;color:#64748b;padding:8px;border:1px dashed #cbd5e1;border-radius:6px;">Ve složce <code>/workspace/{html.escape(pid)}/notebooks</code> na CT 315 zatím nejsou žádné <code>.ipynb</code> notebooky.</div>'
    )

    default_layer = "GOLD" if gold_exists else "SILVER"
    header_fields_html = render_project_header_fields_html(
        hdr,
        include_layer_select=True,
        default_layer=default_layer,
    )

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
    hist_table = "".join(hist_rows) or "<tr><td colspan='6'>Zatím nebyly vytvořeny žádné publikace v lokálním Zenodo Sandboxu.</td></tr>"

    active_proj_chip = (
        f'<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">'
        f'<span style="background:#e6fffa;border:1px solid #5eead4;color:#0f4c4a;padding:6px 12px;border-radius:999px;font-size:0.85rem;font-weight:700;">'
        f'📁 Aktivní projekt: <code>{html.escape(pid)}</code> – {html.escape(ptitle)}'
        f'</span>'
        f'<a class="btn secondary small" href="/projects/{html.escape(pid)}">← Detail projektu</a>'
        f'</div>'
        if pid
        else '<span class="badge badge-WARN">Nejprve zaregistrujte projekt v menu Projekty</span>'
    )

    body = f"""
    <script>window.__sctestRenderedProject = {json.dumps(pid)};</script>
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
      <div>
        <h1 style="margin-bottom:2px;">🔖 Automatizovaná publikace do lokálního Zenodo (DOI) &amp; RO-Crate 1.1 export</h1>
        <div style="font-size:0.86rem;color:#475569;">
          Vychází z <b>aktivního projektu v pravém horním rohu</b>. Elektronicky zabalí datové sady z Kadi4Mat,
          celé Jupyter notebooky (<code>.ipynb</code> + <code>.html</code>) i zdrojový kód z GitHubu / Forgejo se SHA-256 součty.
        </div>
      </div>
      {active_proj_chip}
    </div>

    {result_banner}

    <div class="card" style="margin-top:1rem;">
      <form method="POST" action="/ui/publish" enctype="multipart/form-data" id="publishForm">
        <input type="hidden" name="project_id" value="{html.escape(pid)}">

        <fieldset>
          <legend><span class="step-num">1</span> Publikační parametry &amp; FAIR licence (převzato z hlavičky projektu – k editaci)</legend>
          {header_fields_html}
          <div style="margin-top:10px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
            <label style="flex-direction:row;align-items:center;font-weight:500;">
              <input type="checkbox" name="save_project_header" value="1" checked>
              💾 Uložit případné úpravy (včetně automaticky navýšené verze pro příští export) zpět do hlavičky projektu <code>{html.escape(pid or '—')}</code>
            </label>
          </div>

          <details id="liveBibDetails" style="margin-top:10px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px 12px;">
            <summary id="liveBibSummary" style="cursor:pointer;font-weight:600;font-size:0.84rem;color:#0f4c4a;">👁️ Živý náhled generovaného BibTeX &amp; Data / Code Availability Statement</summary>
            <pre id="liveBibPreview" style="background:#0f172a;color:#e2e8f0;padding:0.8rem;border-radius:6px;font-size:0.8rem;margin:8px 0 0;overflow-x:auto;"></pre>
          </details>
        </fieldset>

        <fieldset>
          <legend><span class="step-num">2</span> Obsah balíčku RO-Crate 1.1 (Data z Kadi4Mat · Celé notebooky · Kód z GitHubu/Forgejo)</legend>

          <div id="secKadiDatasets" style="margin-bottom:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:5px;flex-wrap:wrap;gap:6px;">
              <b style="font-size:0.86rem;color:#1e293b;">📦 A) Datové sady z Kadi4Mat (<code>datasets/&lt;record_id&gt;/</code>):</b>
              <div style="display:flex;gap:6px;flex-wrap:wrap;">
                <button type="button" class="small secondary" onclick="toggleLayerChecks('gold', true)" {'disabled title="Ve vrstvě 03-gold zatím není žádný záznam"' if gold_cnt == 0 else ''}>🥇 Vybrat Gold ({gold_cnt})</button>
                <button type="button" class="small secondary" onclick="toggleLayerChecks('silver', true)" {'disabled title="Ve vrstvě 02-silver zatím není žádný záznam"' if silver_cnt == 0 else ''}>🥈 Vybrat Silver ({silver_cnt})</button>
                <button type="button" class="small secondary" onclick="toggleLayerChecks('bronze', true)" {'disabled title="Ve vrstvě 01-bronze zatím není žádný záznam"' if bronze_cnt == 0 else ''}>🥉 Vybrat Bronze ({bronze_cnt})</button>
                <button type="button" class="small secondary" onclick="toggleLayerChecks('', false)">Zrušit výběr dat</button>
              </div>
            </div>
            {kadi_html}
          </div>

          <div id="secNotebooks" style="margin-bottom:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:5px;flex-wrap:wrap;gap:6px;">
              <b style="font-size:0.86rem;color:#1e293b;">🔬 B) Výsledky a celé Jupyter notebooky z CT 315 (<code>notebooks/*.ipynb</code>):</b>
              <div style="display:flex;gap:6px;">
                <button type="button" class="small secondary" onclick="document.querySelectorAll('.nb-chk').forEach(c=>c.checked=true)">Vybrat všechny notebooky ({len(notebooks)})</button>
                <button type="button" class="small secondary" onclick="document.querySelectorAll('.nb-chk').forEach(c=>c.checked=false)">Zrušit výběr</button>
              </div>
            </div>
            {nb_html}
            <label style="flex-direction:row;align-items:center;font-weight:500;margin-top:6px;font-size:0.83rem;">
              <input type="checkbox" name="export_notebooks_html" value="1" checked>
              <span>Automaticky vyrenderovat a přiložit i čitelné <code>.html</code> reporty vybraných notebooků (<code>nbconvert</code>)</span>
            </label>
          </div>

          <div id="secGitRepo" style="margin-bottom:12px;padding:10px 12px;border:1px solid #cbd5e1;border-radius:6px;background:#fff;">
            <label style="flex-direction:row;align-items:center;font-weight:700;font-size:0.86rem;color:#1e293b;margin-bottom:8px;">
              <input type="checkbox" name="include_git_code" id="incGitCode" value="1" {"checked" if (hdr["upload_type"] in ("software", "combined") and hdr["repo_url"]) else ""} onchange="updateLiveCitationPreview();">
              <span>🐙 C) Automaticky stáhnout a zabalit celý repozitář z GitHubu / Forgejo (<code>code/&lt;repo&gt;-&lt;sha&gt;.zip</code> + <code>GIT_PROVENANCE.json</code>)</span>
            </label>
            <div class="grid">
              <label><span>URL Git repozitáře (GitHub.com / Forgejo / GitLab)</span>
                <input type="text" name="git_repo_url" id="pubRepoUrl" value="{html.escape(hdr['repo_url'])}"
                       placeholder="např. https://github.com/martinrichtersupervag/{html.escape(pid or 'icaros48')}.git"
                       oninput="updateLiveCitationPreview();">
              </label>
              <label><span>Větev, release tag nebo commit SHA</span>
                <input type="text" name="git_repo_ref" value="{html.escape(hdr['repo_ref'])}" placeholder="main / devel / v1.0.0">
              </label>
            </div>
          </div>

          <div id="secExtraFiles">
            <label><span>📎 D) Volitelně přiložit další lokální soubory z počítače (např. PDF reporty, tabulky, vlastní .zip)</span>
              <input type="file" name="extra_files" multiple>
            </label>
          </div>
        </fieldset>

        <fieldset id="secPublishActions" style="background:#f0fdfa;border-color:#5eead4;">
          <legend><span class="step-num">3</span> Elektronické zabalení (SHA-256 + RO-Crate 1.1 + CITATION.bib/.cff) a publikace</legend>
          <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:center;">
            <button type="submit" name="action" value="publish_zenodo" {'disabled' if not pid else ''}>
              🚀 Zabalit RO-Crate + Publikovat do lokálního Zenodo (získat DOI &amp; BibTeX)
            </button>
            <button type="submit" name="action" value="export_only" class="secondary" {'disabled' if not pid else ''}>
              ⬇ Pouze elektronicky zabalit a stáhnout RO-Crate (.rocrate.zip)
            </button>
          </div>
          <div style="font-size:0.8rem;color:#115e59;margin-top:6px;">
            Oba režimy vytvoří kryptograficky ověřený <code>.rocrate.zip</code> se soubory <code>ro-crate-metadata.json</code>,
            <code>CITATION.bib</code>, <code>CITATION.cff</code> a <code>AVAILABILITY_STATEMENT.txt</code> a automaticky posunou verzi pro další export.
          </div>
        </fieldset>
      </form>
    </div>

    <h2 id="history">📜 Historie DOI publikací (Lokální Zenodo Sandbox) &amp; archiv RO-Crate balíčků</h2>
    <table>
      <thead><tr><th>Projekt / Verze</th><th>Název &amp; Autoři</th><th>Přidělené testovací DOI</th><th>Vrstva / FAIR licence</th><th>Publikováno</th><th>Akce</th></tr></thead>
      <tbody>{hist_table}</tbody>
    </table>

    <script>
    function toggleLayerChecks(layer, state) {{
      document.querySelectorAll('input[name="kadi_records"]').forEach(chk => {{
        if (!layer || chk.getAttribute('data-rec-layer') === layer) chk.checked = state;
      }});
      if (state && layer) {{
        const sel = document.getElementById('pubLayerSelect');
        if (sel) sel.value = layer.toUpperCase();
      }}
    }}
    function onExportPresetChange(val) {{
      const ut = (val || 'dataset|CC-BY-4.0').split('|')[0];
      const gitChk = document.getElementById('incGitCode');
      if (ut === 'workflow') {{
        document.querySelectorAll('.nb-chk').forEach(c => c.checked = true);
        if (gitChk) gitChk.checked = false;
      }} else if (ut === 'software') {{
        toggleLayerChecks('', false);
        document.querySelectorAll('.nb-chk').forEach(c => c.checked = false);
        if (gitChk) gitChk.checked = true;
      }} else if (ut === 'combined') {{
        toggleLayerChecks('gold', true);
        document.querySelectorAll('.nb-chk').forEach(c => c.checked = true);
        if (gitChk) gitChk.checked = true;
      }} else if (ut === 'dataset') {{
        if (gitChk) gitChk.checked = false;
      }}
      updateLiveCitationPreview();
    }}
    function updateLiveCitationPreview() {{
      const pid = {json.dumps(pid or "project")};
      const title = (document.getElementById('pubTitle')?.value || pid).replace(/ – /g, ' -- ');
      const rawAuth = document.getElementById('pubAuthors')?.value || 'Richter, Martin';
      const auth = rawAuth.split(';').map(s => s.trim()).filter(Boolean).join(' and ');
      const year = document.getElementById('pubYear')?.value || '2026';
      const ver = document.getElementById('pubVersion')?.value || '1.0';
      const pub = document.getElementById('pubPublisher')?.value || 'Zenodo';
      const preset = document.getElementById('pubExportPreset')?.value || 'dataset|CC-BY-4.0';
      const [ut, lic] = preset.split('|');
      const key = document.getElementById('pubBibtexKey')?.value || ('author_' + year + '_' + pid);
      const etype = (ut === 'software') ? 'software' : 'dataset';
      const doi = '10.5072/zenodo.k217.' + pid + '-v' + ver;
      const incGit = document.getElementById('incGitCode')?.checked;
      const repo = (document.getElementById('pubRepoUrl')?.value || '').replace(/\\.git$/, '');

      let txt = '# --- Data Availability Statement (do článku) ---\\n';
      txt += '# The datasets generated and analyzed during this study are available in ' + pub + '\\n';
      txt += '# at https://doi.org/' + doi + ' (' + lic + ').\\n';
      if ((incGit || ut === 'software' || ut === 'combined') && repo) {{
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
    ['pubTitle','pubAuthors','pubYear','pubVersion','pubPublisher','pubExportPreset','pubBibtexKey'].forEach(id => {{
      const el = document.getElementById(id);
      if (el) el.addEventListener('input', updateLiveCitationPreview);
      if (el) el.addEventListener('change', updateLiveCitationPreview);
    }});
    updateLiveCitationPreview();
    </script>
    """
    return render_shell("Publikace & Export", body, projects=projects, users=users, toast_message=toast_message)
