"""Nové a přepracované HTML stránky SCTEST217:
  - /               (Provozní dashboard bez správy uživatelů)
  - /users          (Správa operátorů & Kadi4Mat PAT tokenů)
  - /projects/<id>  (Kompletní přehled a statistiky testů pro jedno repo/projekt + CSV/MD export)
  - /compare        (Porovnání 2–4 vybraných běhů vedle sebe)
"""

from __future__ import annotations

import csv
import html
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from sctest217.core_server.ui_layout import render_shell


def _load_bundle_metrics(run: Dict[str, Any], runs_root: Optional[Path]) -> Dict[str, Any]:
    """Načte detailní metriky z compliance_report.json a run_manifest.json (pokud existují)."""
    out: Dict[str, Any] = {
        "telemetry_samples": None,
        "loss_pct": None,
        "avg_latency_ms": None,
        "p99_latency_ms": None,
        "qos_events_total": None,
        "external_rtps_leaks": None,
        "time_sync_offset_ms": None,
        "pcap_mb": None,
        "checks": [],
    }
    if not runs_root:
        return out
    bdir = runs_root / str(run.get("run_id", "")) / "bundle"
    if not bdir.exists():
        return out
    cr = bdir / "compliance_report.json"
    if cr.exists():
        try:
            d = json.loads(cr.read_text(encoding="utf-8"))
            m = d.get("metrics") or {}
            out.update({
                "telemetry_samples": m.get("telemetry_samples"),
                "loss_pct": m.get("loss_pct"),
                "avg_latency_ms": m.get("avg_latency_ms"),
                "p99_latency_ms": m.get("p99_latency_ms"),
                "qos_events_total": m.get("qos_events_total"),
                "external_rtps_leaks": m.get("external_rtps_leaks"),
                "checks": d.get("checks") or [],
            })
        except Exception:
            pass
    mf = bdir / "run_manifest.json"
    if mf.exists():
        try:
            md = json.loads(mf.read_text(encoding="utf-8"))
            out["time_sync_offset_ms"] = (md.get("data_quality") or {}).get("time_sync_offset_ms")
        except Exception:
            pass
    pcap = bdir / "traffic.pcap"
    if pcap.exists():
        try:
            out["pcap_mb"] = round(pcap.stat().st_size / (1024 * 1024), 2)
        except Exception:
            pass
    return out


def _fmt_local_dt(iso: str) -> str:
    if not iso:
        return "—"
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.astimezone(ZoneInfo("Europe/Prague")).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return iso[:16].replace("T", " ")


def render_dashboard_page(
    projects: List[Dict[str, Any]],
    runs: List[Dict[str, Any]],
    pubs: List[Dict[str, Any]],
    users: List[Dict[str, Any]],
    kadi_host: str,
    zenodo_url: str,
    toast_message: str = "",
) -> str:
    """Čistý úvodní dashboard / (bez zakládání uživatelů)."""
    active_states = {
        "QUEUED", "PROVISIONING", "DEPLOYING", "ISOLATING", "RUNNING",
        "COLLECTING", "ARCHIVING", "ANALYZING", "CLEANING_UP",
    }
    active = [r for r in runs if r.get("state") in active_states]
    scheduled = [r for r in runs if r.get("state") == "SCHEDULED"]
    passed = sum(1 for r in runs if r.get("compliance_verdict") == "PASS")
    failed = sum(1 for r in runs if r.get("compliance_verdict") == "FAIL")

    active_banner = ""
    if active:
        cur = active[0]
        rid = html.escape(cur["run_id"])
        active_banner = (
            f'<div class="card" style="border-left:4px solid #2563eb;">'
            f'<b>Právě běží:</b> <code>{rid}</code> – {html.escape(cur.get("title", ""))} '
            f'<span class="badge badge-{html.escape(cur["state"])}">{html.escape(cur["state"])}</span> '
            f'| Čeká ve frontě FIFO: <b>{len(scheduled)}</b> '
            f'<a class="btn small" style="margin-left:10px;" href="/runs">Otevřít frontu →</a> '
            f'<a class="btn small" style="background:#0284c7;" href="/runs/{rid}/services" target="_blank">🌐 Živé stránky</a> '
            f'<a class="btn small secondary" href="/runs/{rid}/log" target="_blank">Log</a>'
            f'</div>'
        )

    proj_cards = []
    for p in projects:
        pid = str(p["project_id"])
        p_runs = [r for r in runs if r.get("project_id") == pid]
        p_pass = sum(1 for r in p_runs if r.get("compliance_verdict") == "PASS")
        p_fail = sum(1 for r in p_runs if r.get("compliance_verdict") == "FAIL")
        p_hrs = round(sum(int(r.get("duration_planned_s") or 0) for r in p_runs if r.get("state") == "COMPLETED") / 3600.0, 1)
        j_btn = (
            f'<a class="btn small secondary" href="{html.escape(p["jupyter_url"])}" target="_blank">JupyterLab</a>'
            if p.get("jupyter_url") else ""
        )
        run_btn = (
            f'<a class="btn small grafana" href="/runs?project={html.escape(pid)}">🚀 Spustit test</a>'
            if str(p.get("profile") or "") == "ansible_testbed" else ""
        )
        proj_cards.append(
            f'<div class="card" style="margin:0;">'
            f'<h3 style="margin-bottom:4px;">📁 {html.escape(pid)}</h3>'
            f'<div style="color:#475569;font-size:0.86rem;margin-bottom:8px;">{html.escape(p.get("title", ""))}</div>'
            f'<div style="font-size:0.82rem;color:#334155;margin-bottom:10px;">'
            f'Repo: <code>{html.escape(p.get("repo_url") or "—")}</code><br>'
            f'Kolekce: <code>{html.escape(p.get("root_collection") or "—")}</code><br>'
            f'Běhů: <b>{len(p_runs)}</b> (<span style="color:#166534;">{p_pass} PASS</span> / <span style="color:#991b1b;">{p_fail} FAIL</span>) · Měření: <b>{p_hrs} h</b>'
            f'</div>'
            f'<div style="display:flex;gap:8px;flex-wrap:wrap;">'
            f'<a class="btn small" href="/projects/{html.escape(pid)}">📊 Detail projektu</a>'
            f'<a class="btn small" style="background:#4f46e5;" href="/publish?project={html.escape(pid)}">🔖 Publikovat (Lokální Zenodo)</a>'
            f'{run_btn}'
            f'{j_btn}'
            f'</div></div>'
        )
    proj_grid = (
        '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(320px,1fr));">'
        + "\n".join(proj_cards) + "</div>"
        if proj_cards else '<div class="card">Zatím nejsou registrovány žádné projekty.</div>'
    )

    pub_rows = "\n".join(
        f"<tr><td><b>{html.escape(pub['project_id'])}</b></td>"
        f"<td>{html.escape(pub['title'])}</td>"
        f"<td><code>{html.escape(pub['doi'])}</code></td>"
        f"<td>{html.escape(pub['layer'])}</td>"
        f"<td>{html.escape(_fmt_local_dt(pub.get('published_at', '')))}</td>"
        f"<td><a class='btn small secondary' href='/publish?project={html.escape(pub['project_id'])}&amp;pub_id={int(pub['id'])}'>📋 BibTeX / ZIP</a></td></tr>"
        for pub in pubs[:10]
    ) or "<tr><td colspan='6'>Zatím žádné testovací DOI publikace.</td></tr>"

    body = f"""
    <h1>Přehled testbedu SCTEST217</h1>
    <div class="kpi-grid">
      <div class="kpi"><div class="kpi-label">Aktivní / Fronta</div><div class="kpi-val">{len(active)} / {len(scheduled)}</div><div class="kpi-sub">běžící · čeká FIFO</div></div>
      <div class="kpi"><div class="kpi-label">Dokončené běhy</div><div class="kpi-val">{len(runs)}</div><div class="kpi-sub">{passed} PASS · {failed} FAIL</div></div>
      <div class="kpi"><div class="kpi-label">Registrované projekty</div><div class="kpi-val">{len(projects)}</div><div class="kpi-sub">v Kadi4Mat</div></div>
      <div class="kpi"><div class="kpi-label">Operátoři</div><div class="kpi-val">{len(users)}</div><div class="kpi-sub"><a href="/users">spravovat účty →</a></div></div>
    </div>

    {active_banner}

    <h2>Sdílené jádro SCTEST217</h2>
    <div class="grid" style="margin-bottom:1rem;">
      <div class="card" style="margin:0;"><b>CT 311 · Kadi4Mat &amp; Lokální Zenodo</b><br><small><code>192.168.0.240</code></small><br><a class="btn small secondary" style="margin-top:8px;" href="{html.escape(kadi_host)}" target="_blank">Kadi4Mat (:80)</a> <a class="btn small secondary" style="margin-top:8px;" href="{html.escape(zenodo_url)}" target="_blank">Lokální Zenodo (:8095)</a></div>
      <div class="card" style="margin:0;"><b>CT 312 · Core &amp; Orchestrátor</b><br><small><code>192.168.0.241:8501</code></small><br><a class="btn small" style="margin-top:8px;" href="/runs">🚀 Spustit test</a> <a class="btn small secondary" style="margin-top:8px;" href="/compare">⚖️ Porovnat</a></div>
      <div class="card" style="margin:0;"><b>CT 313 · Prometheus &amp; Grafana</b><br><small><code>192.168.0.242</code></small><br><a class="btn small grafana" style="margin-top:8px;" href="http://192.168.0.242:3000/d/sctest217_runs/sctest217-digital-shadow-runs" target="_blank">Grafana (:3000)</a> <a class="btn small secondary" style="margin-top:8px;" href="http://192.168.0.242:9090" target="_blank">Prometheus</a></div>
      <div class="card" style="margin:0;"><b>CT 314 · Forgejo Git</b><br><small><code>192.168.0.243:3000</code></small><br><a class="btn small secondary" style="margin-top:8px;" href="http://192.168.0.243:3000" target="_blank">Otevřít Forgejo</a></div>
    </div>

    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin:1.1rem 0 0.6rem;">
      <h2 style="margin:0;">Projekty &amp; Repozitáře</h2>
      <a class="btn small" href="/projects/new">➕ Nový projekt (Externí RDM / Testbed)</a>
    </div>
    {proj_grid}

    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin:1.1rem 0 0.6rem;">
      <h2 style="margin:0;">Poslední testovací publikace (Lokální Zenodo Sandbox DOI)</h2>
      <a class="btn small" href="/publish">🔖 Publikovat do lokálního Zenodo / Export →</a>
    </div>
    <table>
      <thead><tr><th>Projekt</th><th>Název</th><th>DOI</th><th>Vrstva</th><th>Datum</th><th>Citace</th></tr></thead>
      <tbody>{pub_rows}</tbody>
    </table>
    """
    return render_shell("Přehled", body, projects=projects, users=users, toast_message=toast_message)


def render_users_page(
    users: List[Dict[str, Any]],
    projects: List[Dict[str, Any]],
    toast_message: str = "",
) -> str:
    """Vyčleněná správa operátorů a Kadi4Mat PAT tokenů (/users)."""
    u_rows = "\n".join(
        f"<tr><td><b>{html.escape(u['username'])}</b></td>"
        f"<td>{html.escape(u['displayname'])}</td>"
        f"<td>{html.escape(u['email'])}</td>"
        f"<td>{u['kadi_user_id'] or '—'}</td>"
        f"<td>{'Ano' if u['is_sysadmin'] else 'Ne'}</td>"
        f"<td><code>{html.escape((u['kadi_pat'][:12] + '…') if u.get('kadi_pat') else '—')}</code></td></tr>"
        for u in users
    ) or "<tr><td colspan='6'>Zatím nejsou založeni žádní uživatelé.</td></tr>"

    body = f"""
    <h1>Operátoři &amp; propojení s Kadi4Mat</h1>
    <div class="card">
      <h2>Založit / Synchronizovat uživatele + PAT token</h2>
      <form method="POST" action="/ui/users">
        <div class="grid">
          <label>Username <input type="text" name="username" placeholder="např. mrichter" required></label>
          <label>Celé jméno <input type="text" name="displayname" placeholder="Martin Richter" required></label>
          <label>E-mail <input type="email" name="email" placeholder="martin.richter2@unob.cz" required></label>
          <label>Heslo do Kadi4Mat (min. 8 znaků) <input type="password" name="password" minlength="8" required></label>
        </div>
        <div style="margin-top:0.8rem;display:flex;gap:14px;align-items:center;">
          <label style="flex-direction:row;align-items:center;"><input type="checkbox" name="is_sysadmin" value="1"> Sysadmin</label>
          <button type="submit">Založit / Synchronizovat uživatele + PAT v Kadi4Mat</button>
        </div>
        <p style="font-size:0.82rem;color:#64748b;margin:0.6rem 0 0;">
          Vytvoří uživatele v Kadi4Mat (pokud ještě neexistuje), vygeneruje API PAT token a uloží jej do lokální databáze orchestrátoru (nikdy do Gitu).
        </p>
      </form>
    </div>

    <h2>Registrovaní operátoři</h2>
    <table>
      <thead><tr><th>Username</th><th>Jméno</th><th>E-mail</th><th>Kadi ID</th><th>Sysadmin</th><th>PAT</th></tr></thead>
      <tbody>{u_rows}</tbody>
    </table>
    """
    return render_shell("Operátoři", body, projects=projects, users=users, toast_message=toast_message)


def render_project_detail_page(
    project: Dict[str, Any],
    runs: List[Dict[str, Any]],
    projects: List[Dict[str, Any]],
    users: List[Dict[str, Any]],
    runs_root: Optional[Path] = None,
    filters: Optional[Dict[str, str]] = None,
    toast_message: str = "",
    jupyter_panel_html: str = "",
) -> str:
    """Kompletní přehled, filtry, KPI statistiky a export pro jeden projekt/repo (/projects/<id>)."""
    from sctest217.core_server.orchestrator_ui import _grafana_url
    from sctest217.core_server.publish_pages import render_project_header_card

    pid = str(project["project_id"])
    f = filters or {}
    f_ref = f.get("repo_ref", "").strip()
    f_5g = f.get("profile", "").strip()
    f_verdict = f.get("verdict", "").strip()

    proj_runs = [r for r in runs if r.get("project_id") == pid]
    branches = sorted({str(r.get("repo_ref") or "") for r in proj_runs if r.get("repo_ref")})
    profiles = sorted({str(r.get("network_5g_profile") or "") for r in proj_runs if r.get("network_5g_profile")})

    filtered = []
    for r in proj_runs:
        if f_ref and str(r.get("repo_ref") or "") != f_ref:
            continue
        if f_5g and str(r.get("network_5g_profile") or "") != f_5g:
            continue
        rv = str(r.get("compliance_verdict") or "")
        if f_verdict == "__NONE__":
            if rv:
                continue
        elif f_verdict and rv != f_verdict:
            continue
        filtered.append(r)

    enriched = [(r, _load_bundle_metrics(r, runs_root)) for r in filtered]
    pass_cnt = sum(1 for r, _ in enriched if r.get("compliance_verdict") == "PASS")
    warn_cnt = sum(1 for r, _ in enriched if r.get("compliance_verdict") == "WARN")
    fail_cnt = sum(1 for r, _ in enriched if r.get("compliance_verdict") == "FAIL")
    no_verdict_cnt = len(enriched) - (pass_cnt + warn_cnt + fail_cnt)
    exec_failed_cnt = sum(1 for r, _ in enriched if r.get("state") == "FAILED")
    exec_ok_cnt = sum(1 for r, _ in enriched if r.get("state") == "COMPLETED")
    exec_other_cnt = len(enriched) - exec_ok_cnt - exec_failed_cnt
    tot_hrs = round(sum(int(r.get("duration_planned_s") or 0) for r, _ in enriched if r.get("state") == "COMPLETED") / 3600.0, 2)
    avgs = [m["avg_latency_ms"] for _, m in enriched if m["avg_latency_ms"] is not None]
    p99s = [m["p99_latency_ms"] for _, m in enriched if m["p99_latency_ms"] is not None]
    leaks = sum(int(m["external_rtps_leaks"] or 0) for _, m in enriched if m["external_rtps_leaks"] is not None)
    avg_disp = f"{round(sum(avgs)/len(avgs), 2)} ms" if avgs else "—"
    p99_disp = f"{max(p99s)} ms" if p99s else "—"

    rows = []
    for r, m in enriched:
        rid = html.escape(r["run_id"])
        q = r.get("qos_expected") or {}
        qos_txt = f"{q.get('reliability', '—')} / {q.get('durability', '—')}"
        loss_txt = f"{m['loss_pct']} %" if m["loss_pct"] is not None else "—"
        a_txt = f"{m['avg_latency_ms']} ms" if m["avg_latency_ms"] is not None else "—"
        p_txt = f"{m['p99_latency_ms']} ms" if m["p99_latency_ms"] is not None else "—"
        pcap_txt = f"{m['pcap_mb']} MB" if m["pcap_mb"] is not None else "—"
        ntp_txt = f"{m['time_sync_offset_ms']} ms" if m["time_sync_offset_ms"] is not None else "—"
        v = r.get("compliance_verdict") or "—"
        rows.append(
            f"<tr>"
            f"<td><input type='checkbox' name='runs' value='{rid}'></td>"
            f"<td><code>{rid}</code><br><a href='/runs/{rid}/services' target='_blank' style='font-size:0.78rem;color:#0284c7;'>🌐 Stránky</a> · <a href='/runs/{rid}/log' target='_blank' style='font-size:0.78rem;'>↗ Log</a> · <a href='{_grafana_url(r)}' target='_blank' style='font-size:0.78rem;color:#059669;'>📊 Grafana</a> · <a href='/runs?clone={rid}' style='font-size:0.78rem;color:#475569;'>🔁 Opakovat</a></td>"
            f"<td><b>{html.escape(r.get('title', ''))}</b><br><small>větev: <code>{html.escape(r.get('repo_ref') or 'default')}</code> · {html.escape(_fmt_local_dt(r.get('started_at', '')))} · {r.get('duration_planned_s', 0)} s</small></td>"
            f"<td>{html.escape(r.get('network_5g_profile', ''))}<br><small><code>{html.escape(qos_txt)}</code></small></td>"
            f"<td><span class='badge badge-{html.escape(r.get('state', ''))}'>{html.escape(r.get('state', ''))}</span><br><span class='badge badge-{html.escape(v if v != '—' else 'QUEUED')}' style='margin-top:3px;'>{html.escape(v)}</span></td>"
            f"<td>{loss_txt}</td>"
            f"<td>{a_txt} / {p_txt}</td>"
            f"<td>{pcap_txt}<br><small>NTP: {ntp_txt}</small></td>"
            f"<td><code>{html.escape(r.get('kadi_bronze_id') or '—')}</code></td>"
            f"</tr>"
        )

    br_opts = '<option value="">Všechny větve</option>' + "".join(
        f'<option value="{html.escape(b)}"{" selected" if b == f_ref else ""}>{html.escape(b)}</option>' for b in branches
    )
    pr_opts = '<option value="">Všechny 5G profily</option>' + "".join(
        f'<option value="{html.escape(p)}"{" selected" if p == f_5g else ""}>{html.escape(p)}</option>' for p in profiles
    )
    vd_opts = "".join(
        f'<option value="{k}"{" selected" if k == f_verdict else ""}>{lbl}</option>'
        for k, lbl in [
            ("", "Všechny verdikty"),
            ("PASS", "PASS"),
            ("WARN", "WARN"),
            ("FAIL", "FAIL"),
            ("__NONE__", "Bez verdiktu (chyba / běží)"),
        ]
    )

    is_testbed = str(project.get("profile") or "external_rdm").strip().lower() == "ansible_testbed"
    repo_meta = (
        f'Repo: <code>{html.escape(project.get("repo_url") or "—")}</code> · '
        if (is_testbed or project.get("repo_url"))
        else 'Režim: <code>Externí data (RDM, notebooky v Kadi4Mat)</code> · '
    )
    action_buttons = (
        f'<a class="btn" href="/projects/{html.escape(pid)}/upload">📤 Nahrát externí data</a>'
        f'<a class="btn" style="background:#4f46e5;" href="/publish?project={html.escape(pid)}">🔖 Publikovat &amp; Export (Lokální Zenodo / RO-Crate)</a>'
        f'<a class="btn secondary" href="/transfer?project={html.escape(pid)}">🔄 Přenos (.zip)</a>'
        + (f'<a class="btn grafana" href="/runs?project={html.escape(pid)}">🚀 Spustit nový test</a>' if is_testbed else "")
        + (
            f'<a class="btn secondary" href="/projects/{html.escape(pid)}?export=csv&repo_ref={html.escape(f_ref)}&profile={html.escape(f_5g)}&verdict={html.escape(f_verdict)}">⬇ Export CSV</a>'
            f'<a class="btn secondary" href="/projects/{html.escape(pid)}?export=md&repo_ref={html.escape(f_ref)}&profile={html.escape(f_5g)}&verdict={html.escape(f_verdict)}">⬇ Export Markdown</a>'
            if is_testbed
            else ""
        )
    )
    medallion_html = f"""
    <div class="card" style="background:#f0fdfa;border-color:#99f6e4;margin-top:1rem;">
      <div style="font-size:0.88rem;color:#115e59;">
        <b>Medailonová struktura projektu v Kadi4Mat (<code>{html.escape(project.get('root_collection') or f'proj-{pid}')}</code>):</b>
        <code>00-notebooks</code> (zdrojové .ipynb šablony) →
        <code>01-bronze</code> (surová data) →
        <code>02-silver</code> (analýzy &amp; výsledky) →
        <code>03-gold</code> (finální dataset / DOI).
        Tento projekt nemá připojenou testbed/simulační infrastrukturu.
      </div>
    </div>
    """
    runs_sub_parts = [f"dokončeno: {exec_ok_cnt}"]
    if exec_failed_cnt:
        runs_sub_parts.append(f"chyba: {exec_failed_cnt}")
    if exec_other_cnt:
        runs_sub_parts.append(f"jiné: {exec_other_cnt}")
    runs_sub = " · ".join(runs_sub_parts)
    verdict_sub = (
        f"bez verdiktu: {no_verdict_cnt} (celkem {len(enriched)})"
        if no_verdict_cnt
        else "compliance verdikty"
    )
    testbed_section_html = (
        f"""
    <div class="kpi-grid" style="margin-top:1rem;">
      <div class="kpi"><div class="kpi-label">Počet běhů</div><div class="kpi-val">{len(enriched)}</div><div class="kpi-sub">{runs_sub}</div></div>
      <div class="kpi"><div class="kpi-label">PASS / WARN / FAIL</div><div class="kpi-val"><span style="color:#166534;">{pass_cnt}</span> / <span style="color:#854d0e;">{warn_cnt}</span> / <span style="color:#991b1b;">{fail_cnt}</span></div><div class="kpi-sub">{verdict_sub}</div></div>
      <div class="kpi"><div class="kpi-label">Celkem změřeno</div><div class="kpi-val">{tot_hrs} h</div><div class="kpi-sub">dokončené běhy</div></div>
      <div class="kpi"><div class="kpi-label">Latence avg / max P99</div><div class="kpi-val" style="font-size:1.15rem;">{avg_disp} / {p99_disp}</div><div class="kpi-sub">napříč filtrem</div></div>
      <div class="kpi"><div class="kpi-label">RTPS úniky celkem</div><div class="kpi-val" style="color:{'#166534' if leaks == 0 else '#991b1b'};">{leaks}</div><div class="kpi-sub">invariant = 0</div></div>
    </div>

    <div class="card">
      <form method="GET" action="/projects/{html.escape(pid)}" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;">
        <label>Git větev <select name="repo_ref">{br_opts}</select></label>
        <label>5G profil <select name="profile">{pr_opts}</select></label>
        <label>Verdikt <select name="verdict">{vd_opts}</select></label>
        <button type="submit">Filtrovat</button>
        <a class="btn secondary" href="/projects/{html.escape(pid)}">Zrušit filtr</a>
      </form>
    </div>

    <form method="GET" action="/compare">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.4rem;">
        <h2 style="margin:0;">Provedené testy ({len(enriched)})</h2>
        <button type="submit" class="secondary small">⚖️ Porovnat vybrané (2–4)</button>
      </div>
      <table>
        <thead><tr><th></th><th>RUN ID</th><th>Název / Větev / Čas</th><th>5G &amp; DDS QoS</th><th>Stav / Verdikt</th><th>Ztráta</th><th>Avg / P99</th><th>PCAP / NTP</th><th>Kadi4Mat (01-bronze)</th></tr></thead>
        <tbody>{"".join(rows) or "<tr><td colspan='9'>Žádné testy neodpovídají zvolenému filtru.</td></tr>"}</tbody>
      </table>
    </form>
        """
        if is_testbed
        else medallion_html
    )

    header_card_html = render_project_header_card(project, users)
    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
      <div>
        <h1 style="margin-bottom:2px;">{'🚀' if is_testbed else '📁'} {html.escape(pid)} – {html.escape(project.get('title', ''))}</h1>
        <div style="font-size:0.86rem;color:#475569;">{repo_meta}Kolekce Kadi4Mat: <code>{html.escape(project.get('root_collection') or '—')}</code></div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        {action_buttons}
      </div>
    </div>

    {header_card_html}
    {jupyter_panel_html}
    {testbed_section_html}
    """
    return render_shell(f"Projekt {pid}", body, projects=projects, users=users, toast_message=toast_message)


def export_project_runs(
    project_id: str,
    runs: List[Dict[str, Any]],
    runs_root: Optional[Path],
    fmt: str = "csv",
) -> tuple[str, str]:
    """Exportuje filtrované běhy projektu do CSV nebo Markdown tabulky (pro články)."""
    enriched = [(r, _load_bundle_metrics(r, runs_root)) for r in runs]
    if fmt == "md":
        lines = [
            "| Run ID | Branch | 5G Profile | DDS QoS | Duration (s) | Samples | Loss (%) | Avg (ms) | P99 (ms) | RTPS Leaks | NTP Offset (ms) | PCAP (MB) | Verdict |",
            "| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
        for r, m in enriched:
            q = r.get("qos_expected") or {}
            qos = f"{q.get('reliability','')}/{q.get('durability','')}"
            lines.append(
                f"| `{r['run_id']}` | `{r.get('repo_ref','')}` | {r.get('network_5g_profile','')} | `{qos}` "
                f"| {r.get('duration_planned_s',0)} | {m['telemetry_samples']} | {m['loss_pct']} | {m['avg_latency_ms']} "
                f"| {m['p99_latency_ms']} | {m['external_rtps_leaks']} | {m['time_sync_offset_ms']} | {m['pcap_mb']} | **{r.get('compliance_verdict','')}** |"
            )
        return "\n".join(lines) + "\n", "text/markdown; charset=utf-8"

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["run_id", "title", "repo_ref", "network_5g_profile", "qos_reliability", "qos_durability", "duration_planned_s", "state", "verdict", "telemetry_samples", "loss_pct", "avg_latency_ms", "p99_latency_ms", "qos_events_total", "external_rtps_leaks", "time_sync_offset_ms", "pcap_mb", "kadi_bronze_id"])
    for r, m in enriched:
        q = r.get("qos_expected") or {}
        w.writerow([
            r["run_id"], r.get("title", ""), r.get("repo_ref", ""), r.get("network_5g_profile", ""),
            q.get("reliability", ""), q.get("durability", ""), r.get("duration_planned_s", 0),
            r.get("state", ""), r.get("compliance_verdict", ""), m["telemetry_samples"], m["loss_pct"],
            m["avg_latency_ms"], m["p99_latency_ms"], m["qos_events_total"], m["external_rtps_leaks"],
            m["time_sync_offset_ms"], m["pcap_mb"], r.get("kadi_bronze_id", ""),
        ])
    return buf.getvalue(), "text/csv; charset=utf-8"


def render_compare_page(
    runs: List[Dict[str, Any]],
    selected_ids: List[str],
    projects: List[Dict[str, Any]],
    users: List[Dict[str, Any]],
    runs_root: Optional[Path] = None,
) -> str:
    """Porovnání 2–4 vybraných běhů vedle sebe (/compare)."""
    from sctest217.core_server.orchestrator_ui import _grafana_url
    from sctest217.core_server.publish_pages import render_project_header_card

    by_id = {r["run_id"]: r for r in runs}
    chosen = [by_id[rid] for rid in selected_ids if rid in by_id][:4]
    if not chosen:
        chosen = [r for r in runs if r.get("state") == "COMPLETED"][:4]
    enriched = [(r, _load_bundle_metrics(r, runs_root)) for r in chosen]

    if not enriched:
        body = "<h1>⚖️ Porovnání běhů</h1><div class='card'>Zatím nejsou k dispozici žádné dokončené běhy.</div>"
        return render_shell("Porovnání běhů", body, projects=projects, users=users)

    hdrs = "".join(f"<th><code>{html.escape(r['run_id'])}</code><br><small style='font-weight:400;'>{html.escape(r.get('title', '')[:48])}</small></th>" for r, _ in enriched)

    def _row(label: str, fn) -> str:
        return f"<tr><td><b>{html.escape(label)}</b></td>" + "".join(f"<td>{fn(r, m)}</td>" for r, m in enriched) + "</tr>"

    table_rows = "\n".join([
        _row("Projekt / Větev", lambda r, _: f"<code>{html.escape(r['project_id'])}</code> / <code>{html.escape(r.get('repo_ref') or 'default')}</code>"),
        _row("5G profil", lambda r, _: html.escape(r.get("network_5g_profile", "—"))),
        _row("DDS QoS", lambda r, _: f"<code>{html.escape((r.get('qos_expected') or {}).get('reliability','—'))} / {html.escape((r.get('qos_expected') or {}).get('durability','—'))}</code>"),
        _row("Délka běhu", lambda r, _: f"{r.get('duration_planned_s', 0)} s"),
        _row("Compliance verdikt", lambda r, _: f"<span class='badge badge-{html.escape(r.get('compliance_verdict') or 'QUEUED')}'>{html.escape(r.get('compliance_verdict') or '—')}</span>"),
        _row("Počet vzorků", lambda _, m: str(m["telemetry_samples"] if m["telemetry_samples"] is not None else "—")),
        _row("Ztrátovost (%)", lambda _, m: f"<b>{m['loss_pct']} %</b>" if m["loss_pct"] is not None else "—"),
        _row("Latence avg (ms)", lambda _, m: f"<b>{m['avg_latency_ms']} ms</b>" if m["avg_latency_ms"] is not None else "—"),
        _row("Latence P99 (ms)", lambda _, m: f"<b>{m['p99_latency_ms']} ms</b>" if m["p99_latency_ms"] is not None else "—"),
        _row("DCPS QoS události", lambda _, m: str(m["qos_events_total"] if m["qos_events_total"] is not None else "—")),
        _row("RTPS úniky (vmbr0)", lambda _, m: str(m["external_rtps_leaks"] if m["external_rtps_leaks"] is not None else "—")),
        _row("chrony NTP offset", lambda _, m: f"{m['time_sync_offset_ms']} ms" if m["time_sync_offset_ms"] is not None else "—"),
        _row("PCAP velikost", lambda _, m: f"{m['pcap_mb']} MB" if m["pcap_mb"] is not None else "—"),
        _row("Odkazy", lambda r, _: f"<a class='btn small grafana' href='{_grafana_url(r)}' target='_blank'>📊 Grafana</a> <a class='btn small secondary' href='/runs/{html.escape(r['run_id'])}/log' target='_blank'>Log</a>"),
    ])

    chk_items = "".join(
        f"<label style='flex-direction:row;align-items:center;font-weight:500;gap:5px;'>"
        f"<input type='checkbox' name='runs' value='{html.escape(r['run_id'])}'{' checked' if r in chosen else ''}>"
        f"<code>{html.escape(r['run_id'][-10:])}</code> {html.escape(r.get('title','')[:34])}</label>"
        for r in runs[:16]
    )

    body = f"""
    <h1>⚖️ Porovnání běhů vedle sebe</h1>
    <div class="card">
      <form method="GET" action="/compare">
        <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(260px,1fr));">{chk_items}</div>
        <button type="submit" style="margin-top:0.8rem;">Porovnat vybrané (max 4)</button>
      </form>
    </div>
    <table>
      <thead><tr><th>Metrika</th>{hdrs}</tr></thead>
      <tbody>{table_rows}</tbody>
    </table>
    """
    return render_shell("Porovnání běhů", body, projects=projects, users=users)
