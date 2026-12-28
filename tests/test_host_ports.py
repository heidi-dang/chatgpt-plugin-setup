"""Existing-host non-destructive port assignment and immutable recovery."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('host_ports', Path(__file__).resolve().parents[1] / 'oneclick/host-ports.py')
ports = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ports)


class HostPortsTests(unittest.TestCase):
    def state(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        root.chmod(0o700)
        return root

    def test_occupied_ports_fall_back_and_reuse_is_stable(self):
        root = self.state()
        with patch.object(ports, 'available', side_effect=lambda port: port not in (8000, 8787)):
            first = ports.allocate(root, os.getuid())
        self.assertEqual(first, {'backend': 18000, 'mcp': 18787})
        self.assertEqual(ports.read_ports(root/'ports.json', os.getuid()), first)
        with patch.object(ports, 'available', side_effect=AssertionError('no renumbering')):
            self.assertEqual(ports.allocate(root, os.getuid()), first)
        self.assertEqual((root/'ports.json').stat().st_mode & 0o777, 0o600)

    def test_port_journal_never_requires_unlink_after_publication(self):
        root = self.state()
        # A process death between hard-link publication and temporary-name
        # removal leaves the journal with two links forever. Atomic rename
        # must complete without relying on a subsequent unlink operation.
        with patch.object(ports, "available", return_value=True):
            with patch.object(ports.os, "unlink", side_effect=RuntimeError("interrupted after publication")):
                assigned = ports.allocate(root, os.getuid())
        self.assertEqual((root / "ports.json").stat().st_nlink, 1)
        with patch.object(ports, "available", side_effect=AssertionError("must not renumber")):
            self.assertEqual(ports.allocate(root, os.getuid()), assigned)

    def test_unavailable_candidates_fail_without_creating_journal(self):
        root = self.state()
        with patch.object(ports, 'available', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'No safe'):
                ports.allocate(root, os.getuid())
        self.assertFalse((root/'ports.json').exists())

    def test_foreign_symlink_and_malformed_journal_refused(self):
        root = self.state()
        journal = root/'ports.json'
        journal.symlink_to(root/'foreign')
        with self.assertRaises(OSError):
            ports.allocate(root, os.getuid())
        journal.unlink()
        journal.write_text('{"version":1,"backend":8000,"mcp":8000}')
        journal.chmod(0o600)
        with self.assertRaisesRegex(ValueError, 'Invalid'):
            ports.allocate(root, os.getuid())

    def test_untrusted_parent_refused_without_writes(self):
        root = self.state()
        root.chmod(0o777)
        with self.assertRaisesRegex(ValueError, 'Untrusted'):
            ports.allocate(root, os.getuid())
        self.assertFalse((root/'ports.lock').exists())

    def test_actual_loopback_listener_is_preserved(self):
        import socket
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            self.assertFalse(ports.available(listener.getsockname()[1]))
            self.assertEqual(listener.fileno() >= 0, True)

if __name__ == '__main__':
    unittest.main()
