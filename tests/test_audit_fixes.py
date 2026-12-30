import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from cremy.core.core_service import select_conversation, show_models
from cremy.core.environment import SessionEnvironment
from cremy.tools.subprocess_tool import SubprocessTool


class TestAuditFixes(unittest.TestCase):

    def test_importing_cremy_submodules_has_no_db_side_effects(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_data = Path(tmp) / "data"
            env = dict(os.environ)
            env["XDG_DATA_HOME"] = str(fake_data)
            env["XDG_CONFIG_HOME"] = str(Path(tmp) / "config")
            env["XDG_CACHE_HOME"] = str(Path(tmp) / "cache")
            proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import cremy, cremy.core.vault, cremy.tools.registry, cremy.core.core_service, cremy.core.chat_service",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertFalse((fake_data / "cremy" / "database.db").exists())

    def test_cli_req_and_chat_support_text_and_image_flags(self):
        repo_root = Path(__file__).resolve().parents[1]
        for subcmd in ("req", "chat"):
            proc = subprocess.run(
                [sys.executable, str(repo_root / "main.py"), subcmd, "--help"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("--text", proc.stdout)
            self.assertIn("--image", proc.stdout)

    def test_show_models_handles_missing_context_length(self):
        fake_response = MagicMock()
        fake_response.read.return_value = json.dumps(
            {
                "models": [
                    {
                        "name": "model-without-ctx:latest",
                        "size": 1024,
                        "details": {"parameter_size": "3B", "quantization_level": "Q4_K_M"},
                    },
                    {
                        "name": "model-with-ctx:latest",
                        "size": 2048,
                        "details": {
                            "parameter_size": "7B",
                            "quantization_level": "Q4_K_M",
                            "context_length": 8192,
                        },
                    },
                ]
            }
        ).encode("utf-8")
        fake_response.__enter__.return_value = fake_response
        fake_response.__exit__.return_value = False

        with (
            patch("cremy.core.core_service.get_config", side_effect=lambda k: "http://localhost:11434" if k == "url" else "model-with-ctx:latest"),
            patch("cremy.core.core_service.write_config") as mock_write,
            patch("cremy.core.core_service.urllib.request.urlopen", return_value=fake_response),
        ):
            code = show_models(argparse.Namespace())
            self.assertEqual(code, 0)
            mock_write.assert_called_once()
            saved_models = mock_write.call_args[0][1]
            self.assertIn("model-without-ctx:latest", saved_models)
            self.assertIn("model-with-ctx:latest", saved_models)

    def test_select_conversation_handles_empty_list(self):
        with (
            patch("cremy.core.core_service.dataservice.show_all", return_value=[]),
            patch("cremy.core.core_service.questionary.select") as mock_select,
        ):
            result = select_conversation()
            self.assertIsNone(result)
            mock_select.assert_not_called()

    def test_subprocess_tool_strips_sensitive_env_vars(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tool_dir = root / "env_probe"
            tool_dir.mkdir()
            (tool_dir / "probe.py").write_text(
                "import json, os, sys\n"
                "sys.stdin.read()\n"
                "print(json.dumps({'result': {\n"
                "  'has_secret': 'TAVILY_API_KEY' in os.environ,\n"
                "  'has_token': 'MY_CUSTOM_TOKEN' in os.environ,\n"
                "  'safe_var': os.environ.get('CREMY_SAFE_TEST_VAR'),\n"
                "}}))\n",
                encoding="utf-8",
            )
            tool = SubprocessTool(
                name="env_probe",
                description="Inspecciona variables de entorno",
                command=[sys.executable, "probe.py"],
                tool_dir=tool_dir,
                require_confirmation=False,
            )
            env = SessionEnvironment(workspace_dir=root / "ws", ephemeral=True)
            with patch.dict(
                os.environ,
                {
                    "TAVILY_API_KEY": "super-secret",
                    "MY_CUSTOM_TOKEN": "tok-123",
                    "CREMY_SAFE_TEST_VAR": "visible",
                },
            ):
                res = tool.run(_env=env)

            self.assertTrue(res["success"])
            self.assertFalse(res["result"]["has_secret"])
            self.assertFalse(res["result"]["has_token"])
            self.assertEqual(res["result"]["safe_var"], "visible")


if __name__ == "__main__":
    unittest.main()
