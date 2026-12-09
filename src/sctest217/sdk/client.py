"""TestbedClient – jednoduché Python SDK pro projekty připojené k SCTEST217.

Použití v libovolném projektu (např. Icaros48 – v projektovém LXC i lokálně na Windows):
    from sctest217 import TestbedClient
    tb = TestbedClient(project_id="icaros48")
    tb.upload_bronze("data/1 C.txt", identifier="icaros48-raw-1c", title="Měření 1 °C")
    pub = tb.publish_to_zenodo(
        title="Icaros48 – Teplotní odezva optického vlákna",
        description="Kalibrovaná časová řada 15 Hz + analýza",
        files=["README_INPUTSIGNAL_TIMING.MD"],
    )
    print("Přidělené testovací DOI:", pub["doi"])
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from sctest217.config import settings
from sctest217.kadi.client import KadiTestbedClient
from sctest217.kadi.project_seed import slugify
from sctest217.zenodo.publisher import ZenodoPublisher


class TestbedClient:
    """Jednotný vstupní bod projektu ke sdílenému jádru SCTEST217."""

    def __init__(
        self,
        project_id: Optional[str] = None,
        kadi_host: Optional[str] = None,
        kadi_pat: Optional[str] = None,
        zenodo_url: Optional[str] = None,
        zenodo_token: Optional[str] = None,
        core_url: Optional[str] = None,
    ) -> None:
        self.project_id = project_id or settings.project_id
        if not self.project_id:
            raise ValueError("Zadej project_id nebo nastav proměnnou prostředí SCTEST217_PROJECT_ID.")
        self.slug = slugify(self.project_id)
        self.core_url = (core_url or settings.core_url).rstrip("/")
        self.kadi = KadiTestbedClient(host=kadi_host, pat=kadi_pat)
        self.zenodo = ZenodoPublisher(base_url=zenodo_url, token=zenodo_token)

    def collection_id(self, layer: str) -> str:
        layer_map = {
            "bronze": f"proj-{self.slug}-01-bronze",
            "silver": f"proj-{self.slug}-02-silver",
            "gold": f"proj-{self.slug}-03-gold",
            "root": f"proj-{self.slug}",
        }
        key = layer.strip().lower()
        if key not in layer_map:
            raise ValueError(f"Neznámá vrstva '{layer}'. Povolené: bronze, silver, gold, root.")
        return layer_map[key]

    def upload_bronze(
        self,
        file_path: Path | str,
        identifier: str,
        title: str,
        extras: Optional[List[Dict[str, Any]]] = None,
        tags: Optional[List[str]] = None,
        description: str = "",
    ) -> Any:
        """Nahraje neměnný surový soubor do vrstvy 01 Bronze daného projektu."""
        meta = [{"key": "project_id", "type": "str", "value": self.project_id}] + (extras or [])
        return self.kadi.create_or_update_record(
            identifier=identifier,
            title=title,
            record_type="bronze_raw",
            extras=meta,
            files=[file_path],
            collection_identifier=self.collection_id("bronze"),
            tags=["bronze", f"project:{self.slug}"] + (tags or []),
            description=description,
            allow_file_overwrite=False,
        )

    def save_silver(
        self,
        file_path: Path | str,
        identifier: str,
        title: str,
        derived_from: Optional[str] = None,
        extras: Optional[List[Dict[str, Any]]] = None,
        tags: Optional[List[str]] = None,
        description: str = "",
    ) -> Any:
        """Uloží vyčištěná/analyzovaná data do 02 Silver a propojí je lineage vazbou."""
        meta = [{"key": "project_id", "type": "str", "value": self.project_id}] + (extras or [])
        rec = self.kadi.create_or_update_record(
            identifier=identifier,
            title=title,
            record_type="silver_analysis",
            extras=meta,
            files=[file_path],
            collection_identifier=self.collection_id("silver"),
            tags=["silver", f"project:{self.slug}"] + (tags or []),
            description=description,
            allow_file_overwrite=True,
        )
        if derived_from:
            self.kadi.link_records(identifier, derived_from, name="is_derived_from")
        return rec

    def publish_to_zenodo(
        self,
        title: str,
        description: str = "",
        files: Optional[List[Path | str]] = None,
        creators: Optional[List[Dict[str, str]]] = None,
        layer: str = "SILVER",
        license_id: str = "CC-BY-4.0",
        notify_core: bool = True,
    ) -> Dict[str, Any]:
        """Odešle datový balíček do lokálního Zenodo Sandboxu a získá testovací DOI."""
        pub = self.zenodo.publish_dataset(
            project_id=self.project_id,
            title=title,
            description=description,
            files=files,
            creators=creators,
            layer=layer,
            license_id=license_id,
        )
        if notify_core:
            try:
                requests.post(
                    f"{self.core_url}/api/v1/publications",
                    json={
                        "project_id": self.project_id,
                        "deposition_id": str(pub["id"]),
                        "doi": pub["doi"],
                        "title": title,
                        "layer": layer,
                        "zenodo_url": f"{self.zenodo.base_url}/records/{pub['id']}",
                    },
                    timeout=5,
                )
            except Exception:
                pass
        return pub
