"""Unit tests for Forgejo pull-mirror helper and automatic warm batch execution mode."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from sctest217.config import settings
from sctest217.orchestrator.runner import TestRunOrchestrator
from sctest217.registry import ProjectRegistry
from sync_deps_to_forgejo import build_mirror_payload, derive_repo_name


class TestOfflineForgejoAndWarmBatch(unittest.TestCase):
    def test_derive_repo_name_and_mirror_payload(self):
        self.assertEqual(
            derive_repo_name("https://github.com/martinrichtersupervag/5gddstestbed.git"),
            "5gddstestbed",
        )
        self.assertEqual(
            derive_repo_name("git@github.com:martinrichtersupervag/SCTEST217.git"),
            "SCTEST217",
        )
        payload = build_mirror_payload("https://github.com/org/repo.git", "repo", interval="24h")
        self.assertTrue(payload["mirror"])
        self.assertEqual(payload["mirror_interval"], "24h")
        self.assertEqual(payload["repo_name"], "repo")

    def test_submit_batch_defaults_to_warm_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reg = ProjectRegistry(tmp_path / "reg.sqlite3")
            reg.upsert_project(
                project_id="5gtestbed",
                title="5G Testbed",
                repo_url="https://github.com/martinrichtersupervag/5gddstestbed.git",
                repo_ref="master",
            )
            reg.upsert_target(
                target_id="hermes2",
                site_profile="home",
                target_type="proxmox_lxc_host",
                mgmt_ip="192.168.0.233",
                cpu_cores=16,
                ram_total_mb=32768,
                disk_free_gb=200.0,
            )
            orch = TestRunOrchestrator(reg, work_root=tmp_path / "runs", dry_run=True)

            # Prevent background scheduler from picking up the batch immediately during test assertions
            with patch.object(orch, "start_scheduler", lambda: None):
                runs = orch.submit_batch(
                    repeat_count=3,
                    project_id="5gtestbed",
                    title="Batch Test",
                    operator_username="mrichter",
                    role_assignments=[
                        {"role": "dds_nodes", "target_id": "hermes2"},
                        {"role": "ros2_nodes", "target_id": "hermes2"},
                        {"role": "gateway_nodes", "target_id": "hermes2"},
                        {"role": "monitoring_nodes", "target_id": "hermes2"},
                    ],
                    teardown_policy="destroy_nodes",
                )

            self.assertEqual(len(runs), 3)
            self.assertEqual(runs[0]["project_params"]["execution_mode"], "cold")
            self.assertEqual(runs[0]["teardown_policy"], "stop_services")
            self.assertEqual(runs[1]["project_params"]["execution_mode"], "warm")
            self.assertEqual(runs[1]["teardown_policy"], "stop_services")
            self.assertEqual(runs[2]["project_params"]["execution_mode"], "warm")
            self.assertEqual(runs[2]["teardown_policy"], "destroy_nodes")

    def test_effective_repo_url_and_warm_state_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reg = ProjectRegistry(tmp_path / "reg.sqlite3")
            orch = TestRunOrchestrator(reg, work_root=tmp_path / "runs", dry_run=True)
            primary = "https://github.com/martinrichtersupervag/5gddstestbed.git"

            with patch.object(settings, "forgejo_mirror_enabled", False):
                self.assertEqual(orch._effective_repo_url(primary), primary)

            with patch.object(settings, "forgejo_mirror_enabled", True), \
                 patch.object(settings, "forgejo_url", "http://192.168.0.243:3000"), \
                 patch.object(settings, "forgejo_owner", "mrichter"):
                self.assertEqual(
                    orch._effective_repo_url(primary),
                    "http://192.168.0.243:3000/mrichter/5gddstestbed.git",
                )

            self.assertIsNone(orch._read_warm_state(0))
            orch._write_warm_state(0, "5gtestbed", "abc12345", primary)
            st = orch._read_warm_state(0)
            self.assertEqual(st["commit_sha"], "abc12345")
            orch._clear_warm_state(0)
            self.assertIsNone(orch._read_warm_state(0))


if __name__ == "__main__":
    unittest.main()
