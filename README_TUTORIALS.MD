# README_TUTORIALS – Koncepce a zadání pro přepracování výukových videí `SCTEST217`

Tento dokument definuje novou **didaktickou a obsahovou koncepci** všech tutoriálů v `docs/tutorials/`. Nejde jen o „jak se kliká myší v programu“ (základní postupy), ale o pochopení **celého vědeckého, důkazního a publikačního řetězce** nad systémem `SCTEST217` / Kadi4Mat / JupyterLab / Zenodo / GitHub.

---

## 1. Požadavky na obsah a logiku tutoriálů (7 pilířů)

1. **Zachování a modernizace původních výukových videí**
   - Původní čistě výuková videa zůstanou zachována, ale musí se upravit podle technických návrhů (přechod na sdílený `CT 315`, odstranění natvrdo zadrátovaných URL a číselných ID, přegenerování zastaralých `.mp4` / `.vtt`).

2. **Tři vrstvy v Kadi4Mat (medailonová architektura) a jejich smysl**
   - Vysvětlit účel, pravidla neměnnosti a přechod mezi vrstvami:
     - `01-bronze` – surová, neměnná vstupní data z měření (`SHA256SUMS.txt`, `ro-crate-metadata.json`).
     - `02-silver` – očištěná, validovaná a zpracovaná data s datovou linií (`is_derived_from`).
     - `03-gold` – finální, kurátorované výstupy, souhrnné tabulky/grafy a publikační balíčky připravené k citování.

3. **Vrstvy `bronze` a `silver` jako důkaz měření (podklad pro *Results* a *Discussion*)**
   - Ukázat, jak data v `01-bronze` a `02-silver` fungují jako ověřitelný důkaz průběhu měření a zpracování a přímo tvoří podklad pro kapitoly **Results** a **Discussion** ve vědeckých článcích.

4. **Jupyter notebook: načtení dat z Kadi4Mat → matematická analýza → uložení zpět**
   - Ukázat kompletní reprodukovatelný postup v JupyterLab (`CT 315`):
     - načtení dat z Kadi4Mat databáze přes `TestbedClient` (`list_records()`, `fetch_record()`),
     - provedení matematické/statistické analýzy a vizualizace,
     - uložení výsledku zpět do Kadi4Mat (`save_silver()` / `save_gold()`) včetně vyhodnoceného `.ipynb`, `.html` reportu, `git_commit_sha` a vazby `is_derived_from`.

5. **Vrstva `gold` jako podklad pro *Conclusion***
   - Vysvětlit roli vrstvy `03-gold` jako zhuštěného, reprodukovatelného a ověřeného výsledku, který přímo podpírá závěry (**Conclusion**) vědeckého článku.

6. **Zveřejnění dat do Zenodo a citování v článku**
   - Konkrétní průchod nad naší lokální testovací instancí Zenodo Sandbox (`http://192.168.0.240:8095` / `{{ zenodo_url }}`).
   - Ukázat proces vydání DOI, kontrolu metadat a přesný příklad, jak výsledný odkaz / DOI **citovat ve vědeckém článku** (včetně BibTeX / textové citace).

7. **Zveřejnění testovaného repozitáře na GitHub.com a citování v článku**
   - Jak zveřejnit (nebo označit release/tag/commit SHA) testovaný repozitář na `github.com` (např. propojení na konkrétní verzi kódu / monorepa).
   - Jak výsledný odkaz na repozitář a konkrétní commit/release **citovat ve vědeckém článku** (včetně reproducibility statementu a propojení na dataset DOI).

---

## 2. Technické úkoly navazující na audit (`2026-12-26`)

Viz také [docs/tutorials/TODO.md](docs/tutorials/TODO.md):

- **Přegenerovat zastaralá videa** (`docs/tutorials/videos/*.mp4` a `*.vtt` jsou z 9. 12. 2026, zatímco `build_video.py`, `01_sctest217_workflow.yml` a `04_jupyter_zpet_do_kadi4mat.yml` byly změněny 23. 12. 2026).
- **Odstranit tvrdě zadrátované URL a číselná ID** ve storyboardech:
  - `02_kadi4mat_orientace.yml` (`records/1`)
  - `03_kadi4mat_workflow_lineage.yml` (`templates/1`, `records/1`–`4`)
  - `05_ml_dataset_finetuning.yml` (`records/4`, `collections/6`, `records/5`)
  - Používat symbolické šablony (`{{ core_url }}`, `{{ kadi_url }}`, `{{ jupyter_url }}`, `{{ zenodo_url }}`) a API překlad (`kadi_record_id`, `kadi_collection_id`).
- **Doplnit nové workflow v UI:** `/projects/new` (vč. správy SSH klíčů v `/targets` a TLS), `/projects/<id>/upload`, 1-klik spouštěč `POST /ui/projects/<id>/analyze`, dvojí provenience notebooků (Forgejo `CT 314` + `CT 315` + Kadi4Mat).

---

## 3. Související soubory
- Generátor videí: `docs/tutorials/build_video.py`
- Katalog tutoriálů pro web `/tutorials`: `docs/tutorials/catalog.json`
- Storyboardy: `docs/tutorials/storyboards/*.yml`
- Vygenerovaná videa a titulky: `docs/tutorials/videos/*.mp4`, `*.vtt`
- Agent skill: `.agents/skills/tutorials-and-publications/SKILL.md`
