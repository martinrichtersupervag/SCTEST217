"""Automatické testy pro SCTEST217 (Registry, Zenodo Sandbox DOI, RO-Crate, SDK)."""

from __future__ import annotations

import threading
from http.server import HTTPServer
from pathlib import Path

import pytest

from sctest217.core_server.app import make_core_handler
from sctest217.kadi.client import KadiTestbedClient
from sctest217.registry import ProjectRegistry
from sctest217.rocrate.manager import build_rocrate_zip, verify_rocrate_zip
from sctest217.sdk.client import TestbedClient
from sctest217.zenodo.sandbox_server import ZenodoSandboxStore, make_handler


def test_project_registry_crud_and_publications(tmp_path: Path) -> None:
    reg = ProjectRegistry(tmp_path / "registry.sqlite3")
    p = reg.upsert_project(
        project_id="icaros48",
        title="Icaros48",
        ctid=320,
        ip="192.168.0.245",
        jupyter_url="http://192.168.0.245:8888",
    )
    assert p["project_id"] == "icaros48"
    assert p["root_collection"] == "proj-icaros48"
    assert len(reg.list_projects()) == 1

    pub = reg.record_publication(
        project_id="icaros48",
        deposition_id="1001",
        doi="10.5072/zenodo.k217.icaros48.1001.abc123",
        title="Test Dataset",
    )
    assert pub["doi"].startswith("10.5072/zenodo.k217.icaros48.")
    assert len(reg.list_publications("icaros48")) == 1

    assert reg.delete_project("icaros48") is True
    assert reg.get_project("icaros48") is None


def test_rocrate_build_and_sha256_verification(tmp_path: Path) -> None:
    sample = tmp_path / "sample.txt"
    sample.write_text("0.000000\t1.23e-5\n", encoding="utf-8")
    out_zip = tmp_path / "icaros48.rocrate.zip"

    info = build_rocrate_zip("icaros48", "Icaros48 Snapshot", [sample], out_zip)
    assert info["files_count"] == 1
    assert out_zip.is_file()

    ver = verify_rocrate_zip(out_zip)
    assert ver["valid"] is True
    assert ver["project_id"] == "icaros48"
    assert ver["verified_files"] == 1


def test_kadi_iri_enrichment() -> None:
    client = KadiTestbedClient(host="http://127.0.0.1", pat="dummy")
    enriched = client.enrich_extras_with_iri(
        [{"key": "temperature_c", "type": "float", "value": 12.0}]
    )
    assert len(enriched) == 1
    assert enriched[0]["key"] == "temperature_c"


def test_zenodo_sandbox_doi_and_core_integration(tmp_path: Path) -> None:
    # Spusť lokální Zenodo Sandbox a SCTEST217 Core na náhodných volných portech
    z_store = ZenodoSandboxStore(tmp_path / "zenodo")
    z_srv = HTTPServer(("127.0.0.1", 0), make_handler(z_store))
    z_port = z_srv.server_address[1]
    t_z = threading.Thread(target=z_srv.serve_forever, daemon=True)
    t_z.start()

    reg = ProjectRegistry(tmp_path / "core.sqlite3")
    reg.upsert_project(project_id="icaros48", title="Icaros48")
    c_srv = HTTPServer(("127.0.0.1", 0), make_core_handler(reg))
    c_port = c_srv.server_address[1]
    t_c = threading.Thread(target=c_srv.serve_forever, daemon=True)
    t_c.start()

    try:
        sample = tmp_path / "dataset.csv"
        sample.write_text("t,y\n0.0,1.0\n", encoding="utf-8")

        tb = TestbedClient(
            project_id="icaros48",
            zenodo_url=f"http://127.0.0.1:{z_port}",
            core_url=f"http://127.0.0.1:{c_port}",
        )
        pub = tb.publish_to_zenodo(
            title="Icaros48 Test DOI Publication",
            description="Testovací zveřejnění dat",
            files=[sample],
            layer="SILVER",
        )
        assert pub["submitted"] is True
        assert pub["doi"].startswith("10.5072/zenodo.k217.icaros48.")
        assert len(pub["files"]) == 1
        assert pub["files"][0]["checksum"].startswith("sha256:")

        # Ověř perzistenci na disku i zápis do Core registru
        reloaded = ZenodoSandboxStore(tmp_path / "zenodo")
        assert len(reloaded.list_depositions("icaros48")) == 1
        assert len(reg.list_publications("icaros48")) == 1

        # Publikovaný záznam nesmí dovolit dodatečný zápis souboru (FAIR immutability)
        with pytest.raises(ValueError):
            z_store.add_file(str(pub["id"]), "hack.txt", b"123")
    finally:
        z_srv.shutdown()
        c_srv.shutdown()
