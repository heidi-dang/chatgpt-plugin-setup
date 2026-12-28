"""Deterministic host-provision recovery tests using only isolated temp trees."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest

SPEC = importlib.util.spec_from_file_location(
    "host_provision",
    Path(__file__).resolve().parents[1] / "oneclick/host-provision-transaction.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class InjectedPowerLoss(BaseException):
    pass


class FakeAccounts:
    def __init__(self):
        self.groups = {}
        self.gshadows = {}
        self.users = {}
        self.calls = []

    def group(self, name):
        value = self.groups.get(name)
        return dict(value) if value else None

    def group_by_gid(self, gid):
        return next((dict(item) for item in self.groups.values() if item["gid"] == gid), None)

    def gshadow(self, name):
        value = self.gshadows.get(name)
        return dict(value) if value else None

    def user(self, name):
        value = self.users.get(name)
        return dict(value) if value else None

    def user_by_uid(self, uid):
        return next((dict(item) for item in self.users.values() if item["uid"] == uid), None)

    def all_gids(self):
        return {item["gid"] for item in self.groups.values()}

    def all_uids(self):
        return {item["uid"] for item in self.users.values()}

    def add_group(self, name, gid):
        self.calls.append(("groupadd", name, gid))
        if name in self.groups or self.group_by_gid(gid):
            raise RuntimeError("group collision")
        self.groups[name] = {"name": name, "gid": gid, "members": []}
        self.gshadows[name] = {
            "name": name, "locked": True, "admins": [], "members": [],
        }

    def add_user(self, name, uid, gid, home, shell):
        self.calls.append(("useradd", name, uid, gid))
        if name in self.users or self.user_by_uid(uid):
            raise RuntimeError("user collision")
        self.users[name] = {
            "name": name, "uid": uid, "gid": gid, "home": home,
            "shell": shell, "locked": True,
        }


class HostProvisionTransactionTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for relative in ("etc", "opt", "var/lib"):
            (self.root / relative).mkdir(parents=True, exist_ok=True)
        self.accounts = FakeAccounts()
        self.crash_at = None

    def fault(self, point):
        if point == self.crash_at:
            raise InjectedPowerLoss(point)

    def provisioner(self, fault=True):
        return MODULE.HostProvisioner(
            self.root,
            accounts=self.accounts,
            root_uid=os.getuid(),
            root_gid=os.getgid(),
            uid_range=(os.getuid(), os.getuid()),
            gid_range=(os.getgid(), os.getgid()),
            fault=self.fault if fault else None,
        )

    def test_fresh_commit_records_owned_resources_and_verifies(self):
        tx = self.provisioner()
        self.assertTrue(tx.provision())
        tx.verify()
        self.assertEqual(tx.document["phase"], "committed")
        self.assertEqual(len(self.accounts.calls), 2)
        for item in tx.document["directories"]:
            target = self.root / item["target"]
            info = target.stat()
            self.assertEqual(stat.S_IMODE(info.st_mode), item["mode"])
            self.assertEqual(info.st_uid, item["uid"])
            self.assertEqual(info.st_gid, item["gid"])
            self.assertEqual((info.st_dev, info.st_ino), (
                item["identity"]["dev"], item["identity"]["ino"],
            ))
            self.assertFalse((self.root / item["staging"]).exists())
        journal = tx.journal_path.read_text()
        self.assertNotIn("CPTR_API_TOKEN", journal)
        self.assertEqual(stat.S_IMODE(tx.journal_path.stat().st_mode), 0o600)

    def test_explicit_resume_is_idempotent_and_does_not_recreate_accounts(self):
        tx = self.provisioner()
        tx.provision()
        before = {
            item["target"]: (item["identity"]["dev"], item["identity"]["ino"])
            for item in tx.document["directories"]
        }
        calls = list(self.accounts.calls)
        self.assertFalse(self.provisioner().provision(resume=True))
        self.assertEqual(self.accounts.calls, calls)
        self.assertEqual(before, {
            item["target"]: (item["identity"]["dev"], item["identity"]["ino"])
            for item in tx._read_journal()["directories"]
        })

    def test_fresh_mode_refuses_existing_journal(self):
        self.provisioner().provision()
        with self.assertRaisesRegex(MODULE.ProvisionError, "explicit resume"):
            self.provisioner().provision(resume=False)

    def test_process_loss_after_group_add_resumes_without_duplicate_account(self):
        self.crash_at = "after_group_add"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        self.assertEqual(len(self.accounts.groups), 1)
        self.assertEqual(self.accounts.users, {})
        self.crash_at = None
        resumed = self.provisioner()
        self.assertTrue(resumed.provision(resume=True))
        self.assertEqual([call[0] for call in self.accounts.calls], ["groupadd", "useradd"])
        resumed.verify()

    def test_process_loss_after_user_add_resumes_without_rotating_identity(self):
        self.crash_at = "after_user_add"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        self.assertEqual(len(self.accounts.groups), 1)
        self.assertEqual(len(self.accounts.users), 1)
        saved_user = dict(self.accounts.users["cptr"])
        self.crash_at = None
        resumed = self.provisioner()
        resumed.provision(resume=True)
        self.assertEqual(self.accounts.users["cptr"], saved_user)
        self.assertEqual([call[0] for call in self.accounts.calls], ["groupadd", "useradd"])
        resumed.verify()

    def test_process_loss_after_directory_rename_recovers_by_inode(self):
        self.crash_at = "after_directory_publish:etc/cptr"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        journal = self.provisioner(fault=False)._read_journal()
        first = journal["directories"][0]
        target = self.root / first["target"]
        self.assertTrue(target.is_dir())
        self.assertEqual(first["state"], "ready")
        self.crash_at = None
        resumed = self.provisioner()
        resumed.provision(resume=True)
        resumed.verify()
        self.assertEqual(resumed.document["directories"][0]["state"], "published")

    def test_process_loss_after_staging_marker_recovers_owned_directory(self):
        self.crash_at = "after_directory_marker:etc/cptr"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        tx = self.provisioner(fault=False)
        journal = tx._read_journal()
        first = journal["directories"][0]
        stage = self.root / first["staging"]
        self.assertEqual((stage / MODULE.OWNERSHIP_MARKER).read_text().splitlines()[1],
                         journal["transaction"])
        self.crash_at = None
        tx.provision(resume=True)
        tx.verify()

    def test_foreign_staged_contents_are_never_published_or_deleted(self):
        self.crash_at = "after_directory_ready:etc/cptr"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        tx = self.provisioner(fault=False)
        first = tx._read_journal()["directories"][0]
        stage = self.root / first["staging"]
        target = self.root / first["target"]
        foreign = stage / "foreign.txt"
        foreign.write_text("keep")
        self.crash_at = None
        with self.assertRaisesRegex(MODULE.ProvisionError, "Unexpected contents in staged directory"):
            tx.provision(resume=True)
        self.assertEqual(foreign.read_text(), "keep")
        self.assertFalse(target.exists())

    def test_process_loss_after_state_lock_link_recovers_without_replacing_it(self):
        self.crash_at = "after_state_lock_publish"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        tx = self.provisioner(fault=False)
        journal = tx._read_journal()
        entry = journal["state_lock"]
        target = self.root / entry["target"]
        stage = self.root / entry["staging"]
        self.assertTrue(target.is_file())
        self.assertTrue(stage.is_file())
        self.assertEqual(target.stat().st_ino, stage.stat().st_ino)
        self.crash_at = None
        tx.provision(resume=True)
        tx.verify()
        self.assertFalse(stage.exists())
        self.assertEqual(target.stat().st_nlink, 1)

    def test_process_loss_after_state_lock_marker_resumes_by_transaction_identity(self):
        self.crash_at = "after_state_lock_marker"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        tx = self.provisioner(fault=False)
        journal = tx._read_journal()
        stage = self.root / journal["state_lock"]["staging"]
        self.assertIn(journal["transaction"], stage.read_text())
        self.crash_at = None
        tx.provision(resume=True)
        tx.verify()
        self.assertFalse(stage.exists())

    def test_preexisting_foreign_file_is_preserved(self):
        target = self.root / "etc/cptr"
        target.write_text("foreign")
        tx = self.provisioner()
        with self.assertRaisesRegex(MODULE.ProvisionError, "Existing CPTR resource"):
            tx.provision()
        self.assertEqual(target.read_text(), "foreign")
        self.assertEqual(self.accounts.calls, [])
        self.assertFalse(tx.journal_path.exists())

    def test_preexisting_symlink_is_not_followed_or_removed(self):
        target = self.root / "etc/cptr"
        outside = self.root / "outside"
        outside.write_text("untouched")
        target.symlink_to(outside)
        with self.assertRaisesRegex(MODULE.ProvisionError, "Existing CPTR resource"):
            self.provisioner().provision()
        self.assertTrue(target.is_symlink())
        self.assertEqual(outside.read_text(), "untouched")

    def test_foreign_target_added_during_resume_is_preserved(self):
        self.crash_at = "after_group_add"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        target = self.root / "etc/cptr"
        target.mkdir()
        (target / "foreign.txt").write_text("keep")
        self.crash_at = None
        with self.assertRaisesRegex(MODULE.ProvisionError, "Foreign directory conflict"):
            self.provisioner().provision(resume=True)
        self.assertEqual((target / "foreign.txt").read_text(), "keep")
        self.assertEqual(len(self.accounts.groups), 1)
        self.assertEqual(len(self.accounts.users), 1)

    def test_foreign_account_present_before_fresh_transaction_is_refused(self):
        self.accounts.groups["cptr"] = {
            "name": "cptr", "gid": os.getgid(), "members": [],
        }
        with self.assertRaisesRegex(MODULE.ProvisionError, "Existing CPTR group"):
            self.provisioner().provision()
        self.assertFalse((self.root / "etc/cptr").exists())
        self.assertFalse(self.provisioner(fault=False).journal_path.exists())

    def test_invalid_journal_fails_closed_without_repair(self):
        self.crash_at = "after_group_add"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        tx = self.provisioner(fault=False)
        document = tx._read_journal()
        document["phase"] = "delete-everything"
        tx.journal_path.write_text(json.dumps(document))
        tx.journal_path.chmod(0o600)
        with self.assertRaisesRegex(MODULE.ProvisionError, "journal header"):
            self.provisioner(fault=False).provision(resume=True)
        self.assertEqual(len(self.accounts.groups), 1)
        self.assertEqual(self.accounts.users, {})

    def test_journal_phase_cannot_skip_account_transition(self):
        self.crash_at = "after_group_add"
        with self.assertRaises(InjectedPowerLoss):
            self.provisioner().provision()
        tx = self.provisioner(fault=False)
        document = tx._read_journal()
        document["group"]["state"] = "complete"
        tx.journal_path.write_text(json.dumps(document))
        tx.journal_path.chmod(0o600)
        with self.assertRaisesRegex(MODULE.ProvisionError, "phase does not match"):
            self.provisioner(fault=False).provision(resume=True)
        self.assertEqual(self.accounts.users, {})

    def test_committed_identity_drift_is_refused_not_repaired(self):
        tx = self.provisioner()
        tx.provision()
        target = self.root / "etc/cptr"
        target.chmod(0o700)
        with self.assertRaisesRegex(MODULE.ProvisionError, "identity changed"):
            self.provisioner(fault=False).verify()
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)

    def test_second_concurrent_transaction_is_rejected(self):
        entered = threading.Event()
        release = threading.Event()
        errors = []

        def hold_lock(point):
            if point == "after_group_add":
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("test release timed out")

        first = MODULE.HostProvisioner(
            self.root, accounts=self.accounts, root_uid=os.getuid(),
            root_gid=os.getgid(), uid_range=(os.getuid(), os.getuid()),
            gid_range=(os.getgid(), os.getgid()), fault=hold_lock,
        )

        def run_first():
            try:
                first.provision()
            except BaseException as error:
                errors.append(error)

        worker = threading.Thread(target=run_first)
        worker.start()
        try:
            self.assertTrue(entered.wait(10))
            with self.assertRaisesRegex(MODULE.ProvisionError, "already active"):
                self.provisioner(fault=False).provision(resume=True)
        finally:
            release.set()
            # Real durable fsync operations can exceed ten seconds on a busy host.
            worker.join(60)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.provisioner(fault=False).verify()


if __name__ == "__main__":
    unittest.main()
