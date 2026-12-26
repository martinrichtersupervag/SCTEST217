# TODO – Aktualizace a doplnění video tutoriálů (`docs/tutorials/`)

Kompletní zadání a didaktická koncepce (7 pilířů): viz [../../README_TUTORIALS.MD](../../README_TUTORIALS.MD) a `.agents/skills/tutorials-and-publications/SKILL.md`.

## Stav k 2026-12-26
- [x] Přepsány scénáře `01`–`05` a přidány nové scénáře `06` (Zenodo Sandbox DOI + citace) a `07` (GitHub.com release + citace).
- [x] Všechny storyboardy převedeny na symbolické URL (`{{ core_url }}`, `{{ kadi_url }}`, `{{ jupyter_url }}`) a `kadi_record_id` / `kadi_collection_id`.
- [x] Aktualizován `catalog.json` a nasazen na Core `CT 312`.
- [x] Vygenerováno všech 7 videí (`.mp4` + `.vtt`) v `docs/tutorials/videos/`.

## Volitelné doplnění
- [ ] Až budou na `CT 311` (`192.168.0.240`) vytvořeny konkrétní záznamy `icaros48-raw-1c`, `icaros48-silver-1c`, `icaros48-raw-35c-invalid`, `icaros48-gold-ml-preset-v1` a `icaros48-gold-kalibrace-v1` (při dnešním renderu vracelo Kadi4Mat API `404`, takže `build_video.py` použil fallback `/records`), přegenerovat videa `02`–`06`.
- [ ] Přidat podporu `{{ zenodo_url }}` do `build_video.py`, pokud se Zenodo Sandbox přesune na jiného hosta než `{{ kadi_url }}:8095`.
