"""Real cross-filesystem publication on a private fixture mount only."""
import os
from pathlib import Path
import subprocess
import unittest
from test_development_orchestrator import OrchestratorTests

class CrossDeviceFixture(OrchestratorTests):
    def setUp(self):
        super().setUp()
        if os.geteuid() != 0 or os.readlink("/proc/self/ns/mnt") == os.readlink("/proc/1/ns/mnt"):
            self.fail("fixture requires root in a private mount namespace")
        target = self.release_path().parent
        subprocess.run(["mount","-t","tmpfs","-o","size=64m,mode=0755","tmpfs",str(target)],check=True,timeout=10)
        self.addCleanup(lambda: subprocess.run(["umount",str(target)],check=True,timeout=10))
        self.assertNotEqual(target.stat().st_dev,self.state_dir.stat().st_dev)

if __name__ == "__main__":
    suite=unittest.TestSuite([CrossDeviceFixture("test_signed_prebuilt_preparation_and_cache_reuse")])
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
