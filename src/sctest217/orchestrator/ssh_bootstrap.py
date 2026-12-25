"""Sprava SSH klicu orchestratoru a inicializace cilovych stroju (/targets).

Podporuje bezheslove nasazeni Ed25519 verejneho klice na:
  - Proxmox VE hostitele (OpenSSH)
  - Linux servery / workstationy / Raspberry Pi / Banana Pi (OpenSSH)
  - OpenWrt routery (Dropbear: /etc/dropbear/authorized_keys, cisty POSIX /bin/sh)

Jednorazove heslo se predava pouze v pameti pres env `SSHPASS` (`sshpass -e`)
a NIKDY se neuklada do databaze ani do logu.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_SSH_DIR = Path(os.environ.get("SCTEST217_SSH_DIR", "/root/.ssh"))
DEFAULT_KEY_NAME = "id_ed25519"

# Cisty POSIX /bin/sh skript kompatibilni s BusyBox ash (OpenWrt) i bash/dash
POSIX_INSTALL_KEY_SCRIPT = r"""
set -e
PUB="$1"
umask 077
mkdir -p "$HOME/.ssh"
chmod 700 "$HOME/.ssh"
touch "$HOME/.ssh/authorized_keys"
grep -qxF "$PUB" "$HOME/.ssh/authorized_keys" 2>/dev/null || printf '%s\n' "$PUB" >> "$HOME/.ssh/authorized_keys"
chmod 600 "$HOME/.ssh/authorized_keys"
if [ -d /etc/dropbear ]; then
  touch /etc/dropbear/authorized_keys
  grep -qxF "$PUB" /etc/dropbear/authorized_keys 2>/dev/null || printf '%s\n' "$PUB" >> /etc/dropbear/authorized_keys
  chmod 600 /etc/dropbear/authorized_keys
fi
echo "KEY_INSTALLED"
"""

POSIX_PROBE_SCRIPT = r"""
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
HOST_NAME="$(hostname -s 2>/dev/null || uname -n 2>/dev/null || echo '')"
ARCH="$(uname -m 2>/dev/null || echo unknown)"
CPU="$(nproc 2>/dev/null || grep -c '^processor' /proc/cpuinfo 2>/dev/null || echo 1)"
RAM_KB="$(awk '/^MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)"
RAM_MB=$((RAM_KB / 1024))
DISK_TOTAL_KB="$(df -Pk / 2>/dev/null | awk 'NR==2 {print $2}' || echo 0)"
DISK_FREE_KB="$(df -Pk / 2>/dev/null | awk 'NR==2 {print $4}' || echo 0)"
if command -v pvesm >/dev/null 2>&1; then
  PVE_DISK="$(pvesm status 2>/dev/null | awk 'NR>1 && $3=="active" && ($4+0)>max {max=$4+0; free=$6+0} END {if (max>0) printf "%.0f %.0f", max, free}')"
  if [ -n "$PVE_DISK" ]; then
    DISK_TOTAL_KB="$(echo "$PVE_DISK" | awk '{print $1}')"
    DISK_FREE_KB="$(echo "$PVE_DISK" | awk '{print $2}')"
  fi
else
  BIG_DISK="$(df -Pk 2>/dev/null | awk 'NR>1 && $1 ~ "^/dev/" && ($2+0)>max {max=$2+0; free=$4+0} END {if (max>0) printf "%.0f %.0f", max, free}')"
  if [ -n "$BIG_DISK" ]; then
    DISK_TOTAL_KB="$(echo "$BIG_DISK" | awk '{print $1}')"
    DISK_FREE_KB="$(echo "$BIG_DISK" | awk '{print $2}')"
  fi
fi
DISK_TOTAL_GB="$(awk -v k="$DISK_TOTAL_KB" 'BEGIN {printf "%.1f", (k*1024)/1000000000}' 2>/dev/null || echo 0)"
DISK_FREE_GB="$(awk -v k="$DISK_FREE_KB" 'BEGIN {printf "%.1f", (k*1024)/1000000000}' 2>/dev/null || echo 0)"
IFACE="$(ip route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')"
[ -z "$IFACE" ] && IFACE="eth0"
OS_INFO="$( (grep '^PRETTY_NAME=' /etc/os-release 2>/dev/null || grep '^DISTRIB_DESCRIPTION=' /etc/openwrt_release 2>/dev/null || uname -sr) | head -n 1 | cut -d= -f2- | tr -d '"' )"
TYPE="bare_metal_server"
if [ -d /etc/pve ] && command -v pct >/dev/null 2>&1; then
  TYPE="proxmox_lxc_host"
elif [ -f /etc/openwrt_release ]; then
  TYPE="openwrt_router"
elif [ -f /proc/device-tree/model ] && grep -qiE 'raspberry|banana|orange' /proc/device-tree/model 2>/dev/null; then
  TYPE="bare_metal_sbc"
fi
case "$ARCH" in
  x86_64|amd64) ARCH="amd64" ;;
  aarch64|arm64) ARCH="arm64" ;;
  armv7*|armhf) ARCH="armv7" ;;
esac
printf 'HOSTNAME=%s\nTYPE=%s\nARCH=%s\nCPU=%s\nRAM_MB=%s\nDISK_TOTAL_GB=%s\nDISK_FREE_GB=%s\nIFACE=%s\nOS=%s\n' "$HOST_NAME" "$TYPE" "$ARCH" "$CPU" "$RAM_MB" "$DISK_TOTAL_GB" "$DISK_FREE_GB" "$IFACE" "$OS_INFO"
"""


def ensure_orchestrator_keypair(
    ssh_dir: Path | str = DEFAULT_SSH_DIR,
    key_name: str = DEFAULT_KEY_NAME,
    comment: str = "sctest217-orchestrator",
) -> Dict[str, Any]:
    """Zajisti existenci Ed25519 SSH klice orchestratoru a vrati jeho cestu + verejny klic."""
    sdir = Path(ssh_dir)
    sdir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(sdir, 0o700)
    except OSError:
        pass
    priv = sdir / key_name
    pub = sdir / f"{key_name}.pub"
    if not priv.exists() or not pub.exists():
        subprocess.run(
            ["ssh-keygen", "-t", "ed25519", "-N", "", "-C", comment, "-f", str(priv)],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
    return {
        "private_key_path": str(priv),
        "public_key_path": str(pub),
        "public_key": pub.read_text(encoding="utf-8").strip(),
    }


def get_public_key(ssh_dir: Path | str = DEFAULT_SSH_DIR, key_name: str = DEFAULT_KEY_NAME) -> str:
    """Vrati verejny SSH klic orchestratoru (pokud jeste neexistuje, vygeneruje jej)."""
    return str(ensure_orchestrator_keypair(ssh_dir=ssh_dir, key_name=key_name)["public_key"])


def _parse_probe_output(stdout: str) -> Dict[str, Any]:
    data: Dict[str, str] = {}
    for line in stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k.strip().upper()] = v.strip()
    return {
        "hostname": data.get("HOSTNAME", ""),
        "target_type": data.get("TYPE", "bare_metal_server"),
        "arch": data.get("ARCH", "amd64"),
        "cpu_cores": int(data.get("CPU", "1") or 1),
        "ram_total_mb": int(data.get("RAM_MB", "0") or 0),
        "disk_total_gb": float(data.get("DISK_TOTAL_GB", "0") or 0.0),
        "disk_free_gb": float(data.get("DISK_FREE_GB", "0") or 0.0),
        "dds_iface": data.get("IFACE", "eth0") or "eth0",
        "os_info": data.get("OS", ""),
    }


def probe_target_ssh(
    mgmt_ip: str,
    ssh_user: str = "root",
    ssh_port: int = 22,
    ssh_dir: Path | str = DEFAULT_SSH_DIR,
    timeout_s: int = 8,
) -> Dict[str, Any]:
    """Overi bezheslove SSH spojeni a provede POSIX autodetekci typu stroje a HW zdroju."""
    kp = ensure_orchestrator_keypair(ssh_dir=ssh_dir)
    cmd = [
        "ssh",
        "-i",
        kp["private_key_path"],
        "-p",
        str(int(ssh_port)),
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"ConnectTimeout={timeout_s}",
        f"{ssh_user}@{mgmt_ip}",
        "sh -s",
    ]
    res = subprocess.run(
        cmd,
        input=POSIX_PROBE_SCRIPT,
        capture_output=True,
        text=True,
        timeout=timeout_s + 6,
    )
    if res.returncode != 0:
        return {
            "ok": False,
            "ssh_status": "ERROR",
            "error": (res.stderr or res.stdout).strip()[:300],
        }
    info = _parse_probe_output(res.stdout)
    return {"ok": True, "ssh_status": "READY", **info}


def bootstrap_target_ssh(
    mgmt_ip: str,
    password: str,
    ssh_user: str = "root",
    ssh_port: int = 22,
    ssh_dir: Path | str = DEFAULT_SSH_DIR,
    timeout_s: int = 12,
) -> Dict[str, Any]:
    """Nahraje verejny SSH klic orchestratoru na cil pomoci jednorazoveho hesla (`sshpass -e`).

    Heslo se neuklada na disk ani do databaze. Podporuje OpenSSH i OpenWrt Dropbear.
    Pokud uz bezheslovy SSH klic na stroji funguje, rovnou vrati vysledek autodetekce.
    """
    existing = probe_target_ssh(
        mgmt_ip=mgmt_ip,
        ssh_user=ssh_user,
        ssh_port=ssh_port,
        ssh_dir=ssh_dir,
        timeout_s=min(timeout_s, 6),
    )
    if existing.get("ok"):
        return existing

    if not password:
        raise ValueError("Pro prvotní nahrání SSH klíče je nutné zadat jednorázové heslo.")
    if not shutil.which("sshpass"):
        raise RuntimeError("Na serveru SCTEST217 chybí nástroj 'sshpass' pro nahrání SSH klíče.")

    kp = ensure_orchestrator_keypair(ssh_dir=ssh_dir)
    pubkey = kp["public_key"]

    env = dict(os.environ)
    env["SSHPASS"] = password
    safe_pub = pubkey.replace("'", "'\\''")
    remote_cmd = f"sh -s -- '{safe_pub}'"

    cmd = [
        "sshpass",
        "-e",
        "ssh",
        "-p",
        str(int(ssh_port)),
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "PubkeyAuthentication=no",
        "-o",
        f"ConnectTimeout={timeout_s}",
        f"{ssh_user}@{mgmt_ip}",
        remote_cmd,
    ]
    res = subprocess.run(
        cmd,
        input=POSIX_INSTALL_KEY_SCRIPT,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout_s + 10,
    )
    if res.returncode != 0:
        return {
            "ok": False,
            "ssh_status": "AUTH_FAILED",
            "error": (res.stderr or res.stdout).strip()[:300],
        }

    # Ihned ověřit bezheslové přihlášení a načíst HW/OS detaily
    probe = probe_target_ssh(
        mgmt_ip=mgmt_ip,
        ssh_user=ssh_user,
        ssh_port=ssh_port,
        ssh_dir=ssh_dir,
        timeout_s=timeout_s,
    )
    return probe
