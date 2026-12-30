import unittest
from unittest.mock import patch, MagicMock
import argparse
from cremy.core.command_service import CommandService, command_service
from cremy.core.core_service import instant_req, handle_interactive_chat_turn
from cremy.tools.definitions import DateTimeTool, ReadFileTool, BashTool


class TestCommandService(unittest.TestCase):

    def setUp(self):
        self.cmd_svc = CommandService()

    def test_is_command(self):
        self.assertTrue(self.cmd_svc.is_command("/datetime"))
        self.assertTrue(self.cmd_svc.is_command("/help"))
        self.assertTrue(self.cmd_svc.is_command("/exit"))
        self.assertTrue(self.cmd_svc.is_command("exit"))
        self.assertTrue(self.cmd_svc.is_command("quit"))
        self.assertFalse(self.cmd_svc.is_command("hola mundo"))
        self.assertFalse(self.cmd_svc.is_command(""))
        self.assertFalse(self.cmd_svc.is_command(None))

    def test_parse_command_input(self):
        # 1. Simple command without args
        cmd, args, prompt = self.cmd_svc.parse_command_input("/help")
        self.assertEqual(cmd, "help")
        self.assertEqual(args, "")
        self.assertIsNone(prompt)

        # 2. Command with args
        cmd, args, prompt = self.cmd_svc.parse_command_input("/bash echo hola")
        self.assertEqual(cmd, "bash")
        self.assertEqual(args, "echo hola")
        self.assertIsNone(prompt)

        # 3. Command with args and extra prompt via delimiter '--'
        cmd, args, prompt = self.cmd_svc.parse_command_input("/read_file main.py -- Resume las funciones principales")
        self.assertEqual(cmd, "read_file")
        self.assertEqual(args, "main.py")
        self.assertEqual(prompt, "Resume las funciones principales")

        # 4. Command without leading slash
        cmd, args, prompt = self.cmd_svc.parse_command_input("exit")
        self.assertEqual(cmd, "exit")
        self.assertEqual(args, "")
        self.assertIsNone(prompt)

    def test_find_tool_by_command(self):
        # Buscar por nombre exacto
        dt_tool = self.cmd_svc.find_tool_by_command("get_current_datetime")
        self.assertIsNotNone(dt_tool)
        self.assertEqual(dt_tool.name, "get_current_datetime")

        # Buscar por alias
        bash_alias = self.cmd_svc.find_tool_by_command("bash")
        self.assertIsNotNone(bash_alias)
        self.assertEqual(bash_alias.name, "execute_bash")

        read_alias = self.cmd_svc.find_tool_by_command("read")
        self.assertIsNotNone(read_alias)
        self.assertEqual(read_alias.name, "read_file")

        date_alias = self.cmd_svc.find_tool_by_command("datetime")
        self.assertIsNotNone(date_alias)
        self.assertEqual(date_alias.name, "get_current_datetime")

        # Inexistente (incluye calculator ya eliminada)
        self.assertIsNone(self.cmd_svc.find_tool_by_command("calculator"))
        unknown = self.cmd_svc.find_tool_by_command("no_existe_tool")
        self.assertIsNone(unknown)

    def test_parse_tool_arguments_primary_arg(self):
        tool = BashTool()
        args = self.cmd_svc.parse_tool_arguments(tool, "echo 'hola mundo'")
        self.assertEqual(args, {"command": "echo 'hola mundo'"})

    def test_parse_tool_arguments_key_value(self):
        tool = ReadFileTool()
        args = self.cmd_svc.parse_tool_arguments(tool, "file_path=test.txt max_lines=25")
        self.assertEqual(args, {"file_path": "test.txt", "max_lines": 25})

    def test_parse_tool_arguments_read_file_positional(self):
        tool = ReadFileTool()
        args = self.cmd_svc.parse_tool_arguments(tool, "main.py 40")
        self.assertEqual(args, {"file_path": "main.py", "max_lines": 40})

    def test_build_enriched_prompt_success(self):
        tool = DateTimeTool()
        args_dict = {}
        exec_res = {"success": True, "result": {"datetime": "2026-12-30 16:00:00"}}
        user_prompt = "¿Qué día de la semana corresponde?"

        prompt = self.cmd_svc.build_enriched_prompt(tool, args_dict, exec_res, user_prompt)
        self.assertIn("[Herramienta ejecutada manualmente: get_current_datetime]", prompt)
        self.assertIn("2026-12-30 16:00:00", prompt)
        self.assertIn("Instrucción del usuario:", prompt)
        self.assertIn(user_prompt, prompt)

    def test_build_enriched_prompt_error(self):
        tool = ReadFileTool()
        args_dict = {"file_path": "inexistente.txt"}
        exec_res = {"success": False, "error": "archivo no encontrado"}

        prompt = self.cmd_svc.build_enriched_prompt(tool, args_dict, exec_res, user_prompt=None)
        self.assertIn("[Error al ejecutar herramienta manual: read_file]", prompt)
        self.assertIn("archivo no encontrado", prompt)
        self.assertIn("Informa al usuario sobre el inconveniente", prompt)

    @patch("cremy.core.command_service.get_tools_config")
    @patch("cremy.tools.registry.registry.execute_tool")
    @patch("cremy.gui.tools_view.render_tool_result")
    def test_execute_manual_tool_success(self, mock_render, mock_exec, mock_get_cfg):
        mock_get_cfg.return_value = {
            "enabled": True,
            "tools": {"get_current_datetime": {"enabled": True, "require_confirmation": False}}
        }
        mock_exec.return_value = {"success": True, "result": {"datetime": "2026-12-30"}}

        tool = DateTimeTool()
        success, res, cancelled = self.cmd_svc.execute_manual_tool(tool, {})

        self.assertTrue(success)
        self.assertFalse(cancelled)
        self.assertEqual(res["result"]["datetime"], "2026-12-30")
        mock_render.assert_called_once()

    @patch("cremy.core.command_service.get_tools_config")
    @patch("cremy.gui.tools_view.ask_tool_confirmation", return_value=False)
    def test_execute_manual_tool_cancelled(self, mock_ask_confirm, mock_get_cfg):
        mock_get_cfg.return_value = {
            "enabled": True,
            "tools": {"execute_bash": {"enabled": True, "require_confirmation": True}}
        }
        tool = BashTool()
        success, res, cancelled = self.cmd_svc.execute_manual_tool(tool, {"command": "rm -rf /tmp/foo"})

        self.assertFalse(success)
        self.assertTrue(cancelled)
        mock_ask_confirm.assert_called_once()

    def test_handle_session_command_exit(self):
        args = argparse.Namespace()
        result = self.cmd_svc.handle_session_command("exit", "", args)
        self.assertTrue(result.is_command)
        self.assertTrue(result.should_exit)
        self.assertTrue(result.should_skip_model)

    @patch("cremy.core.chat_service.clear_context")
    def test_handle_session_command_clear(self, mock_clear_context):
        args = argparse.Namespace()
        result = self.cmd_svc.handle_session_command("clear", "", args)
        self.assertTrue(result.is_command)
        self.assertFalse(result.should_exit)
        self.assertTrue(result.should_skip_model)
        mock_clear_context.assert_called_once()

    def test_handle_session_command_model(self):
        args = argparse.Namespace(model="qwen2.5:1.5b")
        result = self.cmd_svc.handle_session_command("model", "llama3.2:3b", args)
        self.assertTrue(result.is_command)
        self.assertEqual(args.model, "llama3.2:3b")
        self.assertTrue(result.should_skip_model)

    @patch("cremy.core.command_service.CommandService.show_help")
    def test_handle_session_command_help(self, mock_show_help):
        args = argparse.Namespace()
        result = self.cmd_svc.handle_session_command("help", "", args)
        self.assertTrue(result.is_command)
        self.assertTrue(result.should_skip_model)
        mock_show_help.assert_called_once()

    @patch("cremy.core.chat_service.compact_active_context")
    def test_handle_session_command_compact(self, mock_compact):
        from cremy.core.context_manager import CompactionResult

        mock_compact.return_value = CompactionResult(
            compacted=True,
            compacted_turns=2,
            remaining_turns=1,
            tokens_before=1200,
            tokens_after=350,
            summary="Resumen",
        )
        args = argparse.Namespace(model="qwen2.5:1.5b", uuid=None)
        result = self.cmd_svc.handle_session_command("compact", "", args)
        self.assertTrue(result.is_command)
        self.assertTrue(result.handled)
        self.assertTrue(result.should_skip_model)
        self.assertEqual(result.exit_code, 0)
        mock_compact.assert_called_once_with(args, force=True)

    def test_handle_session_command_memory(self):
        args = argparse.Namespace(model="qwen2.5:1.5b", uuid=None)
        result = self.cmd_svc.handle_session_command("memory", "", args)
        self.assertTrue(result.is_command)
        self.assertTrue(result.handled)
        self.assertTrue(result.should_skip_model)
        self.assertEqual(result.exit_code, 0)

    def test_handle_session_command_plan_subcommands(self):
        from cremy.core.chat_service import plan_manager
        from cremy.core.planner import PlanStep, TaskPlan

        plan_manager.reset_memory()
        args = argparse.Namespace(model="qwen2.5:1.5b", uuid=None)

        # /plan status sin plan activo
        res_empty = self.cmd_svc.handle_session_command("plan", "status", args)
        self.assertTrue(res_empty.handled)
        self.assertTrue(res_empty.should_skip_model)

        # Cargar un plan y probar done / skip / clear
        plan_manager.set_plan(
            TaskPlan(
                goal="Test plan",
                status="approved",
                steps=[PlanStep(id=1, title="Paso 1"), PlanStep(id=2, title="Paso 2")],
            )
        )
        res_done = self.cmd_svc.handle_session_command("plan", "done 1 Listo", args)
        self.assertEqual(res_done.exit_code, 0)
        self.assertEqual(plan_manager.active_plan.steps[0].status, "done")
        self.assertEqual(plan_manager.active_plan.steps[0].result_summary, "Listo")

        res_skip = self.cmd_svc.handle_session_command("plan", "skip 2", args)
        self.assertEqual(res_skip.exit_code, 0)
        self.assertEqual(plan_manager.active_plan.status, "completed")

        res_clear = self.cmd_svc.handle_session_command("plan", "clear", args)
        self.assertEqual(res_clear.exit_code, 0)
        self.assertIsNone(plan_manager.active_plan)

    @patch("questionary.select")
    @patch("cremy.core.chat_service.send_chat_request")
    def test_handle_session_command_plan_create_and_approve(self, mock_send, mock_select):
        from cremy.core.chat_service import plan_manager

        plan_manager.reset_memory()

        def fake_send(args, user_input=None, images=None, read_only_tools=False, capture_response=None):
            self.assertTrue(read_only_tools)
            if isinstance(capture_response, dict):
                capture_response["content"] = (
                    '```json\n{"goal": "Crear API", "steps": [{"title": "Definir rutas"}], "verification": ["Tests"]}\n```'
                )
            return 0

        mock_send.side_effect = fake_send
        mock_select.return_value.ask.return_value = "approve_only"

        args = argparse.Namespace(model="qwen2.5:1.5b", uuid=None)
        res = self.cmd_svc.handle_session_command("plan", "Crear API", args)
        self.assertEqual(res.exit_code, 0)
        self.assertIsNotNone(plan_manager.active_plan)
        self.assertEqual(plan_manager.active_plan.status, "approved")
        self.assertEqual(plan_manager.active_plan.steps[0].title, "Definir rutas")
        plan_manager.reset_memory()


class TestCoreServiceCommandIntegration(unittest.TestCase):

    @patch("cremy.core.session_service.send_chat_request")
    def test_instant_req_with_tool_command(self, mock_send_req):
        mock_send_req.return_value = 0
        args = argparse.Namespace(text="/datetime")

        exit_code = instant_req(args)

        self.assertEqual(exit_code, 0)
        mock_send_req.assert_called_once()
        user_input_arg = mock_send_req.call_args[1].get("user_input")
        self.assertIn("[Herramienta ejecutada manualmente: get_current_datetime]", user_input_arg)
        self.assertIn('"datetime"', user_input_arg)

    @patch("cremy.core.session_service.send_chat_request")
    def test_instant_req_with_session_command_help(self, mock_send_req):
        args = argparse.Namespace(text="/help")
        with patch("cremy.core.command_service.command_service.show_help"):
            exit_code = instant_req(args)
            self.assertEqual(exit_code, 0)
            mock_send_req.assert_not_called()

    @patch("cremy.core.session_service.send_chat_request")
    def test_handle_interactive_chat_turn_normal_text(self, mock_send_req):
        mock_send_req.return_value = 0
        args = argparse.Namespace()
        should_continue, code = handle_interactive_chat_turn("Hola asistente", args)

        self.assertTrue(should_continue)
        self.assertEqual(code, 0)
        mock_send_req.assert_called_once_with(args, user_input="Hola asistente")

    @patch("cremy.core.session_service.send_chat_request")
    def test_handle_interactive_chat_turn_tool_command(self, mock_send_req):
        mock_send_req.return_value = 0
        args = argparse.Namespace()
        should_continue, code = handle_interactive_chat_turn("/datetime", args)

        self.assertTrue(should_continue)
        self.assertEqual(code, 0)
        mock_send_req.assert_called_once()
        user_input_arg = mock_send_req.call_args[1].get("user_input")
        self.assertIn('"datetime"', user_input_arg)

    @patch("cremy.core.session_service.send_chat_request")
    def test_handle_interactive_chat_turn_image_command(self, mock_send_req):
        mock_send_req.return_value = 0
        args = argparse.Namespace()
        should_continue, code = handle_interactive_chat_turn("/image test.png ¿Qué hay aquí?", args)

        self.assertTrue(should_continue)
        self.assertEqual(code, 0)
        mock_send_req.assert_called_once_with(args, user_input="¿Qué hay aquí?", images=["test.png"])

    @patch("cremy.core.session_service.send_chat_request")
    def test_handle_interactive_chat_turn_image_without_path(self, mock_send_req):
        args = argparse.Namespace()
        should_continue, code = handle_interactive_chat_turn("/image", args)

        self.assertTrue(should_continue)
        self.assertEqual(code, 0)
        mock_send_req.assert_not_called()

    def test_handle_interactive_chat_turn_exit(self):
        args = argparse.Namespace()
        should_continue, code = handle_interactive_chat_turn("/exit", args)
        self.assertFalse(should_continue)
        self.assertEqual(code, 0)

    def test_handle_interactive_chat_turn_none_exits_cleanly(self):
        args = argparse.Namespace()
        should_continue, code = handle_interactive_chat_turn(None, args)
        self.assertFalse(should_continue)
        self.assertEqual(code, 0)

    @patch("cremy.core.session_service.command_service.execute_manual_tool")
    def test_handle_interactive_chat_turn_bang_shortcut(self, mock_exec):
        args = argparse.Namespace()

        # 1. '!' vacío no invoca execute_bash
        should_continue, code = handle_interactive_chat_turn("!", args)
        self.assertTrue(should_continue)
        self.assertEqual(code, 0)
        mock_exec.assert_not_called()

        # 2. Comando con '=' se pasa intacto sin romperse y respeta prefijo !proj
        mock_exec.return_value = (
            True,
            {"success": True, "result": {"stdout": "ok\n", "stderr": "", "exit_code": 0, "target": "project", "isolation": "restricted", "workdir": "/tmp"}},
            False,
        )
        should_continue, code = handle_interactive_chat_turn('!proj python -c "x=1; print(x)"', args)
        self.assertTrue(should_continue)
        self.assertEqual(code, 0)
        called_args = mock_exec.call_args[0][1]
        self.assertEqual(called_args["command"], 'python -c "x=1; print(x)"')
        self.assertEqual(called_args["target"], "project")

        # 3. Error de herramienta (sin clave 'result') no lanza KeyError ni corta el chat
        mock_exec.return_value = (False, {"error": "La herramienta está desactivada."}, False)
        should_continue, code = handle_interactive_chat_turn("!ls -la", args)
        self.assertTrue(should_continue)
        self.assertEqual(code, 0)

    def test_prompt_history_reset_dedup_and_order(self):
        import cremy.core.core_service as cs

        cs._reset_prompt_history()
        self.assertEqual(cs.historial.get_strings(), [])

        cs._record_prompt_history("primer mensaje")
        cs._record_prompt_history("primer mensaje")  # duplicado consecutivo ignorado
        cs._record_prompt_history("   ")              # vacío ignorado
        cs._record_prompt_history("segundo mensaje")

        self.assertEqual(cs.historial.get_strings(), ["primer mensaje", "segundo mensaje"])
        # load_history_strings devuelve primero el más reciente (flecha Arriba)
        self.assertEqual(list(cs.historial.load_history_strings()), ["segundo mensaje", "primer mensaje"])

    def test_slash_config_show_edit_set_unset_dispatch(self):
        args = argparse.Namespace()
        cmd_svc = CommandService()

        with patch("cremy.core.config_views.show_config", return_value=0) as mock_show:
            res_empty = cmd_svc.dispatch("/config", args)
            self.assertTrue(res_empty.handled)
            self.assertTrue(res_empty.should_skip_model)
            mock_show.assert_called_once_with(args)

        with patch("cremy.core.config_views.show_config", return_value=0) as mock_show:
            res_cat = cmd_svc.dispatch("/config memory", args)
            self.assertTrue(res_cat.handled)
            mock_show.assert_called_once_with(args, category="memory")

        with patch("cremy.core.config_editor.run_config_set", return_value=0) as mock_set:
            res_set = cmd_svc.dispatch("/config set memory.compact_threshold 0.8 --scope workspace", args)
            self.assertTrue(res_set.handled)
            self.assertEqual(res_set.exit_code, 0)
            mock_set.assert_called_once_with(
                "memory.compact_threshold",
                "0.8",
                scope="workspace",
                allow_cwd_project=False,
            )

        with patch("cremy.core.config_editor.run_config_unset", return_value=0) as mock_unset:
            res_unset = cmd_svc.dispatch("/config unset options.temperature --scope=project", args)
            self.assertTrue(res_unset.handled)
            self.assertEqual(res_unset.exit_code, 0)
            mock_unset.assert_called_once_with(
                "options.temperature",
                scope="project",
                allow_cwd_project=False,
            )

        with patch("cremy.core.config_editor.run_interactive_config_editor", return_value=0) as mock_edit:
            res_edit = cmd_svc.dispatch("/config edit environment --scope workspace", args)
            self.assertTrue(res_edit.handled)
            self.assertEqual(res_edit.exit_code, 0)
            mock_edit.assert_called_once_with(
                category="environment",
                scope="workspace",
                allow_cwd_project=False,
            )


if __name__ == "__main__":
    unittest.main()
