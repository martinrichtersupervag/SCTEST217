"""Škálovatelný výukový portál SCTEST217 (katalog lekcí, české návody, HTML5 video)."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


def get_tutorials_dir() -> Path:
    env_dir = os.environ.get("SCTEST217_TUTORIALS_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    # Výchozí cesta relativně k repozitáři (/opt/sctest217/src/docs/tutorials)
    return Path(__file__).resolve().parents[3] / "docs" / "tutorials"


def load_catalog() -> Dict[str, Any]:
    cat_path = get_tutorials_dir() / "catalog.json"
    if not cat_path.is_file():
        return {"title": "Výukový portál SCTEST217", "subtitle": "", "modules": []}
    return json.loads(cat_path.read_text(encoding="utf-8"))


def video_exists(filename: str) -> bool:
    if not filename:
        return False
    return (get_tutorials_dir() / "videos" / Path(filename).name).is_file()


def vtt_for_video(filename: str) -> Optional[str]:
    if not filename:
        return None
    vtt_name = Path(filename).with_suffix(".vtt").name
    if (get_tutorials_dir() / "videos" / vtt_name).is_file():
        return vtt_name
    return None


_BASE_STYLE = """
body{font-family:system-ui,-apple-system,sans-serif;max-width:1150px;margin:2rem auto;padding:0 1rem;color:#0f172a;line-height:1.55;}
.nav{margin-bottom:1.5rem;display:flex;gap:10px;flex-wrap:wrap;}
.nav a{padding:7px 13px;background:#0f172a;color:#fff;text-decoration:none;border-radius:6px;font-size:0.92rem;}
.nav a.sec{background:#334155;}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:16px;margin-top:1.2rem;}
.card{background:#f8fafc;border:1px solid #cbd5e1;border-radius:10px;padding:1.1rem 1.25rem;display:flex;flex-direction:column;justify-content:space-between;}
.card h3{margin:0.35rem 0 0.5rem;font-size:1.08rem;}
.card p{margin:0 0 0.9rem;color:#334155;font-size:0.93rem;}
.meta{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:0.82rem;}
.badge{padding:2px 8px;border-radius:999px;font-weight:600;}
.b-cat{background:#e2e8f0;color:#1e293b;}
.b-vid{background:#dcfce7;color:#166534;}
.b-txt{background:#dbeafe;color:#1e40af;}
.b-plan{background:#fef3c7;color:#92400e;}
.btn{display:inline-block;padding:7px 13px;background:#2563eb;color:#fff;text-decoration:none;border-radius:6px;font-weight:600;font-size:0.9rem;}
.btn:hover{background:#1d4ed8;}
.step{background:#f8fafc;border-left:4px solid #2563eb;padding:0.9rem 1.1rem;margin:0.9rem 0;border-radius:0 8px 8px 0;}
.step h3{margin:0 0 0.35rem;font-size:1.02rem;}
pre{background:#0f172a;color:#e2e8f0;padding:1rem;border-radius:8px;overflow-x:auto;font-size:0.88rem;}
video{width:100%;max-height:560px;border-radius:10px;background:#000;margin:1rem 0;}
"""


def render_tutorials_index(
    kadi_host: str,
    zenodo_url: str,
    projects: Optional[list] = None,
    users: Optional[list] = None,
) -> str:
    from sctest217.core_server.ui_layout import render_shell

    cat = load_catalog()
    cards = []
    for mod in cat.get("modules", []):
        has_vid = video_exists(mod.get("video_file", ""))
        if has_vid:
            status_badge = '<span class="badge b-vid">🎬 Video + návod</span>'
        elif mod.get("status") == "guide_ready":
            status_badge = '<span class="badge b-txt">📝 Návod (video se chystá)</span>'
        else:
            status_badge = '<span class="badge b-plan">🗓️ Plánovaná lekce</span>'

        cards.append(
            f"""<div class="card" style="margin:0;display:flex;flex-direction:column;justify-content:space-between;">
              <div>
                <div class="meta">
                  <span class="badge" style="background:#e2e8f0;color:#1e293b;">Lekce {html.escape(mod['number'])} • {html.escape(mod.get('category',''))}</span>
                  {status_badge}
                  <span style="color:#64748b;font-size:0.82rem;">{html.escape(mod.get('duration',''))}</span>
                </div>
                <h3 style="margin:0.45rem 0;">{html.escape(mod['title'])}</h3>
                <p style="margin:0 0 0.9rem;color:#334155;font-size:0.9rem;">{html.escape(mod.get('summary',''))}</p>
              </div>
              <div><a class="btn small" href="/tutorials/{html.escape(mod['id'])}">Otevřít lekci →</a></div>
            </div>"""
        )

    cards_html = "\n".join(cards) or "<p>Katalog lekcí je zatím prázdný.</p>"
    body = f"""
    <h1>📚 {html.escape(cat.get('title', 'Výukový portál SCTEST217'))}</h1>
    <p style="color:#475569;margin-top:-0.35rem;">{html.escape(cat.get('subtitle', ''))}</p>
    <div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(330px,1fr));margin-top:1rem;">{cards_html}</div>
    """
    return render_shell("Výukový portál", body, projects=projects, users=users, extra_head=f"<style>.b-vid{{background:#dcfce7;color:#166534;}}.b-txt{{background:#dbeafe;color:#1e40af;}}.b-plan{{background:#fef3c7;color:#92400e;}}</style>")


def render_tutorial_detail(
    module_id: str,
    kadi_host: str,
    zenodo_url: str,
    projects: Optional[list] = None,
    users: Optional[list] = None,
) -> Optional[str]:
    from sctest217.core_server.ui_layout import render_shell

    cat = load_catalog()
    modules = cat.get("modules", [])
    idx = next((i for i, m in enumerate(modules) if m.get("id") == module_id), None)
    if idx is None:
        return None
    mod = modules[idx]

    vid_file = mod.get("video_file", "")
    if video_exists(vid_file):
        vtt = vtt_for_video(vid_file)
        track_html = (
            f'<track label="Čeština" kind="subtitles" srclang="cs" src="/tutorials/media/{html.escape(vtt)}">'
            if vtt
            else ""
        )
        video_block = (
            f'<video controls preload="metadata" style="width:100%;max-height:560px;border-radius:10px;background:#000;margin:1rem 0;">'
            f'<source src="/tutorials/media/{html.escape(vid_file)}" type="video/mp4">'
            f"{track_html}Váš prohlížeč nepodporuje HTML5 video.</video>"
        )
    else:
        video_block = (
            '<div class="card" style="background:#fffbeb;border-color:#fde68a;margin:1rem 0;">'
            "<b>🎬 Výukové video pro tuto lekci se připravuje.</b> "
            f"Jakmile bude vygenerován soubor <code>docs/tutorials/videos/{html.escape(vid_file)}</code>, "
            "přehrávač se zde automaticky zobrazí. Níže najdeš kompletní textový postup.</div>"
        )

    steps_html = "\n".join(
        f'<div class="card" style="border-left:4px solid #0d9488;padding:0.85rem 1.05rem;">'
        f'<h3 style="margin:0 0 0.3rem;font-size:1rem;">{html.escape(s["heading"])}</h3>'
        f'<p style="margin:0;color:#334155;">{html.escape(s["text"])}</p></div>'
        for s in mod.get("steps", [])
    )
    code_html = (
        f'<h2>Ukázkový kód / příkaz</h2><pre style="background:#0f172a;color:#e2e8f0;padding:1rem;border-radius:8px;overflow-x:auto;font-size:0.86rem;"><code>{html.escape(mod["code_example"])}</code></pre>'
        if mod.get("code_example")
        else ""
    )

    prev_link = (
        f'<a class="btn secondary" href="/tutorials/{html.escape(modules[idx-1]["id"])}">← Lekce {html.escape(modules[idx-1]["number"])}</a>'
        if idx > 0
        else ""
    )
    next_link = (
        f'<a class="btn" href="/tutorials/{html.escape(modules[idx+1]["id"])}">Lekce {html.escape(modules[idx+1]["number"])} →</a>'
        if idx + 1 < len(modules)
        else ""
    )

    body = f"""
    <div style="margin-bottom:0.8rem;"><a class="btn secondary small" href="/tutorials">← Všechny výukové lekce</a></div>
    <div style="display:flex;gap:8px;align-items:center;font-size:0.84rem;color:#64748b;">
      <span class="badge" style="background:#e2e8f0;color:#1e293b;">Lekce {html.escape(mod['number'])} • {html.escape(mod.get('category',''))}</span>
      <span>Délka: {html.escape(mod.get('duration',''))}</span>
    </div>
    <h1 style="margin-top:0.4rem;">{html.escape(mod['title'])}</h1>
    <p style="color:#334155;">{html.escape(mod.get('summary',''))}</p>
    {video_block}
    <h2>Postup krok za krokem</h2>
    {steps_html}
    {code_html}
    <div style="margin-top:1.5rem;display:flex;justify-content:space-between;">
      <div>{prev_link}</div><div>{next_link}</div>
    </div>
    """
    return render_shell(f"Lekce {mod['number']}: {mod['title']}", body, projects=projects, users=users)


def resolve_media_file(filename: str) -> Optional[Tuple[Path, str]]:
    safe = Path(filename).name
    path = get_tutorials_dir() / "videos" / safe
    if not path.is_file():
        return None
    ext = path.suffix.lower()
    ctype = {".mp4": "video/mp4", ".webm": "video/webm", ".vtt": "text/vtt; charset=utf-8"}.get(
        ext, "application/octet-stream"
    )
    return path, ctype
