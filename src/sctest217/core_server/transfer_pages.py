"""Webové rozhraní /transfer pro přenos celého projektu SCTEST217 / Kadi4Mat mezi instancemi.

Podporuje:
  1. Offline export celého projektu (Kadi4Mat data, metadata, lineage + hlavička + notebooky) do .zip
  2. Offline import ze .zip — upload z počítače NEBO stažení z přímého odkazu (např. Úschovna.cz)
  3. Přímý online přenos do druhé běžící instance Kadi4Mat (pokud na sebe obě sítě vidí)
"""

from __future__ import annotations

import html
import json
from typing import Any, Dict, List, Optional

from sctest217.core_server.ui_layout import render_shell


def render_transfer_page(
    *,
    selected_project: Optional[Dict[str, Any]],
    projects: List[Dict[str, Any]],
    users: List[Dict[str, Any]],
    kadi_counts: Dict[str, int],
    notebooks_count: int,
    toast_message: str = "",
) -> str:
    pid = str(selected_project["project_id"]) if selected_project else ""
    ptitle = str((selected_project or {}).get("title") or pid)
    total_recs = sum(kadi_counts.values())

    active_chip = (
        f'<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">'
        f'<span style="background:#e6fffa;border:1px solid #5eead4;color:#0f4c4a;padding:6px 12px;border-radius:999px;font-size:0.85rem;font-weight:700;">'
        f'📁 Aktivní projekt: <code>{html.escape(pid)}</code> – {html.escape(ptitle)}'
        f'</span>'
        f'<a class="btn secondary small" href="/projects/{html.escape(pid)}">← Detail projektu</a>'
        f'</div>'
        if pid
        else '<span class="badge badge-WARN">Nejprve vyberte nebo zaregistrujte projekt</span>'
    )

    body = f"""
    <script>window.__sctestRenderedProject = {json.dumps(pid)};</script>
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
      <div>
        <h1 style="margin-bottom:2px;">🔄 Přenos &amp; migrace celého projektu (Kadi4Mat + SCTEST217)</h1>
        <div style="font-size:0.86rem;color:#475569;">
          Offline přenos mezi dvěma nepropojenými sítěmi přes <b>jeden ověřený .zip balíček</b>
          (nahrání souboru nebo stažení z přímého odkazu např. z <b>Úschovna.cz</b>), nebo přímý online přenos.
        </div>
      </div>
      {active_chip}
    </div>

    <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(460px,1fr));margin-top:1rem;align-items:start;">
      <!-- 1. EXPORT -->
      <div class="card" style="border-left:4px solid #0d9488;margin:0;">
        <h2>📤 1. Exportovat projekt do jednoho <code>.zip</code> balíčku</h2>
        <p style="font-size:0.84rem;color:#475569;margin-top:-0.25rem;">
          Zabalí hlavičku projektu (vč. publikačních metadat), vybrané vrstvy z Kadi4Mat
          (soubory, <code>extras</code>, tagy i lineage vazby <code>is_derived_from</code>) a volitelně
          Jupyter notebooky ze sdíleného CT 315 do jednoho archivu se SHA-256 kontrolou.
        </p>

        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:0.8rem;font-size:0.8rem;">
          <span class="badge badge-COMPLETED">Celkem v Kadi4Mat: {total_recs}</span>
          <span class="badge" style="background:#fef08a;color:#854d0e;">03-gold: {kadi_counts.get('03-gold', 0)}</span>
          <span class="badge" style="background:#e0f2fe;color:#075985;">02-silver: {kadi_counts.get('02-silver', 0)}</span>
          <span class="badge" style="background:#fef3c7;color:#92400e;">01-bronze: {kadi_counts.get('01-bronze', 0)}</span>
          <span class="badge" style="background:#e2e8f0;color:#1e293b;">00-notebooks: {kadi_counts.get('00-notebooks', 0)}</span>
          <span class="badge" style="background:#ede9fe;color:#5b21b6;">CT 315 .ipynb: {notebooks_count}</span>
        </div>

        <form method="POST" action="/ui/transfer/export">
          <input type="hidden" name="project_id" value="{html.escape(pid)}">
          <fieldset>
            <legend>Vrstvy Kadi4Mat k exportu</legend>
            <div style="display:flex;gap:14px;flex-wrap:wrap;">
              <label style="flex-direction:row;align-items:center;font-weight:500;">
                <input type="checkbox" name="layers" value="00-notebooks" checked> <code>00-notebooks</code>
              </label>
              <label style="flex-direction:row;align-items:center;font-weight:500;">
                <input type="checkbox" name="layers" value="01-bronze" checked> <code>01-bronze</code>
              </label>
              <label style="flex-direction:row;align-items:center;font-weight:500;">
                <input type="checkbox" name="layers" value="02-silver" checked> <code>02-silver</code>
              </label>
              <label style="flex-direction:row;align-items:center;font-weight:500;">
                <input type="checkbox" name="layers" value="03-gold" checked> <code>03-gold</code>
              </label>
            </div>
            <label style="flex-direction:row;align-items:center;font-weight:500;margin-top:8px;">
              <input type="checkbox" name="include_notebooks" value="1" checked>
              <span>Přibalit i živé Jupyter notebooky z CT 315 (<code>/workspace/{html.escape(pid)}/notebooks/*.ipynb</code>)</span>
            </label>
          </fieldset>

          <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
            <button type="submit" {'disabled' if not pid else ''}>⬇ Vygenerovat a stáhnout <code>.zip</code> balíček</button>
          </div>
          <div style="font-size:0.79rem;color:#64748b;margin-top:8px;">
            💡 <b>Tip pro offline přenos:</b> Stažený <code>.zip</code> odešli přes <a href="https://www.uschovna.cz/" target="_blank">Úschovna.cz</a>
            (nebo flashku / vlastní HTTPS úložiště) a na cílovém SCTEST217 použij panel <b>2. Importovat projekt</b>.
          </div>
        </form>
      </div>

      <!-- 2. IMPORT (Soubor nebo URL / Úschovna.cz) -->
      <div class="card" style="border-left:4px solid #4f46e5;margin:0;">
        <h2>📥 2. Importovat projekt ze <code>.zip</code> balíčku</h2>
        <p style="font-size:0.84rem;color:#475569;margin-top:-0.25rem;">
          Ověří SHA-256 integritu, založí projekt v SCTEST217 i kolekce v Kadi4Mat, nahraje všechny záznamy
          se soubory a obnoví lineage vazby (<code>is_derived_from</code>).
        </p>

        <form method="POST" action="/ui/transfer/import" enctype="multipart/form-data">
          <fieldset>
            <legend>Zdroj balíčku (vyplň URL <u>nebo</u> nahraj soubor)</legend>
            <label>Přímý odkaz ke stažení <code>.zip</code> (např. přímá URL z Úschovna.cz / HTTP(S))
              <input type="url" name="bundle_url" placeholder="https://www.uschovna.cz/... nebo jiný přímý odkaz na .zip">
            </label>
            <div style="font-size:0.76rem;color:#64748b;margin:4px 0 10px;">
              U Úschovna.cz zkopíruj přímou URL souboru (pravým klikem na tlačítko „Stáhnout“ → „Kopírovat adresu odkazu“).
              Pokud stránka vyžaduje interaktivní kliknutí, stáhni <code>.zip</code> v prohlížeči a použij pole níže.
            </div>
            <label>… nebo nahraj stažený <code>.zip</code> balíček z počítače
              <input type="file" name="bundle_file" accept=".zip,application/zip">
            </label>
          </fieldset>

          <fieldset>
            <legend>Nastavení importu na cílové instanci</legend>
            <div class="grid">
              <label>Cílové ID projektu (volitelné — prázdné = zachovat původní)
                <input type="text" name="target_project_id" pattern="[a-zA-Z0-9_-]*" placeholder="ponech prázdné pro původní ID">
              </label>
            </div>
            <label style="flex-direction:row;align-items:center;font-weight:500;margin-top:8px;">
              <input type="checkbox" name="restore_notebooks" value="1" checked>
              <span>Obnovit Jupyter notebooky do <code>/workspace/&lt;id&gt;/notebooks/</code> na cílovém CT 315</span>
            </label>
          </fieldset>

          <button type="submit">📥 Ověřit SHA-256 a naimportovat projekt</button>
        </form>
      </div>
    </div>

    <!-- 3. ONLINE PŘÍMÝ PŘENOS -->
    <div class="card" style="border-left:4px solid #64748b;margin-top:1rem;">
      <details>
        <summary style="cursor:pointer;font-weight:700;color:#1e293b;">
          🌐 3. Volitelné: Přímý online přenos do druhé běžící instance Kadi4Mat (pokud na sebe obě sítě vidí)
        </summary>
        <form method="POST" action="/ui/transfer/direct" style="margin-top:0.8rem;">
          <input type="hidden" name="project_id" value="{html.escape(pid)}">
          <div class="grid">
            <label>URL cílového Kadi4Mat
              <input type="url" name="dst_kadi_host" placeholder="http://192.168.1.240" required>
            </label>
            <label>Cílový Kadi4Mat PAT token
              <input type="password" name="dst_kadi_pat" placeholder="PAT token na cílovém serveru" required>
            </label>
            <label>Cílové ID projektu (volitelné)
              <input type="text" name="target_project_id" pattern="[a-zA-Z0-9_-]*" placeholder="ponech prázdné pro {html.escape(pid)}">
            </label>
          </div>
          <button type="submit" style="margin-top:10px;" {'disabled' if not pid else ''}>
            🚀 Přenést projekt <code>{html.escape(pid)}</code> přímo přes API
          </button>
        </form>
      </details>
    </div>
    """
    return render_shell("Přenos projektu", body, projects=projects, users=users, toast_message=toast_message)
