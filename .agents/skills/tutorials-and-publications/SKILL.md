---
name: tutorials-and-publications
description: >-
  Use when designing, editing, or regenerating SCTEST217 video tutorials
  (docs/tutorials/build_video.py, storyboards, catalog.json) or documenting
  the scientific evidence chain (Kadi4Mat medallion layers, JupyterLab
  analysis, Zenodo DOI, and GitHub citation).
---

# SCTEST217 Tutorials & Scientific Publication Workflow

Full requirements live in `README_TUTORIALS.MD` and pending technical tasks in `docs/tutorials/TODO.md`.

## Pedagogical Principles (Do not teach only "where to click")
Every tutorial redesign must cover the scientific reasoning and evidence chain, not just basic UI clicks:

1. **Keep and modernize the original instructional videos** – update them to match the current architecture (shared `CT 315` JupyterLab, symbolic URLs/IDs, regenerated `.mp4`/`.vtt`).
2. **Explain the 3 Kadi4Mat medallion layers and their purpose** – `01-bronze` (immutable raw data, `SHA256SUMS.txt`, `ro-crate-metadata.json`), `02-silver` (cleaned/processed data with `is_derived_from` lineage), `03-gold` (curated final outputs ready for publication).
3. **`bronze`/`silver` as measurement evidence** – explain how they serve as verifiable proof for the **Results** and **Discussion** sections of scientific papers.
4. **JupyterLab end-to-end analysis loop** – load data from Kadi4Mat via `TestbedClient` (`list_records()`, `fetch_record()`), perform mathematical/statistical analysis, and save results back (`save_silver()` / `save_gold()`) with executed `.ipynb`, `.html` report, `git_commit_sha`, and `is_derived_from`.
5. **`gold` as the basis for *Conclusion*** – show how curated, reproducible gold outputs support paper conclusions.
6. **Publishing data to Zenodo & citing it** – concrete walkthrough on the local Zenodo Sandbox (`http://192.168.0.240:8095`), issuing a DOI, and showing how to cite that dataset DOI in a paper.
7. **Publishing the tested repository on GitHub.com & citing it** – tagging/releasing a specific commit SHA on `github.com` and showing how to cite the repository/release alongside the dataset DOI in a paper.

## Technical Rules for `docs/tutorials/`
- **Never hardcode numeric Kadi4Mat IDs or host IPs in storyboards.** Use symbolic templates (`{{ core_url }}`, `{{ kadi_url }}`, `{{ jupyter_url }}`, `{{ zenodo_url }}`) and `kadi_record_id` / `kadi_collection_id` resolved dynamically by `docs/tutorials/build_video.py`.
- Keep `docs/tutorials/catalog.json` synchronized with any added, renamed, or updated storyboards and videos.
- When `build_video.py` or a storyboard changes, regenerate the affected `.mp4` and `.vtt` files in `docs/tutorials/videos/`.
- Follow the Git workflow rule in `AGENTS.md`: edit locally, commit and push; never patch files directly on servers.
