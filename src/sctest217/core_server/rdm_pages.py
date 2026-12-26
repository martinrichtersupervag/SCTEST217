"""Webové stránky pro obecnou FAIR RDM vrstvu SCTEST217:
  - /projects/new           (Registrace nového projektu: external_rdm nebo ansible_testbed)
  - /projects/<id>/upload   (Nahrání externích měření / ZIP do 01-bronze + SHA256 + RO-Crate)
  - Panel JupyterLab & spuštění analýz (in: bronze/silver -> out: silver/gold)
"""

from __future__ import annotations

import html
import os
from typing import Any, Dict, List

from sctest217.core_server.ui_layout import render_shell


def project_capabilities(project: Dict[str, Any]) -> Dict[str, bool]:
    """Určí schopnosti projektu podle jeho profilu (jediný zdroj pravdy pro UI).

    - external_rdm: pouze externí data + JupyterLab + 00-notebooks v Kadi4Mat (bez testbedu/orchestrace).
    - ansible_testbed: automatizovaný testbed se simulací / vlastním měřením a Git repozitářem.
    """
    profile = str(project.get("profile") or "external_rdm").strip().lower()
    is_testbed = profile == "ansible_testbed"
    return {
        "is_testbed": is_testbed,
        "orchestration": is_testbed,
        "run_filters": is_testbed,
        "git_repo_suggested": is_testbed,
        "kadi_notebooks": not is_testbed,
        "bronze_upload": True,
        "jupyter_analysis": True,
        "zenodo_publish": True,
    }


def jupyter_base_url() -> str:
    ip = os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244")
    token = os.environ.get("SCTEST217_JUPYTER_TOKEN", "sctest217")
    return f"https://{ip}/lab?token={token}"


def jupyter_project_url(project_id: str) -> str:
    ip = os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244")
    token = os.environ.get("SCTEST217_JUPYTER_TOKEN", "sctest217")
    return f"https://{ip}/lab/tree/{html.escape(project_id)}?token={token}"


def render_new_project_page(
    projects: List[Dict[str, Any]],
    users: List[Dict[str, Any]],
    toast_message: str = "",
) -> str:
    """Formulář /projects/new pro registraci externího RDM projektu i testbed projektu."""
    from sctest217.core_server.publish_pages import (
        project_publication_header,
        render_project_header_fields_html,
    )

    git_ip = os.environ.get("SCTEST217_GIT_HOST", "192.168.0.243")
    default_hdr = project_publication_header(None, users)
    header_fields_html = render_project_header_fields_html(default_hdr)
    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
      <h1>➕ Registrace nového projektu</h1>
      <a class="btn secondary" href="/">← Zpět na přehled</a>
    </div>
    <p style="color:#475569;margin-top:-0.4rem;">
      Zaregistruje projekt v <b>SCTEST217 Core</b>, automaticky založí medailonovou hierarchii kolekcí
      v <b>Kadi4Mat</b> (<code>proj-&lt;id&gt;</code> → <code>00-notebooks</code> / <code>01-bronze</code> / <code>02-silver</code> / <code>03-gold</code>)
      a připraví pracovní složku v sdíleném <b>JupyterLabu (CT 315)</b>.
    </p>

    <div class="card">
      <form method="POST" action="/ui/projects/new">
        <fieldset>
          <legend>1. Základní identifikace &amp; typ projektu</legend>
          <div class="grid">
            <label>ID projektu (slug, bez mezer)
              <input type="text" name="project_id" id="newProjId" placeholder="např. icaros48" pattern="[a-zA-Z0-9_-]+" required
                     oninput="updateNewProjGitPlaceholder();">
            </label>
            <label>Název projektu
              <input type="text" name="title" id="newProjTitle" placeholder="např. Icaros48 – Teplotní odezva optického vlákna" required
                     oninput="const pt=document.getElementById('pubTitle');if(pt&&!pt.dataset.touched)pt.value=this.value;">
            </label>
            <label>Typ projektu
              <select name="profile" id="newProjProfile" onchange="toggleNewProjGitSection();">
                <option value="external_rdm">📁 Externí / laboratorní měření (Režim A – bez testbedu, notebooky v Kadi4Mat)</option>
                <option value="ansible_testbed">🚀 Automatizovaný testbed (Režim B – Ansible orchestrace + Git)</option>
              </select>
            </label>
          </div>
          <label style="margin-top:10px;">Popis projektu / záměr měření
            <textarea name="description" rows="2" placeholder="Senzory, metodika, účel sběru dat..."></textarea>
          </label>
        </fieldset>

        <fieldset id="newProjKadiNbNote" style="background:#f0fdfa;border-color:#99f6e4;">
          <legend>2. Úložiště notebooků a dat (výchozí: Kadi4Mat – bez nutnosti Gitu)</legend>
          <div style="font-size:0.86rem;color:#115e59;">
            Čisté <code>.ipynb</code> notebooky se ukládají do kolekce <code>00-notebooks</code> přímo v Kadi4Mat pod tímto projektem,
            surová data do <code>01-bronze</code>, vyhodnocené výsledky do <code>02-silver</code> a finální datasety do <code>03-gold</code>.
            Git repozitář není vyžadován.
          </div>
        </fieldset>

        <fieldset id="newProjGitFieldset" style="display:none;">
          <legend>2. Git repozitář pro testbed / kód (Forgejo / GitHub)</legend>
          <div class="grid">
            <label>URL Git repozitáře
              <input type="text" name="repo_url" id="newRepoUrl" placeholder="">
            </label>
            <label>Výchozí větev
              <input type="text" name="repo_ref" value="main" placeholder="main / master">
            </label>
          </div>
        </fieldset>

        <details id="newProjOptionalGit" style="margin-bottom:1rem;font-size:0.86rem;color:#475569;">
          <summary style="cursor:pointer;font-weight:600;color:#0f4c4a;">Volitelně připojit externí Git repozitář pro notebooky</summary>
          <div class="grid" style="margin-top:8px;">
            <label>URL Git repozitáře (volitelné)
              <input type="text" id="newRepoUrlOpt" placeholder="např. https://github.com/org/repo.git"
                     oninput="document.getElementById('newRepoUrl').value=this.value;">
            </label>
          </div>
        </details>

        <script>
        function updateNewProjGitPlaceholder() {{
          const v = (document.getElementById('newProjId').value || '').trim().toLowerCase();
          const isTb = document.getElementById('newProjProfile').value === 'ansible_testbed';
          document.getElementById('newRepoUrl').placeholder = (isTb && v) ? 'https://{git_ip}/mrichter/' + v + '.git' : '';
          const bk = document.getElementById('pubBibtexKey');
          const au = ((document.getElementById('pubAuthors')?.value || 'richter').split(';')[0].split(',')[0].trim().toLowerCase().replace(/[^a-z0-9]+/g,'_')) || 'author';
          const yr = (document.getElementById('pubYear')?.value || '2026').trim();
          if (bk && !bk.dataset.touched && v) bk.value = au + '_' + yr + '_' + v.replace(/[^a-z0-9]+/g,'_');
          const kw = document.getElementById('pubKeywords');
          if (kw && !kw.dataset.touched && v) kw.value = 'SCTEST217, K217, ' + v + ', FAIR';
        }}
        function toggleNewProjGitSection() {{
          const isTb = document.getElementById('newProjProfile').value === 'ansible_testbed';
          document.getElementById('newProjGitFieldset').style.display = isTb ? '' : 'none';
          document.getElementById('newProjKadiNbNote').style.display = isTb ? 'none' : '';
          document.getElementById('newProjOptionalGit').style.display = isTb ? 'none' : '';
          updateNewProjGitPlaceholder();
        }}
        document.addEventListener('DOMContentLoaded', () => {{
          ['pubTitle','pubBibtexKey','pubKeywords'].forEach(id => {{
            const el = document.getElementById(id);
            if (el) el.addEventListener('input', () => {{ el.dataset.touched = '1'; }});
          }});
        }});
        toggleNewProjGitSection();
        </script>

        <fieldset style="border-color:#a5b4fc;background:#fafafe;">
          <legend>3. Hlavička projektu pro publikace &amp; citace (Lokální Zenodo DOI, RO-Crate, BibTeX)</legend>
          <div style="font-size:0.82rem;color:#475569;margin-bottom:8px;">
            Vyplňte jednou při založení projektu – hodnoty (včetně typu exportu a spojené FAIR licence) se automaticky převezmou do průvodce
            (<code>Publikace → Publikovat do lokálního Zenodo</code>), kde je před vydáním jen zkontrolujete.
          </div>
          {header_fields_html}
        </fieldset>

        <fieldset>
          <legend>4. Automatická inicializace prostředí</legend>
          <div style="display:flex;flex-direction:column;gap:8px;">
            <label style="flex-direction:row;align-items:center;font-weight:500;">
              <input type="checkbox" name="seed_kadi" value="1" checked>
              Automaticky založit kolekce v Kadi4Mat (<code>00-notebooks</code>, <code>01-bronze</code>, <code>02-silver</code>, <code>03-gold</code>)
            </label>
            <label style="flex-direction:row;align-items:center;font-weight:500;">
              <input type="checkbox" name="init_workspace" value="1" checked>
              Vytvořit pracovní složku <code>/workspace/&lt;id&gt;/notebooks</code> v JupyterLabu (CT 315)
            </label>
          </div>
        </fieldset>

        <div style="display:flex;gap:10px;">
          <button type="submit">✅ Registrovat projekt a připravit Kadi4Mat</button>
          <a class="btn secondary" href="/">Zrušit</a>
        </div>
      </form>
    </div>
    """
    return render_shell("Nový projekt", body, projects=projects, users=users, toast_message=toast_message)


def render_upload_dataset_page(
    project: Dict[str, Any],
    projects: List[Dict[str, Any]],
    users: List[Dict[str, Any]],
    toast_message: str = "",
) -> str:
    """Formulář /projects/<id>/upload pro nahrání externích měření / ZIP do Kadi4Mat."""
    pid = html.escape(str(project["project_id"]))
    user_opts = "".join(
        f'<option value="{html.escape(u["username"])}">{html.escape(u["username"])} ({html.escape(u.get("displayname",""))})</option>'
        for u in users
    ) or '<option value="mrichter">mrichter</option>'

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
      <div>
        <h1 style="margin-bottom:2px;">📤 Nahrát externí datovou sadu – <code>{pid}</code></h1>
        <div style="font-size:0.86rem;color:#475569;">
          Soubory se automaticky doplní o <code>SHA256SUMS.txt</code> a <code>ro-crate-metadata.json</code>
          a uloží se do neměnné vrstvy <code>01-bronze</code> v Kadi4Mat.
        </div>
      </div>
      <a class="btn secondary" href="/projects/{pid}">← Zpět na projekt {pid}</a>
    </div>

    <div class="card" style="margin-top:1rem;">
      <form method="POST" action="/ui/projects/{pid}/upload" enctype="multipart/form-data">
        <fieldset>
          <legend>1. Soubory a cílová vrstva</legend>
          <div class="grid">
            <label>Datové soubory (1 nebo více, popř. .zip / .tar.gz)
              <input type="file" name="files" multiple required>
            </label>
            <label>Cílová vrstva Kadi4Mat
              <select name="layer">
                <option value="bronze" selected>🥉 01-bronze (neměnná surová měření)</option>
                <option value="silver">🥈 02-silver (předzpracovaná / opravená data)</option>
              </select>
            </label>
            <label>Identifikátor záznamu (volitelné, max 50 znaků)
              <input type="text" name="identifier" maxlength="50" placeholder="ponech prázdné pro auto-ID">
            </label>
            <label>Operátor (KDO)
              <select name="operator_username" data-sync-operator="1">{user_opts}</select>
            </label>
          </div>
          <label style="margin-top:10px;">Název záznamu (Title)
            <input type="text" name="title" placeholder="např. Ophir Vega PD300-IR – Měření 1 °C (15 Hz)" required>
          </label>
          <label style="margin-top:8px;">Popis / poznámky k měření
            <textarea name="description" rows="2" placeholder="Podmínky experimentu, kalibrace, případné anomálie..."></textarea>
          </label>
        </fieldset>

        <fieldset>
          <legend>2. Fyzikální metadata &amp; kvalita (QUDT / SOSA Extras)</legend>
          <div class="grid">
            <label>Přístroj / senzor
              <input type="text" name="sensor_model" placeholder="např. Ophir Vega PD300-IR">
            </label>
            <label>Vzorkovací frekvence (Hz)
              <input type="number" step="any" name="sampling_rate_hz" placeholder="15.0">
            </label>
            <label>Teplota (°C)
              <input type="number" step="any" name="temperature_c" placeholder="1.0">
            </label>
            <label>Tagy (oddělené čárkou)
              <input type="text" name="tags" placeholder="optical, timeseries, lab">
            </label>
          </div>
          <div style="margin-top:10px;display:flex;gap:18px;flex-wrap:wrap;align-items:flex-end;">
            <label style="flex-direction:row;align-items:center;font-weight:600;">
              <input type="checkbox" name="is_valid" value="1" checked>
              Validní měření (<code>is_valid = true</code>)
            </label>
            <label style="flex:1;min-width:260px;">Důvod nevalidity (jen pokud je odškrtnuto – např. výpadek paprsku)
              <input type="text" name="invalid_reason" placeholder="např. Beam dropout 0 uW at 795.4–798.1 s">
            </label>
          </div>
          <label style="margin-top:10px;">Další vlastní metadata (volitelně JSON pole objektů pro Kadi4Mat Extras)
            <textarea name="extra_json" rows="2" placeholder='[{{"key": "wavelength_nm", "type": "float", "value": 1550.0, "unit": "nm"}}]'></textarea>
          </label>
        </fieldset>

        <button type="submit">📤 Nahrát do Kadi4Mat + vygenerovat SHA256 &amp; RO-Crate</button>
      </form>
    </div>

    <div class="card">
      <h3>💡 Hromadný upload z počítače přes Python SDK (pro velké složky jako <code>icaros48/data</code>)</h3>
      <pre style="background:#0f172a;color:#e2e8f0;padding:0.9rem;border-radius:8px;overflow-x:auto;font-size:0.84rem;"><code>from sctest217 import TestbedClient

tb = TestbedClient(project_id="{pid}")
ids = tb.upload_bronze_batch("D:/prog/python/jupyter/{pid}/data", pattern="*.txt")
print(f"Nahráno {{len(ids)}} souborů do 01-bronze.")</code></pre>
    </div>
    """
    return render_shell(f"Upload – {pid}", body, projects=projects, users=users, toast_message=toast_message)


def render_jupyter_analysis_panel(
    project: Dict[str, Any],
    notebooks: List[str],
    bronze_records: List[Dict[str, Any]],
    silver_records: List[Dict[str, Any]],
) -> str:
    """Kompaktní panel na /projects/<id> pro otevření JupyterLabu i 1-klik spuštění analýzy."""
    pid = html.escape(str(project["project_id"]))
    jup_url = jupyter_project_url(str(project["project_id"]))

    nb_opts = "".join(
        f'<option value="{html.escape(nb)}">{html.escape(nb)}</option>' for nb in notebooks
    ) or '<option value="">(zatím žádné .ipynb v /workspace/' + pid + '/notebooks)</option>'

    in_items = []
    for rec in bronze_records[:30]:
        rid = html.escape(str(rec.get("identifier", "")))
        ttl = html.escape(str(rec.get("title", ""))[:45])
        in_items.append(
            f'<label style="flex-direction:row;align-items:center;font-weight:500;font-size:0.82rem;gap:5px;">'
            f'<input type="checkbox" name="input_records" value="{rid}">'
            f'<span class="badge" style="background:#fef3c7;color:#92400e;">bronze</span> <code>{rid}</code> {ttl}</label>'
        )
    for rec in silver_records[:30]:
        rid = html.escape(str(rec.get("identifier", "")))
        ttl = html.escape(str(rec.get("title", ""))[:45])
        in_items.append(
            f'<label style="flex-direction:row;align-items:center;font-weight:500;font-size:0.82rem;gap:5px;">'
            f'<input type="checkbox" name="input_records" value="{rid}">'
            f'<span class="badge" style="background:#e0f2fe;color:#075985;">silver</span> <code>{rid}</code> {ttl}</label>'
        )
    in_html = (
        '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr));max-height:170px;overflow:auto;padding:6px;border:1px solid #e2e8f0;border-radius:6px;background:#fff;">'
        + "".join(in_items) + "</div>"
        if in_items
        else '<div style="font-size:0.84rem;color:#64748b;">V Kadi4Mat zatím nejsou nalezeny žádné záznamy pro tento projekt (nebo není nastaven PAT token).</div>'
    )

    return f"""
    <div class="card" style="border-left:4px solid #0d9488;margin-top:1rem;">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:0.75rem;">
        <div>
          <h2 style="margin:0;">🔬 JupyterLab &amp; Analýzy (<code>Bronze/Silver → Silver/Gold</code>)</h2>
          <div style="font-size:0.82rem;color:#475569;">
            Zdrojové kódy <code>.ipynb</code> jsou verzovány ve Forgejo Gitu; při spuštění se vyhodnocený
            <code>.ipynb</code> + <code>.html</code> snapshot + Git commit SHA automaticky přiloží do výsledného záznamu v Kadi4Mat.
          </div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <a class="btn" href="{jup_url}" target="_blank">🔬 Otevřít JupyterLab projektu</a>
          <a class="btn secondary" href="/projects/{pid}/upload">📤 Nahrát externí data (01-bronze)</a>
        </div>
      </div>

      <form method="POST" action="/ui/projects/{pid}/analyze">
        <div class="grid">
          <label>Notebook z Git repozitáře (<code>notebooks/</code>)
            <select name="notebook_path" required>{nb_opts}</select>
          </label>
          <label>Cílová vrstva (OUT)
            <select name="output_layer">
              <option value="silver">🥈 02-silver (odvozená analýza)</option>
              <option value="gold">🥇 03-gold (finální dataset / publikace)</option>
            </select>
          </label>
          <label>ID výstupního záznamu (max 50 znaků)
            <input type="text" name="output_identifier" maxlength="50" placeholder="např. {pid}-silver-run1">
          </label>
          <label>Název výstupního záznamu
            <input type="text" name="output_title" placeholder="např. {pid} – Výsledek analýzy" required>
          </label>
        </div>
        <div style="margin-top:0.7rem;">
          <div style="font-size:0.82rem;font-weight:600;color:#334155;margin-bottom:4px;">Vstupní záznamy z Kadi4Mat (IN – vazba <code>is_derived_from</code>):</div>
          {in_html}
        </div>
        <div style="margin-top:0.7rem;display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap;">
          <label style="flex:1;min-width:260px;">Parametry pro papermill (volitelně JSON)
            <input type="text" name="params_json" placeholder='{{"window_s": 30}}'>
          </label>
          <button type="submit" {'disabled' if not notebooks else ''}>⚡ Spustit analýzu &amp; uložit do Kadi4Mat</button>
        </div>
      </form>
    </div>
    """
