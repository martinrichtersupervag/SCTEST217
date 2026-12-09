"""Příkazová řádka `sctest217` pro správu projektů, RO-Crate a testovacích DOI v Zenodo Sandboxu."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sctest217.kadi.client import KadiTestbedClient
from sctest217.kadi.project_seed import seed_core, seed_project
from sctest217.rocrate.manager import build_rocrate_zip, verify_rocrate_zip
from sctest217.sdk.client import TestbedClient


def main() -> None:
    parser = argparse.ArgumentParser(prog="sctest217", description="SCTEST217 CLI – Department K217 Scientific Testbed")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_seed = sub.add_parser("seed-project", help="Založí Kadi4Mat FAIR kolekce pro projekt")
    p_seed.add_argument("--project", required=True)
    p_seed.add_argument("--title", default="")
    p_seed.add_argument("--description", default="")

    sub.add_parser("seed-core", help="Založí základní sdílené kolekce a šablony v Kadi4Mat")

    p_crate = sub.add_parser("export-rocrate", help="Vytvoří RO-Crate 1.1 .zip balíček ze zadaných souborů")
    p_crate.add_argument("--project", required=True)
    p_crate.add_argument("--title", required=True)
    p_crate.add_argument("--output", required=True)
    p_crate.add_argument("files", nargs="+")

    p_ver = sub.add_parser("verify-rocrate", help="Ověří integritu SHA-256 RO-Crate archivu")
    p_ver.add_argument("archive")

    p_pub = sub.add_parser("publish-zenodo", help="Publikuje dataset do lokálního Zenodo Sandboxu a získá testovací DOI")
    p_pub.add_argument("--project", required=True)
    p_pub.add_argument("--title", required=True)
    p_pub.add_argument("--description", default="")
    p_pub.add_argument("--layer", default="SILVER")
    p_pub.add_argument("files", nargs="*")

    args = parser.parse_args()

    if args.cmd == "seed-core":
        print(json.dumps(seed_core(KadiTestbedClient()), ensure_ascii=False, indent=2))
    elif args.cmd == "seed-project":
        res = seed_project(KadiTestbedClient(), args.project, title=args.title, description=args.description)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "export-rocrate":
        res = build_rocrate_zip(args.project, args.title, [Path(f) for f in args.files], Path(args.output))
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "verify-rocrate":
        print(json.dumps(verify_rocrate_zip(Path(args.archive)), ensure_ascii=False, indent=2))
    elif args.cmd == "publish-zenodo":
        tb = TestbedClient(project_id=args.project)
        res = tb.publish_to_zenodo(title=args.title, description=args.description, files=args.files, layer=args.layer)
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
