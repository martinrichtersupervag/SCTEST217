"""Automatický FAIR Seed pro jádro SCTEST217 i jednotlivé vědecké projekty.

- `seed_core()`: založí kořenovou kolekci `sctest217-root`, sdílenou knihovnu šablon
  `00-templates-code` a základní FAIR šablony (Bronze / Silver / Gold) s QUDT/SOSA IRI.
- `seed_project(project_id, ...)`: pro každý nový projekt (např. `icaros48`) založí
  izolovaný strom kolekcí `proj-<id>` -> `01-bronze`, `02-silver`, `03-gold`.
"""

from __future__ import annotations

import argparse
import re
from typing import Any, Dict, List

from sctest217.kadi.client import KadiTestbedClient


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")


def base_fair_templates() -> List[Dict[str, Any]]:
    return [
        {
            "identifier": "sctest217-tpl-bronze-raw",
            "title": "SCTEST217 – Bronze Surová data (FAIR)",
            "type": "extras",
            "description": "Šablona pro neměnná surová měření s QUDT/SOSA IRI.",
            "data": [
                {"key": "project_id", "type": "str", "value": ""},
                {"key": "sensor_model", "type": "str", "value": ""},
                {"key": "sampling_rate_hz", "type": "float", "value": 0.0, "unit": "Hz"},
                {"key": "temperature_c", "type": "float", "value": 0.0, "unit": "°C"},
                {"key": "is_valid", "type": "bool", "value": True},
                {"key": "export_to_zenodo", "type": "bool", "value": False},
            ],
        },
        {
            "identifier": "sctest217-tpl-silver-analysis",
            "title": "SCTEST217 – Silver Odvozená analýza (FAIR)",
            "type": "extras",
            "description": "Šablona pro vyčištěná data, transformace a analytické notebooky.",
            "data": [
                {"key": "project_id", "type": "str", "value": ""},
                {"key": "method_name", "type": "str", "value": ""},
                {"key": "source_record", "type": "str", "value": ""},
                {"key": "export_to_zenodo", "type": "bool", "value": True},
            ],
        },
        {
            "identifier": "sctest217-tpl-gold-publication",
            "title": "SCTEST217 – Gold Dataset / Publikace (FAIR + DOI)",
            "type": "extras",
            "description": "Šablona pro finální dataset, model a publikační DOI ze Zenodo.",
            "data": [
                {"key": "project_id", "type": "str", "value": ""},
                {"key": "zenodo_doi", "type": "str", "value": ""},
                {"key": "license", "type": "str", "value": "CC-BY-4.0"},
                {"key": "rocrate_sha256", "type": "str", "value": ""},
            ],
        },
    ]


def seed_core(client: KadiTestbedClient) -> Dict[str, Any]:
    """Inicializuje sdílené kořenové kolekce a FAIR šablony SCTEST217 v Kadi4Mat."""
    root = client.ensure_collection(
        identifier="sctest217-root",
        title="SCTEST217 – Scientific Testbed Department K217",
        description="Kořenová kolekce univerzálního vědeckého FAIR testbedu katedry K217.",
        tags=["sctest217", "k217", "fair"],
    )
    tpl_col = client.ensure_collection(
        identifier="00-templates-code",
        title="00 – Sdílené šablony kódu a notebooků",
        description="Znovupoužitelné analytické Jupyter notebooky a skripty napříč projekty.",
        tags=["sctest217", "templates", "notebooks"],
        parent_collection_id=root.id,
    )
    created_templates = []
    for tpl in base_fair_templates():
        enriched_data = client.enrich_extras_with_iri(tpl["data"])
        client.ensure_template(
            identifier=tpl["identifier"],
            title=tpl["title"],
            template_type=tpl["type"],
            data=enriched_data,
            description=tpl["description"],
        )
        created_templates.append(tpl["identifier"])

    return {
        "root_collection": "sctest217-root",
        "templates_collection": "00-templates-code",
        "templates": created_templates,
    }


def seed_project(
    client: KadiTestbedClient,
    project_id: str,
    title: str = "",
    description: str = "",
) -> Dict[str, Any]:
    """Vytvoří izolovanou medailonovou hierarchii kolekcí pro jeden vědecký projekt."""
    slug = slugify(project_id)
    proj_title = title or f"Projekt {project_id}"
    root = client.ensure_collection(
        identifier="sctest217-root",
        title="SCTEST217 – Scientific Testbed Department K217",
        tags=["sctest217", "k217"],
    )
    proj_root_id = f"proj-{slug}"
    proj_root = client.ensure_collection(
        identifier=proj_root_id,
        title=f"Projekt: {proj_title}",
        description=description or f"Vědecký projekt {project_id} spravovaný v SCTEST217.",
        tags=["sctest217", f"project:{slug}"],
        parent_collection_id=root.id,
    )

    layers = [
        (f"{proj_root_id}-00-notebooks", f"{proj_title} – 00 Notebooks (Zdrojové .ipynb šablony)", ["notebooks", f"project:{slug}"]),
        (f"{proj_root_id}-01-bronze", f"{proj_title} – 01 Bronze (Surová data)", ["bronze", f"project:{slug}"]),
        (f"{proj_root_id}-02-silver", f"{proj_title} – 02 Silver (Vyčištěná data & Analýzy)", ["silver", f"project:{slug}"]),
        (f"{proj_root_id}-03-gold", f"{proj_title} – 03 Gold (Datasety, Modely & Publikace)", ["gold", f"project:{slug}"]),
    ]
    created_layers = {}
    for col_id, col_title, col_tags in layers:
        client.ensure_collection(
            identifier=col_id,
            title=col_title,
            tags=col_tags,
            parent_collection_id=proj_root.id,
        )
        created_layers[col_tags[0]] = col_id

    return {
        "project_id": project_id,
        "root_collection": proj_root_id,
        "layers": created_layers,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="FAIR Seed Kadi4Mat pro SCTEST217.")
    parser.add_argument("--core", action="store_true", help="Inicializovat sdílené jádro SCTEST217")
    parser.add_argument("--project", type=str, default="", help="ID projektu k inicializaci (např. icaros48)")
    parser.add_argument("--title", type=str, default="", help="Lidský název projektu")
    parser.add_argument("--description", type=str, default="", help="Popis projektu")
    args = parser.parse_args()

    client = KadiTestbedClient()
    if args.core or not args.project:
        res = seed_core(client)
        print("FAIR Seed SCTEST217 Core OK:", res)
    if args.project:
        res_p = seed_project(client, project_id=args.project, title=args.title, description=args.description)
        print("FAIR Seed SCTEST217 Project OK:", res_p)


if __name__ == "__main__":
    main()
