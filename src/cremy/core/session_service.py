import json
from pathlib import Path
import questionary
from questionary import Choice
from rich.markdown import Markdown

from cremy.core.chat_service import (
    clear_context,
    context,
    context_manager,
    plan_manager,
    send_chat_request,
)
from cremy.core.command_service import command_service
from cremy.core.context_manager import sanitize_window_messages
from cremy.core.environment import EnvironmentRules, SessionEnvironment, env_manager
from cremy.gui.input_prompt import (
    _ask_prompt,
    _record_prompt_history,
    _reset_prompt_history,
    historial,
)
from cremy.gui.render import render_banner, render_conversation
from cremy.gui.theme import (
    CatppuccinMochaPygmentsStyle,
    C_ERROR,
    C_INFO,
    C_MUTED,
    C_RESET,
    C_SUCCESS,
    C_WARNING,
    QUESTIONARY_MOCHA_STYLE,
    console,
)
from cremy.persistence.db import LazyDataServiceProxy
from cremy.utils.helpers import encode_image, get_config, parse_interactive_image_input

dataservice = LazyDataServiceProxy()


def instant_req(args):
    """Realiza una pregunta rápida a Ollama, soportando comandos /command de herramientas y sesión."""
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
            print(f"{C_WARNING}Uso: {C_INFO}/image <ruta_de_imagen> [pregunta opcional]{C_RESET}")
            return 1

        if command_service.is_command(stripped):
            dispatch_res = command_service.dispatch(stripped, args)
            if dispatch_res.should_exit:
                return 0
            if dispatch_res.should_skip_model:
                return dispatch_res.exit_code
            if dispatch_res.enriched_prompt:
                prompt_to_send, attached_images = parse_interactive_image_input(
                    dispatch_res.enriched_prompt
                )
                if attached_images:
                    return send_chat_request(args, user_input=prompt_to_send, images=attached_images)
                return send_chat_request(args, user_input=f"{dispatch_res.enriched_prompt}, {req}")
            if dispatch_res.handled:
                return dispatch_res.exit_code

        # Entrada normal del usuario
        prompt, attached_images = parse_interactive_image_input(req)
        if attached_images:
            return send_chat_request(args, user_input=prompt, images=attached_images)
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
    """Procesa un turno en el bucle interactivo de chat o continue_chat.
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
        print(f"{C_WARNING}Uso: {C_INFO}/image <ruta_de_imagen> [pregunta opcional]{C_RESET}")
        return True, 0

    if command_service.is_command(stripped):
        dispatch_res = command_service.dispatch(stripped, args)
        if dispatch_res.should_exit:
            return False, 0
        if dispatch_res.should_skip_model:
            return True, dispatch_res.exit_code
        if dispatch_res.enriched_prompt:
            prompt_to_send, attached_images = parse_interactive_image_input(
                dispatch_res.enriched_prompt
            )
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
    """Inicia una conversación persistente con un modelo de IA local usando Ollama."""
    render_banner()
    _reset_prompt_history()

    # Validar proyecto si fue pasado por CLI antes de crear la conversación
    project_arg = getattr(args, "project", None)
    validated_project_path = None
    if project_arg:
        candidate = Path(project_arg).expanduser().resolve()
        if not candidate.exists() or not candidate.is_dir():
            print(f"\n{C_ERROR}Error: La ruta de proyecto '{project_arg}' no existe o no es un directorio.{C_RESET}")
            return 1
        validated_project_path = str(candidate)
        print(f"Project: {validated_project_path}")

    preview_env = None
    if validated_project_path:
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

    if get_config("model") == "ollama":
        print(f"\n{C_ERROR}Error: No se ingreso un modelo valido, configura con el comando 'change_model'.{C_RESET}")
        return 1

    # Limpiar el contexto en memoria para una nueva conversación
    clear_context()

    initial_input = args.text
    stripped = initial_input.strip()
    if not stripped:
        return 0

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
        model_to_bind = args.model if getattr(args, "model", None) else get_config("model")
        args.uuid = dataservice.create_conversation(
            name, model=model_to_bind, project_path=validated_project_path
        )
        env = env_manager.start_conversation_env(args.uuid, project_path=validated_project_path)
        print(f"\nNew Chat - {args.uuid}")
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
        model_to_bind = args.model if getattr(args, "model", None) else get_config("model")
        args.uuid = dataservice.create_conversation(
            name, model=model_to_bind, project_path=validated_project_path
        )
        env = env_manager.start_conversation_env(args.uuid, project_path=validated_project_path)
        print(f"\nNew Chat - {args.uuid}")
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
    """Reanuda una conversación guardada restaurando memoria, entorno y plan activo."""
    uuid = select_conversation()
    if not uuid or uuid == 1:
        print(f"\n{C_ERROR}Error: No se seleccionó una conversación válida.{C_RESET}")
        return 0

    args.uuid = uuid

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

    if not getattr(args, "model", None):
        if bound_model:
            args.model = bound_model
            print(f"{C_INFO}Modelo asociado al chat: {C_SUCCESS}{args.model}{C_RESET}")
    else:
        if bound_model and args.model != bound_model:
            print(
                f"{C_WARNING}Cambiando temporalmente el modelo a: {C_SUCCESS}{args.model}{C_RESET} "
                f"{C_MUTED}(original: {bound_model}){C_RESET}"
            )

    clear_context()
    _reset_prompt_history()

    render_banner()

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
    """Elimina una conversación guardada y su workspace si está habilitada la auto-limpieza."""
    uuid = select_conversation()
    if not uuid or uuid == 1:
        print(f"\n{C_ERROR}Error: No se seleccionó una conversación válida.{C_RESET}")
        return 0

    deleted = dataservice.delete(uuid)
    if deleted:
        rules = EnvironmentRules.from_config()
        if rules.workspace_auto_cleanup_on_delete:
            removed_ws = env_manager.delete_conversation_workspace(uuid)
            if removed_ws:
                print(f"{C_MUTED}Workspace de la conversación eliminado.{C_RESET}")
        print(f"\n{C_SUCCESS}Conversación eliminada exitosamente.{C_RESET}")
    return 0


def select_conversation():
    """Selecciona una conversación guardada en la base de datos y retorna su UUID."""
    conversations = dataservice.show_all()
    if not conversations:
        print(f"\n{C_WARNING}No hay conversaciones guardadas.{C_RESET}")
        return None

    choices = [
        Choice(
            title=f"{conversation[0]} - {conversation[1]} [{conversation[3]}]",
            value=conversation[0],
        )
        for conversation in conversations
    ]

    return questionary.select(
        "Selecciona una conversación:",
        choices=choices,
        style=QUESTIONARY_MOCHA_STYLE,
    ).ask()
