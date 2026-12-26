"""Klientský publisher pro lokální Zenodo Sandbox (:8095) a testovací DOI."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from sctest217.config import settings


class ZenodoPublisher:
    """Odešle metadata + soubory (vč. RO-Crate) do lokálního Zenodo Sandboxu a získá DOI."""

    def __init__(self, base_url: Optional[str] = None, token: Optional[str] = None) -> None:
        self.base_url = (base_url or settings.zenodo_url).rstrip("/")
        self.token = token or settings.zenodo_token

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def health(self) -> Dict[str, Any]:
        resp = requests.get(f"{self.base_url}/health", timeout=5)
        resp.raise_for_status()
        return resp.json()

    def publish_dataset(
        self,
        project_id: str,
        title: str,
        description: str = "",
        files: Optional[List[Path | str]] = None,
        creators: Optional[List[Dict[str, str]]] = None,
        layer: str = "SILVER",
        license_id: str = "CC-BY-4.0",
        keywords: Optional[List[str]] = None,
        upload_type: str = "dataset",
        version: str = "1.0",
        lineage_records: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Kompletní 3-krokový publikační tok: create draft -> upload files -> publish (DOI)."""
        payload = {
            "metadata": {
                "project_id": project_id,
                "title": title,
                "upload_type": upload_type,
                "version": version,
                "description": description,
                "creators": creators or [{"name": "Department K217", "affiliation": "UNOB"}],
                "license": license_id,
                "layer": layer,
                "keywords": keywords or ["SCTEST217", "K217", project_id],
                "lineage_records": lineage_records or [],
            }
        }
        r_create = requests.post(
            f"{self.base_url}/api/deposit/depositions",
            json=payload,
            headers=self._headers(),
            timeout=15,
        )
        r_create.raise_for_status()
        dep = r_create.json()
        dep_id = dep["id"]

        for file_path in files or []:
            p = Path(file_path)
            if not p.is_file():
                continue
            headers = {**self._headers(), "X-Filename": p.name}
            r_up = requests.post(
                f"{self.base_url}/api/deposit/depositions/{dep_id}/files?filename={p.name}",
                data=p.read_bytes(),
                headers=headers,
                timeout=30,
            )
            r_up.raise_for_status()

        r_pub = requests.post(
            f"{self.base_url}/api/deposit/depositions/{dep_id}/actions/publish",
            headers=self._headers(),
            timeout=15,
        )
        r_pub.raise_for_status()
        return r_pub.json()
