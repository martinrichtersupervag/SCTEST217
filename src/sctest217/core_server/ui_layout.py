"""Jednotný vizuální layout SCTEST217 – horní petrol/teal menu (odlišené od Kadi4Mat).

Princip:
  - Kadi4Mat má tmavě modrý levý sidebar.
  - SCTEST217 používá horní navigační lištu v barvě petrol/teal (#0f4c4a / #115e59)
    s rozbalovacími CSS menu, přepínačem aktivního operátora a toast notifikacemi.
"""

from __future__ import annotations

import html
import os
from typing import Any, Dict, List, Optional

CORE_STYLE = """
:root {
  --brand: #0f4c4a;
  --brand-hover: #115e59;
  --brand-accent: #14b8a6;
  --bg: #f1f5f9;
  --card: #ffffff;
  --border: #cbd5e1;
  --text: #0f172a;
  --muted: #475569;
}
* { box-sizing: border-box; }
body { font-family: system-ui, -apple-system, sans-serif; margin: 0; background: var(--bg); color: var(--text); }
.page-wrap { max-width: 1440px; margin: 0 auto; padding: 1.25rem 1.5rem 2.5rem; }
.topbar {
  background: linear-gradient(90deg, #0b3a39 0%, #0f4c4a 60%, #115e59 100%);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 1.25rem;
  height: 52px;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.18);
  position: sticky;
  top: 0;
  z-index: 1000;
}
.topbar-left { display: flex; align-items: center; gap: 6px; }
.brand {
  color: #fff;
  text-decoration: none;
  font-weight: 800;
  font-size: 0.98rem;
  letter-spacing: 0.02em;
  padding: 6px 10px 6px 4px;
  margin-right: 10px;
  border-right: 1px solid rgba(255,255,255,0.22);
  display: flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}
.brand-dot { width: 10px; height: 10px; border-radius: 50%; background: #2dd4bf; display: inline-block; }
.dd { position: relative; display: inline-block; }
.dd > button, .dd > a.nav-link {
  background: transparent;
  border: none;
  color: #e2e8f0;
  font-size: 0.88rem;
  font-weight: 600;
  padding: 15px 12px;
  cursor: pointer;
  text-decoration: none;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}
.dd > button:hover, .dd > a.nav-link:hover, .dd:hover > button { color: #fff; background: rgba(255,255,255,0.10); }
.dd-menu {
  display: none;
  position: absolute;
  top: 100%;
  left: 0;
  min-width: 265px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 0 0 8px 8px;
  box-shadow: 0 10px 25px rgba(15, 23, 42, 0.16);
  padding: 6px 0;
  z-index: 1001;
}
.dd:hover .dd-menu, .dd:focus-within .dd-menu { display: block; }
.dd-menu a {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  color: var(--text);
  text-decoration: none;
  font-size: 0.85rem;
  font-weight: 500;
}
.dd-menu a:hover { background: #ecfdf5; color: var(--brand); }
.dd-sep { height: 1px; background: #e2e8f0; margin: 5px 0; }
.dd-hdr { padding: 4px 14px; font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.05em; color: #64748b; font-weight: 700; }
.topbar-right { display: flex; align-items: center; gap: 8px; }
.op-picker {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: rgba(255,255,255,0.12);
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 0.82rem;
  color: #fff;
}
.op-picker select {
  background: transparent;
  color: #fff;
  border: none;
  font-size: 0.82rem;
  font-weight: 600;
  cursor: pointer;
  padding: 2px;
}
.op-picker select option { color: #0f172a; background: #fff; }
.card { background: var(--card); border: 1px solid #e2e8f0; border-radius: 10px; padding: 1.15rem 1.25rem; margin: 0 0 1rem; box-shadow: 0 1px 3px rgba(15,23,42,0.06); }
.card h2, .card h3 { margin-top: 0; color: var(--text); }
h1 { font-size: 1.45rem; margin: 0.25rem 0 0.85rem; color: var(--text); }
h2 { font-size: 1.15rem; margin: 1.1rem 0 0.6rem; color: #1e293b; }
table { border-collapse: collapse; width: 100%; background: var(--card); box-shadow: 0 1px 3px rgba(15,23,42,0.06); border-radius: 8px; overflow: hidden; margin-bottom: 1rem; }
th, td { border: 1px solid #e2e8f0; padding: 8px 10px; text-align: left; vertical-align: top; font-size: 0.86rem; }
th { background: #134e4a; color: #fff; font-weight: 600; }
tr:nth-child(even) td { background: #f8fafc; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px 14px; }
.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 1rem; }
.kpi { background: #fff; border: 1px solid #e2e8f0; border-left: 4px solid var(--brand-accent); border-radius: 8px; padding: 0.85rem 1rem; box-shadow: 0 1px 2px rgba(15,23,42,0.04); }
.kpi .kpi-label { font-size: 0.76rem; color: #64748b; text-transform: uppercase; letter-spacing: 0.04em; font-weight: 700; }
.kpi .kpi-val { font-size: 1.45rem; font-weight: 800; color: var(--text); margin-top: 2px; }
.kpi .kpi-sub { font-size: 0.76rem; color: var(--muted); margin-top: 2px; }
fieldset { border: 1px solid #cbd5e1; border-radius: 8px; padding: 0.9rem 1.05rem; margin: 0 0 0.9rem; background: #fcfdfd; }
legend { font-weight: 700; font-size: 0.9rem; color: var(--brand); padding: 0 8px; }
.step-num { display: inline-flex; width: 22px; height: 22px; border-radius: 50%; background: var(--brand); color: #fff; align-items: center; justify-content: center; font-size: 0.78rem; margin-right: 6px; font-weight: 700; }
label { display: flex; flex-direction: column; font-size: 0.82rem; font-weight: 600; color: #334155; gap: 4px; }
input, select, textarea { padding: 6px 8px; border: 1px solid #cbd5e1; border-radius: 5px; font-size: 0.88rem; font-family: inherit; }
input:focus, select:focus, textarea:focus { outline: 2px solid rgba(20, 184, 166, 0.35); border-color: var(--brand-accent); }
button, .btn { padding: 7px 14px; border: none; border-radius: 6px; background: var(--brand); color: #fff; font-weight: 600; font-size: 0.86rem; cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; gap: 5px; }
button:hover, .btn:hover { background: var(--brand-hover); }
button.secondary, .btn.secondary { background: #475569; }
button.secondary:hover, .btn.secondary:hover { background: #334155; }
button.danger, .btn.danger { background: #dc2626; }
button.danger:hover, .btn.danger:hover { background: #b91c1c; }
button.small, .btn.small { padding: 4px 8px; font-size: 0.78rem; }
button.grafana, .btn.grafana { background: #059669; }
button.grafana:hover, .btn.grafana:hover { background: #047857; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.74rem; font-weight: 700; white-space: nowrap; }
.badge-COMPLETED, .badge-PASS, .badge-READY, .badge-UP { background: #dcfce7; color: #166534; }
.badge-FAILED, .badge-FAIL, .badge-ERROR, .badge-DOWN { background: #fee2e2; color: #991b1b; }
.badge-RUNNING, .badge-PROVISIONING, .badge-DEPLOYING, .badge-ISOLATING, .badge-COLLECTING, .badge-ARCHIVING, .badge-ANALYZING, .badge-CLEANING_UP { background: #dbeafe; color: #1e40af; }
.badge-QUEUED, .badge-SCHEDULED, .badge-WARN, .badge-UNCONFIGURED { background: #fef9c3; color: #854d0e; }
.nav { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 1rem; }
.nav a { text-decoration: none; background: #0f766e; color: #fff; padding: 5px 11px; border-radius: 6px; font-size: 0.84rem; font-weight: 500; }
.nav a:hover { background: #115e59; }
.toast {
  position: fixed;
  right: 20px;
  bottom: 20px;
  max-width: 480px;
  background: #0f4c4a;
  color: #fff;
  padding: 12px 16px;
  border-radius: 8px;
  box-shadow: 0 10px 28px rgba(15, 23, 42, 0.25);
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 0.88rem;
  z-index: 2000;
  border-left: 4px solid #2dd4bf;
}
.toast button { background: transparent; color: #cbd5e1; padding: 2px 6px; font-size: 1rem; }
.toast button:hover { color: #fff; background: rgba(255,255,255,0.12); }
.msg { background: #ecfdf5; border: 1px solid #5eead4; color: #115e59; padding: 9px 12px; border-radius: 6px; margin-bottom: 0.9rem; font-size: 0.88rem; }
code { background: #e2e8f0; padding: 1px 5px; border-radius: 4px; font-size: 0.83rem; }
pre code { background: transparent; color: inherit; padding: 0; border-radius: 0; font-size: inherit; }
.subtabs { display: flex; gap: 6px; border-bottom: 2px solid #cbd5e1; margin-bottom: 1rem; }
.subtabs a { text-decoration: none; padding: 8px 14px; font-weight: 600; font-size: 0.88rem; color: #475569; border-bottom: 3px solid transparent; margin-bottom: -2px; }
.subtabs a.active { color: var(--brand); border-bottom-color: var(--brand-accent); }
"""


def render_shell(
    title: str,
    body_html: str,
    projects: Optional[List[Dict[str, Any]]] = None,
    users: Optional[List[Dict[str, Any]]] = None,
    toast_message: str = "",
    active_section: str = "",
    extra_head: str = "",
) -> str:
    """Obalí obsah stránky jednotným petrol/teal horním menu a toast notifikací."""
    kadi_raw = os.environ.get("SCTEST217_KADI_HOST", "https://192.168.0.240").rstrip("/")
    kadi_ip = kadi_raw.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    mon_ip = os.environ.get("SCTEST217_MONITORING_HOST", "192.168.0.242")
    git_ip = os.environ.get("SCTEST217_GIT_HOST", "192.168.0.243")
    jup_ip = os.environ.get("SCTEST217_JUPYTER_HOST", "192.168.0.244")
    jup_tok = os.environ.get("SCTEST217_JUPYTER_TOKEN", "sctest217")
    kadi_url = f"https://{kadi_ip}"
    zenodo_url = f"https://{kadi_ip}:8443"
    grafana_url = f"https://{mon_ip}/d/sctest217_runs/sctest217-digital-shadow-runs"
    forgejo_url = f"https://{git_ip}"
    jupyter_url = f"https://{jup_ip}/lab?token={jup_tok}"

    rdm_links = ""
    testbed_links = ""
    proj_opts = ""
    if projects:
        for p in projects:
            pid = html.escape(str(p.get("project_id", "")))
            pname = html.escape(str(p.get("name") or p.get("title") or pid))
            is_tb = str(p.get("profile") or "external_rdm").strip().lower() == "ansible_testbed"
            icon = "🚀" if is_tb else "📁"
            link_html = f'<a href="/projects/{pid}" data-proj-link="{pid}">{icon} {pid} – {pname}</a>'
            rdm_links += link_html
            if is_tb:
                testbed_links += link_html
            proj_opts += f'<option value="{pid}">{icon} {pid}</option>'
    else:
        rdm_links = '<span style="display:block;padding:6px 14px;font-size:0.82rem;color:#64748b;">(zatím žádný projekt)</span>'
        proj_opts = '<option value="">(žádný projekt)</option>'
    if not testbed_links:
        testbed_links = '<span style="display:block;padding:6px 14px;font-size:0.82rem;color:#64748b;">(žádný testbed projekt)</span>'

    user_opts = ""
    u_list = users or []
    if u_list:
        for u in u_list:
            un = html.escape(str(u.get("username", "")))
            user_opts += f'<option value="{un}">{un}</option>'
    else:
        user_opts = '<option value="mrichter">mrichter</option>'

    toast_html = ""
    if toast_message:
        toast_html = (
            f'<div id="sctestToast" class="toast">'
            f'<span>{html.escape(toast_message)}</span>'
            f'<button type="button" onclick="this.parentElement.remove()" aria-label="Zavřít">×</button>'
            f'</div>'
            f'<script>'
            f'setTimeout(()=>{{const t=document.getElementById("sctestToast");if(t)t.remove();}},6000);'
            f'if(window.location.search.includes("msg=")){{const u=new URL(window.location);u.searchParams.delete("msg");window.history.replaceState({{}},"",u);}}'
            f'</script>'
        )

    return f"""<!doctype html>
<html lang="cs">
<head>
  <meta charset="utf-8">
  <title>{html.escape(title)} – SCTEST217</title>
  <style>{CORE_STYLE}</style>
  {extra_head}
</head>
<body>
  <nav class="topbar">
    <div class="topbar-left">
      <a class="brand" href="/"><span class="brand-dot"></span>SCTEST217 · K217</a>

      <div class="dd">
        <button type="button">Projekty ▾</button>
        <div class="dd-menu">
          <div class="dd-hdr">Všechny projekty (RDM &amp; data)</div>
          {rdm_links}
          <div class="dd-sep"></div>
          <a href="/projects/new">➕ Registrovat nový projekt (RDM / Testbed)</a>
          <a href="/transfer" data-active-proj-href="/transfer">🔄 Přenos projektu (Export / Import .zip)</a>
        </div>
      </div>

      <div class="dd">
        <button type="button">Testy ▾</button>
        <div class="dd-menu">
          <a href="/runs">🚀 Spustit test &amp; Aktivní fronta</a>
          <div class="dd-sep"></div>
          <div class="dd-hdr">Testbed projekty (simulace)</div>
          {testbed_links}
          <div class="dd-sep"></div>
          <a href="/compare">⚖️ Porovnání běhů vedle sebe</a>
          <a href="/runs/history">📜 Globální historie všech běhů</a>
        </div>
      </div>

      <div class="dd" id="navPublishMenu">
        <button type="button">Publikace ▾</button>
        <div class="dd-menu">
          <a href="/publish" data-active-proj-href="/publish">🚀 Publikovat do lokálního Zenodo &amp; Export RO-Crate</a>
          <a href="/publish#history" data-active-proj-href="/publish#history">📜 Historie DOI publikací &amp; BibTeX citace</a>
          <div class="dd-sep"></div>
          <a href="{zenodo_url}" target="_blank">↗ Lokální Zenodo Sandbox (:8443)</a>
        </div>
      </div>

      <div class="dd">
        <button type="button">Infrastruktura ▾</button>
        <div class="dd-menu">
          <a href="/config">⚙️ HW sestavy &amp; síťové zapojení</a>
          <a href="/targets">🖥️ Registrované počítače &amp; SSH</a>
        </div>
      </div>

      <div class="dd">
        <button type="button">Služby &amp; API ▾</button>
        <div class="dd-menu">
          <div class="dd-hdr">Externí platformy (HTTPS)</div>
          <a href="{jupyter_url}" target="_blank">🔬 JupyterLab – Analýzy (HTTPS)</a>
          <a href="{grafana_url}" target="_blank">📊 Grafana – Monitoring (HTTPS)</a>
          <a href="{kadi_url}" target="_blank">📦 Kadi4Mat – FAIR RDM (HTTPS)</a>
          <a href="{forgejo_url}" target="_blank">🦊 Forgejo – Lokální Git (HTTPS)</a>
          <a href="{zenodo_url}" target="_blank">🔖 Lokální Zenodo Sandbox DOI (:8443 HTTPS)</a>
          <div class="dd-sep"></div>
          <div class="dd-hdr">REST API (JSON)</div>
          <a href="/api/v1/runs" target="_blank">{{}} API: Běhy</a>
          <a href="/api/v1/targets" target="_blank">{{}} API: Cíle</a>
          <a href="/api/v1/environments" target="_blank">{{}} API: Prostředí</a>
        </div>
      </div>

      <div class="dd">
        <button type="button">Správa ▾</button>
        <div class="dd-menu">
          <a href="/users">👥 Operátoři &amp; Kadi4Mat PAT</a>
          <a href="/tutorials">📚 Výukový portál &amp; Návody K217</a>
        </div>
      </div>
    </div>

    <div class="topbar-right">
      <div class="op-picker" title="Aktivní projekt (přepne na detail projektu)">
        <span>📁</span>
        <select id="globalProjectSelect" onchange="setActiveProject(this.value, true)">
          {proj_opts}
        </select>
      </div>
      <div class="op-picker" title="Aktivní operátor (uložen v prohlížeči)">
        <span>👤</span>
        <select id="globalOperatorSelect" onchange="setActiveOperator(this.value)">
          {user_opts}
        </select>
      </div>
    </div>
  </nav>

  <main class="page-wrap">
    {body_html}
  </main>
  {toast_html}
  <script>
  function setActiveOperator(name) {{
    try {{
      localStorage.setItem('sctest_active_operator', name);
      document.cookie = 'sctest_operator=' + encodeURIComponent(name) + '; path=/; max-age=31536000';
      document.querySelectorAll('select[data-sync-operator], input[data-sync-operator]').forEach(el => {{ el.value = name; }});
    }} catch (e) {{}}
  }}
  function setActiveProject(pid, navigate) {{
    try {{
      localStorage.setItem('sctest_active_project', pid);
      document.cookie = 'sctest_project=' + encodeURIComponent(pid) + '; path=/; max-age=31536000';
      highlightActiveProject(pid);
      updateActiveProjectMenuLinks(pid);
      if (navigate && pid) {{
        if (window.location.pathname === '/publish') {{
          window.location.href = '/publish?project=' + encodeURIComponent(pid);
        }} else if (window.location.pathname === '/transfer') {{
          window.location.href = '/transfer?project=' + encodeURIComponent(pid);
        }} else if (window.location.pathname === '/runs') {{
          window.location.href = '/runs?project=' + encodeURIComponent(pid);
        }} else {{
          window.location.href = '/projects/' + encodeURIComponent(pid);
        }}
      }}
    }} catch (e) {{}}
  }}
  function updateActiveProjectMenuLinks(pid) {{
    document.querySelectorAll('a[data-active-proj-href]').forEach(a => {{
      const base = a.getAttribute('data-active-proj-href') || '/publish';
      const parts = base.split('#');
      a.href = pid ? (parts[0] + '?project=' + encodeURIComponent(pid) + (parts[1] ? '#' + parts[1] : '')) : base;
    }});
  }}
  function highlightActiveProject(pid) {{
    document.querySelectorAll('[data-proj-link]').forEach(a => {{
      if (a.getAttribute('data-proj-link') === pid) {{
        a.style.background = '#e6fffa';
        a.style.fontWeight = '700';
        a.style.color = '#0f4c4a';
        a.style.borderLeft = '3px solid #14b8a6';
      }} else {{
        a.style.background = '';
        a.style.fontWeight = '';
        a.style.color = '';
        a.style.borderLeft = '';
      }}
    }});
  }}
  (function initProject() {{
    try {{
      const sel = document.getElementById('globalProjectSelect');
      if (!sel) return;
      const m = window.location.pathname.match(/^\\/projects\\/([^/]+)/);
      const qProj = new URLSearchParams(window.location.search).get('project');
      let pid = (m && m[1] !== 'new') ? decodeURIComponent(m[1]) : (qProj || localStorage.getItem('sctest_active_project'));
      if (pid && Array.from(sel.options).some(o => o.value === pid)) {{
        sel.value = pid;
        localStorage.setItem('sctest_active_project', pid);
      }} else {{
        pid = sel.value;
      }}
      if (pid) {{
        document.cookie = 'sctest_project=' + encodeURIComponent(pid) + '; path=/; max-age=31536000';
      }}
      highlightActiveProject(pid);
      updateActiveProjectMenuLinks(pid);
      if ((window.location.pathname === '/publish' || window.location.pathname === '/transfer') && !qProj && pid && window.__sctestRenderedProject && window.__sctestRenderedProject !== pid) {{
        window.location.replace(window.location.pathname + '?project=' + encodeURIComponent(pid) + window.location.hash);
      }}
    }} catch (e) {{}}
  }})();
  (function initOperator() {{
    try {{
      const saved = localStorage.getItem('sctest_active_operator');
      const sel = document.getElementById('globalOperatorSelect');
      if (saved && sel && Array.from(sel.options).some(o => o.value === saved)) {{
        sel.value = saved;
      }}
      if (sel) {{
        document.querySelectorAll('select[data-sync-operator], input[data-sync-operator]').forEach(el => {{
          if (!el.dataset.locked && Array.from(el.options || []).some(o => o.value === sel.value)) {{
            el.value = sel.value;
          }}
        }});
      }}
    }} catch (e) {{}}
  }})();
  </script>
</body>
</html>"""
