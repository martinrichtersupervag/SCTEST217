"""RO-Crate 1.1 balíčkování a SHA-256 verifikace pro projekty SCTEST217."""

from sctest217.rocrate.manager import build_rocrate_zip, verify_rocrate_zip

__all__ = ["build_rocrate_zip", "verify_rocrate_zip"]
