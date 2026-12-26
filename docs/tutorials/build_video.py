"""Univerzální generátor výukových videí SCTEST217 (Playwright + edge-tts + ffmpeg).

Vylepšená verze v2:
- Automaticky ořízne počáteční bílou načítací obrazovku (`-ss load_trim_s`), takže každá
  scéna začíná rovnou na 100% vykreslené stránce.
- Delší klidná doba zobrazení hotové stránky (+2,0 s po skončení komentáře).
- Výrazné červené orámování s popiskem (`highlight`) pro bod, o kterém se mluví.
- Pomalé, plynulé scrollování (2,2 s) s jasně viditelnou pulzující šipkou na pravém okraji
  (`▼ Posouváme dolů`), aby bylo vždy patrné odkud kam se přechází.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import edge_tts
import yaml
from playwright.sync_api import sync_playwright


def probe_duration_s(media_path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ],
        text=True,
    ).strip()
    return float(out)


def fmt_vtt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, rem = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{rem:03d}"


async def synth_tts(text: str, voice: str, out_mp3: Path) -> None:
    communicate = edge_tts.Communicate(text.strip(), voice=voice, rate="-4%")
    await communicate.save(str(out_mp3))


def create_kadi_storage_state(login_url: str, username: str, password: str, state_path: Path) -> None:
    """Přihlásí se do Kadi4Mat a uloží cookies/session pro všechny scény videa."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1920, "height": 1080})
        page = context.new_page()
        page.set_default_timeout(25000)
        page.goto(login_url, wait_until="networkidle")
        page.fill('input[name="username"]', username)
        page.fill('input[name="password"]', password)
        page.click('input[type="submit"], button[type="submit"]')
        page.wait_for_load_state("networkidle")
        context.storage_state(path=str(state_path))
        context.close()
        browser.close()


_OVERLAY_HELPERS_JS = r"""
() => {
  if (window.__sctest217Helpers) return;
  const style = document.createElement('style');
  style.textContent = `
    @keyframes sc217Pulse {
      0%, 100% { transform: translateY(0); box-shadow: 0 8px 24px rgba(37,99,235,0.45); }
      50% { transform: translateY(8px); box-shadow: 0 12px 30px rgba(37,99,235,0.75); }
    }
    .sc217-highlight-box {
      position: fixed;
      pointer-events: none;
      z-index: 999990;
      border: 4px solid #ef4444;
      border-radius: 10px;
      background: rgba(254, 240, 138, 0.14);
      box-shadow: 0 0 0 6px rgba(239, 68, 68, 0.22);
      transition: all 0.35s ease;
    }
    .sc217-highlight-label {
      position: absolute;
      top: -36px;
      left: 0;
      background: #dc2626;
      color: #ffffff;
      padding: 4px 12px;
      border-radius: 6px;
      font-family: system-ui, sans-serif;
      font-size: 16px;
      font-weight: 700;
      white-space: nowrap;
      box-shadow: 0 4px 12px rgba(0,0,0,0.3);
    }
    .sc217-scroll-indicator {
      position: fixed;
      right: 28px;
      top: 50%;
      transform: translateY(-50%);
      z-index: 999995;
      background: rgba(37, 99, 235, 0.94);
      color: #fff;
      padding: 16px 18px;
      border-radius: 14px;
      font-family: system-ui, sans-serif;
      font-size: 18px;
      font-weight: 700;
      text-align: center;
      display: none;
      animation: sc217Pulse 0.9s infinite ease-in-out;
    }
  `;
  document.head.appendChild(style);

  const ind = document.createElement('div');
  ind.id = 'sc217-scroll-ind';
  ind.className = 'sc217-scroll-indicator';
  document.body.appendChild(ind);

  window.__sctest217Helpers = {
    clearHighlights() {
      document.querySelectorAll('.sc217-highlight-box').forEach(e => e.remove());
    },
    highlight(selector, label) {
      this.clearHighlights();
      const el = document.querySelector(selector);
      if (!el) return false;
      const r = el.getBoundingClientRect();
      if (r.width < 5 || r.height < 5) return false;
      const box = document.createElement('div');
      box.className = 'sc217-highlight-box';
      const pad = 6;
      const top = Math.max(4, r.top - pad);
      const left = Math.max(4, r.left - pad);
      const width = Math.min(window.innerWidth - left - 8, r.width + pad * 2);
      const height = Math.min(window.innerHeight - top - 8, r.height + pad * 2);
      box.style.top = top + 'px';
      box.style.left = left + 'px';
      box.style.width = width + 'px';
      box.style.height = height + 'px';
      if (label) {
        const tag = document.createElement('div');
        tag.className = 'sc217-highlight-label';
        tag.textContent = label;
        if (top < 42) tag.style.top = '6px';
        box.appendChild(tag);
      }
      document.body.appendChild(box);
      return true;
    },
    async slowScrollTo(targetY, durationMs, directionText) {
      this.clearHighlights();
      const startY = window.scrollY;
      const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
      const endY = Math.max(0, Math.min(maxScroll, targetY));
      if (Math.abs(endY - startY) < 15) return;

      const ind = document.getElementById('sc217-scroll-ind');
      const goingDown = endY > startY;
      ind.innerHTML = goingDown
        ? `<div style="font-size:32px;line-height:1;">▼</div><div>${directionText || 'Posouváme dolů'}</div>`
        : `<div style="font-size:32px;line-height:1;">▲</div><div>${directionText || 'Posouváme nahoru'}</div>`;
      ind.style.display = 'block';

      await new Promise(r => setTimeout(r, 450));
      const t0 = performance.now();
      await new Promise(resolve => {
        function step(now) {
          const p = Math.min(1, (now - t0) / durationMs);
          const ease = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
          window.scrollTo(0, startY + (endY - startY) * ease);
          if (p < 1) requestAnimationFrame(step);
          else resolve();
        }
        requestAnimationFrame(step);
      });
      await new Promise(r => setTimeout(r, 450));
      ind.style.display = 'none';
    },
    async slowScrollToSelector(selector, durationMs, directionText) {
      const el = document.querySelector(selector);
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const targetY = window.scrollY + rect.top - 140;
      await this.slowScrollTo(targetY, durationMs, directionText);
    }
  };
}
"""


def record_scene_video(
    url: str,
    title: str,
    duration_s: float,
    actions: List[Dict[str, Any]],
    width: int,
    height: int,
    work_dir: Path,
    storage_state: Optional[Path] = None,
) -> Tuple[Path, float]:
    """Nahraje scénu a vrátí (cesta_k_webm, počet_sekund_načítání_k_oříznutí)."""
    rec_dir = work_dir / "rec"
    rec_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx_kwargs: Dict[str, Any] = {
            "viewport": {"width": width, "height": height},
            "record_video_dir": str(rec_dir),
            "record_video_size": {"width": width, "height": height},
        }
        if storage_state and storage_state.is_file():
            ctx_kwargs["storage_state"] = str(storage_state)

        rec_start = time.monotonic()
        context = browser.new_context(**ctx_kwargs)
        page = context.new_page()
        page.set_default_timeout(25000)

        try:
            page.goto(url, wait_until="networkidle")
        except Exception:
            page.goto(url, wait_until="domcontentloaded")

        # Počkej na úplné dokreslení Vue/JS komponent (žádná bílá obrazovka!)
        page.wait_for_timeout(1600)

        # Zavři případný vestavěný anglický Kadi4Mat Tour modal
        page.evaluate(
            """() => {
                document.querySelectorAll('.shepherd-cancel-icon, .tour-close').forEach(el => el.click());
            }"""
        )
        page.evaluate(_OVERLAY_HELPERS_JS)

        # Spodní informační lišta scény (lower-third)
        page.evaluate(
            """(titleText) => {
                const bar = document.createElement('div');
                bar.id = 'sctest217-banner';
                bar.textContent = titleText;
                Object.assign(bar.style, {
                    position: 'fixed', left: '32px', bottom: '24px', zIndex: '999999',
                    background: 'rgba(15, 23, 42, 0.92)', color: '#ffffff',
                    padding: '13px 22px', borderRadius: '10px',
                    fontFamily: 'system-ui, sans-serif', fontSize: '22px', fontWeight: '600',
                    borderLeft: '6px solid #3b82f6', boxShadow: '0 8px 24px rgba(0,0,0,0.35)'
                });
                document.body.appendChild(bar);
            }""",
            title,
        )
        page.wait_for_timeout(250)

        # Od tohoto okamžiku je stránka 100% vykreslená – předchozí čas načítání ořízneme!
        load_trim_s = max(0.0, time.monotonic() - rec_start)

        # Krátký úvodní klidný záběr na hotovou stránku (1,0 s)
        page.wait_for_timeout(1000)
        elapsed = 1.0

        for act in actions or []:
            if "wait" in act:
                sec = float(act["wait"])
                page.wait_for_timeout(int(sec * 1000))
                elapsed += sec
            elif "highlight" in act:
                spec_h = act["highlight"]
                if isinstance(spec_h, dict):
                    sel = str(spec_h["selector"])
                    lbl = str(spec_h.get("label", ""))
                else:
                    sel = str(spec_h)
                    lbl = ""
                page.evaluate("([s, l]) => window.__sctest217Helpers.highlight(s, l)", [sel, lbl])
                hold = float(act.get("hold", 2.2))
                page.wait_for_timeout(int(hold * 1000))
                elapsed += hold
            elif "scroll_to" in act:
                spec_s = act["scroll_to"]
                if isinstance(spec_s, dict):
                    sel = str(spec_s["selector"])
                    dur_ms = int(float(spec_s.get("duration_s", 2.2)) * 1000)
                    lbl = str(spec_s.get("label", "Posouváme dolů"))
                else:
                    sel = str(spec_s)
                    dur_ms = 2200
                    lbl = "Posouváme dolů"
                page.evaluate(
                    "async ([s, d, l]) => await window.__sctest217Helpers.slowScrollToSelector(s, d, l)",
                    [sel, dur_ms, lbl],
                )
                elapsed += (dur_ms / 1000.0) + 0.9
            elif "scroll_by" in act:
                px = int(act["scroll_by"])
                dur_ms = int(float(act.get("duration_s", 2.2)) * 1000)
                lbl = str(act.get("label", "Posouváme dolů" if px > 0 else "Posouváme nahoru"))
                page.evaluate(
                    "async ([dy, d, l]) => await window.__sctest217Helpers.slowScrollTo(window.scrollY + dy, d, l)",
                    [px, dur_ms, lbl],
                )
                elapsed += (dur_ms / 1000.0) + 0.9
            elif "click" in act:
                sel = str(act["click"])
                try:
                    page.evaluate("([s, l]) => window.__sctest217Helpers.highlight(s, l)", [sel, "Klikáme zde"])
                    page.wait_for_timeout(900)
                    page.locator(sel).first.click(timeout=5000)
                    page.wait_for_load_state("networkidle")
                    page.wait_for_timeout(1200)
                    page.evaluate(_OVERLAY_HELPERS_JS)
                    elapsed += 2.1
                except Exception:
                    pass

        # Delší klidné podržení hotové stránky po skončení komentáře (+2,2 s)
        target_visual_s = duration_s + 2.2
        remaining = max(2.2, target_visual_s - elapsed)
        page.wait_for_timeout(int(remaining * 1000))

        video_obj = page.video
        context.close()
        browser.close()
        return Path(video_obj.path()), load_trim_s


def _resolve_kadi_url(
    url_template: str,
    spec: Dict[str, Any],
    scene: Dict[str, Any],
) -> str:
    """Nahradí {{ core_url }}, {{ kadi_url }}, {{ jupyter_url }} a symbolická Kadi4Mat ID."""
    import json
    import urllib.request

    vars_map = {
        "core_url": os.environ.get("SCTEST217_CORE_URL", spec.get("core_url", "http://192.168.0.241:8501")).rstrip("/"),
        "kadi_url": os.environ.get("SCTEST217_KADI_HOST", spec.get("kadi_url", "http://192.168.0.240")).rstrip("/"),
        "jupyter_url": os.environ.get("SCTEST217_JUPYTER_URL", spec.get("jupyter_url", "http://192.168.0.244:8888")).rstrip("/"),
        "grafana_url": os.environ.get("SCTEST217_GRAFANA_URL", spec.get("grafana_url", "http://192.168.0.242:3000")).rstrip("/"),
        "zenodo_url": os.environ.get("SCTEST217_ZENODO_URL", spec.get("zenodo_url", "http://192.168.0.240:8095")).rstrip("/"),
    }
    url = url_template
    for k, v in vars_map.items():
        url = url.replace("{{" + k + "}}", v).replace("{{ " + k + " }}", v)

    pub_proj = scene.get("latest_pub_project")
    if pub_proj:
        import re as _re
        try:
            html_txt = urllib.request.urlopen(f"{vars_map['core_url']}/publish?project={pub_proj}", timeout=5).read().decode("utf-8", errors="ignore")
            m = _re.search(rf"/publish\?project={_re.escape(str(pub_proj))}&(?:amp;)?pub_id=(\d+)", html_txt)
            if m:
                url = f"{vars_map['core_url']}/publish?project={pub_proj}&pub_id={m.group(1)}"
        except Exception as exc:
            print(f"VAROVÁNÍ: Nelze najít poslední publikaci projektu {pub_proj}: {exc}", flush=True)

    pat = os.environ.get("KADI_PAT", "").strip()
    if pat:
        headers = {"Authorization": f"Bearer {pat}"}
        for kind, key in (("records", "kadi_record_id"), ("collections", "kadi_collection_id")):
            ident = scene.get(key)
            if ident:
                try:
                    req = urllib.request.Request(
                        f"{vars_map['kadi_url']}/api/{kind}/identifier/{ident}",
                        headers=headers,
                    )
                    obj = json.loads(urllib.request.urlopen(req, timeout=5).read())
                    if obj.get("id"):
                        url = f"{vars_map['kadi_url']}/{kind}/{obj['id']}"
                        if scene.get("kadi_tab"):
                            url += f"?tab={scene['kadi_tab']}"
                except Exception as exc:
                    print(f"VAROVÁNÍ: Nelze přeložit {key}={ident}: {exc}", flush=True)
    return url


def build_from_storyboard(storyboard_path: Path) -> Path:
    spec = yaml.safe_load(storyboard_path.read_text(encoding="utf-8"))
    repo_root = storyboard_path.resolve().parents[3]
    out_video = repo_root / spec["output_video"]
    out_video.parent.mkdir(parents=True, exist_ok=True)
    out_vtt = out_video.with_suffix(".vtt")

    voice = spec.get("voice", "cs-CZ-AntoninNeural")
    res = spec.get("resolution", "1920x1080")
    width, height = [int(x) for x in res.lower().split("x")]

    scene_clips: List[Path] = []
    vtt_cues: List[str] = ["WEBVTT", ""]
    cursor_s = 0.0

    with tempfile.TemporaryDirectory(prefix="sctest217_vid_") as tmp:
        tmp_dir = Path(tmp)

        storage_state: Optional[Path] = None
        if spec.get("kadi_login_url"):
            k_user = os.environ.get("KADI_USER", "").strip()
            k_pass = os.environ.get("KADI_PASS", "").strip()
            if k_user and k_pass:
                storage_state = tmp_dir / "kadi_state.json"
                print(f"Přihlašuji Playwright do Kadi4Mat jako '{k_user}'...", flush=True)
                create_kadi_storage_state(spec["kadi_login_url"], k_user, k_pass, storage_state)

        for idx, scene in enumerate(spec.get("scenes", []), 1):
            sid = scene.get("id", f"scene_{idx:02d}")
            title = scene.get("title", sid)
            url = _resolve_kadi_url(str(scene.get("url", "")), spec, scene)
            narration = " ".join(str(scene["narration"]).split())
            print(f"[{idx}/{len(spec['scenes'])}] Scéna '{sid}': hlas + záznam {url}", flush=True)

            s_dir = tmp_dir / sid
            s_dir.mkdir(parents=True, exist_ok=True)
            mp3_path = s_dir / "voice.mp3"
            asyncio.run(synth_tts(narration, voice, mp3_path))
            audio_dur = probe_duration_s(mp3_path)

            raw_webm, load_trim_s = record_scene_video(
                url=url,
                title=title,
                duration_s=audio_dur,
                actions=scene.get("actions", []),
                width=width,
                height=height,
                work_dir=s_dir,
                storage_state=storage_state,
            )

            # Audio začne po 0,4 s (aby divák nejprve klidně viděl stránku) a po komentáři zůstane +2,0 s tichý dojezd
            audio_delay_ms = 400
            target_dur = audio_dur + 2.4
            clip_mp4 = s_dir / f"{sid}.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-ss",
                    f"{load_trim_s:.3f}",
                    "-i",
                    str(raw_webm),
                    "-i",
                    str(mp3_path),
                    "-vf",
                    f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,tpad=stop_mode=clone:stop_duration=4",
                    "-af",
                    f"adelay={audio_delay_ms}|{audio_delay_ms},apad=pad_dur=3",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-pix_fmt",
                    "yuv420p",
                    "-r",
                    "25",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-t",
                    f"{target_dur:.3f}",
                    str(clip_mp4),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            scene_clips.append(clip_mp4)

            vtt_cues.append(f"{fmt_vtt_time(cursor_s + 0.4)} --> {fmt_vtt_time(cursor_s + 0.4 + audio_dur)}")
            vtt_cues.append(narration)
            vtt_cues.append("")
            cursor_s += target_dur

        concat_list = tmp_dir / "concat.txt"
        concat_list.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in scene_clips) + "\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(out_video),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    out_vtt.write_text("\n".join(vtt_cues), encoding="utf-8")
    total_dur = probe_duration_s(out_video)
    size_mb = out_video.stat().st_size / (1024 * 1024)
    print(f"HOTOVO: {out_video} ({size_mb:.2f} MB, délka {total_dur:.1f} s) + titulky {out_vtt.name}", flush=True)
    return out_video


def main() -> None:
    parser = argparse.ArgumentParser(description="Generátor výukových videí SCTEST217")
    parser.add_argument("storyboard", type=Path, help="Cesta k YAML scénáři")
    args = parser.parse_args()
    build_from_storyboard(args.storyboard)


if __name__ == "__main__":
    main()
