# TODO – Aktualizace a doplnění video tutoriálů (`docs/tutorials/`)

Kompletní zadání a didaktická koncepce (7 pilířů): viz [../../README_TUTORIALS.MD](../../README_TUTORIALS.MD) a `.agents/skills/tutorials-and-publications/SKILL.md`.

Poznámky ze stavu k **2026-12-26**:

1. **Přegenerovat zastaralá videa (`.mp4` + `.vtt`):**
   - Všechny soubory v `docs/tutorials/videos/` jsou z **9. 12. 2026** (commit `111000d`).
   - Dne **23. 12. 2026** (commit `bc058de`) byly upraveny `build_video.py`, `storyboards/01_sctest217_workflow.yml` a `storyboards/04_jupyter_zpet_do_kadi4mat.yml` (přechod na sdílený `CT 315` a symbolické URL).
   - Úkol: spustit `build_video.py` a přegenerovat minimálně videa `01` a `04` (ideálně všech 5).

2. **Převést zbývající storyboardy na symbolické URL a API překlad ID:**
   - `storyboards/02_kadi4mat_orientace.yml` – stále obsahuje natvrdo `http://192.168.0.240/records/1`.
   - `storyboards/03_kadi4mat_workflow_lineage.yml` – stále obsahuje natvrdo `templates/1`, `records/1` až `records/4`.
   - `storyboards/05_ml_dataset_finetuning.yml` – stále obsahuje natvrdo `records/4`, `collections/6`, `records/5`.
   - Úkol: nahradit `{{ kadi_url }}`, `kadi_record_id`, `kadi_collection_id` obdobně jako v `01` a `04`.

3. **Doplnit tutoriál pro nové dvourežimové RDM workflow:**
   - Registrace projektu přes webové rozhraní `/projects/new` (vč. správy SSH klíčů v `/targets` a TLS).
   - Webový multipart upload `/projects/<id>/upload` do `01-bronze` (`SHA256SUMS.txt` + `ro-crate-metadata.json`).
   - 1-klik spouštění analýz z UI (`POST /ui/projects/<id>/analyze`) a dvojí provenience notebooků (Forgejo `CT 314` + sdílený JupyterLab `CT 315` + Kadi4Mat).
