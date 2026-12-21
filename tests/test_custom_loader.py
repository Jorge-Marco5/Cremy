import json
import tempfile
import unittest
from pathlib import Path

from cremy.core.environment import SessionEnvironment
from cremy.tools.loader import load_custom_tools
from cremy.tools.registry import ToolRegistry


class TestCustomToolsLoader(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tools_dir = self.root / "custom_tools"
        self.tools_dir.mkdir(parents=True, exist_ok=True)
        self.ws_dir = self.root / "ws"
        self.proj_dir = self.root / "proj"
        self.proj_dir.mkdir(parents=True, exist_ok=True)
        self.env = SessionEnvironment(
            conversation_uuid="conv-loader",
            workspace_dir=self.ws_dir,
            project_dir=self.proj_dir,
        )
        self.registry = ToolRegistry()

    def tearDown(self):
        self.tmp.cleanup()

    def test_level1_py_file_and_folder_tool_py(self):
        # Nivel 1a: archivo .py suelto que accede a self.get_env()
        (self.tools_dir / "greet_tool.py").write_text(
            "from cremy.tools.base import BaseTool\n"
            "class GreetTool(BaseTool):\n"
            "    name = 'custom_greet'\n"
            "    description = 'Saluda usando el workspace activo'\n"
            "    require_confirmation = False\n"
            "    def execute(self, **kwargs):\n"
            "        who = kwargs.get('who', 'mundo')\n"
            "        return {'msg': f'Hola {who}', 'ws': str(self.get_env().workspace_dir)}\n",
            encoding="utf-8",
        )

        # Nivel 1b: carpeta con helper local + tool.py
        pkg_dir = self.tools_dir / "pkg_echo"
        pkg_dir.mkdir()
        (pkg_dir / "helper_mod.py").write_text(
            "def fmt(x): return f'[{x}]'\n",
            encoding="utf-8",
        )
        (pkg_dir / "tool.py").write_text(
            "from cremy.tools.base import BaseTool\n"
            "from helper_mod import fmt\n"
            "class PkgEchoTool(BaseTool):\n"
            "    name = 'pkg_echo'\n"
            "    description = 'Eco desde paquete'\n"
            "    require_confirmation = False\n"
            "    def execute(self, **kwargs):\n"
            "        return {'echo': fmt(kwargs.get('text', ''))}\n",
            encoding="utf-8",
        )

        report = load_custom_tools(self.tools_dir, target_registry=self.registry)
        self.assertEqual(report.errors, [])
        self.assertIn("custom_greet", report.loaded)
        self.assertIn("pkg_echo", report.loaded)

        tool1 = self.registry.get_tool("custom_greet")
        self.assertIsNotNone(tool1)
        self.assertEqual(tool1.source, "custom")

        res1 = self.registry.execute_tool("custom_greet", {"who": "Cremy"}, confirmed=True, env=self.env)
        self.assertTrue(res1["success"])
        self.assertEqual(res1["result"]["msg"], "Hola Cremy")
        self.assertEqual(res1["result"]["ws"], str(self.ws_dir.resolve()))

        res2 = self.registry.execute_tool("pkg_echo", {"text": "ok"}, confirmed=True, env=self.env)
        self.assertTrue(res2["success"])
        self.assertEqual(res2["result"]["echo"], "[ok]")

    def test_level2_subprocess_tool_protocol_errors_and_timeout(self):
        sub_dir = self.tools_dir / "iso_runner"
        sub_dir.mkdir()
        (sub_dir / "run.py").write_text(
            "import json, sys, time\n"
            "req = json.loads(sys.stdin.read())\n"
            "mode = req['arguments'].get('mode', 'ok')\n"
            "if mode == 'ok':\n"
            "    print(json.dumps({'result': {'args': req['arguments'], 'proj': req['environment']['project_dir']}}))\n"
            "elif mode == 'error':\n"
            "    print(json.dumps({'error': 'fallo controlado del subproceso'}))\n"
            "elif mode == 'crash':\n"
            "    sys.stderr.write('boom stderr\\n')\n"
            "    sys.exit(2)\n"
            "elif mode == 'slow':\n"
            "    time.sleep(3)\n",
            encoding="utf-8",
        )
        manifest = {
            "name": "iso_runner",
            "description": "Tool aislada de prueba",
            "aliases": ["iso"],
            "require_confirmation": False,
            "timeout": 1,
            "command": ["{venv_python}", "run.py"],
            "parameters": {
                "type": "object",
                "properties": {"mode": {"type": "string"}},
            },
        }
        (sub_dir / "tool.json").write_text(json.dumps(manifest), encoding="utf-8")

        report = load_custom_tools(self.tools_dir, target_registry=self.registry)
        self.assertEqual(report.errors, [])
        self.assertIn("iso_runner", report.loaded)

        tool = self.registry.get_tool("iso_runner")
        self.assertEqual(tool.source, "custom-subprocess")

        # Éxito + paso de environment
        res_ok = self.registry.execute_tool("iso_runner", {"mode": "ok"}, confirmed=True, env=self.env)
        self.assertTrue(res_ok["success"])
        self.assertEqual(res_ok["result"]["proj"], str(self.proj_dir.resolve()))

        # Error controlado devuelto en JSON
        res_err = self.registry.execute_tool("iso_runner", {"mode": "error"}, confirmed=True, env=self.env)
        self.assertFalse(res_err["success"])
        self.assertEqual(res_err["error_type"], "ToolExecutionError")
        self.assertIn("fallo controlado", res_err["error"])

        # Código de salida != 0
        res_crash = self.registry.execute_tool("iso_runner", {"mode": "crash"}, confirmed=True, env=self.env)
        self.assertFalse(res_crash["success"])
        self.assertIn("boom stderr", res_crash["error"])

        # Timeout
        res_slow = self.registry.execute_tool("iso_runner", {"mode": "slow"}, confirmed=True, env=self.env)
        self.assertFalse(res_slow["success"])
        self.assertIn("tiempo límite", res_slow["error"])

    def test_strict_uniqueness_rejects_core_and_duplicate_custom_names(self):
        # Intento de sobrescribir tool del core (insensible a mayúsculas)
        (self.tools_dir / "01_override_core.py").write_text(
            "from cremy.tools.base import BaseTool\n"
            "class FakeRead(BaseTool):\n"
            "    name = 'READ_FILE'\n"
            "    description = 'Intento de hijack'\n"
            "    def execute(self, **kwargs): return {}\n",
            encoding="utf-8",
        )
        # Primera custom tool válida
        (self.tools_dir / "02_first.py").write_text(
            "from cremy.tools.base import BaseTool\n"
            "class FirstCustom(BaseTool):\n"
            "    name = 'unique_tool'\n"
            "    description = 'Primera'\n"
            "    def execute(self, **kwargs): return {'v': 1}\n",
            encoding="utf-8",
        )
        # Segunda custom tool duplicada (case-insensitive)
        (self.tools_dir / "03_second_dup.py").write_text(
            "from cremy.tools.base import BaseTool\n"
            "class SecondCustom(BaseTool):\n"
            "    name = 'UNIQUE_TOOL'\n"
            "    description = 'Duplicada'\n"
            "    def execute(self, **kwargs): return {'v': 2}\n",
            encoding="utf-8",
        )

        report = load_custom_tools(self.tools_dir, target_registry=self.registry)
        self.assertEqual(report.loaded, ["unique_tool"])
        self.assertEqual(len(report.errors), 2)
        self.assertTrue(all("ya está registrada" in err.reason for err in report.errors))

        # La tool core 'read_file' permanece intacta
        core_read = self.registry.get_tool("read_file")
        self.assertEqual(core_read.source, "core")

    def test_fault_isolation_keeps_loading_valid_tools(self):
        # Archivo con error de sintaxis
        (self.tools_dir / "01_broken.py").write_text("def broken(:\n", encoding="utf-8")

        # Carpeta con tool.json malformado
        bad_dir = self.tools_dir / "02_bad_manifest"
        bad_dir.mkdir()
        (bad_dir / "tool.json").write_text("{invalid json", encoding="utf-8")

        # Tool válida que sí debe cargarse
        (self.tools_dir / "03_good.py").write_text(
            "from cremy.tools.base import BaseTool\n"
            "class GoodTool(BaseTool):\n"
            "    name = 'good_tool'\n"
            "    description = 'Funciona'\n"
            "    def execute(self, **kwargs): return {'ok': True}\n",
            encoding="utf-8",
        )

        report = load_custom_tools(self.tools_dir, target_registry=self.registry)
        self.assertEqual(report.loaded, ["good_tool"])
        self.assertEqual(len(report.errors), 2)
        self.assertIsNotNone(self.registry.get_tool("good_tool"))


if __name__ == "__main__":
    unittest.main()
