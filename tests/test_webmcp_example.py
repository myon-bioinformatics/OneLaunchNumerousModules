"""WebMCP試作（examples/webmcp）の契約テスト。olnm本番は実行しない。"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "olnm_webmcp", ROOT / "examples" / "webmcp" / "olnm_webmcp.py")
webmcp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(webmcp)


class WebMcpExampleTest(unittest.TestCase):
    def test_definitions_pass_entry_checks(self):
        definitions = webmcp.validate_definitions(webmcp.tool_definitions())
        self.assertEqual(
            [d["name"] for d in definitions],
            ["olnm_ls", "olnm_grep", "olnm_like", "olnm_sections",
             "olnm_show", "olnm_calc"])
        for tool in definitions:
            self.assertTrue(tool["description"].strip())
            self.assertTrue(tool["readOnly"])
            self.assertFalse(tool["inputSchema"]["additionalProperties"])

    def test_new_shape_puts_description_under_natural_language(self):
        for tool in webmcp.tool_definitions():
            shape = webmcp.new_tool_shape(tool)
            self.assertEqual(set(shape), {"name", "naturalLanguageProperties"})
            nl = shape["naturalLanguageProperties"]
            self.assertEqual(nl["description"], tool["description"])
            self.assertEqual(nl["inputSchema"], tool["inputSchema"])
            self.assertTrue(nl["annotations"]["readOnlyHint"])

    def test_legacy_shape_keeps_description_top_level(self):
        for tool in webmcp.tool_definitions():
            shape = webmcp.legacy_tool_shape(tool)
            self.assertEqual(shape["description"], tool["description"])
            self.assertNotIn("naturalLanguageProperties", shape)

    def test_entry_checks_reject_missing_description_secret_and_duplicate(self):
        base = webmcp.tool_definitions()[0]
        with self.assertRaises(ValueError):
            webmcp.validate_definitions([{**base, "description": " "}])
        secret = {**base, "inputSchema": {
            "type": "object", "additionalProperties": False,
            "properties": {"api_token": {"type": "string"}}, "required": []}}
        with self.assertRaises(ValueError):
            webmcp.validate_definitions([secret])
        with self.assertRaises(ValueError):
            webmcp.validate_definitions([base, dict(base)])

    def test_catalog_parses_help_lines_without_running_olnm(self):
        catalog = webmcp.entries(
            (ROOT / "olnm.py").read_text(encoding="utf-8"))
        self.assertGreater(len(catalog), 100)
        names = {row["name"] for row in catalog}
        self.assertIn("olnm_grep", names)
        self.assertTrue(all(row["desc"] for row in catalog))

    def test_rendered_page_registers_both_hosts(self):
        html = webmcp.render_html([{"section": "meta", "emoji": "🔎",
                                    "name": "olnm_grep", "desc": "search",
                                    "net": False}])
        self.assertIn("window.toolManager", html)
        self.assertIn("document.modelContext", html)
        self.assertIn("naturalLanguageProperties", html)
        for tool in webmcp.tool_definitions():
            self.assertIn(tool["name"], html)


if __name__ == "__main__":
    unittest.main()
