"""Node qualification and privileged-override policy tests."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location(
    "node_runtime", Path(__file__).resolve().parents[1] / "oneclick/node_runtime.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class NodeRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runtime = Path(self.temp.name) / "node"
        self.runtime.write_text("#!/bin/sh\nprintf '22\\n'\n")
        self.runtime.chmod(0o700)
        self.ci_env = {
            "GITHUB_ACTIONS": "true",
            "CPTR_ONECLICK_CI": "true",
            "CPTR_NODE_RUNTIME": str(self.runtime),
        }

    def test_accepts_node_22_override_only_for_unprivileged_ci(self):
        result = MODULE.resolve_node_runtime(
            self.ci_env, effective_uid=os.getuid(), canonical_paths=()
        )
        self.assertEqual(result, self.runtime)

    def test_rejects_runtime_override_for_root_even_with_ci_flags(self):
        with self.assertRaisesRegex(ValueError, "Privileged Node runtime overrides"):
            MODULE.resolve_node_runtime(self.ci_env, effective_uid=0, canonical_paths=())

    def test_rejects_override_without_both_ci_flags(self):
        with self.assertRaisesRegex(ValueError, "restricted to unprivileged CI"):
            MODULE.resolve_node_runtime(
                {"CPTR_NODE_RUNTIME": str(self.runtime)},
                effective_uid=os.getuid(), canonical_paths=(),
            )

    def test_rejects_node_major_other_than_22(self):
        self.runtime.write_text("#!/bin/sh\nprintf '24\\n'\n")
        self.runtime.chmod(0o700)
        with self.assertRaisesRegex(ValueError, "Node 22 is required"):
            MODULE.resolve_node_runtime(
                self.ci_env, effective_uid=os.getuid(), canonical_paths=()
            )

    def test_canonical_runtime_requires_root_controlled_path(self):
        with self.assertRaisesRegex(ValueError, "not root-owned and protected"):
            MODULE.resolve_node_runtime(
                {}, effective_uid=0, root_uid=0,
                canonical_paths=(self.runtime,),
            )

    def test_missing_approved_runtime_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "No qualified Node 22 runtime"):
            MODULE.resolve_node_runtime({}, effective_uid=os.getuid(), canonical_paths=())


if __name__ == "__main__":
    unittest.main()
