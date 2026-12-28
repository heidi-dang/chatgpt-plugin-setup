#!/usr/bin/env python3
"""Exercise the pinned backend's real bootstrap/recovery contract in temp storage."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest


TOKEN_A = "A" * 64
TOKEN_B = "B" * 64
INSPECT_IDENTITY = r"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from sqlalchemy import select
from cptr.models import ControlApiKey, User
from cptr.models.users import Auth
from cptr.utils.db import get_db

async def inspect():
    async with await get_db() as db:
        users = (await db.scalars(select(User))).all()
        auths = (await db.scalars(select(Auth))).all()
        keys = (await db.scalars(select(ControlApiKey))).all()
    token_path = Path(os.environ["CPTR_DATA_DIR"]) / "oneclick-bootstrap.env"
    token_file = token_path.read_bytes() if token_path.exists() else b""
    match = re.fullmatch(rb"CPTR_API_TOKEN=([A-Za-z0-9_-]{64})\n", token_file)
    expected_token = sys.argv[1] if len(sys.argv) > 1 else (
        match.group(1).decode("ascii") if match else ""
    )
    expected_hash = hashlib.sha256(expected_token.encode("ascii")).hexdigest() if expected_token else None
    return {
        "users": sorted((row.id, row.role) for row in users),
        "auths": sorted((row.username, row.user_id) for row in auths),
        "keys": sorted(
            (row.id, row.user_id, row.name, tuple(sorted(row.scopes)))
            for row in keys
        ),
        "key_matches_expected_token": bool(
            expected_hash and any(row.key_hash == expected_hash for row in keys)
        ),
    }

print(json.dumps(asyncio.run(inspect()), sort_keys=True))
"""


class BackendBootstrapIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if os.geteuid() == 0:
            raise RuntimeError("Run this integration test as the unprivileged CPTR service account")
        if sys.prefix == sys.base_prefix:
            raise RuntimeError("Run this integration test with the pinned backend virtual environment")
        cls.python = Path(sys.executable)

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="cptr-bootstrap-integration-", dir="/tmp")
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def new_data_dir(self, name: str) -> Path:
        path = self.root / name
        path.mkdir(mode=0o700)
        return path

    @staticmethod
    def write_token(path: Path, token: str) -> bytes:
        payload = f"CPTR_API_TOKEN={token}\n".encode("ascii")
        path.write_bytes(payload)
        path.chmod(0o600)
        return payload

    def bootstrap(self, data_dir: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                str(self.python),
                "-m",
                "cptr.oneclick_bootstrap",
                "--fresh",
                "--output",
                str(data_dir / "oneclick-bootstrap.env"),
            ],
            env=self.backend_env(data_dir),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def stage_token(self, data_dir: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                str(self.python),
                "-c",
                "import sys; from cptr.oneclick_bootstrap import load_or_create_token; "
                "load_or_create_token(sys.argv[1])",
                str(data_dir / "oneclick-bootstrap.env"),
            ],
            env=self.backend_env(data_dir),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    @staticmethod
    def backend_env(data_dir: Path) -> dict[str, str]:
        env = os.environ.copy()
        env.pop("CPTR_DATA_DIR", None)
        env["CPTR_DATA_DIR"] = str(data_dir)
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def identity_snapshot(
        self, data_dir: Path, expected_token: str | None = None
    ) -> dict[str, object]:
        command = [str(self.python), "-c", INSPECT_IDENTITY]
        if expected_token is not None:
            command.append(expected_token)
        result = subprocess.run(
            command,
            env=self.backend_env(data_dir),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        return json.loads(result.stdout)

    def assert_bootstrap_succeeded(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])

    def test_valid_repeat_preserves_token_and_database_identity(self) -> None:
        data_dir = self.new_data_dir("valid-repeat")
        token_path = data_dir / "oneclick-bootstrap.env"

        self.assertEqual(self.stage_token(data_dir).returncode, 0)
        self.assertFalse((data_dir / "app.db").exists())
        first = self.bootstrap(data_dir)
        self.assert_bootstrap_succeeded(first)
        token_before = token_path.read_bytes()
        token_stat_before = token_path.stat()
        self.assertEqual(token_stat_before.st_uid, os.getuid())
        self.assertEqual(token_stat_before.st_mode & 0o777, 0o600)
        inode_before = token_stat_before.st_ino
        identity_before = self.identity_snapshot(data_dir)

        self.assertEqual(self.stage_token(data_dir).returncode, 0)
        second = self.bootstrap(data_dir)
        self.assert_bootstrap_succeeded(second)

        self.assertEqual(token_path.read_bytes(), token_before)
        self.assertEqual(token_path.stat().st_ino, inode_before)
        self.assertEqual(self.identity_snapshot(data_dir), identity_before)
        self.assertTrue(identity_before["key_matches_expected_token"])
        self.assertEqual(len(identity_before["users"]), 1)
        self.assertEqual(identity_before["auths"], [["cptr-oneclick", identity_before["users"][0][0]]])
        self.assertEqual(len(identity_before["keys"]), 1)
        self.assertEqual(identity_before["keys"][0][1], identity_before["users"][0][0])
        self.assertEqual(identity_before["keys"][0][2], "oneclick-readonly")
        self.assertEqual(
            identity_before["keys"][0][3],
            ["coding:read", "git:read", "task:read", "workspace:read"],
        )

    def test_offline_verifier_preserves_real_identity(self):
        data_dir = self.new_data_dir("offline-verifier")
        self.assert_bootstrap_succeeded(self.bootstrap(data_dir))
        verify = runpy.run_path(str(Path(__file__).with_name("verify-database-identity.py")))["verify"]
        before = {p.name: p.read_bytes() for p in data_dir.iterdir() if p.is_file()}
        verify(data_dir)
        self.assertEqual(before, {p.name: p.read_bytes() for p in data_dir.iterdir() if p.is_file()})

    def test_malformed_staged_credential_fails_without_replacement(self) -> None:
        data_dir = self.new_data_dir("malformed-token")
        token_path = data_dir / "oneclick-bootstrap.env"
        malformed = b"CPTR_API_TOKEN=not-a-valid-token\n"
        token_path.write_bytes(malformed)
        token_path.chmod(0o600)

        result = self.bootstrap(data_dir)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid staged credential", result.stderr)
        self.assertEqual(token_path.read_bytes(), malformed)
        identity = self.identity_snapshot(data_dir)
        self.assertEqual(
            identity,
            {
                "auths": [],
                "key_matches_expected_token": False,
                "keys": [],
                "users": [],
            },
        )

    def test_unsafe_credential_mode_fails_without_replacement(self) -> None:
        data_dir = self.new_data_dir("unsafe-token-mode")
        token_path = data_dir / "oneclick-bootstrap.env"
        token = self.write_token(token_path, TOKEN_A)
        token_path.chmod(0o640)

        result = self.bootstrap(data_dir)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unsafe credential file", result.stderr)
        self.assertEqual(token_path.read_bytes(), token)
        self.assertEqual(token_path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(
            self.identity_snapshot(data_dir),
            {
                "auths": [],
                "key_matches_expected_token": False,
                "keys": [],
                "users": [],
            },
        )

    def test_database_credential_mismatch_fails_closed_without_rotation(self) -> None:
        data_dir = self.new_data_dir("db-mismatch")
        self.assert_bootstrap_succeeded(self.bootstrap(data_dir))
        original_token = (
            (data_dir / "oneclick-bootstrap.env").read_text("ascii").strip().split("=", 1)[1]
        )
        identity_before = self.identity_snapshot(data_dir, original_token)
        self.assertTrue(identity_before["key_matches_expected_token"])

        token_path = data_dir / "oneclick-bootstrap.env"
        mismatched_token = self.write_token(token_path, TOKEN_B)
        inode_before = token_path.stat().st_ino
        self.assertEqual(self.stage_token(data_dir).returncode, 0)
        result = self.bootstrap(data_dir)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Existing identity cannot be recovered with staged credential", result.stderr)
        self.assertEqual(token_path.read_bytes(), mismatched_token)
        self.assertEqual(token_path.stat().st_ino, inode_before)
        self.assertFalse(self.identity_snapshot(data_dir)["key_matches_expected_token"])
        self.assertEqual(self.identity_snapshot(data_dir, original_token), identity_before)

    def test_interruption_after_token_staging_resumes_same_identity(self) -> None:
        data_dir = self.new_data_dir("interrupted-after-token")
        token_path = data_dir / "oneclick-bootstrap.env"
        self.assertEqual(self.stage_token(data_dir).returncode, 0)
        staged_token = token_path.read_bytes()
        self.assertFalse((data_dir / "app.db").exists())

        first_resume = self.bootstrap(data_dir)
        self.assert_bootstrap_succeeded(first_resume)
        identity_after_resume = self.identity_snapshot(data_dir)
        inode_after_resume = token_path.stat().st_ino

        second_resume = self.bootstrap(data_dir)
        self.assert_bootstrap_succeeded(second_resume)

        self.assertEqual(token_path.read_bytes(), staged_token)
        self.assertEqual(token_path.stat().st_ino, inode_after_resume)
        self.assertEqual(self.identity_snapshot(data_dir), identity_after_resume)
        self.assertTrue(identity_after_resume["key_matches_expected_token"])
        self.assertEqual(len(identity_after_resume["users"]), 1)
        self.assertEqual(len(identity_after_resume["auths"]), 1)
        self.assertEqual(len(identity_after_resume["keys"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
