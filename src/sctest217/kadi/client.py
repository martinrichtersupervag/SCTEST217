"""Kadi4Mat 100% FAIR RDM klient pro SCTEST217 (multi-project)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from sctest217.config import settings

logger = logging.getLogger(__name__)


def load_ontologies() -> Dict[str, Any]:
    """Načte mapování QUDT a SOSA/SSN IRI z ontologies.json."""
    ont_path = Path(__file__).parent / "ontologies.json"
    with ont_path.open("r", encoding="utf-8") as f:
        return json.load(f)


class KadiTestbedClient:
    """Abstrakce nad kadi-apy s automatickým IRI obohacením a lineage vazbami."""

    def __init__(
        self,
        host: Optional[str] = None,
        pat: Optional[str] = None,
        verify_ssl: Optional[bool] = None,
    ) -> None:
        self.host = (host or settings.kadi_host).rstrip("/")
        self.pat = pat or settings.kadi_pat
        self.verify_ssl = verify_ssl if verify_ssl is not None else settings.kadi_verify_ssl
        self.ontologies = load_ontologies()
        self._manager = None

    @property
    def manager(self) -> Any:
        if self._manager is None:
            from kadi_apy import KadiManager

            self._manager = KadiManager(
                host=self.host,
                pat=self.pat,
                verify=self.verify_ssl,
            )
        return self._manager

    def enrich_extras_with_iri(self, extras: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Automaticky doplní QUDT a SOSA/SSN IRI odkazy a jednotky."""
        quantities = self.ontologies.get("quantities", {})
        sosa_props = self.ontologies.get("sosa_properties", {})
        enriched: List[Dict[str, Any]] = []

        for item in extras:
            entry = dict(item)
            key = entry.get("key", "")
            if key in quantities:
                q_def = quantities[key]
                entry.setdefault("term", q_def["term_iri"])
                if q_def.get("unit") and entry.get("type") in ("float", "int"):
                    entry.setdefault("unit", q_def["unit"])
            elif key in sosa_props:
                entry.setdefault("term", sosa_props[key]["term_iri"])

            if entry.get("type") == "dict" and isinstance(entry.get("value"), list):
                entry["value"] = self.enrich_extras_with_iri(entry["value"])
            enriched.append(entry)

        return enriched

    def ensure_collection(
        self,
        identifier: str,
        title: str,
        description: str = "",
        tags: Optional[List[str]] = None,
        parent_collection_id: Optional[int] = None,
        visibility: str = "private",
    ) -> Any:
        try:
            col = self.manager.collection(identifier=identifier, create=False)
        except Exception:
            col = self.manager.collection(
                identifier=identifier,
                title=title,
                description=description,
                visibility=visibility,
                create=True,
            )

        for tag in tags or []:
            try:
                col.add_tag(tag)
            except Exception:
                pass

        if parent_collection_id is not None:
            try:
                self.manager.session.post(
                    f"{self.host}/api/collections/{parent_collection_id}/collections",
                    json={"id": col.id},
                )
            except Exception:
                pass

        return col

    def ensure_template(
        self,
        identifier: str,
        title: str,
        template_type: str,
        data: Any,
        description: str = "",
    ) -> Any:
        try:
            return self.manager.template(identifier=identifier, create=False)
        except Exception:
            return self.manager.template(
                identifier=identifier,
                title=title,
                type=template_type,
                data=data,
                description=description,
                create=True,
            )

    def create_or_update_record(
        self,
        identifier: str,
        title: str,
        record_type: str,
        extras: Optional[List[Dict[str, Any]]] = None,
        files: Optional[List[Path | str]] = None,
        collection_identifier: Optional[str] = None,
        tags: Optional[List[str]] = None,
        description: str = "",
        allow_file_overwrite: bool = False,
    ) -> Any:
        record = self.manager.record(
            identifier=identifier,
            title=title,
            description=description,
            type=record_type,
            create=True,
        )

        if extras:
            record.add_metadata(self.enrich_extras_with_iri(extras), force=True)

        for tag in tags or []:
            try:
                record.add_tag(tag)
            except Exception:
                pass

        for file_path in files or []:
            p = Path(file_path)
            if p.is_file():
                record.upload_file(str(p), force=allow_file_overwrite)

        if collection_identifier:
            try:
                col = self.manager.collection(identifier=collection_identifier, create=False)
                record.add_collection_link(col.id)
            except Exception as exc:
                logger.warning("Nelze připojit záznam %s do kolekce %s: %s", identifier, collection_identifier, exc)

        return record

    def link_records(self, source_identifier: str, target_identifier: str, name: str = "is_derived_from") -> bool:
        """Vytvoří směrovanou lineage vazbu source --[name]--> target v Kadi4Mat."""
        try:
            src = self.manager.record(identifier=source_identifier, create=False)
            dst = self.manager.record(identifier=target_identifier, create=False)
            src.link_record(dst.id, name=name)
            return True
        except Exception as exc:
            logger.warning("Lineage vazba %s -> %s selhala: %s", source_identifier, target_identifier, exc)
            return False
