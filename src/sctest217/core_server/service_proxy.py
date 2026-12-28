"""Univerzální dynamický rozcestník a HTTP Reverse Proxy pro webové služby testbed běhu.

Veškerá definice endpointů přichází deklarativně z `testbed.yml` testovaného repozitáře
(`web_endpoints`). SCTEST217 neobsahuje žádné pevné názvy ani porty konkrétního projektu.
"""

from __future__ import annotations

import concurrent.futures
import html
import http.client
import json
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlencode

from sctest217.core_server.ui_layout import render_shell

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
    "host",
}

CATEGORY_META: List[Tuple[str, str]] = [
    ("ui", "🗺️ Aplikační & Taktická rozhraní"),
    ("control", "🩺 Dohled, zdraví & řízení uzlů"),
    ("telemetry", "🔍 Telemetrie, registry & exportery"),
    ("platform", "📊 Centrální monitoring SCTEST217"),
]

_HEAD_RE = re.compile(r"(<head(?:\s[^>]*)?>)", re.IGNORECASE)


def _upstream_host_port(endpoint: Dict[str, Any]) -> Tuple[str, int]:
    kind = endpoint.get("kind")
    if kind == "tunnel":
        lport = endpoint.get("local_proxy_port")
        if not lport:
            raise ConnectionError("SSH tunel pro endpoint nemá přidělený lokální port.")
        return "127.0.0.1", int(lport)
    if kind == "direct_internal":
        rip = str(endpoint.get("remote_ip") or "").strip()
        rport = int(endpoint.get("remote_port") or 80)
        if not rip:
            raise ConnectionError("Chybí cílová IP adresa uzlu.")
        return rip, rport
    raise ValueError(f"Endpoint typu '{kind}' není interní proxy služba.")


def rewrite_html_for_subpath_proxy(raw_html: str, proxy_prefix: str) -> str:
    """Vloží <base href> a lehký JS adaptér pro fetch/XHR, aby pod /runs/<id>/proxy/<ep>/
    fungovaly i webové aplikace volající absolutní cesty jako fetch('/api/status')."""
    prefix = proxy_prefix.rstrip("/")
    base_href = html.escape(prefix + "/", quote=True)
    prefix_js = json.dumps(prefix)
    shim = (
        f'<base href="{base_href}">'
        f"<script>(function(){{"
        f"var P={prefix_js};"
        f"function rw(u){{"
        f"if(typeof u==='string'&&u.charAt(0)==='/'&&u.charAt(1)!=='/'&&u.indexOf(P+'/')!==0&&u!==P){{return P+u;}}"
        f"return u;"
        f"}}"
        f"if(window.fetch){{var _f=window.fetch;window.fetch=function(i,o){{return _f.call(this,rw(i),o);}};}}"
        f"if(window.XMLHttpRequest){{var _o=XMLHttpRequest.prototype.open;"
        f"XMLHttpRequest.prototype.open=function(m,u){{arguments[1]=rw(u);return _o.apply(this,arguments);}};}}"
        f"}})();</script>"
    )
    m = _HEAD_RE.search(raw_html)
    if m:
        idx = m.end(1)
        return raw_html[:idx] + shim + raw_html[idx:]
    return shim + raw_html


def render_pretty_payload_viewer(
    endpoint: Dict[str, Any],
    target_path: str,
    raw_text: str,
    content_type: str,
    raw_url: str,
) -> bytes:
    """Přehledný HTML prohlížeč pro Prometheus /metrics a JSON /status s živým filtrem."""
    title = f"{endpoint.get('label', endpoint.get('id', 'Service'))} – {target_path}"
    is_json = "json" in content_type.lower() or raw_text.lstrip().startswith(("{", "["))

    if is_json:
        try:
            parsed = json.loads(raw_text)
            formatted = json.dumps(parsed, ensure_ascii=False, indent=2)
        except Exception:
            formatted = raw_text
        content_html = (
            f"<pre id='jsonBox' style='background:#0f172a;color:#e2e8f0;padding:14px;border-radius:8px;"
            f"overflow-x:auto;font-size:0.84rem;line-height:1.45;margin:0;'>{html.escape(formatted)}</pre>"
        )
        filter_js = ""
        filter_bar = ""
    else:
        rows_html: List[str] = []
        help_map: Dict[str, str] = {}
        type_map: Dict[str, str] = {}
        for line in raw_text.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("# HELP "):
                parts = s[7:].split(" ", 1)
                if len(parts) == 2:
                    help_map[parts[0]] = parts[1]
                continue
            if s.startswith("# TYPE "):
                parts = s[7:].split(" ", 1)
                if len(parts) == 2:
                    type_map[parts[0]] = parts[1]
                continue
            if s.startswith("#"):
                continue
            # Oddělení metriky+labelů a hodnoty
            if "}" in s:
                idx = s.rfind("}")
                m_part = s[: idx + 1].strip()
                v_part = s[idx + 1 :].strip()
            else:
                sp = s.split(None, 1)
                m_part = sp[0]
                v_part = sp[1] if len(sp) > 1 else ""
            base_name = m_part.split("{", 1)[0]
            m_type = type_map.get(base_name, "")
            m_help = help_map.get(base_name, "")
            help_html = (
                f"<br><small style='color:#64748b;font-family:sans-serif;'>{html.escape(m_help)}</small>"
                if m_help
                else ""
            )
            rows_html.append(
                f"<tr class='m-row'>"
                f"<td style='font-family:monospace;font-size:0.82rem;word-break:break-all;'><b>{html.escape(base_name)}</b>"
                f"{html.escape(m_part[len(base_name):])}"
                f"{help_html}</td>"
                f"<td><span style='font-size:0.75rem;padding:2px 6px;border-radius:4px;background:#e2e8f0;color:#334155;'>{html.escape(m_type or 'metric')}</span></td>"
                f"<td style='font-family:monospace;font-weight:700;font-size:0.9rem;text-align:right;'>{html.escape(v_part)}</td>"
                f"</tr>"
            )
        tbody = "\n".join(rows_html) or f"<tr><td colspan='3'><pre>{html.escape(raw_text)}</pre></td></tr>"
        filter_bar = (
            "<input id='mFilter' type='search' placeholder='Filtrovat metriky nebo labely (např. dds_, leak, node)...' "
            "oninput='applyFilter()' style='flex:1;min-width:240px;padding:7px 10px;border:1px solid #94a3b8;border-radius:6px;font-size:0.86rem;'>"
        )
        content_html = (
            "<table style='width:100%;border-collapse:collapse;background:#fff;'>"
            "<thead><tr style='background:#f1f5f9;border-bottom:2px solid #cbd5e1;text-align:left;'>"
            "<th style='padding:8px 10px;'>Metrika / Labely</th><th style='padding:8px 10px;width:90px;'>Typ</th>"
            "<th style='padding:8px 10px;width:140px;text-align:right;'>Hodnota</th></tr></thead>"
            f"<tbody id='mBody'>{tbody}</tbody></table>"
        )
        filter_js = """
        function applyFilter() {
          const q = (document.getElementById('mFilter').value || '').toLowerCase();
          document.querySelectorAll('#mBody .m-row').forEach(tr => {
            tr.style.display = tr.textContent.toLowerCase().includes(q) ? '' : 'none';
          });
        }
        """

    page = f"""<!DOCTYPE html>
<html lang="cs">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 16px; background: #f8fafc; color: #0f172a; }}
  .bar {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; background: #fff; padding: 10px 14px; border: 1px solid #cbd5e1; border-radius: 8px; }}
  .btn {{ display: inline-block; padding: 6px 11px; border-radius: 6px; border: 1px solid #64748b; background: #f8fafc; color: #0f172a; text-decoration: none; font-size: 0.82rem; font-weight: 600; cursor: pointer; }}
  .btn:hover {{ background: #e2e8f0; }}
  td {{ padding: 7px 10px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }}
</style>
</head>
<body>
  <div class="bar">
    <div>
      <strong>{html.escape(endpoint.get('icon', '🌐'))} {html.escape(title)}</strong>
      <small style="color:#475569;margin-left:8px;"><code>{html.escape(endpoint.get('target_display', ''))}</code></small>
    </div>
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;flex:1;justify-content:flex-end;">
      {filter_bar}
      <button class="btn" onclick="window.location.reload()">🔄 Obnovit</button>
      <a class="btn" href="{html.escape(raw_url)}" target="_blank">📄 Raw výstup</a>
    </div>
  </div>
  {content_html}
<script>{filter_js}</script>
</body>
</html>"""
    return page.encode("utf-8")


def proxy_http_request(
    endpoint: Dict[str, Any],
    method: str,
    subpath: str,
    query_string: str,
    req_headers: Iterable[Tuple[str, str]],
    req_body: bytes,
    proxy_prefix: str,
    is_run_active: bool = True,
    timeout_s: float = 8.0,
) -> Tuple[int, List[Tuple[str, str]], bytes]:
    """Vykoná HTTP požadavek přes lokální SSH tunel (nebo přímou interní IP) a upraví odpověď pro prohlížeč."""
    verb = method.upper()
    if not endpoint.get("interactive", False) and verb not in ("GET", "HEAD"):
        payload = json.dumps(
            {"error": f"Endpoint '{endpoint.get('id')}' je v testbed.yml označen jako read-only (interactive: false)."},
            ensure_ascii=False,
        ).encode("utf-8")
        return 405, [("Content-Type", "application/json; charset=utf-8")], payload

    if not is_run_active:
        msg = (
            f"<!DOCTYPE html><html lang='cs'><head><meta charset='utf-8'></head>"
            f"<body style='font-family:system-ui,sans-serif;padding:24px;color:#334155;'>"
            f"<h3>⏹ Služba <code>{html.escape(str(endpoint.get('label')))}</code> již neběží</h3>"
            f"<p>Testovací běh není ve stavu RUNNING (slot a SSH tunely byly po skončení měření uvolněny). "
            f"Historické časové řady tohoto běhu si můžete zobrazit v centrální Grafaně nebo Prometheu.</p>"
            f"</body></html>"
        ).encode("utf-8")
        return 503, [("Content-Type", "text/html; charset=utf-8")], msg

    qs_parsed = parse_qs(query_string, keep_blank_values=True)
    want_pretty = (qs_parsed.pop("view", [""])[0] or "").lower() == "pretty" and verb == "GET"
    clean_qs = urlencode(qs_parsed, doseq=True)

    eff_sub = subpath if subpath else (endpoint.get("path") or "/")
    if not eff_sub.startswith("/"):
        eff_sub = "/" + eff_sub
    upstream_target = f"{eff_sub}?{clean_qs}" if clean_qs else eff_sub

    try:
        host, port = _upstream_host_port(endpoint)
        conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
        fwd_headers: Dict[str, str] = {"Host": f"{host}:{port}", "Accept-Encoding": "identity", "Connection": "close"}
        for k, v in req_headers:
            kl = k.lower()
            if kl in HOP_BY_HOP_HEADERS or kl == "accept-encoding":
                continue
            fwd_headers[k] = v
        conn.request(verb, upstream_target, body=req_body if req_body else None, headers=fwd_headers)
        resp = conn.getresponse()
        body = resp.read()
        status = resp.status
        raw_headers = resp.getheaders()
        conn.close()
    except Exception as exc:
        err_html = (
            f"<!DOCTYPE html><html lang='cs'><head><meta charset='utf-8'></head>"
            f"<body style='font-family:system-ui,sans-serif;padding:24px;color:#7f1d1d;background:#fef2f2;'>"
            f"<h3>⚠️ Služba <code>{html.escape(str(endpoint.get('label')))}</code> zatím neodpovídá</h3>"
            f"<p>Cíl: <code>{html.escape(str(endpoint.get('target_display')))}</code> ({html.escape(eff_sub)})</p>"
            f"<p><small>Detail: {html.escape(str(exc))}</small></p>"
            f"<button onclick='window.location.reload()' style='padding:6px 12px;cursor:pointer;'>Zkusit znovu</button>"
            f"</body></html>"
        ).encode("utf-8")
        return 502, [("Content-Type", "text/html; charset=utf-8")], err_html

    out_headers: List[Tuple[str, str]] = []
    ctype = "application/octet-stream"
    prefix_clean = proxy_prefix.rstrip("/")
    for k, v in raw_headers:
        kl = k.lower()
        if kl in HOP_BY_HOP_HEADERS:
            continue
        if kl == "content-type":
            ctype = v
        if kl == "location" and v.startswith("/"):
            v = prefix_clean + v
        out_headers.append((k, v))

    if want_pretty and ("text/plain" in ctype.lower() or "application/json" in ctype.lower()):
        raw_url = prefix_clean + eff_sub + (f"?{clean_qs}" if clean_qs else "")
        pretty_bytes = render_pretty_payload_viewer(
            endpoint=endpoint,
            target_path=eff_sub,
            raw_text=body.decode("utf-8", errors="replace"),
            content_type=ctype,
            raw_url=raw_url,
        )
        return status, [("Content-Type", "text/html; charset=utf-8")], pretty_bytes

    if "text/html" in ctype.lower() and verb != "HEAD":
        text = body.decode("utf-8", errors="replace")
        rewritten = rewrite_html_for_subpath_proxy(text, prefix_clean).encode("utf-8")
        out_headers = [(k, v) for k, v in out_headers if k.lower() != "content-type"]
        out_headers.append(("Content-Type", "text/html; charset=utf-8"))
        return status, out_headers, rewritten

    return status, out_headers, body


def probe_run_services(
    run_rec: Dict[str, Any],
    endpoints: List[Dict[str, Any]],
    is_tunnel_open: bool,
    timeout_s: float = 1.5,
) -> List[Dict[str, Any]]:
    """Paralelně ověří živost všech endpointů běhu pro JSON API `/api/v1/runs/<id>/services/status`."""
    state = str(run_rec.get("state") or "")
    live_states = {"ISOLATING", "RUNNING", "COLLECTING"}
    starting_states = {"QUEUED", "SCHEDULED", "PROVISIONING", "DEPLOYING"}

    def _probe_one(ep: Dict[str, Any]) -> Dict[str, Any]:
        kind = ep.get("kind")
        base_info = {
            "id": ep["id"],
            "kind": kind,
            "resolved_url": ep.get("resolved_url", ""),
        }
        if kind in ("platform", "external"):
            return {**base_info, "status": "PLATFORM", "http_code": 200, "latency_ms": None}
        if state in starting_states:
            return {**base_info, "status": "STARTING", "http_code": None, "latency_ms": None}
        if state not in live_states or (kind == "tunnel" and not is_tunnel_open):
            return {**base_info, "status": "ENDED", "http_code": None, "latency_ms": None}

        t0 = time.monotonic()
        try:
            host, port = _upstream_host_port(ep)
            conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
            conn.request("GET", ep.get("health_path") or ep.get("path") or "/", headers={"Connection": "close"})
            resp = conn.getresponse()
            resp.read(256)
            code = resp.status
            conn.close()
            lat = round((time.monotonic() - t0) * 1000.0, 1)
            st = "UP" if 200 <= code < 500 else "DOWN"
            return {**base_info, "status": st, "http_code": code, "latency_ms": lat}
        except Exception:
            return {**base_info, "status": "DOWN", "http_code": None, "latency_ms": None}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(8, len(endpoints)))) as pool:
        return list(pool.map(_probe_one, endpoints))


def render_run_services_hub(
    run: Dict[str, Any],
    endpoints: List[Dict[str, Any]],
    projects: Optional[List[Dict[str, Any]]] = None,
    users: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Statický rozcestník `/runs/<run_id>/services` s dynamickým obsahem podle `testbed.yml`."""
    rid = str(run.get("run_id") or "")
    rid_esc = html.escape(rid)
    state = str(run.get("state") or "")
    is_live = state in {"ISOLATING", "RUNNING", "COLLECTING"}

    default_preview: Optional[Dict[str, Any]] = None
    if is_live:
        for ep in endpoints:
            if ep.get("embeddable") and ep.get("category") in ("ui", "control"):
                default_preview = ep
                break
        if default_preview is None:
            default_preview = next((ep for ep in endpoints if ep.get("embeddable")), None)

    sections_html: List[str] = []
    for cat_key, cat_title in CATEGORY_META:
        cat_eps = [e for e in endpoints if e.get("category") == cat_key]
        if not cat_eps:
            continue
        cards: List[str] = []
        for ep in cat_eps:
            eid = html.escape(str(ep["id"]))
            url_esc = html.escape(str(ep.get("resolved_url") or "#"))
            tgt_esc = html.escape(str(ep.get("target_display") or ""))
            desc_esc = html.escape(str(ep.get("description") or ""))
            mode_pill = (
                "<span style='font-size:0.72rem;padding:2px 7px;border-radius:999px;background:#dbeafe;color:#1e40af;font-weight:600;'>Interaktivní</span>"
                if ep.get("interactive")
                else "<span style='font-size:0.72rem;padding:2px 7px;border-radius:999px;background:#f1f5f9;color:#475569;font-weight:600;'>Read-only</span>"
            )
            init_badge = (
                "<span class='badge badge-COMPLETED'>Centrální</span>"
                if ep.get("kind") in ("platform", "external")
                else (
                    "<span class='badge badge-QUEUED'>Ověřuji…</span>"
                    if is_live
                    else f"<span class='badge badge-QUEUED'>{html.escape('Čeká na start' if state in {'QUEUED','SCHEDULED','PROVISIONING','DEPLOYING'} else 'Ukončeno')}</span>"
                )
            )
            preview_btn = (
                f"<button type='button' class='small secondary' "
                f"onclick=\"openInPreview('{url_esc}', '{html.escape(str(ep['label']), quote=True)}')\">👁️ Zobrazit v panelu</button>"
                if ep.get("embeddable")
                else ""
            )
            extra_btns = "".join(
                f"<a class='btn small secondary' style='font-size:0.75rem;padding:4px 8px;' href='{html.escape(x['url'])}' target='_blank' rel='noopener'>{html.escape(x['label'])}</a>"
                for x in (ep.get("extra_links") or [])
            )
            cards.append(
                f"<div class='card' style='margin:0;display:flex;flex-direction:column;justify-content:space-between;'>"
                f"<div>"
                f"<div style='display:flex;justify-content:space-between;align-items:flex-start;gap:8px;'>"
                f"<div style='font-weight:700;font-size:1rem;'>{html.escape(str(ep.get('icon', '🌐')))} {html.escape(str(ep.get('label')))}</div>"
                f"<span id='svc-st-{eid}'>{init_badge}</span>"
                f"</div>"
                f"<div style='margin:4px 0 8px;display:flex;gap:6px;align-items:center;flex-wrap:wrap;'>"
                f"<code style='font-size:0.76rem;color:#334155;'>{tgt_esc}</code> {mode_pill}"
                f"</div>"
                f"<p style='font-size:0.84rem;color:#475569;margin:0 0 12px;line-height:1.4;'>{desc_esc}</p>"
                f"</div>"
                f"<div style='display:flex;gap:6px;flex-wrap:wrap;align-items:center;'>"
                f"<a class='btn small' href='{url_esc}' target='_blank' rel='noopener'>↗ Otevřít na nové kartě</a>"
                f"{preview_btn}"
                f"{extra_btns}"
                f"</div>"
                f"</div>"
            )
        sections_html.append(
            f"<h2 style='margin:1.1rem 0 0.55rem;font-size:1.08rem;'>{html.escape(cat_title)}</h2>"
            f"<div class='grid' style='grid-template-columns:repeat(auto-fit,minmax(310px,1fr));gap:12px;'>"
            + "\n".join(cards)
            + "</div>"
        )

    def_src = html.escape(str(default_preview["resolved_url"])) if default_preview else "about:blank"
    def_lbl = html.escape(str(default_preview["label"])) if default_preview else "Vyber službu výše tlačítkem „Zobrazit v panelu“"
    preview_display = "block" if default_preview else "none"

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:0.75rem;">
      <div>
        <h1 style="margin-bottom:4px;">🌐 Rozcestník živých stránek běhu</h1>
        <div style="font-size:0.88rem;color:#475569;">
          Běh: <code>{rid_esc}</code> · <b>{html.escape(str(run.get('title') or ''))}</b> ·
          Projekt: <code>{html.escape(str(run.get('project_id') or ''))}</code> ·
          Větev: <code>{html.escape(str(run.get('repo_ref') or 'default'))}</code> ·
          Slot: <code>{run.get('slot_id', 0)} ({html.escape(str(run.get('bridge_name') or 'vmbr20'))})</code> ·
          Stav: <span id="hub-run-state" class="badge badge-{html.escape(state)}">{html.escape(state)}</span>
        </div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <a class="btn small secondary" href="/runs">← Zpět na frontu běhů</a>
        <a class="btn small secondary" href="/runs/{rid_esc}/log" target="_blank">↗ Log běhu</a>
        <button type="button" class="small secondary" onclick="refreshServiceStatuses()">🔄 Ověřit dostupnost</button>
      </div>
    </div>

    <div class="card" style="background:#f0f9ff;border-color:#bae6fd;padding:10px 14px;font-size:0.84rem;color:#0c4a6e;">
      <b>Dynamický kontrakt <code>testbed.yml</code>:</b> Seznam stránek, portů a oprávnění se načítá přímo z testovaného repozitáře.
      Interní uzly v izolované síti <code>{html.escape(str(run.get('bridge_name') or 'vmbr20'))}</code> jsou zpřístupněny bezpečně přes lokální SSH reverse-proxy bez otevírání portů na <code>vmbr0</code>.
    </div>

    {"".join(sections_html)}

    <div id="previewCard" class="card" style="margin-top:1.3rem;display:{preview_display};padding:12px;">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
        <div><b>👁️ Živý náhled:</b> <span id="previewTitle">{def_lbl}</span></div>
        <div style="display:flex;gap:6px;">
          <button type="button" class="small secondary" onclick="reloadPreview()">🔄 Obnovit náhled</button>
          <a id="previewExtLink" class="btn small" href="{def_src}" target="_blank" rel="noopener">↗ Nová karta</a>
          <button type="button" class="small secondary" onclick="document.getElementById('previewCard').style.display='none'">✖ Skrýt</button>
        </div>
      </div>
      <iframe id="servicePreviewFrame" src="{def_src}" style="width:100%;height:700px;border:1.5px solid #cbd5e1;border-radius:8px;background:#ffffff;"></iframe>
    </div>

    <script>
    function openInPreview(url, label) {{
      const card = document.getElementById('previewCard');
      const frame = document.getElementById('servicePreviewFrame');
      document.getElementById('previewTitle').textContent = label;
      document.getElementById('previewExtLink').href = url;
      card.style.display = 'block';
      frame.src = url;
      card.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
    }}
    function reloadPreview() {{
      const frame = document.getElementById('servicePreviewFrame');
      if (frame && frame.src) frame.src = frame.src;
    }}
    async function refreshServiceStatuses() {{
      try {{
        const r = await fetch('/api/v1/runs/{rid_esc}/services/status');
        if (!r.ok) return;
        const d = await r.json();
        if (d.run_state) {{
          const rs = document.getElementById('hub-run-state');
          if (rs) {{
            rs.textContent = d.run_state;
            rs.className = 'badge badge-' + d.run_state;
          }}
        }}
        (d.services || []).forEach(s => {{
          const el = document.getElementById('svc-st-' + s.id);
          if (!el) return;
          if (s.status === 'UP') {{
            const lat = (s.latency_ms !== null && s.latency_ms !== undefined) ? ` (${{s.latency_ms}} ms)` : '';
            el.innerHTML = `<span class="badge badge-PASS">ONLINE${{lat}}</span>`;
          }} else if (s.status === 'PLATFORM') {{
            el.innerHTML = `<span class="badge badge-COMPLETED">Centrální</span>`;
          }} else if (s.status === 'STARTING') {{
            el.innerHTML = `<span class="badge badge-RUNNING">Startuje…</span>`;
          }} else if (s.status === 'ENDED') {{
            el.innerHTML = `<span class="badge badge-QUEUED">Ukončeno</span>`;
          }} else {{
            el.innerHTML = `<span class="badge badge-FAIL">Nedostupné</span>`;
          }}
        }});
      }} catch (e) {{}}
    }}
    refreshServiceStatuses();
    setInterval(refreshServiceStatuses, 6000);
    </script>
    """
    return render_shell(f"Živé stránky {rid}", body, projects=projects, users=users)
