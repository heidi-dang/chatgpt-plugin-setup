"""Lifecycle regressions for the subprocess transfer worker."""
import ast
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "oneclick/artifact-resume.py"

class LifecycleTests(unittest.TestCase):
    def test_no_fork_or_pickle_worker_protocol(self):
        tree = ast.parse(SOURCE.read_text())
        calls = [n.func for n in ast.walk(tree) if isinstance(n, ast.Call)]
        prohibited = [n.attr for n in calls if isinstance(n, ast.Attribute)
                      and isinstance(n.value, ast.Name)
                      and ((n.value.id == "os" and n.attr == "fork")
                           or n.value.id == "pickle")]
        self.assertEqual(prohibited, [])

    def test_no_unbounded_worker_wait_or_pipe_read(self):
        tree = ast.parse(SOURCE.read_text())
        supervisors = {"_terminate_worker", "_run_subprocess_worker", "_run_fork_worker", "_reap_with_grace"}
        violations = []
        for fn in tree.body:
            if not isinstance(fn, ast.FunctionDef) or fn.name not in supervisors:
                continue
            for call in ast.walk(fn):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                    continue
                if call.func.attr == "wait" and not any(k.arg == "timeout" for k in call.keywords):
                    violations.append((fn.name, call.lineno, "wait"))
                if call.func.attr == "waitpid" and len(call.args) == 2 and isinstance(call.args[1], ast.Constant) and call.args[1].value == 0:
                    violations.append((fn.name, call.lineno, "waitpid"))
                if call.func.attr == "read" and not call.args and isinstance(call.func.value, ast.Attribute) and call.func.value.attr == "stdout":
                    violations.append((fn.name, call.lineno, "read"))
        self.assertEqual(violations, [])

if __name__ == "__main__":
    unittest.main()
