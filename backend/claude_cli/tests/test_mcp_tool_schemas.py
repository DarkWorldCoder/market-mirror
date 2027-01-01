"""Check the MCP discovery contract without invoking any tools."""

import ast
import importlib.util
import unittest
from pathlib import Path

MCP = Path(__file__).resolve().parents[3] / "plugin/skills/market-mirror/scripts/mcp_server.py"


def _handled_names(source):
    """Read the top-level name comparisons in call(), including grouped branches."""
    tree = ast.parse(source)
    call = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "call")
    names = set()
    for branch in call.body:
        if not isinstance(branch, ast.If) or not isinstance(branch.test, ast.Compare):
            continue
        test = branch.test
        if not isinstance(test.left, ast.Name) or test.left.id != "name" or len(test.ops) != 1:
            continue
        target = test.comparators[0]
        if isinstance(test.ops[0], ast.Eq) and isinstance(target, ast.Constant):
            names.add(target.value)
        elif isinstance(test.ops[0], ast.In) and isinstance(target, (ast.Tuple, ast.List, ast.Set)):
            names.update(ast.literal_eval(target))
    return names


class ToolSchemas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("mcp_server_under_test", MCP)
        server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(server)
        cls.tools = server.TOOLS

    def test_discovery(self):
        self.assertTrue(self.tools)
        seen = set()
        for index, tool in enumerate(self.tools):
            with self.subTest(index=index, name=tool.get("name")):
                for field in ("name", "description"):
                    self.assertIsInstance(tool.get(field), str)
                    self.assertTrue(tool[field].strip(), field)
                self.assertNotIn(tool["name"], seen)
                seen.add(tool["name"])
                schema = tool["inputSchema"]
                self.assertEqual(schema.get("type"), "object")
                properties = schema.get("properties", {})
                required = schema.get("required", [])
                self.assertIsInstance(properties, dict)
                self.assertIsInstance(required, list)
                for key in required:
                    self.assertIn(key, properties)

    def test_every_advertised_tool_has_a_handler(self):
        handled = _handled_names(MCP.read_text(encoding="utf-8"))
        missing = {tool["name"] for tool in self.tools} - handled
        self.assertFalse(missing, f"Tools missing from call(): {sorted(missing)}")
