import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.environment import EnvironmentRules, SandboxRules, SessionEnvironment
from tools.definitions import BashTool, WebExtractionTool, WebSearchTool
from tools.definitions.web_search_tool import resolve_tavily_api_key
from tools.registry import ToolRegistry


class TestBashAndWebDefaultTools(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ws_dir = self.root / "ws"
        self.proj_dir = self.root / "proj"
        self.proj_dir.mkdir(parents=True, exist_ok=True)
        (self.proj_dir / "marker.txt").write_text("ok", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_tools_include_web_and_bash(self):
        reg = ToolRegistry()
        names = [t.name for t in reg.list_tools()]
        self.assertIn("execute_bash", names)
        self.assertIn("web_search", names)
        self.assertIn("web_extraction", names)

    def test_bash_restricted_mode_targets_workspace_and_project(self):
        rules = EnvironmentRules(sandbox=SandboxRules(mode="restricted", max_timeout=30))
        env = SessionEnvironment(
            conversation_uuid="conv-bash-1",
            workspace_dir=self.ws_dir,
            rules=rules,
        )
        tool = BashTool()

        # En workspace funciona y corre en workspace_dir
        res_ws = tool.run(_env=env, command="pwd", target="workspace")
        self.assertTrue(res_ws["success"])
        self.assertEqual(res_ws["result"]["isolation"], "restricted")
        self.assertEqual(res_ws["result"]["workdir"], str(self.ws_dir.resolve()))
        self.assertIn(str(self.ws_dir.resolve()), res_ws["result"]["stdout"])

        # Sin proyecto vinculado, target='project' devuelve ToolExecutionError
        res_no_proj = tool.run(_env=env, command="ls", target="project")
        self.assertFalse(res_no_proj["success"])
        self.assertEqual(res_no_proj["error_type"], "ToolExecutionError")

        # Vinculando proyecto, corre dentro de proj_dir
        env.bind_project(str(self.proj_dir))
        res_proj = tool.run(_env=env, command="ls", target="project")
        self.assertTrue(res_proj["success"])
        self.assertIn("marker.txt", res_proj["result"]["stdout"])

        # Exceder max_timeout falla con error controlado
        res_to = tool.run(_env=env, command="echo hi", target="workspace", timeout_seconds=999)
        self.assertFalse(res_to["success"])
        self.assertEqual(res_to["error_type"], "ToolExecutionError")

    def test_bash_strict_bwrap_fails_cleanly_when_unavailable(self):
        rules = EnvironmentRules(sandbox=SandboxRules(mode="bwrap", require_bwrap=True))
        env = SessionEnvironment(conversation_uuid="conv-bash-2", workspace_dir=self.ws_dir, rules=rules)
        tool = BashTool()

        with patch("tools.definitions.bash_tool.shutil.which", side_effect=lambda name: None if name == "bwrap" else "/bin/bash"):
            res = tool.run(_env=env, command="echo hi")
            self.assertFalse(res["success"])
            self.assertEqual(res["error_type"], "ToolExecutionError")
            self.assertIn("bwrap", res["error"].lower())

    def test_bash_bwrap_argv_mounts_only_target_and_controls_network(self):
        tool = BashTool()
        argv_no_net = tool._build_bwrap_argv(
            bwrap_path="/usr/bin/bwrap",
            shell_bin="/bin/bash",
            command="echo ok",
            mount_dir=self.ws_dir,
            workdir=self.ws_dir,
            tmp_dir=self.root / "tmp",
            allow_network=False,
        )
        self.assertIn("--unshare-net", argv_no_net)
        self.assertIn(str(self.ws_dir), argv_no_net)
        self.assertNotIn(str(self.proj_dir), argv_no_net)

        argv_net = tool._build_bwrap_argv(
            bwrap_path="/usr/bin/bwrap",
            shell_bin="/bin/bash",
            command="echo ok",
            mount_dir=self.proj_dir,
            workdir=self.proj_dir,
            tmp_dir=self.root / "tmp",
            allow_network=True,
        )
        self.assertNotIn("--unshare-net", argv_net)
        self.assertIn(str(self.proj_dir), argv_net)

    def test_tavily_api_key_resolution_priority(self):
        with patch.dict(os.environ, {"TAVILY_API_KEY": "key-new", "TAVIRY_API_KEY": "key-old"}, clear=False):
            self.assertEqual(resolve_tavily_api_key(), "key-new")

        with patch.dict(os.environ, {"TAVILY_API_KEY": "", "TAVIRY_API_KEY": "key-legacy"}, clear=False):
            self.assertEqual(resolve_tavily_api_key(), "key-legacy")

        with patch.dict(os.environ, {"TAVILY_API_KEY": "", "TAVIRY_API_KEY": ""}, clear=False), \
             patch("tools.definitions.web_search_tool.get_config", return_value="key-cfg"):
            self.assertEqual(resolve_tavily_api_key(), "key-cfg")

    def test_web_search_success_and_errors(self):
        tool = WebSearchTool()

        # Sin API key
        with patch.dict(os.environ, {"TAVILY_API_KEY": "", "TAVIRY_API_KEY": ""}, clear=False), \
             patch("tools.definitions.web_search_tool.get_config", return_value=None):
            res_no_key = tool.run(query="python")
            self.assertFalse(res_no_key["success"])
            self.assertEqual(res_no_key["error_type"], "ToolExecutionError")

        # Respuesta exitosa simulada
        fake_resp = MagicMock()
        fake_resp.read.return_value = json.dumps({
            "results": [{"title": "Python", "url": "https://python.org", "content": "Docs"}]
        }).encode("utf-8")
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False

        with patch.dict(os.environ, {"TAVILY_API_KEY": "test-key"}, clear=False), \
             patch("urllib.request.urlopen", return_value=fake_resp):
            res_ok = tool.run(query="python", num_results=3)
            self.assertTrue(res_ok["success"])
            self.assertEqual(len(res_ok["result"]), 1)
            self.assertEqual(res_ok["result"][0]["url"], "https://python.org")

        # Error HTTP 401
        http_err = urllib.error.HTTPError(
            url="https://api.tavily.com/search",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=io.BytesIO(b'{"detail":"Invalid API key"}'),
        )
        with patch.dict(os.environ, {"TAVILY_API_KEY": "bad-key"}, clear=False), \
             patch("urllib.request.urlopen", side_effect=http_err):
            res_err = tool.run(query="python")
            self.assertFalse(res_err["success"])
            self.assertIn("401", res_err["error"])
            self.assertIn("Invalid API key", res_err["error"])

    def test_web_extraction_success_and_network_error(self):
        tool = WebExtractionTool()

        fake_resp = MagicMock()
        fake_resp.read.return_value = json.dumps({
            "results": [{"url": "https://example.com", "raw_content": "# Hello", "images": []}],
            "failed_results": [],
            "response_time": 0.42,
            "request_id": "req-1",
        }).encode("utf-8")
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False

        with patch.dict(os.environ, {"TAVILY_API_KEY": "test-key"}, clear=False), \
             patch("urllib.request.urlopen", return_value=fake_resp):
            res_ok = tool.run(urls="https://example.com")
            self.assertTrue(res_ok["success"])
            self.assertEqual(res_ok["result"]["results"][0]["raw_content"], "# Hello")
            self.assertEqual(res_ok["result"]["request_id"], "req-1")

        with patch.dict(os.environ, {"TAVILY_API_KEY": "test-key"}, clear=False), \
             patch("urllib.request.urlopen", side_effect=urllib.error.URLError("DNS error")):
            res_net = tool.run(urls=["https://example.com"])
            self.assertFalse(res_net["success"])
            self.assertEqual(res_net["error_type"], "ToolExecutionError")
            self.assertIn("DNS error", res_net["error"])


if __name__ == "__main__":
    unittest.main()
