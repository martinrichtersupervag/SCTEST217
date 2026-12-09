"""Univerzální generátor výukových videí SCTEST217 (Playwright + edge-tts + ffmpeg).

Podporuje:
- automatické přihlášení do Kadi4Mat (přes proměnné prostředí KADI_USER / KADI_PASS),
- akce ve scénáři: `wait`, `scroll_to`, `click`, `highlight` (červené zvýraznění prvku),
- český neurální hlas (`edge-tts`) + časované titulky `.vtt` + H.264/AAC `.mp4` (1920x1080).

Použití na CT 312:
    /opt/sctest217/.venv/bin/python docs/tutorials/build_video.py docs/tutorials/storyboards/02_kadi4mat_orientace.yml
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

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
    communicate = edge_tts.Communicate(text.strip(), voice=voice, rate="+0%")
    await communicate.save(str(out_mp3))


def create_kadi_storage_state(login_url: str, username: str, password: str, state_path: Path) -> None:
    """Přihlásí se do Kadi4Mat a uloží cookies/session pro všechny scény videa."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1920, "height": 1080})
        page = context.new_page()
        page.set_default_timeout(20000)
        page.goto(login_url, wait_until="networkidle")
        page.fill('input[name="username"]', username)
        page.fill('input[name="password"]', password)
        page.click('input[type="submit"], button[type="submit"]')
        page.wait_for_load_state("networkidle")
        context.storage_state(path=str(state_path))
        context.close()
        browser.close()


def record_scene_video(
    url: str,
    title: str,
    duration_s: float,
    actions: List[Dict[str, Any]],
    width: int,
    height: int,
    work_dir: Path,
    storage_state: Optional[Path] = None,
) -> Path:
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
        context = browser.new_context(**ctx_kwargs)
        page = context.new_page()
        page.set_default_timeout(20000)
        try:
            page.goto(url, wait_until="networkidle")
        except Exception:
            page.goto(url, wait_until="domcontentloaded")

        # Zavři případný vestavěný anglický Kadi4Mat Tour modal, pokud by vyskočil
        page.evaluate(
            """() => {
                document.querySelectorAll('.shepherd-cancel-icon, .tour-close').forEach(el => el.click());
            }"""
        )

        # Spodní informační lišta scény (lower-third)
        page.evaluate(
            """(titleText) => {
                const bar = document.createElement('div');
                bar.id = 'sctest217-banner';
                bar.textContent = titleText;
                Object.assign(bar.style, {
                    position: 'fixed', left: '32px', bottom: '28px', zIndex: '999999',
                    background: 'rgba(15, 23, 42, 0.92)', color: '#ffffff',
                    padding: '14px 24px', borderRadius: '10px',
                    fontFamily: 'system-ui, sans-serif', fontSize: '24px', fontWeight: '600',
                    borderLeft: '6px solid #3b82f6', boxShadow: '0 8px 24px rgba(0,0,0,0.35)'
                });
                document.body.appendChild(bar);
            }""",
            title,
        )

        elapsed = 0.0
        for act in actions or []:
            if "wait" in act:
                sec = float(act["wait"])
                page.wait_for_timeout(int(sec * 1000))
                elapsed += sec
            elif "scroll_to" in act:
                sel = str(act["scroll_to"])
                page.evaluate(
                    """(s) => {
                        const el = document.querySelector(s);
                        if (el) el.scrollIntoView({behavior: 'smooth', block: 'center'});
                    }""",
                    sel,
                )
                page.wait_for_timeout(1200)
                elapsed += 1.2
            elif "highlight" in act:
                sel = str(act["highlight"])
                page.evaluate(
                    """(s) => {
                        const el = document.querySelector(s);
                        if (el) {
                            el.scrollIntoView({behavior: 'smooth', block: 'center'});
                            el.style.outline = '4px solid #ef4444';
                            el.style.outlineOffset = '4px';
                            el.style.borderRadius = '6px';
                        }
                    }""",
                    sel,
                )
                page.wait_for_timeout(1200)
                elapsed += 1.2
            elif "click" in act:
                sel = str(act["click"])
                try:
                    page.locator(sel).first.click(timeout=5000)
                    page.wait_for_load_state("networkidle")
                except Exception:
                    pass
                page.wait_for_timeout(1200)
                elapsed += 1.2

        remaining = max(1.0, duration_s - elapsed + 0.8)
        page.wait_for_timeout(int(remaining * 1000))

        video_obj = page.video
        context.close()
        browser.close()
        return Path(video_obj.path())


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
                print(f"Přihlašuji Playwright do Kadi4Mat jako '{k_user}'...")
                create_kadi_storage_state(spec["kadi_login_url"], k_user, k_pass, storage_state)

        for idx, scene in enumerate(spec.get("scenes", []), 1):
            sid = scene.get("id", f"scene_{idx:02d}")
            title = scene.get("title", sid)
            url = scene["url"]
            narration = " ".join(str(scene["narration"]).split())
            print(f"[{idx}/{len(spec['scenes'])}] Scéna '{sid}': generuji hlas + záznam {url}")

            s_dir = tmp_dir / sid
            s_dir.mkdir(parents=True, exist_ok=True)
            mp3_path = s_dir / "voice.mp3"
            asyncio.run(synth_tts(narration, voice, mp3_path))
            audio_dur = probe_duration_s(mp3_path)

            raw_webm = record_scene_video(
                url=url,
                title=title,
                duration_s=audio_dur,
                actions=scene.get("actions", []),
                width=width,
                height=height,
                work_dir=s_dir,
                storage_state=storage_state,
            )

            clip_mp4 = s_dir / f"{sid}.mp4"
            target_dur = audio_dur + 0.6
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(raw_webm),
                    "-i",
                    str(mp3_path),
                    "-vf",
                    f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,tpad=stop_mode=clone:stop_duration=3",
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

            vtt_cues.append(f"{fmt_vtt_time(cursor_s)} --> {fmt_vtt_time(cursor_s + audio_dur)}")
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
    print(f"HOTOVO: {out_video} ({size_mb:.2f} MB, délka {total_dur:.1f} s) + titulky {out_vtt.name}")
    return out_video


def main() -> None:
    parser = argparse.ArgumentParser(description="Generátor výukových videí SCTEST217")
    parser.add_argument("storyboard", type=Path, help="Cesta k YAML scénáři")
    args = parser.parse_args()
    build_from_storyboard(args.storyboard)


if __name__ == "__main__":
    main()
