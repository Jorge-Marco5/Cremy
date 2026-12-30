import argparse
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from cremy.core.config_editor import (
    run_config_set,
    run_config_unset,
    run_interactive_config_editor,
)
from cremy.core.config_service import ConfigService
from cremy.core.core_service import config_handler
from cremy.core.environment import SessionEnvironment, env_manager


class _DummyPrompt:
    def __init__(self, value):
        self._value = value

    def ask(self):
        return self._value


class TestConfigEditor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_dir = self.root / "config"
        self.data_dir = self.root / "data"
        self.cache_dir = self.root / "cache"
        self.project_dir = self.root / "proj"
        self.workspace_dir = self.root / "ws"
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)

        self.svc = ConfigService(
            config_dir=self.cfg_dir,
            data_dir=self.data_dir,
            cache_dir=self.cache_dir,
        )

    def tearDown(self):
        env_manager.set_current(None)
        self.tmp.cleanup()

    def test_run_config_set_and_unset_refreshes_active_environment(self):
        with patch("cremy.core.environment.config_service", self.svc):
            env = SessionEnvironment(workspace_dir=self.workspace_dir, project_dir=self.project_dir)
            env_manager.set_current(env)

            buf = io.StringIO()
            with redirect_stdout(buf):
                code = run_config_set(
                    "environment.sandbox.default_timeout",
                    "25",
                    scope="workspace",
                    service=self.svc,
                )
            self.assertEqual(code, 0)
            self.assertEqual(env.rules.sandbox.default_timeout, 25)

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                code2 = run_config_unset(
                    "environment.sandbox.default_timeout",
                    scope="workspace",
                    service=self.svc,
                )
            self.assertEqual(code2, 0)
            self.assertEqual(env.rules.sandbox.default_timeout, 15)

    def test_run_config_set_warns_on_untrusted_project_security_key(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = run_config_set(
                "environment.sandbox.allow_network",
                "true",
                scope="project",
                project_arg=str(self.project_dir),
                service=self.svc,
            )
        self.assertEqual(code, 0)
        self.assertIn("Aviso de seguridad", buf.getvalue())

    def test_run_config_set_workspace_without_active_session_fails(self):
        env_manager.set_current(None)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = run_config_set("memory.enabled", "false", scope="workspace", service=self.svc)
        self.assertEqual(code, 1)
        self.assertIn("No hay un workspace activo", buf.getvalue())

    def test_interactive_editor_memory_category(self):
        self.svc.ensure_initialized()
        # Secuencia: elegir clave 'memory.keep_recent_turns' -> 'edit' -> ingresar '7' -> '__back__'
        select_answers = iter(["memory.keep_recent_turns", "edit", "__back__"])
        text_answers = iter(["7"])

        with (
            patch(
                "cremy.core.config_editor.questionary.select",
                side_effect=lambda *a, **kw: _DummyPrompt(next(select_answers)),
            ),
            patch(
                "cremy.core.config_editor.questionary.text",
                side_effect=lambda *a, **kw: _DummyPrompt(next(text_answers)),
            ),
        ):
            code = run_interactive_config_editor(
                category="memory",
                scope="global",
                service=self.svc,
            )

        self.assertEqual(code, 0)
        resolved = self.svc.resolve()
        self.assertEqual(resolved.settings["memory"]["keep_recent_turns"], 7)

    def test_interactive_editor_options_category(self):
        # Secuencia: '+ Agregar' -> 'temperature' -> ingresar '0.45' -> '__back__'
        select_answers = iter(["__add__", "temperature", "__back__"])
        text_answers = iter(["0.45"])

        with (
            patch(
                "cremy.core.config_editor.questionary.select",
                side_effect=lambda *a, **kw: _DummyPrompt(next(select_answers)),
            ),
            patch(
                "cremy.core.config_editor.questionary.text",
                side_effect=lambda *a, **kw: _DummyPrompt(next(text_answers)),
            ),
        ):
            code = run_interactive_config_editor(
                category="options",
                scope="project",
                project_arg=str(self.project_dir),
                service=self.svc,
            )

        self.assertEqual(code, 0)
        resolved = self.svc.resolve(project_dir=self.project_dir)
        self.assertAlmostEqual(resolved.settings["options"]["temperature"], 0.45)

    def test_interactive_editor_tools_category(self):
        # Secuencia: elegir 'global:tools.enabled' -> confirm False -> '__back__'
        select_answers = iter(["global:tools.enabled", "__back__"])

        with (
            patch(
                "cremy.core.config_editor.questionary.select",
                side_effect=lambda *a, **kw: _DummyPrompt(next(select_answers)),
            ),
            patch(
                "cremy.core.config_editor.questionary.confirm",
                return_value=_DummyPrompt(False),
            ),
        ):
            code = run_interactive_config_editor(
                category="tools",
                scope="global",
                service=self.svc,
            )

        self.assertEqual(code, 0)
        resolved = self.svc.resolve()
        self.assertFalse(resolved.settings["tools"]["enabled"])

    def test_config_handler_without_action_shows_full_config(self):
        args = argparse.Namespace(config_action=None, project=None, category=None)
        with patch("cremy.core.core_service.show_config", return_value=0) as mock_show:
            code = config_handler(args)
        self.assertEqual(code, 0)
        mock_show.assert_called_once_with(args)


if __name__ == "__main__":
    unittest.main()
