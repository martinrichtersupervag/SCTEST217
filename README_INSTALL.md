# SCTEST217 – Installation & Administration Guide

This document covers Proxmox cluster setup, Ansible deployment, SSH key provisioning, HTTPS/TLS certificates, and operational troubleshooting for **SCTEST217**.

For day-to-day scientific and web UI usage, see [`README.md`](README.md). For CLI and Python SDK usage, see [`README_CLI.md`](README_CLI.md).

---

## 1. Proxmox Clusters

| Node | IP / Web UI | Role |
| :--- | :--- | :--- |
| **`hermes`** | `https://192.168.0.232:8006/` | Primary control node & permanent **core cluster (`CT 311–315`)** (Debian 13 `trixie`, 8 GB RAM) |
| **`hermes2`** | `https://192.168.0.233:8006/` | Secondary Proxmox node for isolated testbed workloads & experiments |

### Core Cluster Containers (`hermes`)

| CTID | Hostname | IP | Resources | Services | `onboot` |
| :---: | :--- | :--- | :--- | :--- | :---: |
| **311** | `sctest217-kadi` | `192.168.0.240` | 4 vCPU, 3 GB RAM, 80 GB | Kadi4Mat (`:80`, HTTPS `:443`), Zenodo Sandbox (`:8095`) | `1` |
| **312** | `sctest217-core` | `192.168.0.241` | 2 vCPU, 1 GB RAM, 25 GB | SCTEST217 Core Web UI & API (`:8501`, HTTPS `:443`) | `1` |
| **313** | `sctest217-monitoring` | `192.168.0.242` | 2 vCPU, 2.5 GB RAM, 20 GB | Prometheus (`:9090`), Grafana (`:3000`, HTTPS `:443`) | `1` |
| **314** | `sctest217-git` | `192.168.0.243` | 1 vCPU, 512 MB RAM, 10 GB | Forgejo Git, Pull Mirror & PyPI Registry (`:3000`, HTTPS `:443`) | `1` |
| **315** | `sctest217-jupyter` | `192.168.0.244` | 2 vCPU, 1.5 GB RAM, 25 GB | Shared JupyterLab (`:8888`, HTTPS `:443`) + `papermill` | `1` |
| **320+** | `sctest217-proj-<id>` | `192.168.0.245+` | 2 vCPU, 2 GB RAM, 20 GB | Optional dedicated project JupyterLab (`create_project.yml`) | `0` |

---

## 2. Deployment Policy (Git-Only Workflow)

- All code and configuration changes are made **locally** in the repository.
- Changes are always **committed and pushed** to the remote Git repository.
- Servers and containers deploy **only via `git pull` / `ansible.builtin.git`** (ad-hoc `scp`/`rsync` patches to code directories are prohibited).

### Initial Setup on `hermes` (Debian 13 `trixie`)

On a fresh Proxmox node without an enterprise subscription, install `git` (and optionally `mkcert` + `libnss3-tools` for generating TLS certificates directly on Linux) using `debian.sources` (to avoid `401 Unauthorized` from `enterprise.proxmox.com`):

```bash
apt-get update -qq -o Dir::Etc::sourcelist=/etc/apt/sources.list.d/debian.sources -o Dir::Etc::sourceparts=/dev/null
apt-get install -y -qq -o Dir::Etc::sourcelist=/etc/apt/sources.list.d/debian.sources -o Dir::Etc::sourceparts=/dev/null git mkcert libnss3-tools
git clone https://github.com/martinrichtersupervag/SCTEST217.git /root/SCTEST217
```

#### Generating TLS Certificates on Linux (`hermes`)
```bash
# 1. Create local CA (export rootCA.pem from `mkcert -CAROOT` to trust on client PCs)
mkcert -install

# 2. Proxmox Web UI certificate (optional, replaces default cert without SAN)
mkdir -p /etc/sctest217/tls && chmod 700 /etc/sctest217/tls
mkcert -cert-file /etc/sctest217/tls/pve-hermes.pem -key-file /etc/sctest217/tls/pve-hermes-key.pem 192.168.0.232 hermes
pvenode cert set /etc/sctest217/tls/pve-hermes.pem /etc/sctest217/tls/pve-hermes-key.pem --force --restart

# 3. Shared multi-SAN certificate for core containers CT 311–315
mkcert -cert-file /etc/sctest217/tls/sctest217.pem -key-file /etc/sctest217/tls/sctest217-key.pem \
  192.168.0.240 sctest217-kadi \
  192.168.0.241 sctest217-core \
  192.168.0.242 sctest217-monitoring \
  192.168.0.243 sctest217-git \
  192.168.0.244 sctest217-jupyter
chmod 644 /etc/sctest217/tls/sctest217.pem && chmod 600 /etc/sctest217/tls/sctest217-key.pem
```

> Copy `rootCA.pem` from the path printed by `mkcert -CAROOT` (typically `/root/.local/share/mkcert/rootCA.pem`) to student/admin workstations and import it into the OS/browser Trusted Root Certification Authorities store.

---

## 3. Ansible Playbooks

Run all playbooks from `/root/SCTEST217/ansible` on `hermes` after `git -C /root/SCTEST217 pull origin main`:

### Deploy or Update the Full Core Cluster (`CT 311–315`)
```bash
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml
```

### Partial Deploy / Update by Tag
Play 1 (`proxmox_lxc`) carries the `always` tag, so container existence and SSH key synchronization run automatically even when targeting a single service tag:

```bash
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml --tags lxc
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml --tags kadi4mat
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml --tags core
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml --tags monitoring
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml --tags forgejo
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml --tags jupyter
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml --tags tls
```

### Destroy the Full Core Cluster (`CT 311–315`)
> **Warning:** Permanently deletes all containers listed in `sctest217_core_containers` and their data.

```bash
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/destroy_core.yml
```

### Creating Projects
Projects are registered through the **SCTEST217 Core Web UI** (`http://192.168.0.241:8501/projects/new`, profile `external_rdm` or `ansible_testbed`), which automatically initializes Kadi4Mat collections (`01-bronze` / `02-silver` / `03-gold`), links the shared JupyterLab workspace (`/workspace/<project_id>/` on `CT 315`), and works with the SSH keys managed under `/targets` and the TLS certificates configured below. Static YAML manifests under `projects/` are no longer used.

---

## 4. HTTPS / TLS Setup (`mkcert`)

Internal certificates are **never committed to Git**. Store them on `hermes` in `/etc/sctest217/tls/` (`chmod 700`).

### 4.1 Install `mkcert` on Windows (Admin Workstation)
```powershell
winget install --id FiloSottile.mkcert -e
# Restart PowerShell, then:
mkcert -install
```
To trust the local CA on other school PCs, distribute `rootCA.pem` from the folder printed by `mkcert -CAROOT`.

### 4.2 Proxmox Web UI Certificates (`hermes` & `hermes2`)
Proxmox's default certificate on `hermes` lacks a `subjectAltName` extension, which modern browsers reject. Generate per-node certs and activate them with `pvenode`:

```powershell
mkcert -cert-file pve-hermes.pem -key-file pve-hermes-key.pem 192.168.0.232 hermes
mkcert -cert-file pve-hermes2.pem -key-file pve-hermes2-key.pem 192.168.0.233 hermes2
```
Upload and activate on each Proxmox node:
```bash
pvenode cert set pve-hermes.pem pve-hermes-key.pem --force --restart
```

### 4.3 Core Cluster HTTPS Reverse Proxy (`CT 311–315`)
The reusable Ansible role `ansible/roles/tls_proxy` looks in `{{ tls_certs_dir }}` (`/etc/sctest217/tls` on `hermes`) for:
1. a per-host certificate (`<hostname>.pem` + `<hostname>-key.pem`), or
2. a shared multi-SAN certificate (`sctest217.pem` + `sctest217-key.pem`).

If no certificate is found, the role skips gracefully without failing deployment.

Generate one shared multi-SAN cert covering all 5 core containers:
```powershell
mkcert -cert-file sctest217.pem -key-file sctest217-key.pem 192.168.0.240 sctest217-kadi 192.168.0.241 sctest217-core 192.168.0.242 sctest217-monitoring 192.168.0.243 sctest217-git 192.168.0.244 sctest217-jupyter
```
Upload to `hermes:/etc/sctest217/tls/` (`chmod 644 sctest217.pem && chmod 600 sctest217-key.pem`) and apply:
```bash
cd /root/SCTEST217/ansible
ansible-playbook -i inventories/proxmox/hosts.yml playbooks/deploy_core.yml --tags tls
```

Notes:
- Original internal HTTP ports (`:80`, `:8095`, `:8501`, `:9090`, `:3000`, `:8888`) remain active so internal API calls and Prometheus scrapes continue working.
- On `CT 311` (`sctest217-kadi`), host `nginx` binds only `:443` (no `:80` redirect) because Docker's `nginx` already owns `:80`.
- `nginx` enables WebSocket headers (`Upgrade` / `Connection`) for Grafana and JupyterLab.

---

## 5. Offline Forgejo Mirror, PyPI Registry & Daily Sync

To eliminate failures caused by unstable internet/modem links during repeated testbed runs, `CT 314` (Forgejo) serves both as a **daily Git Pull Mirror** and as a **local PyPI Package Registry**:

1. **Credentials on `CT 312` (`/etc/sctest217/forgejo.env`, mode `0600`):**
   - Contains `FORGEJO_URL`, `FORGEJO_OWNER`, and `FORGEJO_TOKEN` (PAT with `write:repository,write:package,read:user`).
2. **Daily sync script & systemd timer (`sync-deps-to-forgejo.timer`):**
   - Script: `scripts/sync_deps_to_forgejo.py` (uses `--only-binary=:all:` for `cp310` / `cp311` `manylinux` wheels and sends `sha256_digest` + wheel metadata to Forgejo PyPI).
   - Playbook: `ansible/playbooks/sync_forgejo_timer.yml` (runs daily at `03:00`).
3. **Enabling offline mirror mode on `CT 312` (`/etc/systemd/system/sctest217-core.service.d/offline.conf`):**
   ```ini
   [Service]
   Environment="SCTEST217_FORGEJO_URL=http://192.168.0.243:3000"
   Environment="SCTEST217_FORGEJO_OWNER=mrichter"
   Environment="SCTEST217_FORGEJO_MIRROR_ENABLED=true"
   Environment="SCTEST217_PIP_INDEX_URL=http://192.168.0.243:3000/api/packages/mrichter/pypi/simple/"
   ```
   When enabled, `TestRunOrchestrator` clones from the LAN Forgejo mirror while recording the user's primary upstream URL in `run_manifest.json` provenance.
4. **Golden LXC templates on testbed Proxmox hosts (e.g. `hermes2`):**
   - During initial infrastructure bootstrap (or after migration to new hardware), run the testbed's `ansible/build_templates.yml` once to pre-build `debian-12-decosis.tar.zst` and `ubuntu-22.04-decosis.tar.zst` in `/var/lib/vz/template/cache/`.
   - `provision.yml` automatically detects these templates and falls back to standard Debian/Ubuntu templates if absent.

---

## 6. Known Operational Notes & Troubleshooting

- **SSH host key changed after rebuild:** Clear the cached key on your workstation:
  ```powershell
  ssh-keygen -R 192.168.0.244
  ```
- **Debian 13 LXC memory during `apt-get`:** `proxmox_lxc` installs packages with `--no-install-recommends` to prevent `python3-pip` from pulling compilers and exhausting RAM on the 8 GB `hermes` host.
- **IPv6 timeouts inside LXC:** `monitoring` and `tls_proxy` force IPv4 (`-o Acquire::ForceIPv4=true`, `curl -4`) because some external registries intermittently time out over IPv6.
- **Grafana 13 initial DB migration:** Takes >60 s on first boot; `monitoring/tasks/main.yml` waits up to `180 s`.
- **NumPy compatibility on Python 3.13 (`CT 315`):** `pyproject.toml` pins `numpy>=1.26,<2.4` so Python 3.13 gets prebuilt wheels while preserving `np.trapz` alongside `np.trapezoid`.
- **Grafana settings:** Configured via systemd drop-in `/etc/systemd/system/grafana-server.service.d/sctest217.conf` (`GF_AUTH_ANONYMOUS_*`, `GF_USERS_DEFAULT_THEME`) rather than editing `grafana.ini` with regex.
- **Forgejo `app.ini`:** Deployed with `force: false` so subsequent Ansible runs do not reset `INSTALL_LOCK` after initial setup.

---

## 7. Running Unit Tests

```bash
pip install -e ".[dev]"
pytest -v
```
