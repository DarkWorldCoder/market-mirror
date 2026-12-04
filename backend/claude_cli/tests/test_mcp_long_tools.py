"""MCP server: every tool whose branch can start a background job() is listed in LONG_TOOLS.

LONG_TOOLS is what makes tools/list advertise execution.taskSupport, so a job-backed tool missing from it forces
task clients to poll job_status. A branch counts as job-backed when job() is reached from it, directly or through
any chain of module-level helpers (e.g. `return market_test(...)` -> job(...)). This reads the server source with
ast (no import, no subprocess).
"""

import ast
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MCP = os.path.abspath(os.path.join(HERE, "..", "..", "..", "plugin", "skills", "market-mirror", "scripts", "mcp_server.py"))


def _long_tools(tree):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "LONG_TOOLS" for t in node.targets):
            return {elt.value for elt in node.value.elts}
    raise AssertionError("LONG_TOOLS not found in mcp_server.py")


def _called_names(node):
    """Names of every plain-name call (f(...)) inside node."""
    return {sub.func.id for sub in ast.walk(node) if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name)}


def _starts_job(name, funcs, seen=None):
    """True when the module-level function `name` calls job(), directly or through other module-level helpers."""
    seen = set() if seen is None else seen
    if name in seen or name not in funcs:
        return False
    seen.add(name)
    calls = _called_names(funcs[name])
    return "job" in calls or any(_starts_job(c, funcs, seen) for c in calls)


def _job_backed_tools(tree):
    """Names X of the `if name == "X":` branches of call() whose body reaches job(...)."""
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    call_fn = funcs["call"]
    names = set()
    for node in ast.walk(call_fn):
        if not isinstance(node, ast.If):
            continue
        t = node.test
        if (isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == "name"
                and len(t.ops) == 1 and isinstance(t.ops[0], ast.Eq)
                and isinstance(t.comparators[0], ast.Constant) and isinstance(t.comparators[0].value, str)):
            body_calls = set()
            for stmt in node.body:
                body_calls |= _called_names(stmt)
            if "job" in body_calls or any(_starts_job(c, funcs) for c in body_calls):
                names.add(t.comparators[0].value)
    return names


class LongToolsCoverJobTools(unittest.TestCase):
    def test_every_job_backed_tool_is_in_long_tools(self):
        with open(MCP, encoding="utf-8") as f:
            tree = ast.parse(f.read(), MCP)
        missing = _job_backed_tools(tree) - _long_tools(tree)
        self.assertFalse(missing, f"job-backed tools missing from LONG_TOOLS: {sorted(missing)}")

    def test_helper_reaching_job_is_detected(self):
        # the helper path must count: market_test's branch only reaches job() through market_test()
        with open(MCP, encoding="utf-8") as f:
            tree = ast.parse(f.read(), MCP)
        self.assertIn("market_test", _job_backed_tools(tree))


if __name__ == "__main__":
    unittest.main()
