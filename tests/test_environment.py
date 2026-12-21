import argparse
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cremy.core.chat_service import _build_messages_payload
from cremy.core.command_service import CommandService
from cremy.core.environment import EnvironmentManager, EnvironmentRules, SessionEnvironment
from cremy.core.paths import migrate_legacy_files
from cremy.persistence.db import DataService
from cremy.tools.base import ToolExecutionError
from cremy.tools.definitions.bash_tool import BashTool
from cremy.tools.definitions.read_file_tool import ReadFileTool


class TestEnvironments(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ws_dir = self.root / "ws"
        self.proj_dir = self.root / "project"
        self.proj_dir.mkdir(parents=True, exist_ok=True)
        (self.proj_dir / "app.py").write_text("print('hello')\n", encoding="utf-8")
        (self.proj_dir / ".env").write_text("SECRET=123\n", encoding="utf-8")
        (self.proj_dir / ".git").mkdir()
        (self.proj_dir / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_workspace_creation_and_path_resolution(self):
        env = SessionEnvironment(conversation_uuid="conv-123", workspace_dir=self.ws_dir)
        ws_file = env.resolve_path("workspace", "plan.md", allow_missing=True)
        self.assertEqual(ws_file, (self.ws_dir / "plan.md").resolve())
        self.assertTrue(self.ws_dir.exists())

        # Path traversal fuera del workspace debe ser bloqueado
        with self.assertRaises(ToolExecutionError):
            env.resolve_path("workspace", "../project/app.py")

    def test_project_optional_and_blocked_patterns(self):
        env = SessionEnvironment(conversation_uuid="conv-123", workspace_dir=self.ws_dir)
        # Sin proyecto vinculado debe rechazar scope='project'
        with self.assertRaises(ToolExecutionError):
            env.resolve_path("project", "app.py")

        # Vincular proyecto
        env.bind_project(str(self.proj_dir))
        app_file = env.resolve_path("project", "app.py")
        self.assertEqual(app_file, (self.proj_dir / "app.py").resolve())

        # Patrones bloqueados (.env, .git/config) deben ser rechazados en project
        with self.assertRaises(ToolExecutionError):
            env.resolve_path("project", ".env")
        with self.assertRaises(ToolExecutionError):
            env.resolve_path("project", ".git/config")

        # Path traversal fuera de project debe ser bloqueado
        with self.assertRaises(ToolExecutionError):
            env.resolve_path("project", "../ws/plan.md")

        # Desvincular proyecto
        env.unbind_project()
        self.assertIsNone(env.project_dir)

    def test_symlink_escape_is_blocked(self):
        outside = self.root / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        link_path = self.proj_dir / "escape_link.txt"
        os.symlink(outside, link_path)

        env = SessionEnvironment(
            conversation_uuid="conv-123",
            workspace_dir=self.ws_dir,
            project_dir=self.proj_dir,
        )
        with self.assertRaises(ToolExecutionError):
            env.resolve_path("project", "escape_link.txt")

    def test_sandbox_config_isolation_by_target(self):
        env = SessionEnvironment(conversation_uuid="conv-123", workspace_dir=self.ws_dir)

        ws_cfg = env.get_sandbox_config("workspace")
        self.assertEqual(ws_cfg.target, "workspace")
        self.assertEqual(ws_cfg.mount_dir, self.ws_dir.resolve())
        self.assertFalse(ws_cfg.allow_network)

        # Sin proyecto vinculado, target='project' falla con error controlado
        with self.assertRaises(ToolExecutionError):
            env.get_sandbox_config("project")

        env.bind_project(str(self.proj_dir))
        proj_cfg = env.get_sandbox_config("project")
        self.assertEqual(proj_cfg.target, "project")
        self.assertEqual(proj_cfg.mount_dir, self.proj_dir.resolve())

    def test_read_file_tool_respects_environment_scopes(self):
        env = SessionEnvironment(
            conversation_uuid="conv-123",
            workspace_dir=self.ws_dir,
            project_dir=self.proj_dir,
        )
        env.ensure_workspace()
        (self.ws_dir / "notes.md").write_text("# Plan\nPaso 1\n", encoding="utf-8")

        tool = ReadFileTool()
        res_ws = tool.run(_env=env, file_path="notes.md", scope="workspace")
        self.assertTrue(res_ws["success"])
        self.assertEqual(res_ws["result"]["scope"], "workspace")
        self.assertIn("Paso 1", res_ws["result"]["content"])

        res_proj = tool.run(_env=env, file_path="app.py", scope="project")
        self.assertTrue(res_proj["success"])
        self.assertEqual(res_proj["result"]["scope"], "project")

        # Bloqueado en project (.env)
        res_blocked = tool.run(_env=env, file_path=".env", scope="project")
        self.assertFalse(res_blocked["success"])
        self.assertEqual(res_blocked["error_type"], "ToolExecutionError")

    def test_sandbox_tool_rejects_unlinked_project_and_excess_timeout(self):
        env = SessionEnvironment(conversation_uuid="conv-123", workspace_dir=self.ws_dir)
        tool = BashTool()

        res_no_proj = tool.run(_env=env, command="ls", target="project")
        self.assertFalse(res_no_proj["success"])
        self.assertEqual(res_no_proj["error_type"], "ToolExecutionError")

        res_timeout = tool.run(_env=env, command="ls", target="workspace", timeout=9999)
        self.assertFalse(res_timeout["success"])
        self.assertIn("excede el máximo", res_timeout["error"])

    def test_migrate_legacy_files_non_destructive(self):
        legacy_cfg = self.root / "legacy_config.json"
        target_cfg = self.root / "xdg_config" / "config.json"
        legacy_db = self.root / "legacy.db"
        target_db = self.root / "xdg_data" / "database.db"

        legacy_cfg.write_text('{"model": "test"}', encoding="utf-8")
        legacy_db.write_bytes(b"sqlite-data")

        res1 = migrate_legacy_files(legacy_cfg, target_cfg, legacy_db, target_db)
        self.assertTrue(res1["config"])
        self.assertTrue(res1["database"])
        self.assertTrue(legacy_cfg.exists())
        self.assertEqual(target_cfg.read_text(encoding="utf-8"), '{"model": "test"}')

        # Segunda ejecución es idempotente
        res2 = migrate_legacy_files(legacy_cfg, target_cfg, legacy_db, target_db)
        self.assertFalse(res2["config"])
        self.assertFalse(res2["database"])

    def test_db_persists_project_path_and_workspace_cleanup(self):
        db_file = self.root / "test.db"
        with patch("cremy.persistence.db.file_path", db_file):
            ds = DataService()
            try:
                conv_id = ds.create_conversation("Chat con proyecto", model="qwen", project_path=str(self.proj_dir))
                row = ds.show_one(conv_id)
                self.assertEqual(row[4], str(self.proj_dir))

                ds.update_project_path(conv_id, None)
                self.assertIsNone(ds.show_one(conv_id)[4])
            finally:
                ds.conn.close()

        # Limpieza de workspace por UUID
        mgr = EnvironmentManager()
        ws_root = self.root / "workspaces"
        ws_root.mkdir()
        with patch("cremy.core.environment.WORKSPACES_DIR", ws_root):
            conv_ws = ws_root / "conv-del-1"
            conv_ws.mkdir()
            (conv_ws / "temp.txt").write_text("hi", encoding="utf-8")
            self.assertTrue(mgr.delete_conversation_workspace("conv-del-1"))
            self.assertFalse(conv_ws.exists())

    def test_slash_project_and_system_prompt_injection(self):
        from cremy.core.environment import env_manager

        prev = env_manager.get_current() if env_manager.has_active_environment() else None
        try:
            env = SessionEnvironment(conversation_uuid=None, workspace_dir=self.ws_dir, ephemeral=True)
            env_manager.set_current(env)

            cmd = CommandService()
            args = argparse.Namespace(uuid=None)

            # Vincular proyecto vía /project
            res = cmd.dispatch(f"/project {self.proj_dir}", args)
            self.assertTrue(res.handled)
            self.assertTrue(res.should_skip_model)
            self.assertEqual(env.project_dir, self.proj_dir.resolve())

            # Verificar inyección en system prompt
            with patch("cremy.core.chat_service.get_config", return_value="Eres Cremy."):
                payload = _build_messages_payload([{"role": "user", "content": "hola"}], supports_vision=False)
                self.assertEqual(payload[0]["role"], "system")
                self.assertIn("[Entornos de trabajo disponibles]", payload[0]["content"])
                self.assertIn(str(self.proj_dir.resolve()), payload[0]["content"])

            # Desvincular vía /project off
            res_off = cmd.dispatch("/project off", args)
            self.assertTrue(res_off.handled)
            self.assertIsNone(env.project_dir)
        finally:
            env_manager.set_current(prev)


if __name__ == "__main__":
    unittest.main()
