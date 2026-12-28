"""HTML pohledy řídicí stránky Orchestrátoru (/config, /targets a /runs) pro SCTEST217 Core."""

from __future__ import annotations

import html
from typing import Any, Dict, List

from sctest217.core_server.ui_layout import render_shell


_BASE_STYLE = """
body{font-family:system-ui,sans-serif;max-width:1240px;margin:2rem auto;padding:0 1rem;color:#0f172a;}
.nav a{display:inline-block;margin-right:0.6rem;padding:7px 13px;background:#0f172a;color:#fff;text-decoration:none;border-radius:6px;font-size:0.92rem;}
.nav a.active{background:#2563eb;}
.card{background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;padding:1rem 1.2rem;margin:1.1rem 0;}
fieldset{border:1px solid #cbd5e1;border-radius:7px;padding:0.75rem 1rem 0.9rem;margin:0.85rem 0;background:#fff;}
legend{font-size:0.88rem;font-weight:700;color:#1e293b;padding:0 6px;}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px;}
label{display:flex;flex-direction:column;font-size:0.85rem;font-weight:600;color:#334155;gap:4px;}
input,select,textarea{padding:7px 9px;border:1px solid #94a3b8;border-radius:5px;font-size:0.92rem;}
button{padding:8px 14px;background:#2563eb;color:#fff;border:none;border-radius:5px;cursor:pointer;font-weight:600;}
button.secondary{background:#475569;}
button.small{padding:4px 8px;font-size:0.78rem;}
table{border-collapse:collapse;width:100%;margin-top:0.8rem;margin-bottom:1.8rem;font-size:0.88rem;}
th,td{border:1px solid #cbd5e1;padding:7px 9px;text-align:left;vertical-align:top;}
th{background:#1e293b;color:#fff;}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:0.78rem;font-weight:700;}
.badge-PASS,.badge-OK,.badge-COMPLETED,.badge-READY{background:#dcfce7;color:#166534;}
.badge-WARN,.badge-RUNNING,.badge-QUEUED,.badge-SCHEDULED,.badge-PROVISIONING,.badge-DEPLOYING,.badge-ISOLATING,.badge-COLLECTING,.badge-ARCHIVING,.badge-ANALYZING,.badge-CLEANING_UP,.badge-UNCONFIGURED{background:#fef9c3;color:#854d0e;}
.badge-FAIL,.badge-BLOCK,.badge-FAILED,.badge-ERROR,.badge-AUTH_FAILED{background:#fee2e2;color:#991b1b;}
code{background:#f1f5f9;padding:2px 5px;border-radius:4px;}
"""

CONNECTIVITY_LABELS: Dict[str, str] = {
    "ethernet": "Ethernet (metalický / optický LAN)",
    "wifi": "Wi-Fi (bezdrátová síť)",
    "5g_simulated": "5G simulované (Open5GS + UERANSIM)",
    "5g_real": "5G reálné (fyzický 5G modem / RAN)",
    "mixed": "Kombinované (Ethernet + Wi-Fi + 5G)",
}

ROUTING_LABELS: Dict[str, str] = {
    "direct_bridge": "Přímý izolovaný bridge (L2 bez NAT)",
    "router_l2": "Router / Switch L2 (VLAN / transparentní L2)",
    "router_nat": "Router L3 s NATováním (Masquerade)",
    "vpn_tunnel": "VPN tunel (WireGuard / OpenVPN mezi lokalitami)",
}

TEARDOWN_LABELS: Dict[str, str] = {
    "destroy_nodes": "Smazat uzly po testu (pct destroy --purge)",
    "stop_services": "Zastavit služby (ponechat LXC pro další běh)",
    "keep_running": "Ponechat uzly i služby běžet (pro debug)",
}


def _env_options_html(environments: List[Dict[str, Any]], selected: str = "") -> str:
    if not environments:
        environments = [
            {"env_id": "home", "name": "Domácí sestava (výchozí)", "mgmt_cidr": "192.168.0.0/24"},
            {"env_id": "school", "name": "Školní sestava (výchozí)", "mgmt_cidr": "192.168.100.0/24"},
        ]
    opts = []
    for e in environments:
        sel = " selected" if e["env_id"] == selected else ""
        cidr = f" ({e['mgmt_cidr']})" if e.get("mgmt_cidr") else ""
        opts.append(
            f'<option value="{html.escape(e["env_id"])}"{sel}>{html.escape(e["env_id"])} – {html.escape(e["name"])}{html.escape(cidr)}</option>'
        )
    return "\n".join(opts)


def render_config_page(
    environments: List[Dict[str, Any]],
    targets: List[Dict[str, Any]],
    edit_env: Dict[str, Any] | None = None,
    message: str = "",
    projects: List[Dict[str, Any]] | None = None,
    users: List[Dict[str, Any]] | None = None,
) -> str:
    by_env: Dict[str, List[Dict[str, Any]]] = {}
    for t in targets:
        ep = str(t.get("site_profile") or "")
        by_env.setdefault(ep, []).append(t)

    def _nodes_cell(eid: str) -> str:
        nodes = by_env.get(eid) or []
        if not nodes:
            return "<span style='color:#64748b;'>0 uzlů</span><br><small><a href='/targets'>➕ Přidat počítač</a></small>"
        items = ", ".join(
            f"<a href='/targets' title='{html.escape(str(n.get('mgmt_ip') or ''))}'><code>{html.escape(str(n.get('target_id') or ''))}</code></a>"
            for n in nodes
        )
        return f"<b>{len(nodes)}:</b> {items}"

    rows = "\n".join(
        f"<tr>"
        f"<td><b><code>{html.escape(e['env_id'])}</code></b><br><small>{html.escape(e['name'])}</small></td>"
        f"<td><code>{html.escape(e.get('mgmt_cidr') or '—')}</code><br><small>DDS základna: <code>{html.escape(e.get('internal_dds_base_cidr') or '192.168.20.0/24')}</code></small></td>"
        f"<td>{html.escape(CONNECTIVITY_LABELS.get(e.get('connectivity_type', ''), e.get('connectivity_type', '')))}</td>"
        f"<td>{html.escape(ROUTING_LABELS.get(e.get('routing_mode', ''), e.get('routing_mode', '')))}</td>"
        f"<td><span class='badge badge-OK'>{html.escape(e.get('isolation_policy', 'strict'))}</span></td>"
        f"<td>{_nodes_cell(e['env_id'])}</td>"
        f"<td>"
        f"<a href='/config?edit={html.escape(e['env_id'])}' style='margin-right:8px;'>✏️ Upravit</a>"
        f"<form method='POST' action='/ui/config/{html.escape(e['env_id'])}/delete' style='display:inline;' onsubmit=\"return confirm('Smazat prostředí {html.escape(e['env_id'])}?');\">"
        f"<button type='submit' class='small' style='background:#dc2626;'>Smazat</button></form>"
        f"</td>"
        f"</tr>"
        for e in environments
    ) or "<tr><td colspan='7'>Zatím nejsou definována žádná prostředí / HW sestavy.</td></tr>"

    ed = edit_env or {}
    conn_opts = "\n".join(
        f'<option value="{k}"{" selected" if ed.get("connectivity_type", "5g_simulated") == k else ""}>{html.escape(v)}</option>'
        for k, v in CONNECTIVITY_LABELS.items()
    )
    route_opts = "\n".join(
        f'<option value="{k}"{" selected" if ed.get("routing_mode", "router_nat") == k else ""}>{html.escape(v)}</option>'
        for k, v in ROUTING_LABELS.items()
    )
    iso_opts = "\n".join(
        f'<option value="{k}"{" selected" if ed.get("isolation_policy", "strict") == k else ""}>{k}</option>'
        for k in ("strict", "maintenance")
    )
    msg_html = f"<div class='card' style='border-color:#2563eb;'>{html.escape(message)}</div>" if message else ""
    form_title = f"Upravit prostředí '{ed['env_id']}'" if ed.get("env_id") else "Přidat nové prostředí / HW sestavu a síťové zapojení"

    body = f"""
    <h1>⚙️ Infrastruktura – HW sestavy &amp; síťové zapojení</h1>
    <div class="subtabs">
      <a href="/config" class="active">HW sestavy &amp; sítě</a>
      <a href="/targets">Registrované počítače &amp; SSH</a>
    </div>
    <div class="msg" style="background:#f0fdfa;border-color:#99f6e4;color:#115e59;">
      ℹ️ <b>1 řádek = 1 fyzická laboratoř / síťové zapojení</b> (např. <code>home</code> pro školní/domácí Proxmox,
      jiný řádek jen pokud máte druhou odlišnou fyzickou sestavu, např. RPi v terénu).
      Konkrétní počítače se pak do zvolené sestavy přidávají na záložce <a href="/targets"><b>Registrované počítače &amp; SSH</b></a>.
    </div>
    <div class="card">
      <h3>{html.escape(form_title)}</h3>
      <form method="POST" action="/ui/config">
        <div class="grid">
          <label>ID prostředí (slug) <input name="env_id" value="{html.escape(ed.get('env_id', ''))}" placeholder="např. home, school, field-5g" required></label>
          <label>Název sestavy <input name="name" value="{html.escape(ed.get('name', ''))}" placeholder="např. Polní mobilní 5G sestava" required></label>
          <label>Management podsíť (CIDR) <input name="mgmt_cidr" value="{html.escape(ed.get('mgmt_cidr', ''))}" placeholder="např. 192.168.0.0/24"></label>
          <label>Interní DDS základna (Slot 0) <input name="internal_dds_base_cidr" value="{html.escape(ed.get('internal_dds_base_cidr', '192.168.20.0/24'))}"></label>
          <label>Způsob připojení (Linka) <select name="connectivity_type">{conn_opts}</select></label>
          <label>Směrování / Router <select name="routing_mode">{route_opts}</select></label>
          <label>Izolační politika <select name="isolation_policy">{iso_opts}</select></label>
          <label>Popis sestavy <input name="description" value="{html.escape(ed.get('description', ''))}" placeholder="Stručný popis HW a účelu"></label>
        </div>
        <label style="margin-top:0.8rem;">Poznámky k zapojení (switch, VLAN, Wi-Fi SSID, 5G modem, NAT pravidla)
          <textarea name="notes" rows="2" placeholder="např. Proxmox + RPi5 přes L2 switch VLAN 20, OpenWrt router s NAT">{html.escape(ed.get('notes', ''))}</textarea>
        </label>
        <p style="margin-top:0.9rem;">
          <button type="submit">Uložit konfiguraci prostředí</button>
          {'<a href="/config" style="margin-left:10px;">Zrušit úpravu</a>' if ed.get('env_id') else ''}
        </p>
      </form>
    </div>

    <h2>Nakonfigurovaná prostředí &amp; síťová zapojení</h2>
    <table>
      <thead><tr><th>ID / Název</th><th>IP plán (Mgmt / DDS)</th><th>Připojení</th><th>Směrování / Router</th><th>Izolace</th><th>Uzly</th><th>Akce</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
    """
    return render_shell("Konfigurace sestav & sítí", body, projects=projects, users=users, toast_message=message)


def render_targets_page(
    targets: List[Dict[str, Any]],
    environments: List[Dict[str, Any]] | None = None,
    orchestrator_pubkey: str = "",
    message: str = "",
    projects: List[Dict[str, Any]] | None = None,
    users: List[Dict[str, Any]] | None = None,
) -> str:
    rows_list = []
    for t in targets:
        st = t.get("ssh_status") or "UNCONFIGURED"
        tid_esc = html.escape(t["target_id"])
        pw_form = (
            f"<form method='POST' action='/ui/targets/{tid_esc}/bootstrap' style='display:flex;gap:4px;align-items:center;'>"
            f"<input type='password' name='password' placeholder='Jednorázové heslo' required style='width:125px;padding:3px 6px;font-size:0.78rem;'>"
            f"<button type='submit' class='small' style='background:#059669;'>🔑 Nahrát klíč</button></form>"
        )
        actions = (
            f"<form method='POST' action='/ui/targets/{tid_esc}/probe' style='margin-bottom:4px;'>"
            f"<button type='submit' class='small secondary'>🔍 Ověřit SSH &amp; HW</button></form>"
            + (
                f"<details style='font-size:0.76rem;color:#64748b;'><summary style='cursor:pointer;'>🔑 Znovu nahrát klíč</summary><div style='margin-top:4px;'>{pw_form}</div></details>"
                if st == "READY"
                else pw_form
            )
        )
        rows_list.append(
            f"<tr>"
            f"<td><b>{tid_esc}</b><br><small>{html.escape(t.get('os_info') or '')}</small></td>"
            f"<td><code>{html.escape(t['site_profile'])}</code></td>"
            f"<td>{html.escape(t['target_type'])}</td>"
            f"<td><code>{html.escape(t['mgmt_ip'])}:{int(t.get('ssh_port', 22) or 22)}</code> ({html.escape(t['ssh_user'])})<br><span class='badge badge-{html.escape(st)}'>{html.escape(st)}</span></td>"
            f"<td><code>{html.escape(t['dds_ip'] or 'dynamicky (slot)')}</code> / {html.escape(t['dds_iface'])}</td>"
            f"<td>{html.escape(t['arch'])}<br><small>{t['cpu_cores']} vCPU / {t['ram_total_mb']} MB / {t['disk_free_gb']} z {t.get('disk_total_gb') or t['disk_free_gb']} GB volno</small></td>"
            f"<td>{actions}</td>"
            f"</tr>"
        )
    rows = "\n".join(rows_list) or "<tr><td colspan='7'>Zatím nejsou zaregistrovány žádné cílové počítače.</td></tr>"

    msg_html = f"<div class='card' style='border-color:#2563eb;'>{html.escape(message)}</div>" if message else ""
    pubkey_html = (
        f"<div class='card'><b>Veřejný SSH klíč orchestrátoru SCTEST217</b> (pro ruční vložení do OpenWrt LuCI / <code>~/.ssh/authorized_keys</code>):"
        f"<pre style='background:#0f172a;color:#e2e8f0;padding:8px;border-radius:5px;overflow-x:auto;font-size:0.8rem;margin:0.5rem 0 0;'>{html.escape(orchestrator_pubkey)}</pre></div>"
        if orchestrator_pubkey
        else ""
    )

    body = f"""
    <h1>🖥️ Infrastruktura – Registrované počítače &amp; SSH bootstrap</h1>
    <div class="subtabs">
      <a href="/config">HW sestavy &amp; sítě</a>
      <a href="/targets" class="active">Registrované počítače &amp; SSH</a>
    </div>
    <div class="msg" style="background:#f0fdfa;border-color:#99f6e4;color:#115e59;">
      ℹ️ <b>Sdílený pool pro všechny projekty:</b> registrované počítače nejsou vázané na jeden projekt, ale na zvolené
      <b>Prostředí / HW sestavu</b> (např. <code>home</code>). Při spouštění běhu v <code>/runs</code> vyberete
      <i>projekt</i> i <i>HW sestavu</i> – orchestrátor použije všechny uzly v dané sestavě.
      Projekty typu <code>external_rdm</code> (např. <code>icaros48</code>) tyto cíle nepotřebují.
    </div>
    {pubkey_html}
    <div class="card">
      <h3>Přidat / aktualizovat výpočetní uzel (1-kroková autodetekce přes SSH)</h3>
      <form method="POST" action="/ui/targets">
        <div class="grid">
          <label>Management IP
            <input name="mgmt_ip" placeholder="např. 192.168.0.233" required>
          </label>
          <label>Prostředí / HW sestava
            <select name="site_profile">
              {_env_options_html(environments or [])}
            </select>
          </label>
          <label>Jednorázové SSH heslo (volitelné, nikdy se neukládá)
            <input type="password" name="password" placeholder="prázdné = klíč už je na stroji" autocomplete="new-password">
          </label>
          <label>ID uzlu (volitelné – prázdné = hostname ze stroje)
            <input name="target_id" placeholder="auto z hostname (např. hermes2)">
          </label>
        </div>

        <details style="margin-top:0.75rem;font-size:0.86rem;color:#475569;">
          <summary style="cursor:pointer;font-weight:600;color:#0f4c4a;">Pokročilé / ruční nastavení (jen pokud stroj ještě není online nebo pro pevnou DDS IP)</summary>
          <div class="grid" style="margin-top:0.65rem;">
            <label>SSH uživatel <input name="ssh_user" value="root"></label>
            <label>SSH port <input type="number" name="ssh_port" value="22" min="1" max="65535"></label>
            <label>DDS IP (jen pro fyzický DDS uzel) <input name="dds_ip" placeholder="192.168.20.51"></label>
            <label>Síťové rozhraní (prázdné = autodetekce) <input name="dds_iface" placeholder="auto (vmbr0 / eth0)"></label>
            <label>Typ uzlu (fallback při offline)
              <select name="target_type">
                <option value="">Automaticky detekovat přes SSH</option>
                <option value="proxmox_lxc_host">Proxmox LXC Host (dynamické pct)</option>
                <option value="bare_metal_sbc">Fyzický stroj / Raspberry Pi / Banana Pi</option>
                <option value="bare_metal_server">Fyzický server / Workstation</option>
                <option value="openwrt_router">OpenWrt router (Dropbear SSH)</option>
              </select>
            </label>
            <label>Architektura (fallback)
              <select name="arch">
                <option value="amd64">amd64</option>
                <option value="arm64">arm64 (RPi / Banana Pi)</option>
                <option value="armv7">armv7</option>
              </select>
            </label>
            <label>CPU jádra (fallback) <input type="number" name="cpu_cores" placeholder="auto" min="1"></label>
            <label>RAM celkem MB (fallback) <input type="number" name="ram_total_mb" placeholder="auto" min="64"></label>
            <label>Volný disk GB (fallback) <input type="number" step="0.1" name="disk_free_gb" placeholder="auto" min="0.1"></label>
          </div>
        </details>

        <p style="margin-top:0.8rem;"><small>Systém se rovnou připojí přes SSH (případně nahraje veřejný klíč pomocí zadaného hesla) a automaticky načte <b>hostname, typ uzlu (Proxmox / RPi / OpenWrt), OS, architekturu, CPU jádra, RAM, disk i výchozí síťové rozhraní</b>.</small></p>
        <p style="margin-top:0.5rem;"><button type="submit">➕ Přidat &amp; načíst HW přes SSH</button></p>
      </form>
    </div>
    <table>
      <thead><tr><th>ID cíle / OS</th><th>Prostředí</th><th>Typ</th><th>Mgmt IP / SSH stav</th><th>DDS IP / rozhraní</th><th>HW zdroje</th><th>Inicializace SSH &amp; HW</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
    """
    return render_shell("Registrované počítače & SSH", body, projects=projects, users=users, toast_message=message)


def _timing_summary(run: Dict[str, Any]) -> Dict[str, Any]:
    """Vypočítá čitelný začátek, plánovaný/skutečný konec, uplynulý a zbývající čas."""
    from datetime import datetime, timedelta, timezone

    def _fmt_dt(iso: str) -> str:
        if not iso:
            return "—"
        try:
            from zoneinfo import ZoneInfo

            dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
            return dt.astimezone(ZoneInfo("Europe/Prague")).strftime("%Y-%m-%d %H:%M:%S %Z")
        except Exception:
            return iso[:19].replace("T", " ")

    def _fmt_dur(sec: float) -> str:
        sec_i = max(0, int(sec))
        h, rem = divmod(sec_i, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    started_iso = run.get("started_at") or ""
    measuring_iso = run.get("measuring_started_at") or ""
    ended_iso = run.get("ended_at") or ""
    planned_s = int(run.get("duration_planned_s") or 0)
    active_states = {"QUEUED", "SCHEDULED", "PROVISIONING", "DEPLOYING", "ISOLATING", "RUNNING", "COLLECTING", "ARCHIVING", "ANALYZING", "CLEANING_UP"}
    is_active = run.get("state") in active_states
    is_running = run.get("state") == "RUNNING"

    elapsed_s = 0.0
    remaining_s = float(planned_s)
    eta_iso = ""
    pct = 0.0

    # Odpočet času běží AŽ od okamžiku vstupu do stavu RUNNING (režie předtím je mimo měřený čas)
    if measuring_iso:
        try:
            st = datetime.fromisoformat(measuring_iso.replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            if ended_iso and not is_active:
                en = datetime.fromisoformat(ended_iso.replace("Z", "+00:00"))
                elapsed_s = max(0.0, (en - st).total_seconds())
                remaining_s = 0.0
                pct = 100.0
            else:
                elapsed_s = max(0.0, (now - st).total_seconds())
                eta = st + timedelta(seconds=planned_s)
                eta_iso = eta.isoformat()
                remaining_s = max(0.0, (eta - now).total_seconds())
                pct = min(100.0, round((elapsed_s / planned_s) * 100.0, 1)) if planned_s > 0 else 0.0
        except Exception:
            pass
    elif ended_iso and not is_active:
        elapsed_s = float(run.get("duration_actual_s") or 0.0)
        remaining_s = 0.0
        pct = 100.0

    return {
        "started_display": _fmt_dt(measuring_iso or started_iso),
        "ended_display": _fmt_dt(ended_iso) if ended_iso else ("čeká na RUNNING" if not eta_iso else f"≈ {_fmt_dt(eta_iso)}"),
        "end_label": "Konec" if ended_iso else "Odhadovaný konec (ETA)",
        "elapsed_display": _fmt_dur(elapsed_s),
        "remaining_display": _fmt_dur(remaining_s),
        "remaining_s": int(remaining_s),
        "elapsed_s": int(elapsed_s),
        "pct": pct,
        "is_active": is_active,
        "is_running": is_running,
    }


def _grafana_url(run: Dict[str, Any]) -> str:
    from datetime import datetime, timezone

    rid = html.escape(str(run.get("run_id", "")))
    base = f"http://192.168.0.242:3000/d/sctest217_runs/sctest217-digital-shadow-runs?var-run_id={rid}"

    def _p(val: str) -> Any:
        if not val:
            return None
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    ms = _p(str(run.get("measuring_started_at") or run.get("started_at") or ""))
    me = _p(str(run.get("ended_at") or ""))
    if ms and me and run.get("state") in ("COMPLETED", "FAILED"):
        f_ms = int((ms.timestamp() - 30) * 1000)
        t_ms = int((me.timestamp() + 30) * 1000)
        return f"{base}&from={f_ms}&to={t_ms}"
    return f"{base}&from=now-5m&to=now&refresh=5s"


def render_run_log_page(
    run: Dict[str, Any],
    bundle_dir: Any = None,
) -> str:
    """Samostatná stránka pro prohlížení a porovnávání logů konkrétního běhu (/runs/<run_id>/log)."""
    from pathlib import Path

    rid = html.escape(run["run_id"])
    tm = _timing_summary(run)
    is_active = tm["is_active"]

    extra_sections = ""
    if bundle_dir:
        bpath = Path(bundle_dir)
        if bpath.exists():
            for fname in (
                "compliance_report.json",
                "isolation_audit.json",
                "run_vars.json",
                "ansible_provision.log",
                "ansible_deploy.log",
                "ansible_run_test.log",
                "ansible_collect.log",
                "ansible_teardown.log",
                "ansible_teardown_on_fail.log",
            ):
                fp = bpath / fname
                if fp.exists() and fp.is_file():
                    content = fp.read_text(encoding="utf-8", errors="replace")
                    if len(content) > 60000:
                        content = content[:60000] + "\n... [zkráceno] ..."
                    extra_sections += (
                        f"<h3><code>{html.escape(fname)}</code></h3>"
                        f"<pre style='background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;overflow-x:auto;font-size:0.8rem;white-space:pre-wrap;'>"
                        f"{html.escape(content)}</pre>"
                    )

    refresh_controls = (
        "<label style='flex-direction:row;align-items:center;gap:6px;font-weight:500;'>"
        "<input type='checkbox' id='autoRef' checked onchange='toggleRefresh()'> Auto-refresh (5 s)</label>"
        "<script>"
        "let _rt = null;"
        "function toggleRefresh(){if(document.getElementById('autoRef').checked){_rt=setTimeout(()=>location.reload(),5000);}else if(_rt){clearTimeout(_rt);_rt=null;}}"
        "toggleRefresh();"
        "</script>"
        if is_active
        else ""
    )

    body = f"""
    <h1>Log běhu: <code>{rid}</code></h1>
    <div class="nav">
      <a href="/runs">← Zpět na frontu</a>
      <a href="/projects/{html.escape(run['project_id'])}">📁 Projekt {html.escape(run['project_id'])}</a>
      <a href="/runs/{rid}/services" target="_blank" style="background:#0284c7;">🌐 Živé stránky</a>
      <a href="{_grafana_url(run)}" target="_blank" style="background:#059669;">📊 Otevřít v Grafaně</a>
      <a href="/runs?clone={rid}" style="background:#475569;">🔁 Zkopírovat / Opakovat</a>
      <a href="/api/v1/runs/{rid}" target="_blank">JSON API</a>
    </div>
    <div class="card">
      <p style="margin:0;">
        <b>Název:</b> {html.escape(run['title'])} |
        <b>Stav:</b> <span class='badge badge-{html.escape(run['state'])}'>{html.escape(run['state'])}</span> |
        <b>Compliance:</b> <span class='badge badge-{html.escape(run.get('compliance_verdict') or 'QUEUED')}'>{html.escape(run.get('compliance_verdict') or '—')}</span><br>
        <b>Projekt:</b> <code>{html.escape(run['project_id'])}</code> |
        <b>Operátor:</b> {html.escape(run['operator_username'])} |
        <b>Slot:</b> {run['slot_id']} (<code>{html.escape(run['bridge_name'])}</code>) |
        <b>Délka:</b> {run['duration_planned_s']} s<br>
        <b>Začátek:</b> <code>{html.escape(tm['started_display'])}</code> |
        <b>{html.escape(tm['end_label'])}:</b> <code>{html.escape(tm['ended_display'])}</code><br>
        <b>Uplynulo:</b> <code id='elapsedTxt'>{html.escape(tm['elapsed_display'])}</code> |
        <b>Zbývá:</b> <code id='remainTxt'>{html.escape(tm['remaining_display'])}</code> ({tm['pct']} %)<br>
        <b>Úklid:</b> <code>{html.escape(run.get('teardown_policy', 'destroy_nodes'))}</code> |
        <b>PCAP:</b> <code>{html.escape(run.get('pcap_mode', 'headers_only'))}</code> |
        <b>5G profil:</b> {html.escape(run.get('network_5g_profile', ''))}
      </p>
      <div style="background:#e2e8f0;border-radius:999px;height:10px;margin:0.65rem 0;overflow:hidden;">
        <div style="background:#2563eb;height:100%;width:{tm['pct']}%;"></div>
      </div>
      {'<script>(function(){let el=' + str(tm['elapsed_s']) + ',rm=' + str(tm['remaining_s']) + ';const f=s=>{s=Math.max(0,Math.floor(s));const h=String(Math.floor(s/3600)).padStart(2,"0"),m=String(Math.floor((s%3600)/60)).padStart(2,"0"),x=String(s%60).padStart(2,"0");return h+":"+m+":"+x;};setInterval(()=>{el++;if(rm>0)rm--;const e1=document.getElementById("elapsedTxt"),r1=document.getElementById("remainTxt");if(e1)e1.textContent=f(el);if(r1)r1.textContent=f(rm);},1000);})();</script>' if tm['is_running'] else ''}
      <div style="margin-top:0.6rem;display:flex;gap:14px;align-items:center;">
        <button type="button" class="small secondary" onclick="location.reload()">↻ Obnovit nyní</button>
        {refresh_controls}
      </div>
    </div>
    <h2>Orchestrátor log</h2>
    <pre style="background:#0f172a;color:#e2e8f0;padding:12px;border-radius:6px;overflow-x:auto;font-size:0.82rem;white-space:pre-wrap;">{html.escape(run.get('log_excerpt') or '—')}</pre>
    {extra_sections}
    """
    return render_shell(f"Log běhu {rid}", body)


def _build_run_rows_html(runs: List[Dict[str, Any]], active_states: set[str]) -> str:
    run_rows_list = []
    for r in runs:
        rid_esc = html.escape(r["run_id"])
        stop_btn = (
            f"<form id='stop-{rid_esc}' method='POST' action='/ui/runs/{rid_esc}/stop' style='margin-top:5px;'>"
            f"<button type='submit' class='small' style='background:#dc2626;'>⏹ Zastavit</button></form>"
            if r["state"] in active_states
            else ""
        )
        clone_btn = (
            f"<a href='/runs?clone={rid_esc}' style='display:inline-block;margin-top:5px;padding:3px 7px;"
            f"background:#475569;color:#fff;text-decoration:none;border-radius:4px;font-size:0.78rem;'>🔁 Zkopírovat / Opakovat</a>"
        )
        services_btn = (
            f"<a id='svcs-{rid_esc}' href='/runs/{rid_esc}/services' "
            f"target='_blank' style='display:inline-block;margin-top:5px;margin-right:4px;padding:3px 7px;"
            f"background:#0284c7;color:#fff;text-decoration:none;border-radius:4px;font-size:0.78rem;'>🌐 Živé stránky</a>"
        )
        grafana_btn = (
            f"<a id='gf-{rid_esc}' href='{_grafana_url(r)}' "
            f"target='_blank' style='display:inline-block;margin-top:5px;padding:3px 7px;"
            f"background:#059669;color:#fff;text-decoration:none;border-radius:4px;font-size:0.78rem;'>📊 Otevřít v Grafaně</a>"
        )
        log_page_link = (
            f"<a href='/runs/{rid_esc}/log' target='_blank' style='display:inline-block;margin-left:10px;font-size:0.8rem;color:#0284c7;text-decoration:none;'>↗ Otevřít log na nové stránce</a>"
        )
        log_html = (
            f"<div style='margin-top:4px;'>"
            f"<details data-run-id='{rid_esc}' {'open' if r['state'] in active_states else ''} ontoggle='saveDetailState(this)'>"
            f"<summary style='cursor:pointer;font-size:0.8rem;color:#2563eb;display:inline;'>Log běhu</summary>{log_page_link}"
            f"<pre id='log-{rid_esc}' style='background:#0f172a;color:#e2e8f0;padding:8px;border-radius:5px;font-size:0.76rem;max-width:460px;overflow-x:auto;white-space:pre-wrap;'>{html.escape(r.get('log_excerpt') or '—')}</pre>"
            f"</details></div>"
        )
        parent_info = f"<br><small>Kopie z: <code>{html.escape(r['parent_run_id'])}</code></small>" if r.get("parent_run_id") else ""
        desc_html = (
            f"<div style='font-size:0.77rem;color:#334155;margin:3px 0;max-width:460px;'>{html.escape(str(r['description']))}</div>"
            if r.get("description")
            else ""
        )
        q_exp = r.get("qos_expected") or {}
        qos_txt = f"{q_exp.get('reliability', 'RELIABLE')} / {q_exp.get('durability', 'TRANSIENT_LOCAL')}"
        tm = _timing_summary(r)
        run_rows_list.append(
            f"<tr data-row-run='{rid_esc}'>"
            f"<td><code>{rid_esc}</code>{parent_info}<br>{services_btn}{grafana_btn}<br>{clone_btn}{stop_btn}</td>"
            f"<td><b>{html.escape(r['title'])}</b><br><small>{html.escape(r['operator_username'])} | {html.escape(r['site_profile'])} | slot {r['slot_id']} ({html.escape(r['bridge_name'])}) | větev: <code>{html.escape(r.get('repo_ref') or 'default')}</code> | úklid: {html.escape(r.get('teardown_policy', 'destroy_nodes'))}</small>{desc_html}{log_html}</td>"
            f"<td>{html.escape(r['dds_vendor'])}<br><small>{html.escape(r['network_5g_profile'])}<br>QoS: <code>{html.escape(qos_txt)}</code><br>PCAP: {html.escape(r['pcap_mode'])}</small></td>"
            f"<td>{r['duration_planned_s']} s<br><small>start: {html.escape(tm['started_display'][:19])}<br>uplynulo: <span id='el-{rid_esc}'>{html.escape(tm['elapsed_display'])}</span><br>zbývá: <span id='rm-{rid_esc}'>{html.escape(tm['remaining_display'])}</span></small></td>"
            f"<td><span id='st-{rid_esc}' class='badge badge-{html.escape(r['state'])}'>{html.escape(r['state'])}</span></td>"
            f"<td><span id='cv-{rid_esc}' class='badge badge-{html.escape(r['compliance_verdict'] or 'QUEUED')}'>{html.escape(r['compliance_verdict'] or '—')}</span></td>"
            f"<td><code id='br-{rid_esc}'>{html.escape(r['kadi_bronze_id'] or '—')}</code><br><small>Silver: <code id='sv-{rid_esc}'>{html.escape(r['kadi_silver_id'] or '—')}</code></small></td>"
            f"</tr>"
        )
    return "\n".join(run_rows_list) or "<tr><td colspan='7'>Zatím nebyly spuštěny žádné compliance testy.</td></tr>"


def render_runs_history_page(runs: List[Dict[str, Any]]) -> str:
    """Samostatná stránka s kompletní historií všech testovacích běhů (/runs/history)."""
    active_states = {"QUEUED", "SCHEDULED", "PROVISIONING", "DEPLOYING", "ISOLATING", "RUNNING", "COLLECTING", "ARCHIVING", "ANALYZING", "CLEANING_UP"}
    rows = _build_run_rows_html(runs, active_states)
    body = f"""
    <h1>📜 Kompletní historie testovacích běhů ({len(runs)})</h1>
    <table>
      <thead><tr><th>RUN ID / Akce</th><th>Test / Operátor / Slot</th><th>DDS &amp; 5G / PCAP</th><th>Délka</th><th>Stav</th><th>Compliance</th><th>Kadi4Mat (01-bronze)</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
    <script>
    function saveDetailState(el) {{
      try {{
        const key = 'sctest_open_logs';
        const map = JSON.parse(localStorage.getItem(key) || '{{}}');
        map[el.dataset.runId] = el.open;
        localStorage.setItem(key, JSON.stringify(map));
      }} catch (e) {{}}
    }}
    </script>
    """
    return render_shell("Historie všech běhů", body)


def _collect_repo_branches(projects: List[Dict[str, Any]], override_url: str = "") -> List[str]:
    from sctest217.orchestrator.project_contract import list_repo_branches

    urls: List[str] = []
    if override_url:
        urls.append(override_url)
    for p in projects:
        u = str(p.get("repo_url") or "").strip()
        if u and u not in urls:
            urls.append(u)
    seen: set[str] = set()
    out: List[str] = []
    for u in urls:
        for b in list_repo_branches(u):
            if b not in seen:
                seen.add(b)
                out.append(b)
    return out or ["master", "main"]


def render_runs_page(
    runs: List[Dict[str, Any]],
    targets: List[Dict[str, Any]],
    projects: List[Dict[str, Any]],
    users: List[Dict[str, Any]],
    environments: List[Dict[str, Any]] | None = None,
    clone_run: Dict[str, Any] | None = None,
    message: str = "",
) -> str:
    cl = clone_run or {}
    cl_roles = {n["role"]: n["target_id"] for n in (cl.get("topology") or [])}
    cl_qos = cl.get("qos_expected") or {}

    def _target_opts(selected_tid: str = "") -> str:
        if not targets:
            return '<option value="">-- Nejprve zaregistruj počítač v /targets --</option>'
        return "\n".join(
            f'<option value="{html.escape(t["target_id"])}"{" selected" if t["target_id"] == selected_tid else ""}>'
            f'{html.escape(t["target_id"])} [{html.escape(t["site_profile"])} | {html.escape(t["target_type"])} | {t["ram_total_mb"]} MB RAM]</option>'
            for t in targets
        )

    testbed_projects = [
        p for p in projects
        if str(p.get("profile") or "external_rdm").strip().lower() == "ansible_testbed"
    ]
    proj_opts = "\n".join(
        f'<option value="{html.escape(p["project_id"])}"{" selected" if p["project_id"] == cl.get("project_id") else ""}>'
        f'{html.escape(p["project_id"])} – {html.escape(p["title"])}</option>'
        for p in testbed_projects
    ) or '<option value="">(nejdříve zaregistrujte testbed projekt v Projekty → Nový)</option>'

    user_opts = "\n".join(
        f'<option value="{html.escape(u["username"])}"{" selected" if u["username"] == cl.get("operator_username") else ""}>'
        f'{html.escape(u["username"])} ({html.escape(u["displayname"])})</option>'
        for u in users
    ) or '<option value="mrichter">mrichter</option>'

    def _sel_opts(items: List[tuple[str, str]], selected: str) -> str:
        return "\n".join(
            f'<option value="{html.escape(k)}"{" selected" if k == selected else ""}>{html.escape(lbl)}</option>'
            for k, lbl in items
        )

    active_states = {"QUEUED", "SCHEDULED", "PROVISIONING", "DEPLOYING", "ISOLATING", "RUNNING", "COLLECTING", "ARCHIVING", "ANALYZING", "CLEANING_UP"}
    has_active = any(r["state"] in active_states for r in runs)

    # Na /runs zobrazujeme pouze aktivní běhy a FIFO frontu; kompletní historie je na /projects/<id> a /runs/history
    active_runs = [r for r in runs if r["state"] in active_states]
    run_rows = _build_run_rows_html(active_runs, active_states) if active_runs else "<tr><td colspan='7'>Žádné aktivní ani naplánované běhy. Kompletní výsledky najdeš v <a href='/projects/5gtestbed'>📁 detailu projektu</a> nebo v <a href='/runs/history'>📜 historii</a>.</td></tr>"

    default_dur = int(cl.get("duration_planned_s", 60))
    dur_d, dur_rem = divmod(default_dur, 86400)
    dur_h, dur_rem = divmod(dur_rem, 3600)
    dur_m, dur_s = divmod(dur_rem, 60)
    default_title = f"{cl['title']} (opakování)" if cl.get("title") else ""
    form_heading = (
        f"🔁 Opakování běhu '{cl['run_id']}' – zadej nový název (konfigurace zkopírována)"
        if cl.get("run_id")
        else "Spuštění nového testu (3 logické kroky)"
    )
    lw_checked = " checked" if (cl.get("preflight") or {}).get("lightweight_ram") else ""
    proj_shortcuts = " · ".join(
        f'<a href="/projects/{html.escape(p["project_id"])}">🚀 {html.escape(p["project_id"])}</a>'
        for p in testbed_projects
    ) or '<a href="/projects/new">➕ Registrovat testbed projekt</a>'

    body = f"""
    <h1>🚀 Spustit test &amp; Aktivní fronta</h1>
    <div class="card">
      <h3>{html.escape(form_heading)}</h3>
      <form id="runForm" method="POST" action="/ui/runs">
        <input type="hidden" name="parent_run_id" value="{html.escape(cl.get('run_id', ''))}">

        <fieldset>
          <legend><span class="step-num">1</span>Kontext &amp; Zdrojový kód</legend>
          <div class="grid">
            <label>Operátor (KDO) <select name="operator_username" data-sync-operator="1">{user_opts}</select></label>
            <label>Projekt Kadi4Mat <select name="project_id">{proj_opts}</select></label>
            <label>Prostředí / HW sestava
              <select name="site_profile">
                {_env_options_html(environments or [], selected=cl.get('site_profile', ''))}
              </select>
            </label>
            <label>Git repozitář projektu (volitelné, přepíše výchozí) <input id="repo_url_input" name="repo_url" value="{html.escape(cl.get('repo_url', ''))}" placeholder="http://192.168.0.243:3000/mrichter/5gtestbed.git" onchange="refreshRepoBranches()" onblur="refreshRepoBranches()"></label>
            <label>Git větev / tag / SHA
              <input name="repo_ref" list="repo_ref_list" value="{html.escape(cl.get('repo_ref', ''))}" placeholder="master / decosis-full / tag / SHA" autocomplete="off">
              <datalist id="repo_ref_list">{''.join(f'<option value="{html.escape(b)}">' for b in _collect_repo_branches(projects, cl.get('repo_url', '')))}</datalist>
            </label>
          </div>
        </fieldset>

        <fieldset>
          <legend><span class="step-num">2</span>Výpočetní sestava &amp; Identifikace běhu</legend>
          <div class="grid">
            <label style="grid-column:1 / -1;">Název testu <input name="title" value="{html.escape(default_title)}" placeholder="např. ICMT Campaign – 5QI 82 URLLC compliance" required></label>
            <label>dds-node <select name="target_dds_nodes">{_target_opts(cl_roles.get('dds_nodes', ''))}</select></label>
            <label>ros2-node <select name="target_ros2_nodes">{_target_opts(cl_roles.get('ros2_nodes', ''))}</select></label>
            <label>gateway-node <select name="target_gateway_nodes">{_target_opts(cl_roles.get('gateway_nodes', ''))}</select></label>
            <label>monitor-node <select name="target_monitoring_nodes">{_target_opts(cl_roles.get('monitoring_nodes', ''))}</select></label>
            <label>Chování po skončení testu
              <select name="teardown_policy">{_sel_opts(list(TEARDOWN_LABELS.items()), cl.get('teardown_policy', 'destroy_nodes'))}</select>
            </label>
          </div>
          <div style="margin-top:0.75rem;display:flex;gap:18px;flex-wrap:wrap;align-items:center;">
            <label style="flex-direction:row;align-items:center;"><input type="checkbox" name="lightweight_ram" value="1"{lw_checked}> Odlehčený RAM profil (pro 8 GB stroje)</label>
            <label style="flex-direction:row;align-items:center;" title="Ve výchozím stavu se další test na stejném stroji zařadí do fronty FIFO. Zaškrtni jen na silném serveru (např. Dell R430 64 GB RAM)."><input type="checkbox" name="allow_parallel" value="1"> Povolit paralelní slot na stejném serveru (jinak čeká ve frontě FIFO)</label>
          </div>
        </fieldset>

        <fieldset>
          <legend><span class="step-num">3</span>Parametry experimentu, Časování &amp; Spuštění</legend>
          <div class="grid">
            <label style="grid-column:1 / -1;">Popis záměru / hypotéza (uloží se do hlavičky Kadi4Mat a RO-Crate)
              <input name="description" value="{html.escape(str(cl.get('description', '')))}" placeholder="např. Očekávaný vliv změny 5QI 82 -> 5QI 9 při RELIABLE DDS na P99 latenci a ztrátovost">
            </label>
            <label>Délka testu (d / h / m / s)
              <input type="hidden" id="duration_planned_s" name="duration_planned_s" value="{default_dur}">
              <span style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;font-weight:400;">
                <input type="number" id="dur_d" min="0" max="30" value="{dur_d}" oninput="syncDuration()" style="width:52px;padding:5px;">d
                <input type="number" id="dur_h" min="0" max="23" value="{dur_h}" oninput="syncDuration()" style="width:52px;padding:5px;">h
                <input type="number" id="dur_m" min="0" max="59" value="{dur_m}" oninput="syncDuration()" style="width:52px;padding:5px;">m
                <input type="number" id="dur_s" min="0" max="59" value="{dur_s}" oninput="syncDuration()" style="width:52px;padding:5px;">s
              </span>
              <span style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;margin-top:2px;font-weight:400;font-size:0.76rem;">
                <button type="button" class="small secondary" onclick="setDurationPreset(60)">1m</button>
                <button type="button" class="small secondary" onclick="setDurationPreset(600)">10m</button>
                <button type="button" class="small secondary" onclick="setDurationPreset(3600)">1h</button>
                <button type="button" class="small secondary" onclick="setDurationPreset(10800)">3h</button>
                <button type="button" class="small secondary" onclick="setDurationPreset(86400)">24h</button>
                <code id="dur_total_txt">celkem: {default_dur} s</code>
              </span>
            </label>
            <label>Opakovat test (×)
              <input type="number" name="repeat_count" value="1" min="1" max="100" title="Při >1 se k názvu přidá #1/N, #2/N ... a testy poběží sekvenčně.">
              <small style="font-weight:400;color:#64748b;">Přidá #1/N, #2/N… k názvu</small>
            </label>
            <label>Plánovaný start (volitelné)
              <input type="datetime-local" name="scheduled_at" title="Prázdné = spustit ihned">
              <small style="font-weight:400;color:#64748b;">Prázdné = ihned (fronta FIFO)</small>
            </label>
            <label>DDS Vendor
              <select name="dds_vendor">{_sel_opts([('CycloneDDS','CycloneDDS'),('FastDDS','FastDDS'),('ConnextDDS','RTI Connext DDS'),('CoreDX','CoreDX')], cl.get('dds_vendor', 'CycloneDDS'))}</select>
            </label>
            <label>5G QoS profil
              <select name="network_5g_profile">{_sel_opts([('5QI 82 URLLC','5QI 82 URLLC'),('5QI 9 Best Effort','5QI 9 Best Effort')], cl.get('network_5g_profile', '5QI 82 URLLC'))}</select>
            </label>
            <label>Režim záznamu PCAP
              <select name="pcap_mode">{_sel_opts([('headers_only','Pouze hlavičky RTPS (výchozí)'),('full_with_video','Plný záznam včetně videa')], cl.get('pcap_mode', 'headers_only'))}</select>
            </label>
            <label>Očekávaná DDS Reliability
              <select name="qos_reliability">{_sel_opts([('RELIABLE','RELIABLE'),('BEST_EFFORT','BEST_EFFORT')], cl_qos.get('reliability', 'RELIABLE'))}</select>
            </label>
            <label>Očekávaná DDS Durability
              <select name="qos_durability">{_sel_opts([('TRANSIENT_LOCAL','TRANSIENT_LOCAL'),('VOLATILE','VOLATILE')], cl_qos.get('durability', 'TRANSIENT_LOCAL'))}</select>
            </label>
          </div>
          <p style="margin:1rem 0 0;display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
            <button type="button" class="secondary" onclick="checkPreflight()">🔍 Ověřit kapacitu (Preflight)</button>
            <button type="submit">▶ Zařadit / Spustit test</button>
            {'<a href="/runs" style="margin-left:6px;">Zrušit kopii</a>' if cl.get('run_id') else ''}
          </p>
          <pre id="preflightOut" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;display:none;"></pre>
        </fieldset>
      </form>
    </div>

    <h2>Aktivní běhy &amp; FIFO fronta ({len(active_runs)}) <small style="font-weight:400;font-size:0.86rem;margin-left:10px;">Dokončené testy: {proj_shortcuts} · <a href="/runs/history">📜 Globální historie ({len(runs)})</a></small></h2>
    <table>
      <thead><tr><th>RUN ID / Akce</th><th>Test / Operátor / Slot</th><th>DDS &amp; 5G / PCAP</th><th>Délka</th><th>Stav</th><th>Compliance</th><th>Kadi4Mat (01-bronze)</th></tr></thead>
      <tbody>{run_rows}</tbody>
    </table>

    <script>
    function syncDuration() {{
      const d = Math.max(0, Number(document.getElementById('dur_d').value || 0));
      const h = Math.max(0, Number(document.getElementById('dur_h').value || 0));
      const m = Math.max(0, Number(document.getElementById('dur_m').value || 0));
      const s = Math.max(0, Number(document.getElementById('dur_s').value || 0));
      const total = d * 86400 + h * 3600 + m * 60 + s;
      document.getElementById('duration_planned_s').value = total;
      document.getElementById('dur_total_txt').textContent = 'celkem: ' + total.toLocaleString('cs-CZ') + ' s';
    }}
    function setDurationPreset(total) {{
      const d = Math.floor(total / 86400);
      const h = Math.floor((total % 86400) / 3600);
      const m = Math.floor((total % 3600) / 60);
      const s = total % 60;
      document.getElementById('dur_d').value = d;
      document.getElementById('dur_h').value = h;
      document.getElementById('dur_m').value = m;
      document.getElementById('dur_s').value = s;
      syncDuration();
    }}
    function saveDetailState(el) {{
      try {{
        const key = 'sctest_open_logs';
        const map = JSON.parse(localStorage.getItem(key) || '{{}}');
        map[el.dataset.runId] = el.open;
        localStorage.setItem(key, JSON.stringify(map));
      }} catch (e) {{}}
    }}
    (function restoreLogs() {{
      try {{
        const map = JSON.parse(localStorage.getItem('sctest_open_logs') || '{{}}');
        document.querySelectorAll('details[data-run-id]').forEach(el => {{
          if (Object.prototype.hasOwnProperty.call(map, el.dataset.runId)) {{
            el.open = Boolean(map[el.dataset.runId]);
          }}
        }});
      }} catch (e) {{}}
    }})();
    function fmtDur(sec) {{
      const s = Math.max(0, Math.floor(sec));
      return String(Math.floor(s / 3600)).padStart(2, '0') + ':' + String(Math.floor((s % 3600) / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
    }}
    async function refreshActiveRunsOnly() {{
      try {{
        const resp = await fetch('/api/v1/runs');
        if (!resp.ok) return;
        const list = await resp.json();
        const nowMs = Date.now();
        list.forEach(r => {{
          const stEl = document.getElementById('st-' + r.run_id);
          if (stEl) {{
            stEl.textContent = r.state;
            stEl.className = 'badge badge-' + r.state;
          }}
          const cvEl = document.getElementById('cv-' + r.run_id);
          if (cvEl && r.compliance_verdict) {{
            cvEl.textContent = r.compliance_verdict;
            cvEl.className = 'badge badge-' + r.compliance_verdict;
          }}
          const brEl = document.getElementById('br-' + r.run_id);
          if (brEl && r.kadi_bronze_id) brEl.textContent = r.kadi_bronze_id;
          const svEl = document.getElementById('sv-' + r.run_id);
          if (svEl && r.kadi_silver_id) svEl.textContent = r.kadi_silver_id;
          if (r.state === 'COMPLETED' || r.state === 'FAILED') {{
            const stopEl = document.getElementById('stop-' + r.run_id);
            if (stopEl) stopEl.style.display = 'none';
            const gfEl = document.getElementById('gf-' + r.run_id);
            const sIso = r.measuring_started_at || r.started_at;
            if (gfEl && sIso && r.ended_at) {{
              const fMs = Date.parse(sIso) - 30000;
              const tMs = Date.parse(r.ended_at) + 30000;
              if (!Number.isNaN(fMs) && !Number.isNaN(tMs)) {{
                gfEl.href = 'http://192.168.0.242:3000/d/sctest217_runs/sctest217-digital-shadow-runs?var-run_id=' + encodeURIComponent(r.run_id) + '&from=' + Math.floor(fMs) + '&to=' + Math.floor(tMs);
              }}
            }}
          }}
          const logEl = document.getElementById('log-' + r.run_id);
          if (logEl && r.log_excerpt) {{
            logEl.textContent = r.log_excerpt;
          }}
          if (r.measuring_started_at) {{
            const startMs = Date.parse(r.measuring_started_at);
            if (!Number.isNaN(startMs)) {{
              const endMs = (r.ended_at && r.state !== 'RUNNING') ? Date.parse(r.ended_at) : nowMs;
              const elS = Math.max(0, (endMs - startMs) / 1000);
              const rmS = Math.max(0, Number(r.duration_planned_s || 0) - elS);
              const elNode = document.getElementById('el-' + r.run_id);
              const rmNode = document.getElementById('rm-' + r.run_id);
              if (elNode) elNode.textContent = fmtDur(elS);
              if (rmNode) rmNode.textContent = fmtDur(rmS);
            }}
          }} else {{
            const elNode = document.getElementById('el-' + r.run_id);
            const rmNode = document.getElementById('rm-' + r.run_id);
            if (elNode) elNode.textContent = '00:00:00';
            if (rmNode) rmNode.textContent = fmtDur(Number(r.duration_planned_s || 0));
          }}
        }});
      }} catch (e) {{}}
    }}
    {'setInterval(refreshActiveRunsOnly, 5000);' if has_active else ''}
    async function refreshRepoBranches() {{
      const inp = document.getElementById('repo_url_input');
      const dl = document.getElementById('repo_ref_list');
      if (!inp || !dl) return;
      const url = (inp.value || '').trim();
      try {{
        const resp = await fetch('/api/v1/repo/branches?url=' + encodeURIComponent(url));
        if (!resp.ok) return;
        const data = await resp.json();
        dl.innerHTML = '';
        (data.branches || []).forEach(b => {{
          const opt = document.createElement('option');
          opt.value = b;
          dl.appendChild(opt);
        }});
      }} catch (e) {{}}
    }}
    async function checkPreflight() {{
      const f = new FormData(document.getElementById('runForm'));
      const payload = {{
        duration_planned_s: Number(f.get('duration_planned_s') || 60),
        pcap_mode: f.get('pcap_mode') || 'headers_only',
        lightweight_ram: Boolean(f.get('lightweight_ram')),
        role_assignments: [
          {{role: 'dds_nodes', target_id: f.get('target_dds_nodes')}},
          {{role: 'ros2_nodes', target_id: f.get('target_ros2_nodes')}},
          {{role: 'gateway_nodes', target_id: f.get('target_gateway_nodes')}},
          {{role: 'monitoring_nodes', target_id: f.get('target_monitoring_nodes')}},
        ].filter(x => x.target_id)
      }};
      const r = await fetch('/api/v1/preflight', {{
        method: 'POST', headers: {{'Content-Type': 'application/json'}}, body: JSON.stringify(payload)
      }});
      const d = await r.json();
      const box = document.getElementById('preflightOut');
      box.style.display = 'block';
      box.textContent = JSON.stringify(d, null, 2);
    }}
    </script>
    """
    return render_shell("Spustit test & Aktivní fronta", body, projects=projects, users=users, toast_message=message)
