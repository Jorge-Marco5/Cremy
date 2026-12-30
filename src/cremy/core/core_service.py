from rich.markdown import Markdown
from rich.live import Live
from rich.syntax import Syntax
from rich.table import Table
from rich.console import Console, Group
from rich.prompt import Prompt, Confirm
import urllib.request
import urllib.error
import json
import sys
import os
from halo import Halo
from colorama import init, Fore, Style
import questionary
from questionary import Choice
from prompt_toolkit import PromptSession
from prompt_toolkit.shortcuts import CompleteStyle
from prompt_toolkit.history import InMemoryHistory, FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.filters import has_completions

from cremy.utils.helpers import get_config, write_config, parse_option_value, parse_interactive_image_input, encode_image, format_bytes
from cremy.utils.format_time import format_duration
from cremy.core.chat_service import send_chat_request, clear_context, context, context_manager, plan_manager
from cremy.core.context_manager import sanitize_window_messages
from cremy.core.config_service import config_service
from cremy.core.environment import EnvironmentRules, env_manager
from cremy.core.paths import get_app_paths_summary
from cremy.gui.render import render_message
from cremy.persistence.db import DataService
from cremy.gui.render import render_conversation, render_banner, render_static_message
from cremy.core.command_service import command_service
from cremy.core.vault import set_secret
from cremy.tools.registry import registry
from cremy.gui.tools_view import render_tool_result
from cremy.gui.theme import (
    CatppuccinMocha,
    CatppuccinMochaPygmentsStyle,
    C_ASSISTANT,
    C_ERROR,
    C_INFO,
    C_MUTED,
    C_RESET,
    C_SUCCESS,
    C_SYSTEM,
    C_TOOL,
    C_USER,
    C_WARNING,
    QUESTIONARY_MOCHA_STYLE,
    console,
    ansi_hex
)
from cremy.gui.input_prompt import _ask_prompt, historial, _reset_prompt_history, _record_prompt_history

init(autoreset=True)

dataservice = DataService()
current_project = ''

def instant_req(args):
    """
    Realizar una pregunta rapida a Ollama, soportando comandos /command de herramientas y sesión.
    """
    args.uuid = None
    project_arg = getattr(args, "project", None)
    prev_env = env_manager.get_current() if env_manager.has_active_environment() else None
    try:
        env_manager.start_ephemeral_env(project_path=project_arg)
    except Exception as env_err:
        print(f"\n{C_ERROR}Error al vincular proyecto: {env_err}{C_RESET}")
        return 1

    try:
        if not getattr(args, "text", None):
            req = _ask_prompt("Haz una pregunta: ")
            args.text = req
        else:
            req = args.text
        if not args.text or not args.text.strip():
            print(f"\n{C_ERROR}Error: La pregunta no puede estar vacía.{C_RESET}")
            return 1

        _record_prompt_history(args.text)

        stripped = req.strip()
        if not stripped:
            return 0

        if stripped.startswith("!"):
            return _run_shell_shortcut(stripped[1:])

        # Soporte para comandos de imagen interactiva (/image o /img)
        if stripped.startswith(("/image", "/img")):
            prompt, attached_images = parse_interactive_image_input(req)
            if attached_images:
                return send_chat_request(args, user_input=prompt, images=attached_images)
            else:
                print(f"{C_WARNING}Uso: {C_INFO}/image <ruta_de_imagen> [pregunta opcional]{C_RESET}")
                return 1

        if command_service.is_command(stripped):
            dispatch_res = command_service.dispatch(stripped, args)
            if dispatch_res.should_exit:
                return 0
            if dispatch_res.should_skip_model:
                return dispatch_res.exit_code
            if dispatch_res.enriched_prompt:
                prompt_to_send, attached_images = parse_interactive_image_input(dispatch_res.enriched_prompt)
                if attached_images:
                    return send_chat_request(args, user_input=prompt_to_send, images=attached_images)
                else:
                    return send_chat_request(args, user_input=f"{dispatch_res.enriched_prompt}, {req}")
            if dispatch_res.handled:
                return dispatch_res.exit_code

        # Entrada normal del usuario
        prompt, attached_images = parse_interactive_image_input(req)
        if attached_images:
            return send_chat_request(args, user_input=prompt, images=attached_images)
        else:
            return send_chat_request(args, user_input=req)
    finally:
        env_manager.set_current(prev_env)

def _run_shell_shortcut(raw_cmd: str) -> int:
    """Ejecuta un comando rápido prefijado con '!' sobre el entorno activo ('project' o 'workspace').
    Soporta prefijos opcionales '!ws <cmd>' y '!proj <cmd>'.
    """
    cleaned = (raw_cmd or "").strip()
    if not cleaned:
        print(f"{C_WARNING}Uso: {C_INFO}!<comando>{C_RESET} {C_MUTED}(opcional: !ws <cmd> o !proj <cmd>){C_RESET}")
        return 0

    target = None
    command_str = cleaned
    if cleaned.startswith("ws "):
        target = "workspace"
        command_str = cleaned[3:].strip()
    elif cleaned.startswith("proj "):
        target = "project"
        command_str = cleaned[5:].strip()

    if not command_str:
        print(f"{C_WARNING}Uso: {C_INFO}!<comando>{C_RESET} {C_MUTED}(opcional: !ws <cmd> o !proj <cmd>){C_RESET}")
        return 0

    if target is None:
        active_env = env_manager.get_current() if env_manager.has_active_environment() else None
        target = "project" if (active_env and active_env.project_dir) else "workspace"

    tool = command_service.find_tool_by_command("execute_bash")
    if not tool:
        print(f"{C_ERROR}Error: La herramienta 'execute_bash' no está registrada.{C_RESET}")
        return 0

    parsed_args = {"command": command_str, "target": target}
    success, exec_res, was_cancelled = command_service.execute_manual_tool(tool, parsed_args, render=False)
    if was_cancelled:
        return 0

    if not success:
        err_msg = exec_res.get("error") or "Error desconocido al ejecutar el comando."
        print(f"\n{C_ERROR}Error al ejecutar '!{command_str}': {err_msg}{C_RESET}\n")
        return 0

    result = exec_res.get("result")
    if not isinstance(result, dict):
        console.print(Markdown(f"```text\n{result}\n```", code_theme=CatppuccinMochaPygmentsStyle))
        return 0

    stdout_text = str(result.get("stdout") or "").rstrip()
    stderr_text = str(result.get("stderr") or "").rstrip()
    timeout_err = result.get("error")
    exit_code = result.get("exit_code", 0)
    used_target = result.get("target", target)
    isolation = result.get("isolation", "")
    workdir = result.get("workdir", "")

    header_bits = [used_target]
    if isolation:
        header_bits.append(isolation)
    print(f"{C_MUTED}[{' | '.join(header_bits)}] {workdir}{C_RESET}")

    output_parts = []
    if stdout_text:
        output_parts.append(stdout_text)
    if stderr_text:
        output_parts.append(f"[stderr]\n{stderr_text}" if stdout_text else stderr_text)
    if timeout_err:
        output_parts.append(f"[error]\n{timeout_err}")

    combined_output = "\n\n".join(output_parts) if output_parts else "(sin salida)"
    console.print(Markdown(f"```text\n{combined_output}\n```", code_theme=CatppuccinMochaPygmentsStyle))

    if exit_code != 0:
        print(f"{C_WARNING}Código de salida: {exit_code}{C_RESET}")
    return 0


def handle_interactive_chat_turn(req: str, args):
    """
    Procesa un turno en el bucle interactivo de chat o continue_chat.
    Retorna (should_continue: bool, exit_code: int).
    """
    if req is None:
        return False, 0

    stripped = req.strip()
    if not stripped:
        return True, 0

    _record_prompt_history(stripped)

    if stripped.startswith("!"):
        _run_shell_shortcut(stripped[1:])
        return True, 0

    # Soporte para comandos de imagen interactiva (/image o /img)
    if stripped.startswith(("/image", "/img")):
        prompt, attached_images = parse_interactive_image_input(req)
        if attached_images:
            code = send_chat_request(args, user_input=prompt, images=attached_images)
            return True, code
        else:
            print(f"{C_WARNING}Uso: {C_INFO}/image <ruta_de_imagen> [pregunta opcional]{C_RESET}")
            return True, 0

    if command_service.is_command(stripped):
        dispatch_res = command_service.dispatch(stripped, args)
        if dispatch_res.should_exit:
            return False, 0
        if dispatch_res.should_skip_model:
            return True, dispatch_res.exit_code
        if dispatch_res.enriched_prompt:
            prompt_to_send, attached_images = parse_interactive_image_input(dispatch_res.enriched_prompt)
            if attached_images:
                code = send_chat_request(args, user_input=prompt_to_send, images=attached_images)
            else:
                code = send_chat_request(args, user_input=dispatch_res.enriched_prompt)
            return True, code
        if dispatch_res.handled:
            return True, dispatch_res.exit_code

    # Entrada normal del usuario
    prompt, attached_images = parse_interactive_image_input(req)
    if attached_images:
        code = send_chat_request(args, user_input=prompt, images=attached_images)
    else:
        code = send_chat_request(args, user_input=req)
    return True, code


def chat(args):
    """
    Iniciar una conversacion con un modelo de IA local usando Ollama
    """
    render_banner();
    _reset_prompt_history()

    # Validar proyecto si fue pasado por CLI antes de crear la conversación
    project_arg = getattr(args, "project", None)
    validated_project_path = None
    if project_arg:
        from pathlib import Path
        candidate = Path(project_arg).expanduser().resolve()
        if not candidate.exists() or not candidate.is_dir():
            print(f"\n{C_ERROR}Error: La ruta de proyecto '{project_arg}' no existe o no es un directorio.{C_RESET}")
            return 1
        validated_project_path = str(candidate)
        print(f'Project: {validated_project_path}')

    preview_env = None
    if validated_project_path:
        from pathlib import Path
        from cremy.core.environment import SessionEnvironment
        preview_env = SessionEnvironment(project_dir=Path(validated_project_path), ephemeral=True)

    if not getattr(args, "text", None):
        req = _ask_prompt("Haz una pregunta: ", env=preview_env)
        args.text = req
    else:
        req = args.text
    if not args.text or not args.text.strip():
        print(f"\n{C_ERROR}Error: La pregunta no puede estar vacía.{C_RESET}")
        return 1

    _record_prompt_history(args.text)

    if get_config('model') == 'ollama':
        print(f"\n{C_ERROR}Error: No se ingreso un modelo valido, configura con el comando 'change_model'.{C_RESET}")
        return 1

    # Limpiar el contexto en memoria para una nueva conversación
    clear_context()

    initial_input = args.text

    stripped = initial_input.strip()
    if not stripped:
        return True, 0

    # Evaluar si la entrada inicial es un comando slash
    if command_service.is_command(stripped):
        dispatch_res = command_service.dispatch(stripped, args)
        if dispatch_res.should_exit:
            return 0
        if dispatch_res.should_skip_model:
            stripped = None
        elif dispatch_res.enriched_prompt:
            stripped = dispatch_res.enriched_prompt

    if stripped:
        name = " ".join(args.text.split()[:5])
        model_to_bind = args.model if getattr(args, 'model', None) else get_config("model")
        args.uuid = dataservice.create_conversation(name, model=model_to_bind, project_path=validated_project_path)
        env = env_manager.start_conversation_env(args.uuid, project_path=validated_project_path)
        print(f'\nNew Chat - {args.uuid}')
        print(f"{C_MUTED}Workspace: {env.workspace_dir}{C_RESET}")
        if env.project_dir:
            print(f"{C_INFO}Project:   {C_SUCCESS}{env.project_dir}{C_RESET}")

        prompt, attached_images = parse_interactive_image_input(stripped)
        if attached_images:
            exit_code = send_chat_request(args, user_input=prompt, images=attached_images)
        else:
            exit_code = send_chat_request(args, user_input=f"{stripped}")
    else:
        name = "Nuevo Chat"
        model_to_bind = args.model if getattr(args, 'model', None) else get_config("model")
        args.uuid = dataservice.create_conversation(name, model=model_to_bind, project_path=validated_project_path)
        env = env_manager.start_conversation_env(args.uuid, project_path=validated_project_path)
        print(f'\nNew Chat - {args.uuid}')
        print(f"{C_MUTED}Workspace: {env.workspace_dir}{C_RESET}")
        if env.project_dir:
            print(f"{C_INFO}Project:   {C_SUCCESS}{env.project_dir}{C_RESET}")
        exit_code = 0

    while exit_code == 0:
        req = _ask_prompt("Usuario: ")
        should_continue, exit_code = handle_interactive_chat_turn(req, args)
        if not should_continue:
            break

    return exit_code


def continue_chat(args):
    """
    Iniciar una conversacion con un modelo de IA local usando Ollama
    """
    uuid = select_conversation()
    if not uuid or uuid == 1:
        print(f"\n{C_ERROR}Error: No se seleccionó una conversación válida.{C_RESET}")
        return 0
    
    # Asignar el UUID a los argumentos para que send_chat_request lo use
    args.uuid = uuid

    # Detectar el modelo y proyecto asociados a la conversación
    conv_data = dataservice.show_one(str(uuid))
    bound_model = conv_data[3] if conv_data and len(conv_data) > 3 else None
    bound_project = conv_data[4] if conv_data and len(conv_data) > 4 else None

    project_override = getattr(args, "project", None)
    effective_project = project_override or bound_project
    try:
        env = env_manager.start_conversation_env(str(uuid), project_path=effective_project)
        if project_override and env.project_dir:
            dataservice.update_project_path(str(uuid), str(env.project_dir))
    except Exception as env_err:
        print(f"{C_WARNING}Advertencia al restaurar proyecto '{effective_project}': {env_err}{C_RESET}")
        env = env_manager.start_conversation_env(str(uuid), project_path=None)

    print(f"{C_MUTED}Workspace: {env.workspace_dir}{C_RESET}")
    if env.project_dir:
        print(f"{C_INFO}Project:   {C_SUCCESS}{env.project_dir}{C_RESET}")

    if not getattr(args, 'model', None):
        if bound_model:
            args.model = bound_model
            print(f"{C_INFO}Modelo asociado al chat: {C_SUCCESS}{args.model}{C_RESET}")
    else:
        if bound_model and args.model != bound_model:
            print(f"{C_WARNING}Cambiando temporalmente el modelo a: {C_SUCCESS}{args.model}{C_RESET} {C_MUTED}(original: {bound_model}){C_RESET}")

    # Limpiar contexto y cargar memoria compactada + historial reciente de la conversación
    clear_context()
    _reset_prompt_history()
    
    render_banner();

    saved_summary, summarized_until_id = dataservice.get_conversation_memory(str(uuid))
    context_manager.load_memory_state(saved_summary, summarized_until_id)

    restored_plan = plan_manager.load_from_workspace(env.workspace_dir)
    if restored_plan and restored_plan.status in ("draft", "approved", "in_progress"):
        done_steps, total_steps = restored_plan.progress_counts()
        print(
            f"{C_INFO}Plan activo restaurado:{C_RESET} {C_SUCCESS}{restored_plan.goal}{C_RESET} "
            f"{C_MUTED}({done_steps}/{total_steps} pasos · usa /plan status o /plan next){C_RESET}"
        )

    if saved_summary:
        print(
            f"{C_INFO}Memoria compactada cargada{C_RESET} "
            f"{C_MUTED}({len(saved_summary)} chars, mensajes posteriores a #{summarized_until_id}){C_RESET}"
        )
        messages = dataservice.show_messages_after(str(uuid), after_id=summarized_until_id)
    else:
        messages = dataservice.show_messages(str(uuid))

    if messages:
        for message in messages:
            if message[1] == "user" and message[2]:
                _record_prompt_history(message[2])
            msg_obj = {"id": message[0], "role": message[1], "content": message[2]}
            if len(message) > 4 and message[4]:
                try:
                    img_list = json.loads(message[4]) if isinstance(message[4], str) else message[4]
                    if img_list:
                        b64_list = []
                        for p in img_list:
                            try:
                                b64_list.append(encode_image(p))
                            except Exception:
                                pass
                        if b64_list:
                            msg_obj["images"] = b64_list
                except Exception:
                    pass
            if len(message) > 5 and message[5]:
                try:
                    tools_list = json.loads(message[5]) if isinstance(message[5], str) else message[5]
                    if tools_list:
                        msg_obj["tool_calls"] = tools_list
                except Exception:
                    pass
            if len(message) > 6 and message[6]:
                msg_obj["tool_name"] = message[6]
            context.append(msg_obj)

        context[:] = sanitize_window_messages(context)

    render_conversation(str(uuid))
    exit_code = 0

    while exit_code == 0:
        req = _ask_prompt("Usuario: ")
        should_continue, exit_code = handle_interactive_chat_turn(req, args)
        if not should_continue:
            break

    return exit_code

def delete_chat(args):
    """
    Iniciar una conversacion con un modelo de IA local usando Ollama
    """
    uuid = select_conversation()
    if not uuid or uuid == 1:
        print(f"\n{C_ERROR}Error: No se seleccionó una conversación válida.{C_RESET}")
        return 0
    
    delete = dataservice.delete(uuid)
    if delete:
        rules = EnvironmentRules.from_config()
        if rules.workspace_auto_cleanup_on_delete:
            removed_ws = env_manager.delete_conversation_workspace(uuid)
            if removed_ws:
                print(f"{C_MUTED}Workspace de la conversación eliminado.{C_RESET}")
        print(f"\n{C_SUCCESS}Conversación eliminada exitosamente.{C_RESET}")
    return 0


def show_env(args=None):
    """Muestra las rutas globales de Cremy, reglas configuradas y entorno activo."""
    paths = get_app_paths_summary()
    active_env = env_manager.get_current() if env_manager.has_active_environment() else None
    rules = active_env.rules if active_env is not None else EnvironmentRules.from_config()

    table_paths = Table(
        title=f"[bold {CatppuccinMocha.MAUVE}]Rutas Globales de Cremy (PlatformDirs)[/bold {CatppuccinMocha.MAUVE}]",
        header_style=f"bold {CatppuccinMocha.BLUE}",
        border_style=CatppuccinMocha.SURFACE1,
        show_lines=False,
    )
    table_paths.add_column("Recurso", style=f"bold {CatppuccinMocha.TEAL}", min_width=22)
    table_paths.add_column("Ruta", justify="left")
    table_paths.add_row("Settings (global)", paths["settings_file"])
    table_paths.add_row("Instrucciones (AGENTS.md)", paths["instructions_file"])
    table_paths.add_row("Base de datos", paths["database_file"])
    table_paths.add_row("Estado (uso)", paths["usage_file"])
    table_paths.add_row("Caché de modelos", paths["models_cache_file"])
    table_paths.add_row("Workspaces", paths["workspaces_dir"])
    table_paths.add_row("Tools personalizadas", paths["custom_tools_dir"])
    table_paths.add_row("Caché efímero", paths["ephemeral_dir"])

    table_rules = Table(
        title=f"[bold {CatppuccinMocha.MAUVE}]Reglas Globales de Entornos[/bold {CatppuccinMocha.MAUVE}]",
        header_style=f"bold {CatppuccinMocha.YELLOW}",
        border_style=CatppuccinMocha.SURFACE1,
        show_lines=False,
    )
    table_rules.add_column("Regla", style=f"bold {CatppuccinMocha.PEACH}", min_width=26)
    table_rules.add_column("Valor", justify="left")
    table_rules.add_row("Auto-limpiar workspace", "Sí" if rules.workspace_auto_cleanup_on_delete else "No")
    table_rules.add_row("Tamaño máx. archivo", format_bytes(rules.max_file_size_bytes))
    table_rules.add_row("Patrones bloqueados (project)", ", ".join(rules.blocked_project_patterns))
    table_rules.add_row("Sandbox modo", f"{rules.sandbox.mode} (require_bwrap={'Sí' if rules.sandbox.require_bwrap else 'No'})")
    table_rules.add_row("Sandbox red permitida", "Sí" if rules.sandbox.allow_network else "No (--unshare-net)")
    table_rules.add_row("Sandbox timeout", f"{rules.sandbox.default_timeout}s (máx {rules.sandbox.max_timeout}s)")

    console.print()
    console.print(table_paths)
    console.print()
    console.print(table_rules)

    if env_manager.has_active_environment():
        active = env_manager.get_current()
        table_active = Table(
            title=f"[bold {CatppuccinMocha.GREEN}]Entorno Activo de la Sesión[/bold {CatppuccinMocha.GREEN}]",
            header_style=f"bold {CatppuccinMocha.GREEN}",
            border_style=CatppuccinMocha.SURFACE1,
            show_lines=False,
        )
        table_active.add_column("Entorno", style=f"bold {CatppuccinMocha.TEAL}", min_width=18)
        table_active.add_column("Estado / Ruta", justify="left")
        ws_label = f"{active.workspace_dir} ({'efímero' if active.ephemeral else 'conversación'})"
        proj_label = str(active.project_dir) if active.project_dir else f"[{CatppuccinMocha.OVERLAY0}]No vinculado (usa /project <ruta>)[/]"
        table_active.add_row("workspace", ws_label)
        table_active.add_row("project", proj_label)
        console.print()
        console.print(table_active)

    console.print()
    return 0


def show_config(args=None, category=None):
    """Muestra la configuración efectiva fusionada, su origen por clave, capas Markdown y advertencias de seguridad."""
    from pathlib import Path
    from rich.panel import Panel
    from cremy.core.config_schema import CONFIG_CATEGORIES

    cat_filter = category if category is not None else (getattr(args, "category", None) if args is not None else None)
    if cat_filter is not None:
        cat_filter = str(cat_filter).strip().lower()
        if cat_filter not in CONFIG_CATEGORIES:
            allowed = ", ".join(CONFIG_CATEGORIES.keys())
            print(f"\n{C_ERROR}Categoría inválida '{cat_filter}'. Categorías disponibles: {allowed}.{C_RESET}\n")
            return 1

    active_env = env_manager.get_current() if env_manager.has_active_environment() else None
    project_arg = getattr(args, "project", None) if args is not None else None
    project_dir = Path(project_arg).expanduser().resolve() if project_arg else (active_env.project_dir if active_env else None)
    workspace_dir = active_env.workspace_dir if active_env else None

    resolved = config_service.resolve(project_dir=project_dir, workspace_dir=workspace_dir)
    settings = resolved.settings
    sources = resolved.sources

    title_suffix = f" ({CONFIG_CATEGORIES[cat_filter]['title']})" if cat_filter else ""
    table_cfg = Table(
        title=f"[bold {CatppuccinMocha.MAUVE}]Configuración Efectiva de Cremy{title_suffix}[/bold {CatppuccinMocha.MAUVE}]",
        header_style=f"bold {CatppuccinMocha.BLUE}",
        border_style=CatppuccinMocha.SURFACE1,
        show_lines=False,
    )
    table_cfg.add_column("Categoría", style=f"bold {CatppuccinMocha.PEACH}", min_width=12)
    table_cfg.add_column("Clave", style=f"bold {CatppuccinMocha.TEAL}", min_width=28)
    table_cfg.add_column("Valor", justify="left")
    table_cfg.add_column("Origen", style=CatppuccinMocha.YELLOW, justify="center")

    env_cfg = settings.get("environment") or {}
    sbx_cfg = env_cfg.get("sandbox") or {}
    tools_cfg = settings.get("tools") or {}
    mem_cfg = settings.get("memory") or {}

    categorized_rows = {
        "general": [
            ("app_name", settings.get("app_name"), sources.get("app_name", "default")),
            ("url", settings.get("url"), sources.get("url", "default")),
            ("model", settings.get("model"), sources.get("model", "default")),
            ("think", str(settings.get("think")), sources.get("think", "default")),
            ("stream", str(settings.get("stream")), sources.get("stream", "default")),
            ("max_iterations", str(settings.get("max_iterations")), sources.get("max_iterations", "default")),
        ],
        "tools": [
            ("tools.enabled", str(tools_cfg.get("enabled", True)), sources.get("tools.enabled", "default")),
            ("tools.require_confirmation", str(tools_cfg.get("require_confirmation", True)), sources.get("tools.require_confirmation", "default")),
        ],
        "environment": [
            ("environment.workspace_auto_cleanup_on_delete", str(env_cfg.get("workspace_auto_cleanup_on_delete", True)), sources.get("environment.workspace_auto_cleanup_on_delete", "default")),
            ("environment.max_file_size_bytes", format_bytes(env_cfg.get("max_file_size_bytes", 0)), sources.get("environment.max_file_size_bytes", "default")),
            ("environment.blocked_project_patterns", ", ".join(env_cfg.get("blocked_project_patterns") or []), sources.get("environment.blocked_project_patterns", "default")),
            ("environment.sandbox.mode", str(sbx_cfg.get("mode", "auto")), sources.get("environment.sandbox.mode", "default")),
            ("environment.sandbox.allow_network", str(sbx_cfg.get("allow_network", False)), sources.get("environment.sandbox.allow_network", "default")),
            ("environment.sandbox.default_timeout", f"{sbx_cfg.get('default_timeout', 15)}s", sources.get("environment.sandbox.default_timeout", "default")),
            ("environment.sandbox.max_timeout", f"{sbx_cfg.get('max_timeout', 300)}s", sources.get("environment.sandbox.max_timeout", "default")),
            ("environment.sandbox.require_bwrap", str(sbx_cfg.get("require_bwrap", False)), sources.get("environment.sandbox.require_bwrap", "default")),
        ],
        "memory": [
            ("memory.enabled", str(mem_cfg.get("enabled", True)), sources.get("memory.enabled", "default")),
            ("memory.compact_threshold", str(mem_cfg.get("compact_threshold", 0.70)), sources.get("memory.compact_threshold", "default")),
            ("memory.keep_recent_turns", str(mem_cfg.get("keep_recent_turns", 4)), sources.get("memory.keep_recent_turns", "default")),
            ("memory.max_tool_output_chars", str(mem_cfg.get("max_tool_output_chars", 6000)), sources.get("memory.max_tool_output_chars", "default")),
            ("memory.prune_old_tool_outputs", str(mem_cfg.get("prune_old_tool_outputs", True)), sources.get("memory.prune_old_tool_outputs", "default")),
            ("memory.summary_model", str(mem_cfg.get("summary_model") or "null (modelo activo)"), sources.get("memory.summary_model", "default")),
        ],
        "options": [
            (f"options.{opt_k}", str(opt_v), sources.get(f"options.{opt_k}", "global"))
            for opt_k, opt_v in (settings.get("options") or {}).items()
        ],
    }

    per_tool_cfg = tools_cfg.get("tools") if isinstance(tools_cfg.get("tools"), dict) else {}
    for tool_name, t_vals in sorted(per_tool_cfg.items()):
        if not isinstance(t_vals, dict):
            continue
        if "enabled" in t_vals:
            k = f"tools.tools.{tool_name}.enabled"
            categorized_rows["tools"].append((k, str(t_vals["enabled"]), sources.get(k, "global")))
        if "require_confirmation" in t_vals:
            k = f"tools.tools.{tool_name}.require_confirmation"
            categorized_rows["tools"].append((k, str(t_vals["require_confirmation"]), sources.get(k, "global")))

    cats_to_render = [cat_filter] if cat_filter else ["general", "options", "tools", "environment", "memory"]
    has_rows = False
    for cat_key in cats_to_render:
        for key, val, src in categorized_rows.get(cat_key, []):
            table_cfg.add_row(cat_key, key, str(val), src)
            has_rows = True

    if not has_rows and cat_filter == "options":
        table_cfg.add_row("options", "(sin opciones personalizadas)", "valores por defecto de Ollama", "default")

    console.print()
    console.print(table_cfg)

    if not cat_filter:
        table_layers = Table(
            title=f"[bold {CatppuccinMocha.GREEN}]Capas de Comportamiento (Markdown)[/bold {CatppuccinMocha.GREEN}]",
            header_style=f"bold {CatppuccinMocha.GREEN}",
            border_style=CatppuccinMocha.SURFACE1,
            show_lines=False,
        )
        table_layers.add_column("Ámbito", style=f"bold {CatppuccinMocha.PEACH}", min_width=12)
        table_layers.add_column("Archivo", justify="left")
        table_layers.add_column("Tamaño", justify="right")

        for layer in resolved.instructions:
            path_str = str(layer.path) if layer.path else "(valor por defecto integrado)"
            table_layers.add_row(layer.scope, path_str, f"{len(layer.content)} chars")

        console.print()
        console.print(table_layers)

    if project_dir is not None:
        trust_label = f"[bold {CatppuccinMocha.GREEN}]Confiable[/]" if resolved.project_trusted else f"[bold {CatppuccinMocha.YELLOW}]No confiable (seguro por defecto)[/]"
        console.print(f"\n[bold]Proyecto evaluado:[/] {project_dir} — Estado: {trust_label}")

    if resolved.security_warnings:
        warn_lines = [f"• [bold]{w.key}[/] ({w.scope}): {w.reason}" for w in resolved.security_warnings]
        console.print()
        console.print(
            Panel(
                "\n".join(warn_lines),
                title=f"[bold {CatppuccinMocha.YELLOW}]Overrides bloqueados por seguridad[/]",
                border_style=CatppuccinMocha.YELLOW,
                expand=False,
            )
        )

    console.print()
    return 0


def config_handler(args):
    """Despachador del subcomando CLI 'cremy config'."""
    from pathlib import Path
    from cremy.core.config_editor import (
        run_config_set,
        run_config_unset,
        run_interactive_config_editor,
    )

    action = getattr(args, "config_action", None) or "show"

    if action == "show":
        return show_config(args)

    if action == "edit":
        return run_interactive_config_editor(
            category=getattr(args, "category", None),
            scope=getattr(args, "scope", None),
            project_arg=getattr(args, "project", None),
            allow_cwd_project=True,
        )

    if action == "set":
        return run_config_set(
            getattr(args, "key", ""),
            getattr(args, "value", None),
            scope=getattr(args, "scope", "global") or "global",
            project_arg=getattr(args, "project", None),
            allow_cwd_project=True,
        )

    if action == "unset":
        return run_config_unset(
            getattr(args, "key", ""),
            scope=getattr(args, "scope", "global") or "global",
            project_arg=getattr(args, "project", None),
            allow_cwd_project=True,
        )

    if action == "paths":
        return show_env(args)

    if action == "init":
        scope = getattr(args, "scope", "project") or "project"
        project_arg = getattr(args, "project", None)
        try:
            if scope == "project":
                target_proj = Path(project_arg).expanduser().resolve() if project_arg else Path.cwd()
                created = config_service.init_scope("project", project_dir=target_proj)
            elif scope == "workspace":
                active_env = env_manager.get_current() if env_manager.has_active_environment() else None
                if active_env is None:
                    print(f"{C_ERROR}Error: No hay un workspace activo. Ejecuta esto desde una sesión o indica scope 'project'/'global'.{C_RESET}")
                    return 1
                created = config_service.init_scope("workspace", workspace_dir=active_env.workspace_dir)
            else:
                created = config_service.init_scope("global")

            if created:
                print(f"\n{C_SUCCESS}Archivos de configuración inicializados ({scope}):{C_RESET}")
                for p in created:
                    print(f"  • {C_INFO}{p}{C_RESET}")
            else:
                print(f"\n{C_WARNING}Los archivos de configuración para '{scope}' ya existían; no se sobrescribió nada.{C_RESET}")
            return 0
        except Exception as exc:
            print(f"{C_ERROR}Error al inicializar configuración ({scope}): {exc}{C_RESET}")
            return 1

    if action == "trust":
        target = Path(getattr(args, "path", ".") or ".").expanduser().resolve()
        if not target.exists() or not target.is_dir():
            print(f"{C_ERROR}Error: La ruta '{target}' no existe o no es un directorio.{C_RESET}")
            return 1
        trusted_path = config_service.trust_project(target)
        print(f"\n{C_SUCCESS}Proyecto marcado como confiable:{C_RESET} {C_INFO}{trusted_path}{C_RESET}")
        return 0

    if action == "untrust":
        target = Path(getattr(args, "path", ".") or ".").expanduser().resolve()
        removed = config_service.untrust_project(target)
        if removed:
            print(f"\n{C_SUCCESS}Confianza revocada para:{C_RESET} {C_INFO}{target}{C_RESET}")
        else:
            print(f"\n{C_WARNING}El proyecto '{target}' no estaba en la lista de confianza.{C_RESET}")
        return 0

    print(f"{C_ERROR}Acción de configuración desconocida: '{action}'.{C_RESET}")
    return 1

def select_conversation():
    """
    Seleccionar una conversacion guardada en la base de datos y retornar UUID
    """
    conversations = dataservice.show_all()

    choices = [
        Choice(
            title=f"{conversation[0]} - {conversation[1]} [{conversation[3]}]",
            value=conversation[0]
        )
        for conversation in conversations
    ]

    uuid = questionary.select("Selecciona un modelo:", choices=choices, style=QUESTIONARY_MOCHA_STYLE,).ask()

    return uuid


def show_models(args):
    url_base = get_config("url")
    url = f"{url_base}/api/tags"
    req = urllib.request.Request(
        url,
        headers={"Content-Type": "application/json"}
    )

    spinner = Halo(text=f'{C_INFO}Consultando modelos en {url_base}...{C_RESET}', spinner='dots')
    try:
        spinner.start()
        with urllib.request.urlopen(req, timeout=5) as response:
            spinner.stop()
            response_body = response.read().decode("utf-8")
            data = json.loads(response_body)

            models = data.get("models", [])
            models_dict = {}

            if not models:
                print(f"\n{C_WARNING}No se encontraron modelos instalados en tu servidor Ollama.{C_RESET}")
                print(f"{C_INFO}Puedes descargar un modelo ejecutando por ejemplo:")
                print(f"  ollama run qwen3.5:2b (visión y razonamiento)")
                print(f"  ollama run llama3.2:1b (ligero y rápido){C_RESET}")
                return 0

            current_default = get_config("model")

            table = Table(
                title=f"[bold {CatppuccinMocha.MAUVE}]Modelos de IA Disponibles en Ollama[/bold {CatppuccinMocha.MAUVE}]\n[{CatppuccinMocha.OVERLAY0}]{url_base}[/]",
                header_style=f"bold {CatppuccinMocha.BLUE}",
                border_style=CatppuccinMocha.SURFACE1,
                show_lines=False
            )
            table.add_column("Modelo", style="bold", min_width=22)
            table.add_column("Parámetros", justify="center")
            table.add_column("Cuantización", justify="center")
            table.add_column("Tamaño", justify="right")
            table.add_column("Contexto", justify="center")
            table.add_column("Capacidades Detectadas", justify="left")

            sorted_models = sorted(models, key=lambda obj: obj['details']['context_length'], reverse=True)

            for m in sorted_models:
                model_name = m.get("name") or m.get("model", "desconocido")
                size_bytes = m.get("size", 0)
                size_str = format_bytes(size_bytes)
                details = m.get("details") or {}
                param_size = details.get("parameter_size", "N/A")
                quant = details.get("quantization_level", "N/A")
                ctx_len = details.get("context_length")

                if ctx_len:
                    ctx_str = f"{int(ctx_len // 1024)}k" if ctx_len >= 1024 else str(ctx_len)
                else:
                    ctx_str = "N/A"

                raw_caps = list(m.get("capabilities", []))
                families = [f.lower() for f in details.get("families", [])]
                family = str(details.get("family", "")).lower()
                name_lower = model_name.lower()

                # Inferir capacidades si no vienen explícitas
                if not raw_caps:
                    if any(vf in families or vf == family for vf in ["clip", "mllama", "vision", "qwen35"]) or any(vn in name_lower for vn in ["vision", "llava", "minicpm-v", "moondream", "vl"]):
                        raw_caps.append("vision")
                    if any(rn in name_lower for rn in ["r1", "thinking", "reason", "qwq"]):
                        raw_caps.append("thinking")
                    if "coder" in name_lower or "code" in name_lower:
                        raw_caps.append("code")
                    if not raw_caps:
                        raw_caps.append("completion")

                badges = []
                if "vision" in raw_caps or any(vn in name_lower for vn in ["vision", "minicpm-v", "llava"]):
                    badges.append(f"[bold {CatppuccinMocha.SKY}]Visión[/]")
                if "thinking" in raw_caps or any(rn in name_lower for rn in ["thinking", "r1"]):
                    badges.append(f"[bold {CatppuccinMocha.MAUVE}]Razonamiento[/]")
                if "tools" in raw_caps:
                    badges.append(f"[bold {CatppuccinMocha.YELLOW}]Tools[/]")
                if "code" in raw_caps or "coder" in name_lower:
                    badges.append(f"[bold {CatppuccinMocha.BLUE}]Código[/]")
                if "completion" in raw_caps:
                    badges.append(f"[{CatppuccinMocha.OVERLAY0}]Texto[/]")

                cap_display = " ".join(badges) if badges else f"[{CatppuccinMocha.OVERLAY0}]General[/]"

                is_default = (model_name == current_default)
                if is_default:
                    name_display = f"[bold {CatppuccinMocha.GREEN}]{model_name}[/] [bold {CatppuccinMocha.YELLOW}](Default)[/]"
                else:
                    name_display = f"[{CatppuccinMocha.TEXT}]{model_name}[/]"

                table.add_row(name_display, param_size, quant, size_str, ctx_str, cap_display)

                models_dict[model_name] = {
                    "name": model_name,
                    "capabilities": raw_caps,
                    "parameter_size": param_size,
                    "quantization": quant,
                    "size": size_bytes,
                    "context_length": ctx_len
                }

            write_config("models", models_dict)
            print()
            console.print(table)
            print(f"\n{C_ASSISTANT}Modelo activo por defecto:{C_RESET} {C_SUCCESS}{current_default}{C_RESET}")
            print(f"{C_WARNING}Tip: Cambia el modelo por defecto con: {C_INFO}python main.py change_model -m <nombre>{C_RESET}")
            return 0

    except urllib.error.HTTPError as e:
        spinner.stop()
        print(f"{C_ERROR}{Style.BRIGHT}\nError HTTP del servidor ({e.code}): {e.reason}{Style.RESET_ALL}")
        print(f"{C_WARNING}Verifica que la URL del servidor Ollama sea correcta: {C_USER}{url_base}{Style.RESET_ALL}")
        return 1
    except urllib.error.URLError as e:
        spinner.stop()
        print(f"{C_ERROR}{Style.BRIGHT}\nError de conexión con Ollama: {e.reason}{Style.RESET_ALL}")
        print(f"{C_WARNING}No se pudo contactar al servidor en: {C_USER}{url_base}{Style.RESET_ALL}")
        print(f"{C_WARNING}Verifica que el servicio esté corriendo con: {C_USER}ollama serve{Style.RESET_ALL}")
        print(f"{C_WARNING}O cambia la URL configurada con: {C_USER}python main.py change_server -u <url>{Style.RESET_ALL}")
        return 1
    except TimeoutError:
        spinner.stop()
        print(f"{C_ERROR}{Style.BRIGHT}\nTiempo de espera agotado al conectar con Ollama en {url_base}.{Style.RESET_ALL}")
        return 1
    except json.JSONDecodeError:
        spinner.stop()
        print(f"{C_ERROR}{Style.BRIGHT}\nError: La respuesta del servidor no es un JSON válido.{Style.RESET_ALL}")
        return 1
    except Exception as e:
        spinner.stop()
        print(f"{C_ERROR}{Style.BRIGHT}\nError inesperado: {e}{Style.RESET_ALL}")
        return 1

def change_models(args):

    print(f"\n{ansi_hex(CatppuccinMocha.GREEN)}Modelo actual: {ansi_hex(CatppuccinMocha.SAPPHIRE)}{get_config("model")}\n{C_RESET}")
    models = get_config("models")
    if not models:
        print(f"{C_WARNING}{Style.BRIGHT}No tienes modelos guardados en la configuración. Consulta con 'models' primero.{Style.RESET_ALL}")
        return 1

    model = questionary.select("Selecciona un modelo de IA:", choices=models, style=QUESTIONARY_MOCHA_STYLE,).ask()

    if model not in models:
        show_models(args)
        print(f"{C_ERROR}{Style.BRIGHT}\nModelo '{model}' no encontrado, verifica el nombre.{Style.RESET_ALL}")
        return 1

    write_config("model", model)
    print(f"{ansi_hex(CatppuccinMocha.GREEN, True)}\nModelo default cambiado exitosamente a: {ansi_hex(CatppuccinMocha.SAPPHIRE)}{get_config('model')}{Style.RESET_ALL}")
    return 0

def save_usage(model, tokens, duration):
    from cremy.utils.helpers import save_usage as _save
    return _save(model, tokens, duration)

def show_usage(args):
    spinner = Halo(text=f'{C_USER}Obteniendo modelos...{Style.RESET_ALL}', spinner='dots')
    spinner.start()
    usage = get_config("usage")
    if not usage:
        spinner.stop()
        print(f"{C_WARNING}{Style.BRIGHT}No hay estadísticas de uso disponibles.")
        return
    if not args.model:
        spinner.stop()
        usage = dict(sorted(usage.items(), key=lambda item: item[1]['tokens'], reverse=True))
        for model, data in usage.items():
            print(f"{C_SUCCESS}\n• {model}:")
            print(f"{C_USER}     Tokens totales: {Style.RESET_ALL}{data['tokens']}")
            print(f"{C_USER}     Tiempo de actividad: {Style.RESET_ALL}{format_duration(data['duration'])}")
        return

    if args.model not in usage:
        spinner.stop()
        print(f"{C_WARNING}{Style.BRIGHT}No hay estadísticas de uso para el modelo '{args.model}'.")
        return
    spinner.stop()
    print(f"{C_SUCCESS}\n• {args.model}:")
    print(f"{C_USER}     Tokens totales: {Style.RESET_ALL}{usage[args.model]['tokens']}")
    print(f"{C_USER}     Tiempo de actividad: {Style.RESET_ALL}{format_duration(usage[args.model]['duration'])}")
    print("\n")

def change_host(args):
    try:
        if not args.url:
            print(f"\nHost actual: {get_config("url")}\n")
            print(f"{C_WARNING}{Style.BRIGHT}Ingresa la URL del host.{Style.RESET_ALL}")
            return 1

        write_config("url", args.url)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nURL del host cambiada exitosamente a: {get_config('url')}{Style.RESET_ALL}")
        return 0
    except Exception as e:
        print(f"{C_ERROR}{Style.BRIGHT}Error al cambiar la URL del host: {e}{Style.RESET_ALL}")

def system_prompt(args):
    try:
        if not args.text:
            print(f"\n{ansi_hex(CatppuccinMocha.GREEN)}System prompt actual: {ansi_hex(CatppuccinMocha.SAPPHIRE)}{get_config("system_prompt")}\n")
            print(f"{C_WARNING}{Style.BRIGHT}No se ingreso un nuevo system prompt.{Style.RESET_ALL}")
            return 1
        write_config("system_prompt", args.text)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nSystem prompt cambiado exitosamente.{Style.RESET_ALL}")
        return 0
    except Exception as e:
        print(f"{C_ERROR}{Style.BRIGHT}Error al cambiar el system prompt: {e}{Style.RESET_ALL}")
        return 1

def show_options(args):
    options = get_config("options") or {}
    print(f"{C_ASSISTANT}\nParámetros de opciones configurados:{Style.RESET_ALL}")
    if not options:
        print(f"{C_WARNING}  (Ninguna opción personalizada configurada. Se usan los valores por defecto del modelo en Ollama){Style.RESET_ALL}")
    else:
        for key, val in options.items():
            print(f"{C_USER}  • {key}: {Fore.GREEN}{val} {Fore.WHITE}({type(val).__name__}){Style.RESET_ALL}")

    print(f"{C_ASSISTANT}\nOpciones comunes soportadas por Ollama:{ansi_hex(CatppuccinMocha.TEXT)}")
    print(f"{Fore.WHITE}  • {C_USER}temperature{ansi_hex(CatppuccinMocha.TEXT)} (float): Creatividad / aleatoriedad (ej. 0.2 factual, 0.7 balanceado, 1.2 creativo)")
    print(f"{Fore.WHITE}  • {C_USER}num_ctx{ansi_hex(CatppuccinMocha.TEXT)} (int): Tamaño de ventana de contexto en tokens (ej. 2048, 4096, 8192, 32768)")
    print(f"{Fore.WHITE}  • {C_USER}top_p{ansi_hex(CatppuccinMocha.TEXT)} (float): Muestreo por núcleo (ej. 0.9)")
    print(f"{Fore.WHITE}  • {C_USER}top_k{ansi_hex(CatppuccinMocha.TEXT)} (int): Limita a los K tokens más probables (ej. 40)")
    print(f"{Fore.WHITE}  • {C_USER}num_predict{ansi_hex(CatppuccinMocha.TEXT)} (int): Máximo de tokens a generar (-1 para ilimitado)")
    print(f"{Fore.WHITE}  • {C_USER}repeat_penalty{ansi_hex(CatppuccinMocha.TEXT)} (float): Penalización por repetición (ej. 1.1)")
    print(f"{Fore.WHITE}  • {C_USER}seed{ansi_hex(CatppuccinMocha.TEXT)} (int): Semilla para reproducibilidad de respuestas")
    print(f"\n{C_WARNING}Tip: Modifica una opción con {C_USER}python main.py set_option -k <clave> -v <valor>{Style.RESET_ALL}")
    return 0

def set_option(args):
    if not args.key or args.value is None:
        print(f"{C_WARNING}{Style.BRIGHT}Uso requerido: set_option -k <clave> -v <valor>{Style.RESET_ALL}")
        return 1

    options = get_config("options") or {}
    parsed_value = parse_option_value(args.value)
    options[args.key] = parsed_value
    write_config("options", options)
    print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nOpción configurada exitosamente:{Style.RESET_ALL}")
    print(f"{C_USER}  • {args.key}: {Fore.GREEN}{parsed_value} {Fore.WHITE}({type(parsed_value).__name__}){Style.RESET_ALL}")
    return 0

def reset_options(args):
    write_config("options", {})
    print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nOpciones restablecidas exitosamente. Ahora se usan los valores por defecto de Ollama.{Style.RESET_ALL}")
    return 0

def think_handler(args):
    think_enabled = get_config("think")
    if think_enabled:
        write_config("think", False)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nModo razonamiento desactivado exitosamente.{Style.RESET_ALL}")
    else:
        write_config("think", True)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nModo razonamiento activado exitosamente.{Style.RESET_ALL}")
    return 0

def show_tools(args):
    """Muestra una tabla con las herramientas disponibles, estado y confirmación."""
    from cremy.tools.registry import registry
    from cremy.utils.helpers import get_tools_config

    cfg = get_tools_config()
    global_enabled = cfg.get("enabled", True)
    tools_settings = cfg.get("tools", {})
    all_tools = registry.list_tools()

    status_badge = f"[bold {CatppuccinMocha.GREEN}]Activado[/]" if global_enabled else f"[bold {CatppuccinMocha.RED}]Desactivado[/]"
    
    table = Table(
        title=f"[bold {CatppuccinMocha.BLUE}]Herramientas de IA (Tools / Function Calling)[/]\nEstado global: {status_badge}",
        header_style=f"bold {CatppuccinMocha.YELLOW}",
        border_style=CatppuccinMocha.SURFACE1,
        show_lines=False
    )
    table.add_column("Herramienta", style=f"bold {CatppuccinMocha.TEAL}", min_width=20)
    table.add_column("Origen", justify="center")
    table.add_column("Estado", justify="center")
    table.add_column("Confirmación", justify="center")
    table.add_column("Descripción", justify="left")

    for tool in all_tools:
        tool_cfg = tools_settings.get(tool.name, {})
        is_enabled = tool_cfg.get("enabled", tool.enabled_by_default)
        needs_confirm = tool_cfg.get("require_confirmation", tool.require_confirmation)
        source = getattr(tool, "source", "core")

        if source == "core":
            source_str = f"[{CatppuccinMocha.BLUE}]core[/]"
        elif source == "custom-subprocess":
            source_str = f"[{CatppuccinMocha.MAUVE}]custom-isolated[/]"
        else:
            source_str = f"[{CatppuccinMocha.PEACH}]custom[/]"

        enabled_str = f"[bold {CatppuccinMocha.GREEN}]Activada[/]" if is_enabled else f"[bold {CatppuccinMocha.RED}]Desactivada[/]"
        confirm_str = f"[{CatppuccinMocha.YELLOW}]Requerida[/]" if needs_confirm else f"[{CatppuccinMocha.TEAL}]Automática[/]"

        table.add_row(
            f"[bold {CatppuccinMocha.TEAL}]{tool.name}[/]",
            source_str,
            enabled_str,
            confirm_str,
            tool.description
        )

    console.print(table)

    from cremy.tools.loader import get_last_load_report
    load_report = get_last_load_report()
    if load_report.errors:
        from rich.panel import Panel
        err_lines = [f"• [bold]{err.source_path}[/]: {err.reason}" for err in load_report.errors]
        console.print()
        console.print(
            Panel(
                "\n".join(err_lines),
                title=f"[bold {CatppuccinMocha.YELLOW}]Advertencias al cargar custom tools[/]",
                border_style=CatppuccinMocha.YELLOW,
                expand=False,
            )
        )
    print(f"\n{C_WARNING}Tip:{C_RESET}")
    print(f"  • Activar/desactivar: {C_INFO}python main.py enable_tool -t <nombre>{C_RESET} / {C_INFO}disable_tool -t <nombre>{C_RESET}")
    print(f"  • Cambiar confirmación: {C_INFO}python main.py tool_confirm -t <nombre> -v <true/false>{C_RESET}")
    print(f"  • Conmutar globalmente: {C_INFO}python main.py toggle_tools{C_RESET}")
    return 0

def enable_tool(args):
    """Activa una herramienta específica."""
    from cremy.tools.registry import registry
    from cremy.utils.helpers import update_tool_setting

    tool_name = args.tool.strip()
    if not registry.get_tool(tool_name):
        print(f"{C_ERROR}{Style.BRIGHT}Error:{Style.RESET_ALL} La herramienta '{tool_name}' no existe en el catálogo.")
        return 1

    update_tool_setting(tool_name, enabled=True)
    print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nHerramienta '{tool_name}' activada exitosamente.{Style.RESET_ALL}")
    return 0

def disable_tool(args):
    """Desactiva una herramienta específica."""
    from cremy.tools.registry import registry
    from cremy.utils.helpers import update_tool_setting

    tool_name = args.tool.strip()
    if not registry.get_tool(tool_name):
        print(f"{C_ERROR}{Style.BRIGHT}Error:{Style.RESET_ALL} La herramienta '{tool_name}' no existe en el catálogo.")
        return 1

    update_tool_setting(tool_name, enabled=False)
    print(f"{C_WARNING}{Style.BRIGHT}\nHerramienta '{tool_name}' desactivada exitosamente.{Style.RESET_ALL}")
    return 0

def set_tool_confirmation(args):
    """Configura si una herramienta requiere confirmación previa."""
    from cremy.tools.registry import registry
    from cremy.utils.helpers import update_tool_setting, parse_option_value

    tool_name = args.tool.strip()
    if not registry.get_tool(tool_name):
        print(f"{C_ERROR}{Style.BRIGHT}Error:{Style.RESET_ALL} La herramienta '{tool_name}' no existe en el catálogo.")
        return 1

    parsed_val = parse_option_value(args.value)
    if not isinstance(parsed_val, bool):
        print(f"{C_ERROR}{Style.BRIGHT}Error:{Style.RESET_ALL} El valor debe ser 'true' o 'false'.")
        return 1

    update_tool_setting(tool_name, require_confirmation=parsed_val)
    mode_str = "requerirá confirmación del usuario" if parsed_val else "se ejecutará automáticamente sin confirmación"
    print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nConfiguración actualizada:{Style.RESET_ALL} La herramienta '{tool_name}' {mode_str}.")
    return 0

def toggle_tools_handler(args):
    """Conmuta el uso de herramientas a nivel global."""
    from cremy.utils.helpers import toggle_tools_global

    new_state = toggle_tools_global()
    if new_state:
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nSistema de herramientas activado globalmente.{Style.RESET_ALL}")
    else:
        print(f"{C_WARNING}{Style.BRIGHT}\nSistema de herramientas desactivado globalmente.{Style.RESET_ALL}")
    return 0


def web_config(args):
    """Configuración segura de credenciales para búsqueda y extracción web (Tavily)."""
    try:
        if not getattr(args, "auth", None):
            value = questionary.password("Ingresa tu API_KEY de Tavily:").ask()
            if not value or not value.strip():
                print(f"{C_WARNING}{Style.BRIGHT}\nOperación cancelada: no se ingresó ninguna clave.{Style.RESET_ALL}")
                return 1
            backend = set_secret("TAVILY_API_KEY", value)
            backend_label = "llavero del sistema" if backend == "keyring" else "archivo local de secretos (.env)"
            print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nCredenciales guardadas en {backend_label}.{Style.RESET_ALL}")
        return 0
    except Exception as e:
        print(f"{C_ERROR}{Style.BRIGHT}Error al guardar las credenciales: {e}{Style.RESET_ALL}")
        return 1

def max_iterations(args):
    """Configuracion del numero maximo de iteraciones en llamadas a tools"""
    try:
        if not args.value:
            print(f"\n{ansi_hex(CatppuccinMocha.GREEN)}Maximo de iteraciones actualmente: {ansi_hex(CatppuccinMocha.SAPPHIRE)}{get_config("max_iterations")}\n")
            print(f"{C_WARNING}{Style.BRIGHT}No se ingreso un valor.{Style.RESET_ALL}")
            return 1
        write_config("max_iterations", int(args.value) or 5)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nMaximo de iteraciones actualizado a {ansi_hex(CatppuccinMocha.SAPPHIRE)}{args.value}.{Style.RESET_ALL}")
        return 0
    except Exception as e:
        print(f"{C_ERROR}{Style.BRIGHT}Error al cambiar el maximo de iteraciones: {e}{Style.RESET_ALL}")
        return 1