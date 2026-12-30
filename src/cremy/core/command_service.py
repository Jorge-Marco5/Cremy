import json
import shlex
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from rich.panel import Panel
from rich.table import Table

from cremy.gui.theme import (
    CatppuccinMocha,
    C_ERROR,
    C_INFO,
    C_MUTED,
    C_RESET,
    C_SUCCESS,
    C_TOOL,
    C_WARNING,
    console,
)
from cremy.tools.base import BaseTool
from cremy.tools.registry import registry
from cremy.utils.helpers import get_config, get_tools_config, parse_option_value


@dataclass
class CommandDispatchResult:
    """Resultado del procesamiento de un comando."""
    is_command: bool
    handled: bool = False
    should_exit: bool = False
    should_skip_model: bool = False
    enriched_prompt: Optional[str] = None
    exit_code: int = 0
    error_message: Optional[str] = None


class CommandService:
    """Servicio central para la detección, resolución y ejecución de comandos slash (/command)."""

    SESSION_COMMANDS = {
        "help": "Muestra la guía de comandos slash y herramientas disponibles.",
        "tools": "Muestra el estado detallado de las herramientas del sistema.",
        "env": "Muestra el estado de los entornos activos (workspace, project y sandbox).",
        "config": "Muestra o edita configuración (/config [show|edit|set|unset] [categoría|clave]).",
        "project": "Vincula o desvincula un proyecto del usuario (/project <ruta> o /project off).",
        "clear": "Limpia el contexto de la conversación en memoria.",
        "compact": "Resume y compacta el historial antiguo en memoria para ahorrar contexto.",
        "memory": "Muestra el uso actual de contexto y el resumen de memoria activo.",
        "model": "Muestra o cambia temporalmente el modelo activo en la sesión.",
        "image": "(/img) Envia una imagen al modelo de IA para su analisis",
        "exit": "Termina la sesión interactiva.",
        "plan": "Planifica tareas (/plan <objetivo>, status, next, done <n>, skip <n>, clear).",
    }

    def is_command(self, text: Optional[str]) -> bool:
        """Determina si un texto ingresado por el usuario es un comando slash o palabra clave de control."""
        if not text:
            return False
        stripped = text.strip()
        if not stripped:
            return False
        if stripped.startswith("/"):
            return True
        if stripped.lower() in ["exit", "quit"]:
            return True
        return False
    
    def list_all_commands(self)->List[str]:
        """Retorna la lista ordenada y sin duplicados de todos los comandos disponibles."""
        return list(self.list_detailed_commands().keys())

    def list_detailed_commands(self, max_desc_len: int = 75) -> Dict[str, str]:
        """Retorna un diccionario { '/comando': '(tipo) descripción corta' } para autocomplete."""
        details: Dict[str, str] = {}

        def _short(text: str) -> str:
            clean = " ".join(str(text or "").split())
            return clean if len(clean) <= max_desc_len else f"{clean[:max_desc_len - 3]}..."

        for cmd, desc in self.SESSION_COMMANDS.items():
            details[f"/{cmd}"] = f"(cmd) {_short(desc)}"

        for tool in registry.list_tools():
            short_desc = _short(tool.description)
            candidates = [tool.name, *getattr(tool, "aliases", [])]
            for entry in candidates:
                clean_entry = str(entry).strip()
                if not clean_entry:
                    continue
                key = f"/{clean_entry}"
                if key not in details:
                    details[key] = f"(tool) {short_desc}"

        return details

    def parse_command_input(self, raw_input: str) -> Tuple[str, str, Optional[str]]:
        """Parsea la entrada del usuario extrayendo:
        1. El nombre del comando (sin la barra '/')
        2. Los argumentos para la herramienta o comando (antes de '--')
        3. La instrucción opcional para el modelo LLM (después de '--')
        """
        stripped = raw_input.strip()
        if stripped.startswith("/") or stripped.startswith("!"):
            stripped = stripped[1:]

        user_prompt: Optional[str] = None
        if " -- " in stripped:
            parts = stripped.split(" -- ", 1)
            command_part = parts[0].strip()
            user_prompt = parts[1].strip() or None
        else:
            command_part = stripped

        tokens = command_part.split(maxsplit=1)
        if not tokens:
            return "", "", user_prompt

        command_name = tokens[0].lower().strip()
        args_str = tokens[1].strip() if len(tokens) > 1 else ""

        return command_name, args_str, user_prompt

    def find_tool_by_command(self, command_name: str) -> Optional[BaseTool]:
        """Busca una herramienta en el registro por su nombre exacto o por cualquiera de sus alias."""
        if not command_name:
            return None

        cmd_lower = command_name.lower()
        for tool in registry.list_tools():
            if tool.name.lower() == cmd_lower:
                return tool
            aliases = [a.lower() for a in getattr(tool, "aliases", [])]
            if cmd_lower in aliases:
                return tool

        return None

    def parse_tool_arguments(self, tool: BaseTool, args_str: str) -> Dict[str, Any]:
        """Convierte la cadena de argumentos en un diccionario apto para tool.run(**kwargs).
        Soporta:
        - Argumentos clave=valor (ej. file_path=main.py max_lines=20)
        - Argumento posicional único mapeado a tool.primary_arg
        - Detección de tipos comunes (bool, int, float)
        """
        if not args_str:
            return {}

        args_dict: Dict[str, Any] = {}

        # Intentar tokenizar con shlex respetando comillas
        try:
            tokens = shlex.split(args_str)
        except ValueError:
            tokens = args_str.split()

        # Comprobar si hay argumentos explícitos clave=valor
        has_key_values = any("=" in t for t in tokens)

        if has_key_values:
            pos_index = 0
            properties = tool.parameters.get("properties", {}) if tool.parameters else {}
            prop_keys = list(properties.keys())

            for token in tokens:
                if "=" in token:
                    k, v = token.split("=", 1)
                    args_dict[k.strip()] = parse_option_value(v.strip())
                else:
                    # Argumento posicional residual
                    if pos_index < len(prop_keys):
                        target_key = prop_keys[pos_index]
                        args_dict[target_key] = parse_option_value(token)
                        pos_index += 1
            return args_dict

        # Si no hay clave=valor y hay un argumento primario definido
        if tool.primary_arg:
            # Si el argumento primario es una expresión o comando de shell, usamos todo args_str
            if tool.primary_arg in ["expression", "command"]:
                args_dict[tool.primary_arg] = args_str.strip()
                return args_dict

            # Si es read_file y vienen varios tokens (ej: file_path 50)
            properties = tool.parameters.get("properties", {}) if tool.parameters else {}
            if len(tokens) > 1 and "max_lines" in properties:
                args_dict[tool.primary_arg] = tokens[0]
                try:
                    args_dict["max_lines"] = int(tokens[1])
                except ValueError:
                    pass
                return args_dict

            # Asignación general al argumento primario
            args_dict[tool.primary_arg] = args_str.strip()
            return args_dict

        # Caso por defecto sin argumento primario (ej. formato en datetime si hay argumento)
        properties = tool.parameters.get("properties", {}) if tool.parameters else {}
        prop_keys = list(properties.keys())
        if prop_keys and args_str.strip():
            args_dict[prop_keys[0]] = args_str.strip()

        return args_dict

    def execute_manual_tool(
        self,
        tool: BaseTool,
        args_dict: Dict[str, Any],
        render: bool = True
    ) -> Tuple[bool, Dict[str, Any], bool]:
        """Ejecuta manualmente una herramienta validando estado y confirmación interactiva.
        Retorna (success, resultado_dict, fue_cancelado_por_usuario).
        """
        from cremy.gui.tools_view import ask_tool_confirmation, render_tool_result

        tools_cfg = get_tools_config()

        # 1. Validar que el sistema global esté activo
        if not tools_cfg.get("enabled", True):
            print(f"\n{C_WARNING}El sistema de herramientas está desactivado globalmente.{C_RESET}")
            print(f"{C_INFO}Puedes reactivarlo con: {C_SUCCESS}python main.py toggle_tools{C_RESET}\n")
            return False, {"error": "El sistema global de herramientas está desactivado."}, False

        # 2. Validar que la herramienta esté habilitada individualmente
        if not registry.is_tool_enabled(tool.name, tools_cfg):
            print(f"\n{C_WARNING}La herramienta '{tool.name}' está desactivada en la configuración.{C_RESET}")
            print(f"{C_INFO}Puedes activarla con: {C_SUCCESS}python main.py enable_tool -t {tool.name}{C_RESET}\n")
            return False, {"error": f"La herramienta '{tool.name}' está desactivada."}, False

        # 3. Validar confirmación interactiva si la política lo exige
        needs_confirm = registry.is_confirmation_required(tool.name, tools_cfg)
        if needs_confirm:
            confirmed = ask_tool_confirmation(tool.name, args_dict)
            if not confirmed:
                return False, {"error": "Ejecución cancelada por el usuario."}, True
        else:
            confirmed = True
            if render:
                print(f"{C_TOOL}[Ejecutando herramienta manual: {tool.name}]{C_RESET}")

        # 4. Ejecutar la herramienta
        from cremy.core.environment import env_manager
        active_env = env_manager.get_current() if env_manager.has_active_environment() else None
        exec_res = registry.execute_tool(
            tool.name,
            args_dict,
            tools_config=tools_cfg,
            confirmed=confirmed,
            env=active_env,
        )
        is_err = not exec_res.get("success", False)
        res_display = exec_res.get("result") if not is_err else exec_res.get("error")
        if render:
            render_tool_result(tool.name, res_display, is_error=is_err)

        return exec_res.get("success", False), exec_res, False

    def build_enriched_prompt(
        self,
        tool: BaseTool,
        args_dict: Dict[str, Any],
        exec_res: Dict[str, Any],
        user_prompt: Optional[str]
    ) -> str:
        """Construye el mensaje enriquecido en Markdown que se le enviará al modelo LLM."""
        is_success = exec_res.get("success", False)
        data_content = exec_res.get("result") if is_success else exec_res.get("error")

        if isinstance(data_content, (dict, list)):
            formatted_data = json.dumps(data_content, indent=2, ensure_ascii=False, default=str)
        else:
            formatted_data = str(data_content)

        args_str = json.dumps(args_dict, ensure_ascii=False) if args_dict else "sin argumentos"

        if is_success:
            header = f"[Herramienta ejecutada manualmente: {tool.name}]"
            details = (
                f"{header}\n"
                f"Parámetros: {args_str}\n"
                f"Resultado obtenido:\n```json\n{formatted_data}\n```"
            )
            if user_prompt:
                final_instruction = f"Instrucción del usuario:\n{user_prompt}"
            else:
                final_instruction = (
                    "Por favor, analiza y presenta los datos obtenidos de la herramienta de forma clara, "
                    "precisa y útil para el usuario."
                )
        else:
            header = f"[Error al ejecutar herramienta manual: {tool.name}]"
            details = (
                f"{header}\n"
                f"Parámetros: {args_str}\n"
                f"Detalle del error:\n```\n{formatted_data}\n```"
            )
            if user_prompt:
                final_instruction = f"Pregunta del usuario a pesar del error:\n{user_prompt}"
            else:
                final_instruction = (
                    "Informa al usuario sobre el inconveniente ocurrido al ejecutar la herramienta y sugiere "
                    "cómo solucionarlo o ingresar parámetros válidos."
                )

        return f"{details}\n\n{final_instruction}"

    def show_help(self) -> None:
        """Muestra una pantalla de ayuda Rich con comandos de sesión, herramientas y ejemplos."""
        table_session = Table(
            title=f"[bold {CatppuccinMocha.BLUE}]Comandos de Control de Sesión[/]",
            header_style=f"bold {CatppuccinMocha.MAUVE}",
            border_style=CatppuccinMocha.SURFACE1,
            show_lines=False
        )
        table_session.add_column("Comando", style=f"bold {CatppuccinMocha.GREEN}", min_width=14)
        table_session.add_column("Descripción", justify="left")

        for cmd, desc in self.SESSION_COMMANDS.items():
            table_session.add_row(f"/{cmd}", desc)

        table_tools = Table(
            title=f"[bold {CatppuccinMocha.BLUE}]Herramientas Disponibles para Ejecución Manual[/]",
            header_style=f"bold {CatppuccinMocha.YELLOW}",
            border_style=CatppuccinMocha.SURFACE1,
            show_lines=False
        )
        table_tools.add_column("Herramienta", style=f"bold {CatppuccinMocha.TEAL}", min_width=20)
        table_tools.add_column("Comando / Alias", style=f"bold {CatppuccinMocha.GREEN}", min_width=22)
        table_tools.add_column("Descripción", justify="left")

        for tool in registry.list_tools():
            aliases = getattr(tool, "aliases", [])
            alias_str = ", ".join([f"/{a}" for a in aliases]) if aliases else f"/{tool.name}"
            cmd_display = f"/{tool.name}\n[{CatppuccinMocha.OVERLAY0}]({alias_str})[/]" if aliases else f"/{tool.name}"
            table_tools.add_row(tool.name, cmd_display, tool.description)

        console.print()
        console.print(table_session)
        console.print()
        console.print(table_tools)

        panel_syntax = Panel(
            "[bold white]1. Ejecución simple:[/bold white]\n"
            f"   [{CatppuccinMocha.SKY}]/calc 150 * 1.16[/]  o  [{CatppuccinMocha.SKY}]/weather Madrid[/]  o  [{CatppuccinMocha.SKY}]/datetime[/]\n\n"
            "[bold white]2. Ejecución con instrucción adicional para el modelo (usando '--'):[/bold white]\n"
            f"   [{CatppuccinMocha.SKY}]/read_file README.md -- Resume los puntos principales[/]\n"
            f"   [{CatppuccinMocha.SKY}]/weather Tokio -- ¿Qué tipo de ropa debo empacar para este clima?[/]\n"
            f"   [{CatppuccinMocha.SKY}]/bash git status -- Explica qué cambios están pendientes de commit[/]",
            title=f"[bold {CatppuccinMocha.YELLOW}]Guía de Sintaxis[/]",
            border_style=CatppuccinMocha.SURFACE2,
            expand=False
        )
        console.print()
        console.print(panel_syntax)
        console.print()

    def handle_session_command(
        self,
        command_name: str,
        args_str: str,
        args: Any
    ) -> CommandDispatchResult:
        """Maneja comandos que controlan la sesión interactiva (no llaman a Ollama)."""
        from cremy.core.chat_service import clear_context

        cmd = command_name.lower()

        if cmd in ["exit", "quit"]:
            from cremy.gui.render import render_message
            render_message("System", "**Saliendo...**")
            return CommandDispatchResult(is_command=True, handled=True, should_exit=True, should_skip_model=True)

        if cmd == "help":
            self.show_help()
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        if cmd == "tools":
            from cremy.core.tools_service import show_tools
            show_tools(args)
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        if cmd == "env":
            from cremy.core.config_views import show_env
            show_env(args)
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        if cmd == "config":
            return self._handle_config_command(args_str, args)

        if cmd == "project":
            from cremy.core.environment import env_manager
            from cremy.persistence.db import get_data_service

            target_path = args_str.strip()
            env = env_manager.get_current()
            conv_uuid = getattr(args, "uuid", None)

            if not target_path:
                if env.project_dir:
                    print(f"\n{C_INFO}Proyecto vinculado actualmente: {C_SUCCESS}{env.project_dir}{C_RESET}")
                else:
                    print(f"\n{C_WARNING}No hay ningún proyecto vinculado a esta sesión.{C_RESET}")
                print(f"{C_MUTED}Uso: /project <ruta> para vincular o /project off para desvincular.{C_RESET}\n")
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

            if target_path.lower() in ("off", "none", "clear", "--clear"):
                env.unbind_project()
                if conv_uuid:
                    get_data_service().update_project_path(conv_uuid, None)
                print(f"\n{C_SUCCESS}Proyecto desvinculado. Solo permanece activo el workspace.{C_RESET}\n")
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

            try:
                bound = env.bind_project(target_path)
                if conv_uuid:
                    get_data_service().update_project_path(conv_uuid, str(bound))
                print(f"\n{C_SUCCESS}Proyecto vinculado exitosamente: {C_INFO}{bound}{C_RESET}\n")
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)
            except Exception as err:
                print(f"\n{C_ERROR}Error al vincular proyecto: {err}{C_RESET}\n")
                return CommandDispatchResult(
                    is_command=True,
                    handled=True,
                    should_skip_model=True,
                    exit_code=1,
                    error_message=str(err),
                )
        
        if cmd == "clear":
            clear_context()
            print(f"\n{C_SUCCESS}Contexto de la conversación en memoria limpiado exitosamente.{C_RESET}\n")
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        if cmd == "compact":
            from cremy.core.chat_service import compact_active_context

            result = compact_active_context(args, force=True)
            if result.error:
                print(f"\n{C_ERROR}Error al compactar la memoria: {result.error}{C_RESET}\n")
                return CommandDispatchResult(
                    is_command=True,
                    handled=True,
                    should_skip_model=True,
                    exit_code=1,
                    error_message=result.error,
                )
            if not result.compacted:
                print(
                    f"\n{C_WARNING}No hay suficientes turnos en memoria para compactar "
                    f"(turnos actuales: {result.remaining_turns}).{C_RESET}\n"
                )
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

            print(
                f"\n{C_SUCCESS}Memoria compactada exitosamente:{C_RESET} "
                f"{result.compacted_turns} turnos resumidos, {result.remaining_turns} turnos recientes conservados "
                f"({result.tokens_before} -> {result.tokens_after} tk est.).\n"
            )
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        if cmd == "memory":
            from cremy.core.chat_service import context_manager, _resolve_effective_context_limit

            current_model = getattr(args, "model", None) or get_config("model")
            effective_ctx = _resolve_effective_context_limit(args, current_model)
            stats = context_manager.get_usage_stats(effective_ctx)
            pct = min(100, int(round(stats["usage_ratio"] * 100)))

            lines = [
                f"[bold]Modelo activo:[/bold] {current_model}",
                f"[bold]Uso de contexto:[/bold] {stats['used_tokens']} / {stats['context_limit']} tokens ({pct}%)",
                f"[bold]Mensajes en ventana:[/bold] {stats['message_count']} ({stats['turn_count']} turnos)",
                f"[bold]Último prompt real (Ollama):[/bold] {stats['last_prompt_tokens'] or 'N/A'}",
                f"[bold]Resumen persistido hasta ID:[/bold] {stats['summarized_until_id'] or 'Ninguno'}",
            ]
            if stats["has_summary"]:
                lines.append("\n[bold]Resumen activo:[/bold]\n" + context_manager.summary)
            else:
                lines.append(f"\n[{CatppuccinMocha.OVERLAY0}]Sin resumen compactado aún. Usa /compact para comprimir turnos antiguos.[/]")

            console.print()
            console.print(
                Panel(
                    "\n".join(lines),
                    title=f"[bold {CatppuccinMocha.MAUVE}]Memoria y Contexto[/]",
                    border_style=CatppuccinMocha.SURFACE2,
                    expand=False,
                )
            )
            console.print()
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        if cmd == "model":
            target_model = args_str.strip()
            if target_model:
                args.model = target_model
                print(f"\n{C_SUCCESS}Modelo de la sesión cambiado a: {C_INFO}{target_model}{C_RESET}\n")
            else:
                current_model = getattr(args, "model", None) or get_config("model")
                print(f"\n{C_INFO}Modelo activo actualmente: {C_SUCCESS}{current_model}{C_RESET}")
                print(f"{C_WARNING}Tip: Cambia el modelo temporalmente con: {C_INFO}/model <nombre>{C_RESET}\n")
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        if cmd == "plan":
            return self._handle_plan_command(args_str, args)

        return CommandDispatchResult(is_command=True, handled=False)

    def _handle_config_command(self, args_str: str, args: Any) -> CommandDispatchResult:
        """Gestiona visualización y edición de configuración desde sesión (/config)."""
        from cremy.core.config_editor import (
            run_config_set,
            run_config_unset,
            run_interactive_config_editor,
        )
        from cremy.core.config_schema import CONFIG_CATEGORIES
        from cremy.core.config_views import show_config

        cleaned = (args_str or "").strip()
        if not cleaned:
            show_config(args)
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        try:
            raw_tokens = shlex.split(cleaned)
        except ValueError:
            raw_tokens = cleaned.split()

        # Extraer opción --scope <val> o --scope=<val>
        scope: Optional[str] = None
        tokens: List[str] = []
        i = 0
        while i < len(raw_tokens):
            tok = raw_tokens[i]
            if tok == "--scope" and i + 1 < len(raw_tokens):
                scope = raw_tokens[i + 1]
                i += 2
                continue
            if tok.startswith("--scope="):
                scope = tok.split("=", 1)[1]
                i += 1
                continue
            tokens.append(tok)
            i += 1

        if not tokens:
            show_config(args)
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        subcmd = tokens[0].lower()
        rest = tokens[1:]

        if subcmd in ("help", "-h", "--help"):
            print(f"\n{C_INFO}Uso de /config:{C_RESET}")
            print(f"  • {C_SUCCESS}/config{C_RESET}                                    — Muestra la configuración completa actual")
            print(f"  • {C_SUCCESS}/config show [categoría]{C_RESET}                  — Filtra por categoría ({', '.join(CONFIG_CATEGORIES.keys())})")
            print(f"  • {C_SUCCESS}/config edit [categoría] [--scope <s >]{C_RESET}   — Asistente interactivo por categoría")
            print(f"  • {C_SUCCESS}/config set <clave> <valor> [--scope <s>]{C_RESET} — Edita una clave directamente")
            print(f"  • {C_SUCCESS}/config unset <clave> [--scope <s>]{C_RESET}       — Elimina override o restablece default\n")
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        if subcmd == "show":
            cat = rest[0] if rest else None
            code = show_config(args, category=cat)
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=code)

        if subcmd in CONFIG_CATEGORIES:
            code = show_config(args, category=subcmd)
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=code)

        if subcmd == "edit":
            cat = rest[0] if rest else None
            code = run_interactive_config_editor(
                category=cat,
                scope=scope,
                allow_cwd_project=False,
            )
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=code)

        if subcmd == "set":
            if len(rest) < 2:
                print(f"\n{C_WARNING}Uso: {C_INFO}/config set <clave> <valor> [--scope global|project|project_local|workspace]{C_RESET}\n")
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=1)
            key = rest[0]
            value = " ".join(rest[1:])
            code = run_config_set(
                key,
                value,
                scope=scope or "global",
                allow_cwd_project=False,
            )
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=code)

        if subcmd == "unset":
            if len(rest) < 1:
                print(f"\n{C_WARNING}Uso: {C_INFO}/config unset <clave> [--scope global|project|project_local|workspace]{C_RESET}\n")
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=1)
            code = run_config_unset(
                rest[0],
                scope=scope or "global",
                allow_cwd_project=False,
            )
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=code)

        print(f"\n{C_ERROR}Subcomando de /config no reconocido: '{subcmd}'.{C_RESET}")
        print(f"{C_MUTED}Usa '/config help' para ver las opciones disponibles.{C_RESET}\n")
        return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=1)

    def _get_active_workspace_dir(self):
        """Retorna el `workspace_dir` del entorno activo si existe."""
        try:
            from cremy.core.environment import env_manager

            if env_manager.has_active_environment():
                return env_manager.get_current().workspace_dir
        except Exception:
            pass
        return None

    def _execute_next_plan_step(self, args: Any, workspace_dir) -> CommandDispatchResult:
        """Ejecuta el siguiente paso pendiente del plan activo y registra su resultado."""
        from cremy.core.chat_service import plan_manager, send_chat_request
        from cremy.core.planner import (
            build_step_execution_prompt,
            extract_short_result_summary,
            render_plan_view,
        )

        plan = plan_manager.active_plan
        if plan is None and workspace_dir is not None:
            plan = plan_manager.load_from_workspace(workspace_dir)

        if plan is None:
            print(f"\n{C_WARNING}No hay ningún plan activo. Crea uno con: {C_INFO}/plan <objetivo>{C_RESET}\n")
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        step = plan.get_in_progress_step() or plan.get_next_pending_step()
        if step is None:
            print(f"\n{C_SUCCESS}Todos los pasos del plan ya están completados.{C_RESET}")
            render_plan_view(plan)
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        plan.mark_step(step.id, "in_progress")
        plan_manager.save_to_workspace(workspace_dir)

        done_before, total = plan.progress_counts()
        print(
            f"\n{C_INFO}[Ejecutando paso {step.id}/{total}]{C_RESET} "
            f"{C_SUCCESS}{step.title}{C_RESET}\n"
        )

        captured: Dict[str, Any] = {}
        step_prompt = build_step_execution_prompt(plan, step)
        exit_code = send_chat_request(
            args,
            user_input=step_prompt,
            read_only_tools=False,
            capture_response=captured,
        )

        if exit_code == 0:
            summary = extract_short_result_summary(captured.get("content"))
            plan.mark_step(step.id, "done", result_summary=summary)
            plan_manager.save_to_workspace(workspace_dir)
            done_after, total = plan.progress_counts()
            if plan.status == "completed":
                print(f"\n{C_SUCCESS}Plan completado ({done_after}/{total} pasos).{C_RESET}")
                render_plan_view(plan)
            else:
                print(
                    f"\n{C_SUCCESS}Paso {step.id} completado ({done_after}/{total}).{C_RESET} "
                    f"{C_MUTED}Usa /plan next para continuar o /plan status para revisar.{C_RESET}\n"
                )
        else:
            plan.mark_step(step.id, "failed", result_summary="Error durante la ejecución del paso.")
            plan_manager.save_to_workspace(workspace_dir)
            print(f"\n{C_ERROR}El paso {step.id} finalizó con error.{C_RESET}\n")

        return CommandDispatchResult(
            is_command=True,
            handled=True,
            should_skip_model=True,
            exit_code=exit_code,
        )

    def _handle_plan_command(self, args_str: str, args: Any) -> CommandDispatchResult:
        """Gestiona el flujo completo de planificación (/plan)."""
        import questionary
        from questionary import Choice
        from cremy.core.chat_service import plan_manager, send_chat_request
        from cremy.core.planner import (
            build_planning_prompt,
            parse_plan_from_response,
            render_plan_view,
        )
        from cremy.gui.theme import QUESTIONARY_MOCHA_STYLE

        ws_dir = self._get_active_workspace_dir()
        cleaned = (args_str or "").strip()
        parts = cleaned.split(maxsplit=1) if cleaned else []
        subcmd = parts[0].lower() if parts else ""
        rest = parts[1].strip() if len(parts) > 1 else ""

        # 1. /plan o /plan status -> mostrar plan activo
        if not cleaned or subcmd in ("status", "show"):
            plan = plan_manager.active_plan
            if plan is None and ws_dir is not None:
                plan = plan_manager.load_from_workspace(ws_dir)
            if plan is None:
                print(f"\n{C_WARNING}No hay ningún plan activo en esta sesión.{C_RESET}")
                print(f"{C_MUTED}Uso: /plan <objetivo> | /plan status | /plan next | /plan done <n> | /plan skip <n> | /plan clear{C_RESET}\n")
            else:
                render_plan_view(plan)
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        # 2. /plan clear -> limpiar plan
        if subcmd in ("clear", "cancel", "off"):
            removed = plan_manager.clear(ws_dir)
            if removed:
                print(f"\n{C_SUCCESS}Plan activo descartado y eliminado.{C_RESET}\n")
            else:
                print(f"\n{C_WARNING}No había ningún plan activo que limpiar.{C_RESET}\n")
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        # 3. /plan next o /plan run -> ejecutar siguiente paso
        if subcmd in ("next", "run"):
            return self._execute_next_plan_step(args, ws_dir)

        # 4. /plan done <n> [nota] | /plan skip <n> [nota]
        if subcmd in ("done", "skip"):
            plan = plan_manager.active_plan
            if plan is None and ws_dir is not None:
                plan = plan_manager.load_from_workspace(ws_dir)
            if plan is None:
                print(f"\n{C_WARNING}No hay ningún plan activo.{C_RESET}\n")
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

            step_tokens = rest.split(maxsplit=1) if rest else []
            if not step_tokens:
                print(f"\n{C_WARNING}Uso: {C_INFO}/plan {subcmd} <número_de_paso> [nota opcional]{C_RESET}\n")
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

            try:
                step_id = int(step_tokens[0])
            except ValueError:
                print(f"\n{C_ERROR}Número de paso inválido: '{step_tokens[0]}'.{C_RESET}\n")
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=1)

            note = step_tokens[1].strip() if len(step_tokens) > 1 else ""
            target_status = "done" if subcmd == "done" else "skipped"
            if not plan.mark_step(step_id, target_status, result_summary=note):
                print(f"\n{C_ERROR}No se encontró el paso #{step_id} en el plan activo.{C_RESET}\n")
                return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True, exit_code=1)

            plan_manager.save_to_workspace(ws_dir)
            print(f"\n{C_SUCCESS}Paso #{step_id} marcado como '{target_status}'.{C_RESET}")
            render_plan_view(plan)
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        # 5. /plan <objetivo> -> generar plan en modo solo lectura
        print(f"\n{C_INFO}[Modo planificación (solo lectura)]{C_RESET} {C_MUTED}Analizando objetivo...{C_RESET}")
        captured: Dict[str, Any] = {}
        planning_prompt = build_planning_prompt(cleaned)
        exit_code = send_chat_request(
            args,
            user_input=planning_prompt,
            read_only_tools=True,
            capture_response=captured,
        )
        if exit_code != 0:
            return CommandDispatchResult(
                is_command=True,
                handled=True,
                should_skip_model=True,
                exit_code=exit_code,
            )

        plan = parse_plan_from_response(captured.get("content"), fallback_goal=cleaned)
        plan_manager.set_plan(plan, workspace_dir=ws_dir)
        render_plan_view(plan)

        action = questionary.select(
            "¿Cómo deseas proceder con este plan?",
            choices=[
                Choice(title="Aprobar y ejecutar paso 1 ahora", value="execute_first"),
                Choice(title="Solo aprobar (avanzar manualmente con /plan next)", value="approve_only"),
                Choice(title="Descartar plan", value="discard"),
            ],
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()

        if action == "discard" or action is None:
            plan_manager.clear(ws_dir)
            print(f"\n{C_WARNING}Plan descartado.{C_RESET}\n")
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        plan.status = "approved"
        plan_manager.save_to_workspace(ws_dir)

        if action == "approve_only":
            print(
                f"\n{C_SUCCESS}Plan aprobado.{C_RESET} "
                f"{C_MUTED}Usa /plan next para ejecutar el siguiente paso o /plan status para revisarlo.{C_RESET}\n"
            )
            return CommandDispatchResult(is_command=True, handled=True, should_skip_model=True)

        return self._execute_next_plan_step(args, ws_dir)

    def dispatch(
        self,
        raw_input: str,
        args: Any
    ) -> CommandDispatchResult:
        """Punto de entrada principal para despachar cualquier input del usuario en instant_req, chat o continue_chat."""
        if not self.is_command(raw_input):
            return CommandDispatchResult(is_command=False)

        cmd_name, tool_args_str, user_prompt = self.parse_command_input(raw_input)

        # 1. Comprobar si es un comando de sesión (/help, /tools, /clear, /model, /exit)
        if cmd_name in self.SESSION_COMMANDS or cmd_name in ["quit", "img"]:
            return self.handle_session_command(cmd_name, tool_args_str, args)

        # 2. Comprobar si corresponde a una herramienta registrada
        tool = self.find_tool_by_command(cmd_name)
        if not tool:
            print(f"\n{C_ERROR}Error: Comando '/{cmd_name}' no reconocido.{C_RESET}")
            print(f"{C_WARNING}Escribe {C_INFO}/help{C_WARNING} para ver la lista de comandos y herramientas disponibles.{C_RESET}\n")
            return CommandDispatchResult(
                is_command=True,
                handled=False,
                should_skip_model=True,
                exit_code=1,
                error_message=f"Comando '/{cmd_name}' no reconocido."
            )

        # 3. Parsear argumentos de la herramienta
        parsed_args = self.parse_tool_arguments(tool, tool_args_str)

        # 4. Ejecutar la herramienta manualmente
        success, exec_res, was_cancelled = self.execute_manual_tool(tool, parsed_args)
        if was_cancelled:
            return CommandDispatchResult(
                is_command=True,
                handled=True,
                should_skip_model=True,
                exit_code=0
            )

        # 5. Construir prompt enriquecido para el modelo LLM
        enriched_prompt = self.build_enriched_prompt(tool, parsed_args, exec_res, user_prompt)

        return CommandDispatchResult(
            is_command=True,
            handled=True,
            should_skip_model=False,
            enriched_prompt=enriched_prompt,
            exit_code=0
        )


# Instancia singleton del despachador
command_service = CommandService()
