"""Konfigurace testbedu SCTEST217 (načítaná z prostředí nebo .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv_if_present(env_path: Path | None = None) -> None:
    path = env_path or Path(".env")
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv_if_present()


@dataclass
class Settings:
    """Konfigurace sdíleného jádra SCTEST217 i aktivního projektu."""

    # Sdílené jádro (Hub)
    kadi_host: str = os.environ.get("SCTEST217_KADI_HOST", "http://192.168.0.240")
    kadi_pat: str = os.environ.get("SCTEST217_KADI_PAT", "")
    kadi_verify_ssl: bool = os.environ.get("SCTEST217_KADI_VERIFY_SSL", "false").lower() == "true"

    zenodo_url: str = os.environ.get("SCTEST217_ZENODO_URL", "http://192.168.0.240:8095")
    zenodo_token: str = os.environ.get("SCTEST217_ZENODO_TOKEN", "sctest217_zenodo_sandbox_token")

    core_url: str = os.environ.get("SCTEST217_CORE_URL", "http://192.168.0.241:8501")
    core_port: int = int(os.environ.get("SCTEST217_CORE_PORT", "8501"))

    # Lokální Forgejo sklad (Git Pull Mirror + PyPI Package Registry)
    forgejo_url: str = os.environ.get("SCTEST217_FORGEJO_URL", "http://192.168.0.243:3000")
    forgejo_owner: str = os.environ.get("SCTEST217_FORGEJO_OWNER", "mrichter")
    forgejo_mirror_enabled: bool = os.environ.get("SCTEST217_FORGEJO_MIRROR_ENABLED", "false").lower() == "true"
    pip_index_url: str = os.environ.get("SCTEST217_PIP_INDEX_URL", "")
    offline_mode: bool = os.environ.get("SCTEST217_OFFLINE_MODE", "false").lower() == "true"

    # Stavová DB a data
    data_dir: Path = Path(os.environ.get("SCTEST217_DATA_DIR", "/opt/sctest217/data"))
    state_db_path: Path = Path(
        os.environ.get("SCTEST217_STATE_DB", "/opt/sctest217/data/sctest217_registry.sqlite3")
    )

    # Výchozí kontext projektu (přepisuje se per-project přes .env v LXC instanci)
    project_id: str = os.environ.get("SCTEST217_PROJECT_ID", "")
    project_title: str = os.environ.get("SCTEST217_PROJECT_TITLE", "")


settings = Settings()
