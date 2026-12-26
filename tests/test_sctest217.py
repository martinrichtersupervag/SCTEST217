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


def test_web_ui_publish_header_git_bundle_and_zenodo_doi(tmp_path: Path) -> None:
    import subprocess
    import zipfile
    import requests

    # 1. Připrav lokální Git repozitář simulující GitHub / Forgejo s notebookem a kódem
    repo_dir = tmp_path / "icaros48_repo"
    repo_dir.mkdir()
    (repo_dir / "README.md").write_text("# Icaros48\n", encoding="utf-8")
    (repo_dir / "notebooks").mkdir()
    (repo_dir / "notebooks" / "05_analysis.ipynb").write_text(
        '{"cells":[],"metadata":{},"nbformat":4,"nbformat_minor":5}',
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@unob.cz"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.name", "Martin Richter"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo_dir), check=True, capture_output=True)

    z_store = ZenodoSandboxStore(tmp_path / "zenodo_ui")
    z_srv = HTTPServer(("127.0.0.1", 0), make_handler(z_store))
    z_port = z_srv.server_address[1]
    threading.Thread(target=z_srv.serve_forever, daemon=True).start()

    reg = ProjectRegistry(tmp_path / "core_ui.sqlite3")
    c_srv = HTTPServer(
        ("127.0.0.1", 0),
        make_core_handler(reg, zenodo_url=f"http://127.0.0.1:{z_port}"),
    )
    c_port = c_srv.server_address[1]
    threading.Thread(target=c_srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{c_port}"

    try:
        # Založ nejdříve jiný projekt (5gtestbed), abychom ověřili výběr aktivního projektu přes cookie sctest_project
        reg.upsert_project(project_id="5gtestbed", title="5G DDS Testbed", profile="ansible_testbed")

        # 2. Registrace projektu s vyplněnou publikační hlavičkou přes /ui/projects/new
        r_new = requests.post(
            f"{base}/ui/projects/new",
            data={
                "project_id": "icaros48",
                "title": "Icaros48 – Teplotní odezva",
                "profile": "external_rdm",
                "repo_url": str(repo_dir),
                "repo_ref": "main",
                "export_preset": "dataset|CC-BY-4.0",
                "pub_authors": "Richter, Martin",
                "pub_affiliation": "UNOB – K217",
                "pub_title": "Icaros48 – Optical Fiber Temperature Response Dataset",
                "pub_version": "1.0",
                "version_bump": "0.1",
                "pub_year": "2026",
                "pub_publisher": "Zenodo",
                "pub_bibtex_key": "richter_2026_icaros48",
                "pub_keywords": "SCTEST217, K217, icaros48, FAIR",
            },
            allow_redirects=False,
            timeout=10,
        )
        assert r_new.status_code == 303
        proj = reg.get_project("icaros48")
        assert proj is not None
        assert proj["metadata"]["authors"] == "Richter, Martin"
        assert proj["metadata"]["bibtex_key"] == "richter_2026_icaros48"
        assert proj["metadata"]["license_id"] == "CC-BY-4.0"

        # 3. Kontrola /publish bez ?project=, pouze s cookie sctest_project=icaros48 (z horního menu) + označení 'lokální Zenodo'
        reg.upsert_project(project_id="zzz_newer", title="Newer Project")  # byl by první podle created_at DESC!
        r_page = requests.get(
            f"{base}/publish",
            cookies={"sctest_project": "icaros48"},
            timeout=10,
        )
        assert r_page.status_code == 200
        assert "Publikace ▾" in r_page.text
        assert "Lokální Zenodo Sandbox" in r_page.text
        assert "Publikovat do lokálního Zenodo" in r_page.text
        assert "Icaros48 – Optical Fiber Temperature Response Dataset" in r_page.text
        assert "richter_2026_icaros48" in r_page.text

        # 4. Elektronický export RO-Crate balíčku se spojeným presetem 'combined|CC-BY-4.0 + MIT' a auto-inkrementem verze 1.0 -> 1.1
        r_exp = requests.post(
            f"{base}/ui/publish",
            data={
                "project_id": "icaros48",
                "action": "export_only",
                "export_preset": "combined|CC-BY-4.0 + MIT",
                "layer": "GOLD",
                "pub_authors": "Richter, Martin",
                "pub_affiliation": "UNOB – K217",
                "pub_title": "Icaros48 – Optical Fiber Temperature Response Dataset",
                "pub_version": "1.0",
                "version_bump": "0.1",
                "save_project_header": "1",
                "pub_year": "2026",
                "pub_publisher": "Zenodo",
                "pub_bibtex_key": "richter_2026_icaros48",
                "include_git_code": "1",
                "git_repo_url": str(repo_dir),
                "git_repo_ref": "main",
            },
            timeout=30,
        )
        assert r_exp.status_code == 200
        assert r_exp.headers["Content-Type"] == "application/zip"
        # Po exportu v1.0 se verze v hlavičce projektu sama navýšila o +0.1 na 1.1!
        assert reg.get_project("icaros48")["metadata"]["version"] == "1.1"
        assert reg.get_project("icaros48")["metadata"]["license_id"] == "CC-BY-4.0 + MIT"

        exp_zip = tmp_path / "exported.rocrate.zip"
        exp_zip.write_bytes(r_exp.content)
        ver = verify_rocrate_zip(exp_zip)
        assert ver["valid"] is True
        with zipfile.ZipFile(exp_zip, "r") as zf:
            names = zf.namelist()
            assert "CITATION.bib" in names
            assert "CITATION.cff" in names
            assert "AVAILABILITY_STATEMENT.txt" in names
            assert "code/GIT_PROVENANCE.json" in names
            assert any(n.startswith("code/icaros48_repo-") and n.endswith(".zip") for n in names)

        # 5. Publikace do lokálního Zenodo Sandboxu (použije navýšenou verzi 1.1 a s krokem '1' posune příští verzi na 2.0)
        r_pub = requests.post(
            f"{base}/ui/publish",
            data={
                "project_id": "icaros48",
                "action": "publish_zenodo",
                "export_preset": "dataset|CC-BY-4.0",
                "layer": "GOLD",
                "pub_authors": "Richter, Martin",
                "pub_affiliation": "UNOB – K217",
                "pub_title": "Icaros48 – Optical Fiber Temperature Response Dataset",
                "pub_version": "1.1",
                "version_bump": "1",
                "pub_year": "2026",
                "pub_publisher": "Zenodo",
                "pub_bibtex_key": "richter_2026_icaros48",
                "save_project_header": "1",
                "include_git_code": "1",
                "git_repo_url": str(repo_dir),
                "git_repo_ref": "main",
            },
            timeout=30,
        )
        assert r_pub.status_code == 200
        assert "@dataset{richter_2026_icaros48," in r_pub.text
        assert "10.5072/zenodo.k217.icaros48." in r_pub.text
        assert "The datasets generated and analyzed during this study are available in Zenodo" in r_pub.text

        pubs = reg.list_publications("icaros48")
        assert len(pubs) == 1
        assert pubs[0]["version"] == "1.1"
        assert reg.get_project("icaros48")["metadata"]["version"] == "2.0"

        r_dl = requests.get(f"{base}/publish/download/{pubs[0]['id']}", timeout=10)
        assert r_dl.status_code == 200
        dl_zip = tmp_path / "downloaded_pub.rocrate.zip"
        dl_zip.write_bytes(r_dl.content)
        assert verify_rocrate_zip(dl_zip)["valid"] is True
    finally:
        z_srv.shutdown()
        c_srv.shutdown()


def test_project_transfer_bundle_export_url_download_and_import(tmp_path: Path) -> None:
    from http.server import BaseHTTPRequestHandler
    import requests
    from sctest217.kadi.transfer import (
        download_bundle_from_url,
        export_project_bundle,
        import_project_bundle,
        verify_bundle_zip,
    )

    src_reg = ProjectRegistry(tmp_path / "src.sqlite3")
    proj = src_reg.upsert_project(
        project_id="icaros48",
        title="Icaros48 – Teplotní odezva",
        profile="external_rdm",
        metadata={"authors": "Richter, Martin", "version": "1.2", "bibtex_key": "richter_2026_icaros48"},
    )
    bundle_zip = tmp_path / "icaros48_transfer.zip"
    exp = export_project_bundle(
        project=proj,
        output_zip=bundle_zip,
        kadi_pat="",
        include_notebooks=False,
    )
    assert exp["archive_size"] > 0
    assert bundle_zip.is_file()
    man = verify_bundle_zip(bundle_zip)
    assert man["project"]["project_id"] == "icaros48"
    assert man["project"]["metadata"]["bibtex_key"] == "richter_2026_icaros48"

    # Malý HTTP server simulující přímý odkaz na .zip i HTML stránku Úschovna.cz
    zip_bytes = bundle_zip.read_bytes()

    class MockDlHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path.endswith(".zip"):
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(zip_bytes)))
                self.end_headers()
                self.wfile.write(zip_bytes)
            else:
                body = b"<!DOCTYPE html><html><body>Uschovna landing page</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, format, *args) -> None:
            return

    dl_srv = HTTPServer(("127.0.0.1", 0), MockDlHandler)
    dl_port = dl_srv.server_address[1]
    threading.Thread(target=dl_srv.serve_forever, daemon=True).start()

    dst_reg = ProjectRegistry(tmp_path / "dst.sqlite3")
    c_srv = HTTPServer(("127.0.0.1", 0), make_core_handler(dst_reg))
    c_port = c_srv.server_address[1]
    threading.Thread(target=c_srv.serve_forever, daemon=True).start()

    try:
        # 1. HTML stránka musí skončit srozumitelnou chybou
        with pytest.raises(ValueError, match="HTML"):
            download_bundle_from_url(f"http://127.0.0.1:{dl_port}/zasilka/ABC", tmp_path / "bad.zip")

        # 2. Přímý .zip odkaz se stáhne a naimportuje pod novým ID 'icaros48-copy'
        dl_path = download_bundle_from_url(f"http://127.0.0.1:{dl_port}/icaros48_transfer.zip", tmp_path / "ok.zip")
        res = import_project_bundle(
            bundle_zip=dl_path,
            registry=dst_reg,
            target_project_id="icaros48-copy",
            kadi_pat="",
            restore_notebooks=False,
        )
        assert res["project_id"] == "icaros48-copy"
        imp_proj = dst_reg.get_project("icaros48-copy")
        assert imp_proj is not None
        assert imp_proj["metadata"]["bibtex_key"] == "richter_2026_icaros48"

        # 3. Kontrola Web UI stránky /transfer a položky v menu Projekty
        r_ui = requests.get(f"http://127.0.0.1:{c_port}/transfer", timeout=10)
        assert r_ui.status_code == 200
        assert "Přenos &amp; migrace celého projektu" in r_ui.text
        assert "Úschovna.cz" in r_ui.text
    finally:
        dl_srv.shutdown()
        c_srv.shutdown()
