import tempfile
import unittest
from pathlib import Path

from cremy.core.environment import EnvironmentRules, SessionEnvironment
from cremy.tools.definitions import (
    DeleteFileTool,
    EditFileTool,
    ListFilesTool,
    ReadFileTool,
    WriteFileTool,
)
from cremy.tools.registry import ToolRegistry


class TestFileTools(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ws_dir = self.root / "ws"
        self.proj_dir = self.root / "project"
        self.proj_dir.mkdir(parents=True, exist_ok=True)
        (self.proj_dir / "src").mkdir()
        (self.proj_dir / "src" / "main.py").write_text(
            "def greet():\n    print('hola')\n    print('mundo')\n",
            encoding="utf-8",
        )
        (self.proj_dir / ".env").write_text("API_KEY=secret\n", encoding="utf-8")
        (self.proj_dir / ".git").mkdir()
        (self.proj_dir / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        self.env = SessionEnvironment(
            conversation_uuid="conv-files-1",
            workspace_dir=self.ws_dir,
            project_dir=self.proj_dir,
            rules=EnvironmentRules(max_file_size_bytes=1024),
        )
        self.env.ensure_workspace()

    def tearDown(self):
        self.tmp.cleanup()

    def test_file_tools_registered_by_default(self):
        reg = ToolRegistry()
        names = [t.name for t in reg.list_tools()]
        for expected in ("list_files", "read_file", "write_file", "edit_file", "delete_file"):
            self.assertIn(expected, names)

    def test_list_files_filters_blocked_and_respects_depth(self):
        tool = ListFilesTool()
        res = tool.run(_env=self.env, scope="project", max_depth=2)
        self.assertTrue(res["success"])
        paths = [e["path"] for e in res["result"]["entries"]]
        self.assertIn("src", paths)
        self.assertIn("src/main.py", paths)
        self.assertNotIn(".env", paths)
        self.assertNotIn(".git", paths)

        res_depth1 = tool.run(_env=self.env, scope="project", max_depth=1)
        paths_d1 = [e["path"] for e in res_depth1["result"]["entries"]]
        self.assertIn("src", paths_d1)
        self.assertNotIn("src/main.py", paths_d1)

    def test_read_file_line_ranges_and_numbers(self):
        tool = ReadFileTool()
        res = tool.run(
            _env=self.env,
            scope="project",
            file_path="src/main.py",
            start_line=2,
            max_lines=1,
            include_line_numbers=True,
        )
        self.assertTrue(res["success"])
        data = res["result"]
        self.assertEqual(data["start_line"], 2)
        self.assertEqual(data["end_line"], 2)
        self.assertEqual(data["total_lines"], 3)
        self.assertEqual(data["lines_read"], 1)
        self.assertTrue(data["truncated"])
        self.assertEqual(data["content"], "2:     print('hola')\n")

    def test_write_file_create_overwrite_and_limits(self):
        tool = WriteFileTool()

        # Crear archivo nuevo con carpetas padre en workspace
        res1 = tool.run(_env=self.env, file_path="notes/plan.md", content="# Plan\nPaso 1\n")
        self.assertTrue(res1["success"])
        self.assertTrue(res1["result"]["created"])
        self.assertEqual(res1["result"]["scope"], "workspace")
        self.assertTrue((self.ws_dir / "notes" / "plan.md").is_file())

        # Sin overwrite=True debe fallar si ya existe
        res_dup = tool.run(_env=self.env, file_path="notes/plan.md", content="otro")
        self.assertFalse(res_dup["success"])
        self.assertEqual(res_dup["error_type"], "ToolExecutionError")

        # Con overwrite=True sobrescribe correctamente
        res_ow = tool.run(_env=self.env, file_path="notes/plan.md", content="actualizado", overwrite=True)
        self.assertTrue(res_ow["success"])
        self.assertFalse(res_ow["result"]["created"])
        self.assertEqual((self.ws_dir / "notes" / "plan.md").read_text(encoding="utf-8"), "actualizado")

        # Límite de tamaño (1024 bytes configurado en setUp)
        res_big = tool.run(_env=self.env, file_path="big.txt", content="x" * 2000)
        self.assertFalse(res_big["success"])
        self.assertEqual(res_big["error_type"], "ToolExecutionError")

        # Bloqueo de archivo sensible en project
        res_env = tool.run(_env=self.env, scope="project", file_path=".env", content="HACK=1", overwrite=True)
        self.assertFalse(res_env["success"])
        self.assertEqual(res_env["error_type"], "ToolExecutionError")

    def test_edit_file_exact_ambiguous_replace_all_and_crlf(self):
        tool = EditFileTool()

        # Reemplazo único en project
        res_ok = tool.run(
            _env=self.env,
            scope="project",
            file_path="src/main.py",
            target_block="    print('hola')",
            replacement_block="    print('hola cremy')",
        )
        self.assertTrue(res_ok["success"])
        self.assertEqual(res_ok["result"]["replacements"], 1)
        self.assertIn("print('hola cremy')", (self.proj_dir / "src" / "main.py").read_text(encoding="utf-8"))

        # Bloque inexistente
        res_miss = tool.run(
            _env=self.env,
            scope="project",
            file_path="src/main.py",
            target_block="no existe",
            replacement_block="x",
        )
        self.assertFalse(res_miss["success"])
        self.assertEqual(res_miss["error_type"], "ToolExecutionError")

        # Bloque ambiguo con CRLF
        crlf_file = self.ws_dir / "dup.txt"
        crlf_file.write_bytes(b"item\r\nitem\r\n")
        res_ambig = tool.run(
            _env=self.env,
            scope="workspace",
            file_path="dup.txt",
            target_block="item",
            replacement_block="val",
        )
        self.assertFalse(res_ambig["success"])
        self.assertIn("aparece 2 veces", res_ambig["error"])

        res_all = tool.run(
            _env=self.env,
            scope="workspace",
            file_path="dup.txt",
            target_block="item",
            replacement_block="val",
            replace_all=True,
        )
        self.assertTrue(res_all["success"])
        self.assertEqual(res_all["result"]["replacements"], 2)
        self.assertEqual(crlf_file.read_bytes(), b"val\r\nval\r\n")

    def test_delete_file_safety(self):
        tool = DeleteFileTool()
        target = self.ws_dir / "temp.txt"
        target.write_text("borrar", encoding="utf-8")

        # Eliminar archivo regular en workspace
        res_del = tool.run(_env=self.env, file_path="temp.txt")
        self.assertTrue(res_del["success"])
        self.assertTrue(res_del["result"]["deleted"])
        self.assertFalse(target.exists())

        # No permite eliminar directorios
        res_dir = tool.run(_env=self.env, scope="project", file_path="src")
        self.assertFalse(res_dir["success"])
        self.assertEqual(res_dir["error_type"], "ToolExecutionError")

        # No permite eliminar archivos protegidos (.env) ni path traversal
        res_env = tool.run(_env=self.env, scope="project", file_path=".env")
        self.assertFalse(res_env["success"])
        res_trav = tool.run(_env=self.env, scope="workspace", file_path="../project/src/main.py")
        self.assertFalse(res_trav["success"])


if __name__ == "__main__":
    unittest.main()
