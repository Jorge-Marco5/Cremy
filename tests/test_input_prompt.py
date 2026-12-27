import tempfile
import unittest
from pathlib import Path

from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document

from cremy.core.environment import SessionEnvironment
from cremy.gui.input_prompt import (
    CommandCompleter,
    _split_at_query,
    get_active_scope,
    list_environment_dir,
)


class TestInputPromptCompleter(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.ws_dir = root / "workspace"
        self.proj_dir = root / "project"
        self.ws_dir.mkdir()
        self.proj_dir.mkdir()

        # Estructura en workspace
        (self.ws_dir / "notes.md").write_text("# Notes", encoding="utf-8")
        (self.ws_dir / "drafts").mkdir()
        (self.ws_dir / "drafts" / "plan.txt").write_text("plan", encoding="utf-8")

        # Estructura en project (incluyendo archivos bloqueados)
        (self.proj_dir / "README.md").write_text("# Readme", encoding="utf-8")
        (self.proj_dir / ".env").write_text("SECRET=123", encoding="utf-8")
        (self.proj_dir / ".git").mkdir()
        (self.proj_dir / ".git" / "config").write_text("", encoding="utf-8")
        (self.proj_dir / "src").mkdir()
        (self.proj_dir / "src" / "main.py").write_text("print('hi')", encoding="utf-8")
        (self.proj_dir / "src" / "cremy").mkdir()
        (self.proj_dir / "src" / "cremy" / "app.py").write_text("", encoding="utf-8")
        (self.proj_dir / "src" / "cremy" / "utils.py").write_text("", encoding="utf-8")

        self.commands = {
            "/help": "(cmd) Ayuda",
            "/tools": "(cmd) Herramientas",
            "/read_file": "(tool) Leer archivo",
        }

    def tearDown(self):
        self._tmp.cleanup()

    def _complete(self, completer: CommandCompleter, text: str):
        doc = Document(text=text, cursor_position=len(text))
        return list(completer.get_completions(doc, CompleteEvent()))

    def test_split_at_query(self):
        self.assertEqual(_split_at_query(""), (".", ""))
        self.assertEqual(_split_at_query("sr"), (".", "sr"))
        self.assertEqual(_split_at_query("src/"), ("src", ""))
        self.assertEqual(_split_at_query("src/cre"), ("src", "cre"))
        self.assertEqual(_split_at_query("src\\cremy\\"), ("src/cremy", ""))
        self.assertEqual(_split_at_query("/etc/"), ("/etc", ""))

    def test_workspace_scope_when_no_project(self):
        env = SessionEnvironment(workspace_dir=self.ws_dir, project_dir=None, ephemeral=False)
        self.assertEqual(get_active_scope(env), "workspace")

        completer = CommandCompleter(self.commands, env=env)
        completions = self._complete(completer, "Revisa @")
        texts = [c.text for c in completions]
        self.assertEqual(texts, ["@drafts", "@notes.md"])
        # Las carpetas se insertan sin '/' final para requerir slash manual
        self.assertFalse(completions[0].text.endswith("/"))
        self.assertIn("workspace", completions[0].display_meta_text)

    def test_project_scope_filters_blocked_entries(self):
        env = SessionEnvironment(workspace_dir=self.ws_dir, project_dir=self.proj_dir, ephemeral=False)
        self.assertEqual(get_active_scope(env), "project")

        completer = CommandCompleter(self.commands, env=env)
        completions = self._complete(completer, "@")
        texts = [c.text for c in completions]

        self.assertEqual(texts, ["@src", "@README.md"])
        self.assertNotIn("@.env", texts)
        self.assertNotIn("@.git", texts)
        self.assertIn("project", completions[0].display_meta_text)

    def test_folder_slash_lists_children_dynamically(self):
        env = SessionEnvironment(workspace_dir=self.ws_dir, project_dir=self.proj_dir, ephemeral=False)
        completer = CommandCompleter(self.commands, env=env)

        # Sin slash final: sigue mostrando coincidencia en el nivel actual, no el interior
        before_slash = [c.text for c in self._complete(completer, "@src")]
        self.assertEqual(before_slash, ["@src"])

        # Con slash manual: lista los hijos directos de src/
        inside_src = [c.text for c in self._complete(completer, "@src/")]
        self.assertEqual(inside_src, ["@src/cremy", "@src/main.py"])

        # Segundo nivel con slash y prefijo
        inside_cremy = [c.text for c in self._complete(completer, "@src/cremy/")]
        self.assertEqual(inside_cremy, ["@src/cremy/app.py", "@src/cremy/utils.py"])

        filtered = [c.text for c in self._complete(completer, "@src/cremy/ut")]
        self.assertEqual(filtered, ["@src/cremy/utils.py"])

    def test_workspace_folder_slash_drill_down(self):
        env = SessionEnvironment(workspace_dir=self.ws_dir, project_dir=None, ephemeral=False)
        completer = CommandCompleter(self.commands, env=env)

        inside_drafts = [c.text for c in self._complete(completer, "Abre @drafts/")]
        self.assertEqual(inside_drafts, ["@drafts/plan.txt"])

    def test_path_traversal_and_nonexistent_dirs_are_safe(self):
        env = SessionEnvironment(workspace_dir=self.ws_dir, project_dir=self.proj_dir, ephemeral=False)
        completer = CommandCompleter(self.commands, env=env)

        self.assertEqual(self._complete(completer, "@../"), [])
        self.assertEqual(self._complete(completer, "@/etc/"), [])
        self.assertEqual(self._complete(completer, "@no_existe/"), [])
        self.assertEqual(list_environment_dir(env, "../"), [])

    def test_slash_commands_still_work_and_none_env_is_safe(self):
        completer = CommandCompleter(self.commands, env=None)

        cmd_completions = [c.text for c in self._complete(completer, "/he")]
        self.assertEqual(cmd_completions, ["/help"])
        self.assertEqual(self._complete(completer, "@"), [])


if __name__ == "__main__":
    unittest.main()
