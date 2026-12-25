"""TestbedClient – jednoduché Python SDK pro projekty připojené k SCTEST217.

Podporuje oba režimy práce (Režim A: externí měření jako Icaros48, Režim B: testbedy jako 5Gtestbed)
nad sdílenou medailonovou architekturou Kadi4Mat (01-bronze -> 02-silver -> 03-gold -> Zenodo DOI):

    from sctest217 import TestbedClient
    tb = TestbedClient(project_id="icaros48")

    # 1. Nahrání neměnných surových dat do 01-bronze
    tb.upload_bronze("data/1 C.txt", identifier="icaros48-raw-1c", title="Měření 1 °C")

    # 2. Čtení v JupyterLabu (IN: bronze / silver)
    recs = tb.list_records(layer="bronze")
    local_dir = tb.fetch_record("icaros48-raw-1c")

    # 3. Zápis výsledků (OUT: silver / gold) + dvojí provenience (executed .ipynb/.html + Git SHA)
    tb.save_silver(
        "data_correctedTimeStamp/1 C.txt",
        identifier="icaros48-silver-1c",
        title="Měření 1 °C (opravený timestamp 15 Hz)",
        derived_from="icaros48-raw-1c",
        notebook_path="notebooks/01_prvni_analyza_dat.ipynb",
    )
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Union

import requests

from sctest217.config import settings
from sctest217.kadi.client import KadiTestbedClient
from sctest217.kadi.project_seed import slugify
from sctest217.zenodo.publisher import ZenodoPublisher


def _git_provenance(path: Path) -> Dict[str, str]:
    """Zjistí git repo URL a commit SHA pro zadaný soubor (pokud leží v git repu)."""
    cwd = path.parent if path.is_file() else path
    info: Dict[str, str] = {}
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(cwd), text=True, stderr=subprocess.DEVNULL
        ).strip()
        if sha:
            info["git_commit_sha"] = sha
    except Exception:
        pass
    try:
        url = subprocess.check_output(
            ["git", "remote", "get-url", "origin"], cwd=str(cwd), text=True, stderr=subprocess.DEVNULL
        ).strip()
        if url:
            info["git_repo_url"] = url
    except Exception:
        pass
    return info


def _export_notebook_html(nb_path: Path) -> Optional[Path]:
    """Exportuje .ipynb na čitelný .html snapshot přes nbconvert (pokud je nainstalován)."""
    if not nb_path.is_file() or nb_path.suffix.lower() != ".ipynb":
        return None
    out_html = nb_path.with_suffix(".html")
    try:
        nbconvert = shutil.which("jupyter")
        cmd = (
            [nbconvert, "nbconvert", "--to", "html", "--output", out_html.name, "--output-dir", str(out_html.parent), str(nb_path)]
            if nbconvert
            else ["python3", "-m", "nbconvert", "--to", "html", "--output", out_html.name, "--output-dir", str(out_html.parent), str(nb_path)]
        )
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        return out_html if out_html.is_file() else None
    except Exception:
        return None


def _normalize_files(
    file_path: Optional[Union[Path, str, Sequence[Union[Path, str]]]] = None,
    files: Optional[Iterable[Union[Path, str]]] = None,
) -> List[Path]:
    out: List[Path] = []
    if file_path is not None:
        if isinstance(file_path, (list, tuple, set)):
            out.extend(Path(x) for x in file_path)
        else:
            out.append(Path(file_path))
    if files is not None:
        out.extend(Path(x) for x in files)
    return out


def _normalize_derived(derived_from: Optional[Union[str, Sequence[str]]]) -> List[str]:
    if not derived_from:
        return []
    if isinstance(derived_from, str):
        return [derived_from]
    return [str(x) for x in derived_from if str(x).strip()]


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

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.kadi.pat}"}

    def list_records(
        self,
        layer: Optional[str] = None,
        tag: Optional[str] = None,
        per_page: int = 100,
    ) -> List[Dict[str, Any]]:
        """Vrátí seznam záznamů projektu v Kadi4Mat (volitelně filtrovaný podle vrstvy a tagu)."""
        params: Dict[str, Any] = {"per_page": per_page}
        tags: List[str] = [f"project:{self.slug}"]
        if layer:
            tags.append(layer.strip().lower())
        if tag:
            tags.append(tag.strip())
        params["tag"] = tags
        params["tag_operator"] = "and"
        r = requests.get(f"{self.kadi.host}/api/records", headers=self._headers(), params=params, timeout=15)
        r.raise_for_status()
        required = {t.lower() for t in tags}
        items = r.json().get("items", [])
        filtered = [
            item
            for item in items
            if required.issubset({str(t).lower() for t in item.get("tags", [])})
        ]
        return [
            {
                "id": item.get("id"),
                "identifier": item.get("identifier"),
                "title": item.get("title"),
                "type": item.get("type"),
                "tags": item.get("tags", []),
                "created_at": item.get("created_at"),
                "last_modified": item.get("last_modified"),
            }
            for item in filtered
        ]

    def fetch_record(self, identifier: str, dest_dir: Optional[Path | str] = None) -> Path:
        """Stáhne všechny soubory záznamu z Kadi4Mat do lokální složky pro analýzu v Jupyteru."""
        target = Path(dest_dir) if dest_dir else (Path.cwd() / ".sctest_cache" / identifier)
        target.mkdir(parents=True, exist_ok=True)
        r = requests.get(
            f"{self.kadi.host}/api/records/identifier/{identifier}",
            headers=self._headers(),
            timeout=15,
        )
        r.raise_for_status()
        rec_id = r.json()["id"]
        rf = requests.get(
            f"{self.kadi.host}/api/records/{rec_id}/files?per_page=100",
            headers=self._headers(),
            timeout=15,
        )
        rf.raise_for_status()
        for fobj in rf.json().get("items", []):
            fname = fobj["name"]
            fid = fobj["id"]
            dl = requests.get(
                f"{self.kadi.host}/api/records/{rec_id}/files/{fid}/download",
                headers=self._headers(),
                stream=True,
                timeout=120,
            )
            dl.raise_for_status()
            out_path = target / fname
            with out_path.open("wb") as fh:
                for chunk in dl.iter_content(chunk_size=65536):
                    if chunk:
                        fh.write(chunk)
        return target

    def upload_bronze(
        self,
        file_path: Optional[Union[Path, str, Sequence[Union[Path, str]]]] = None,
        identifier: str = "",
        title: str = "",
        files: Optional[Iterable[Union[Path, str]]] = None,
        extras: Optional[List[Dict[str, Any]]] = None,
        tags: Optional[List[str]] = None,
        description: str = "",
    ) -> Any:
        """Nahraje neměnný surový soubor (nebo více souborů) do vrstvy 01 Bronze daného projektu."""
        all_files = _normalize_files(file_path, files)
        meta = [{"key": "project_id", "type": "str", "value": self.project_id}] + (extras or [])
        return self.kadi.create_or_update_record(
            identifier=identifier,
            title=title or identifier,
            record_type="bronze_raw",
            extras=meta,
            files=all_files,
            collection_identifier=self.collection_id("bronze"),
            tags=["bronze", f"project:{self.slug}"] + (tags or []),
            description=description,
            allow_file_overwrite=False,
        )

    def upload_bronze_batch(
        self,
        folder: Path | str,
        pattern: str = "*",
        identifier_prefix: Optional[str] = None,
        extras_fn: Optional[Any] = None,
        tags: Optional[List[str]] = None,
    ) -> List[str]:
        """Hromadně nahraje všechny odpovídající soubory ze složky do 01-bronze."""
        base = Path(folder)
        if not base.is_dir():
            raise FileNotFoundError(f"Složka neexistuje: {base}")
        prefix = identifier_prefix or f"{self.slug}-raw"
        uploaded: List[str] = []
        for f in sorted(base.glob(pattern)):
            if not f.is_file():
                continue
            rid = slugify(f"{prefix}-{f.stem}")[:50]
            extra_items = extras_fn(f) if callable(extras_fn) else None
            self.upload_bronze(
                file_path=f,
                identifier=rid,
                title=f"{self.project_id} – {f.name}",
                extras=extra_items,
                tags=tags,
            )
            uploaded.append(rid)
        return uploaded

    def _save_derived(
        self,
        layer: str,
        record_type: str,
        file_path: Optional[Union[Path, str, Sequence[Union[Path, str]]]] = None,
        identifier: str = "",
        title: str = "",
        derived_from: Optional[Union[str, Sequence[str]]] = None,
        link_name: str = "is_derived_from",
        files: Optional[Iterable[Union[Path, str]]] = None,
        notebook_path: Optional[Path | str] = None,
        extras: Optional[List[Dict[str, Any]]] = None,
        tags: Optional[List[str]] = None,
        description: str = "",
    ) -> Any:
        all_files = _normalize_files(file_path, files)
        meta: List[Dict[str, Any]] = [{"key": "project_id", "type": "str", "value": self.project_id}] + (extras or [])

        # Dvojí provenience: přilož vyhodnocený .ipynb + .html snapshot + Git commit SHA
        if notebook_path:
            nb = Path(notebook_path)
            if nb.is_file():
                all_files.append(nb)
                html_snap = _export_notebook_html(nb)
                if html_snap:
                    all_files.append(html_snap)
                meta.append({"key": "notebook_path", "type": "str", "value": str(nb)})
                for k, v in _git_provenance(nb).items():
                    meta.append({"key": k, "type": "str", "value": v})

        rec = self.kadi.create_or_update_record(
            identifier=identifier,
            title=title or identifier,
            record_type=record_type,
            extras=meta,
            files=all_files,
            collection_identifier=self.collection_id(layer),
            tags=[layer, f"project:{self.slug}"] + (tags or []),
            description=description,
            allow_file_overwrite=True,
        )
        for parent_id in _normalize_derived(derived_from):
            self.kadi.link_records(identifier, parent_id, name=link_name)
        return rec

    def save_silver(
        self,
        file_path: Optional[Union[Path, str, Sequence[Union[Path, str]]]] = None,
        identifier: str = "",
        title: str = "",
        derived_from: Optional[Union[str, Sequence[str]]] = None,
        files: Optional[Iterable[Union[Path, str]]] = None,
        notebook_path: Optional[Path | str] = None,
        extras: Optional[List[Dict[str, Any]]] = None,
        tags: Optional[List[str]] = None,
        description: str = "",
    ) -> Any:
        """Uloží vyčištěná/analyzovaná data do 02 Silver a propojí je lineage vazbou."""
        return self._save_derived(
            layer="silver",
            record_type="silver_analysis",
            file_path=file_path,
            identifier=identifier,
            title=title,
            derived_from=derived_from,
            link_name="is_derived_from",
            files=files,
            notebook_path=notebook_path,
            extras=extras,
            tags=tags,
            description=description,
        )

    def save_gold(
        self,
        file_path: Optional[Union[Path, str, Sequence[Union[Path, str]]]] = None,
        identifier: str = "",
        title: str = "",
        derived_from: Optional[Union[str, Sequence[str]]] = None,
        link_name: str = "is_derived_from",
        files: Optional[Iterable[Union[Path, str]]] = None,
        notebook_path: Optional[Path | str] = None,
        extras: Optional[List[Dict[str, Any]]] = None,
        tags: Optional[List[str]] = None,
        description: str = "",
    ) -> Any:
        """Uloží finální publikační dataset, kalibraci nebo ML model do 03 Gold."""
        return self._save_derived(
            layer="gold",
            record_type="gold_publication",
            file_path=file_path,
            identifier=identifier,
            title=title,
            derived_from=derived_from,
            link_name=link_name,
            files=files,
            notebook_path=notebook_path,
            extras=extras,
            tags=tags,
            description=description,
        )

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
