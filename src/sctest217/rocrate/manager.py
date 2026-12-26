"""Per-project RO-Crate 1.1 export a kryptografická SHA-256 verifikace."""

from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple, Union


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_rocrate_zip(
    project_id: str,
    title: str,
    files: Sequence[Union[Path, str, Tuple[Union[Path, str], str]]],
    output_zip: Path | str,
    description: str = "",
    license_id: str = "CC-BY-4.0",
    extra_metadata: Dict[str, Any] | None = None,
    version: str = "",
    creators: List[Dict[str, str]] | None = None,
    keywords: List[str] | None = None,
) -> Dict[str, Any]:
    """Vytvoří přenositelný RO-Crate 1.1 .zip archiv se SHA-256 kontrolními součty.

    Položky v `files` mohou být buď cesty `Path | str` (uloží se pod `data/<name>`),
    nebo dvojice `(cesta, arcname)` pro zachování struktury (např. `datasets/...`, `notebooks/...`, `code/...`).
    """
    out_path = Path(output_zip)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    checksums: Dict[str, str] = {}
    has_part: List[Dict[str, str]] = []
    graph_files: List[Dict[str, Any]] = []
    used_arcnames: set[str] = set()

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in files:
            if isinstance(item, tuple):
                p = Path(item[0])
                arcname = str(item[1]).lstrip("/").replace("\\", "/")
            else:
                p = Path(item)
                arcname = f"data/{p.name}"
            if not p.is_file() or arcname == "ro-crate-metadata.json":
                continue
            if arcname in used_arcnames:
                stem, suf = Path(arcname).stem, Path(arcname).suffix
                parent = Path(arcname).parent.as_posix()
                prefix = f"{parent}/" if parent and parent != "." else ""
                idx = 2
                while f"{prefix}{stem}_{idx}{suf}" in used_arcnames:
                    idx += 1
                arcname = f"{prefix}{stem}_{idx}{suf}"
            used_arcnames.add(arcname)

            raw = p.read_bytes()
            zf.writestr(arcname, raw)
            checksums[arcname] = _sha256_bytes(raw)
            has_part.append({"@id": arcname})
            graph_files.append(
                {
                    "@id": arcname,
                    "@type": "File",
                    "name": p.name,
                    "contentSize": len(raw),
                    "sha256": checksums[arcname],
                }
            )

        dataset_node: Dict[str, Any] = {
            "@id": "./",
            "@type": "Dataset",
            "identifier": project_id,
            "name": title,
            "description": description,
            "license": license_id,
            "datePublished": datetime.now(timezone.utc).isoformat(),
            "hasPart": has_part,
            "sctest217:fileChecksumsSha256": checksums,
            "sctest217:extra": extra_metadata or {},
        }
        if version:
            dataset_node["version"] = version
        if creators:
            dataset_node["author"] = [
                {"@type": "Person", **c} for c in creators
            ]
        if keywords:
            dataset_node["keywords"] = ", ".join(keywords)

        manifest = {
            "@context": "https://w3id.org/ro/crate/1.1/context",
            "@graph": [
                {
                    "@type": "CreativeWork",
                    "@id": "ro-crate-metadata.json",
                    "conformsTo": {"@id": "https://w3id.org/ro/crate/1.1"},
                    "about": {"@id": "./"},
                },
                dataset_node,
                *graph_files,
            ],
        }
        zf.writestr("ro-crate-metadata.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    archive_sha256 = _sha256_bytes(out_path.read_bytes())
    return {
        "archive_path": str(out_path),
        "archive_sha256": archive_sha256,
        "files_count": len(checksums),
    }


def write_rocrate_metadata_json(
    bundle_dir: Path | str,
    project_id: str,
    title: str,
    description: str = "",
    license_id: str = "CC-BY-4.0",
    extra_metadata: Dict[str, Any] | None = None,
) -> Path:
    """Vygeneruje samostatný `ro-crate-metadata.json` (RO-Crate 1.1 JSON-LD) pro soubory v bundle_dir."""
    bdir = Path(bundle_dir)
    checksums: Dict[str, str] = {}
    has_part: List[Dict[str, str]] = []
    graph_files: List[Dict[str, Any]] = []

    for p in sorted(bdir.iterdir()):
        if not p.is_file() or p.name in ("ro-crate-metadata.json", "SHA256SUMS.txt"):
            continue
        digest = _sha256_bytes(p.read_bytes())
        checksums[p.name] = digest
        has_part.append({"@id": p.name})
        graph_files.append(
            {
                "@id": p.name,
                "@type": "File",
                "name": p.name,
                "contentSize": p.stat().st_size,
                "sha256": digest,
            }
        )

    manifest = {
        "@context": "https://w3id.org/ro/crate/1.1/context",
        "@graph": [
            {
                "@type": "CreativeWork",
                "@id": "ro-crate-metadata.json",
                "conformsTo": {"@id": "https://w3id.org/ro/crate/1.1"},
                "about": {"@id": "./"},
            },
            {
                "@id": "./",
                "@type": "Dataset",
                "identifier": project_id,
                "name": title,
                "description": description,
                "license": license_id,
                "datePublished": datetime.now(timezone.utc).isoformat(),
                "hasPart": has_part,
                "sctest217:fileChecksumsSha256": checksums,
                "sctest217:extra": extra_metadata or {},
            },
            *graph_files,
        ],
    }
    out_path = bdir / "ro-crate-metadata.json"
    out_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def verify_rocrate_zip(archive_zip: Path | str) -> Dict[str, Any]:
    """Ověří manifest RO-Crate 1.1 a SHA-256 každého souboru v archivu."""
    zpath = Path(archive_zip)
    with zipfile.ZipFile(zpath, "r") as zf:
        manifest = json.loads(zf.read("ro-crate-metadata.json").decode("utf-8"))
        root_node = next(n for n in manifest["@graph"] if n.get("@id") == "./")
        expected: Dict[str, str] = root_node.get("sctest217:fileChecksumsSha256", {})
        for arcname, exp_hash in expected.items():
            actual_hash = _sha256_bytes(zf.read(arcname))
            if actual_hash != exp_hash:
                raise ValueError(f"Porušená integrita SHA-256 souboru {arcname}!")
    return {
        "valid": True,
        "project_id": root_node.get("identifier", ""),
        "verified_files": len(expected),
    }
