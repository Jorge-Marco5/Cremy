from cremy.utils.helpers import get_config, get_memory_config, write_config
from cremy.gui.render import render_response
import urllib.request
from cremy.persistence.db import LazyDataServiceProxy
from cremy.core.context_manager import ContextManager
from cremy.core.planner import PlanManager
import json
from cremy.gui.theme import (
    C_ERROR,
    C_INFO,
    C_MUTED,
    C_RESET,
    C_SUCCESS,
    C_TOOL,
    C_WARNING,
)

dataServices = LazyDataServiceProxy()

global_model = ''

context = []
context_manager = ContextManager(messages_store=context)
plan_manager = PlanManager()

def clear_context():
    """Limpia el historial del chat, la memoria compactada y el plan activo en memoria."""
    context_manager.clear()
    plan_manager.reset_memory()

def _build_messages_payload(
    messages_list,
    supports_vision,
    memory_summary=None,
    prune_old_tools=False,
    plan_block=None,
):
    """Construye el payload de mensajes formateado para la API de Ollama."""
    from cremy.core.config_service import config_service
    from cremy.core.environment import env_manager

    sys_prompt = get_config("system_prompt")
    sys_parts = []
    if sys_prompt and str(sys_prompt).strip():
        sys_parts.append(str(sys_prompt).strip())
    if env_manager.has_active_environment():
        active_env = env_manager.get_current()
        layers = config_service.resolve_instructions(
            project_dir=active_env.project_dir,
            workspace_dir=active_env.workspace_dir,
        )
        for layer in layers:
            if layer.scope == "project":
                label = layer.path.name if layer.path else "project"
                sys_parts.append(f"[Instrucciones del proyecto ({label})]\n{layer.content}")
            elif layer.scope == "workspace":
                label = layer.path.name if layer.path else "workspace"
                sys_parts.append(f"[Instrucciones del workspace ({label})]\n{layer.content}")
        sys_parts.append(active_env.to_system_prompt_block())

    effective_summary = memory_summary
    if effective_summary is None and messages_list is context:
        effective_summary = context_manager.get_summary_system_block()
    elif effective_summary and not str(effective_summary).startswith("[Memoria resumida"):
        effective_summary = f"[Memoria resumida de acciones y resultados previos]\n{str(effective_summary).strip()}"

    if effective_summary:
        sys_parts.append(str(effective_summary))

    effective_plan_block = plan_block
    if effective_plan_block is None and messages_list is context:
        effective_plan_block = plan_manager.get_active_system_block()
    if effective_plan_block:
        sys_parts.append(str(effective_plan_block))

    messages_payload = []
    if sys_parts:
        messages_payload.append({"role": "system", "content": "\n\n".join(sys_parts)})

    source_messages = (
        context_manager.build_active_messages(prune_old_tools=True)
        if (prune_old_tools and messages_list is context)
        else messages_list
    )

    for msg in source_messages:
        msg_dict = {"role": msg["role"], "content": msg.get("content", "")}
        if "tool_calls" in msg and msg["tool_calls"]:
            msg_dict["tool_calls"] = msg["tool_calls"]
        if "tool_name" in msg and msg["tool_name"]:
            msg_dict["tool_name"] = msg["tool_name"]
        if supports_vision and "images" in msg and msg["images"]:
            msg_dict["images"] = msg["images"]
        messages_payload.append(msg_dict)
    return messages_payload


def _resolve_effective_context_limit(args, model, models_info=None, options=None):
    """Calcula el límite de contexto efectivo para el modelo y opciones actuales."""
    opts = dict(options or get_config("options") or {})
    if getattr(args, "num_ctx", None) is not None:
        opts["num_ctx"] = int(args.num_ctx)
    m_info = models_info if models_info is not None else (get_config("models") or {})
    return context_manager.get_effective_context_limit(str(model), m_info, opts)


def compact_active_context(args, force: bool = False):
    """Ejecuta la compactación del contexto activo y persiste el resumen si hay conversación."""
    url_base = get_config("url")
    model = getattr(args, "model", None) or get_config("model")
    memory_cfg = get_memory_config()
    effective_ctx = _resolve_effective_context_limit(args, model)

    return context_manager.compact(
        url_base=url_base,
        model=str(model),
        memory_cfg=memory_cfg,
        conversation_uuid=getattr(args, "uuid", None),
        data_service=dataServices,
        force=force,
        context_limit=effective_ctx,
    )


def send_chat_request(
    args,
    user_input=None,
    images=None,
    read_only_tools: bool = False,
    capture_response=None,
):
    """Realiza una peticion '/api/chat' a la API de Ollama."""
    try:
        global global_model
        url_base = get_config("url")
        stream = get_config("stream")
        models = get_config("models")
        model = args.model if args.model else get_config("model")
        global_model = str(model) if model else ""

        if models and model not in models:
            clear_context()
            print(f"\n{C_ERROR}Error: {C_RESET}El modelo '{model}' no está disponible. Usa 'models' para ver los modelos disponibles.")
            return 1
    
        # Validar si el modelo soporta visión
        models_info = get_config("models") or {}
        target_model_data = models_info.get(str(model))
        model_caps = []
        if isinstance(target_model_data, dict):
            model_caps = target_model_data.get("capabilities", [])
    
        name_lower = str(model).lower()
        supports_vision = ("vision" in model_caps) or any(
            vn in name_lower for vn in ["vision", "minicpm-v", "llava", "moondream", "vl", "qwen3.5"]
        )

        # Determina el contenido del mensaje del usuario
        if user_input:
            content = user_input
        elif hasattr(args, 'text') and args.text:
            content = args.text
        else:
            clear_context()
            return 1 # No hay texto para enviar

        # Determina las imágenes adjuntas si fueron pasadas
        image_paths = []
        if images:
            image_paths = [images] if isinstance(images, str) else list(images)
        elif not user_input and getattr(args, 'image', None):
            raw_img = args.image
            image_paths = [raw_img] if isinstance(raw_img, str) else list(raw_img)

        b64_images = []
        if image_paths:

            if target_model_data and isinstance(target_model_data, dict) and not supports_vision:
                vision_models = [
                    m_name for m_name, m_val in models_info.items()
                    if isinstance(m_val, dict) and ("vision" in m_val.get("capabilities", []) or any(vn in m_name.lower() for vn in ["vision", "minicpm-v", "llava"]))
                ]
                print(f"\n{C_ERROR}Error de compatibilidad:{C_RESET} El modelo '{C_INFO}{model}{C_RESET}' no tiene capacidad de procesamiento de imágenes (visión).")
                if vision_models:
                    print(f"{C_WARNING}Modelos disponibles con soporte de visión en tu servidor:{C_RESET}")
                    for vm in vision_models:
                        print(f"  • {C_SUCCESS}{vm}{C_RESET}")
                    print(f"{C_WARNING}Ejemplo para usar un modelo con visión: {C_INFO}-m {vision_models[0]}{C_RESET}")
                else:
                    print(f"{C_WARNING}Ninguno de tus modelos instalados soporta visión. Puedes descargar uno ejecutando:{C_RESET}")
                    print(f"  {C_INFO}ollama run qwen3.5:2b{C_RESET} o {C_INFO}ollama run llama3.2-vision{C_RESET}")
                return 1

            from cremy.utils.helpers import encode_image
            try:
                for img_p in image_paths:
                    b64_images.append(encode_image(img_p))
                print(f"{C_INFO}[Imagen adjunta: {', '.join(image_paths)}]{C_RESET}")
            except Exception as img_err:
                print(f"\n{C_ERROR}Error al procesar imagen: {img_err}{C_RESET}")
                return 1

        options = dict(get_config("options") or {})
        if getattr(args, 'temperature', None) is not None:
            options['temperature'] = float(args.temperature)
        if getattr(args, 'num_ctx', None) is not None:
            options['num_ctx'] = int(args.num_ctx)
        if getattr(args, 'top_p', None) is not None:
            options['top_p'] = float(args.top_p)
        if getattr(args, 'top_k', None) is not None:
            options['top_k'] = int(args.top_k)

        memory_cfg = get_memory_config()
        effective_ctx = _resolve_effective_context_limit(args, model, models_info=models_info, options=options)

        # Compactación automática antes de añadir el nuevo turno si se superó el umbral
        if context_manager.should_compact(effective_ctx, memory_cfg):
            comp_res = context_manager.compact(
                url_base=url_base,
                model=str(model),
                memory_cfg=memory_cfg,
                conversation_uuid=getattr(args, "uuid", None),
                data_service=dataServices,
                force=False,
                context_limit=effective_ctx,
            )
            if comp_res.compacted:
                print(
                    f"{C_MUTED}[Memoria compactada automáticamente: {comp_res.compacted_turns} turnos resumidos "
                    f"({comp_res.tokens_before} -> {comp_res.tokens_after} tk est.)]{C_RESET}"
                )
            elif comp_res.error:
                print(f"{C_WARNING}[Aviso: no se pudo compactar la memoria: {comp_res.error}]{C_RESET}")

        # Añade el mensaje del usuario al contexto y a la BD si aplica
        user_message = {"role": "user", "content": content}
        if b64_images:
            user_message["images"] = b64_images
        context.append(user_message)

        if args.uuid:
            inserted_id = dataServices.insert_message({
                "conversation_uuid": args.uuid,
                "role": "user",
                "content": content,
                "images": image_paths if image_paths else None
            })
            if isinstance(inserted_id, int) and not isinstance(inserted_id, bool):
                user_message["id"] = inserted_id

        url = f"{url_base}/api/chat"

        # Detección de soporte y esquemas de herramientas
        supports_tools = ("tools" in model_caps)
        from cremy.tools.registry import registry
        from cremy.utils.helpers import get_tools_config
        from cremy.gui.tools_view import ask_tool_confirmation, render_tool_result

        tools_cfg = get_tools_config()
        active_tools = (
            registry.get_active_tools_schemas(tools_cfg, read_only_only=bool(read_only_tools))
            if supports_tools
            else []
        )

        prune_old = bool(memory_cfg.get("prune_old_tool_outputs", True))
        messages_payload = _build_messages_payload(
            context,
            supports_vision,
            prune_old_tools=prune_old,
        )

        payload = {
            "model": str(model),
            "messages": messages_payload,
            "think": get_config("think"),
            "stream": stream
        }
        if active_tools:
            payload["tools"] = active_tools
        if options:
            payload["options"] = options

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )
        response_metrics = {}
        response_content, exit_code, tool_calls = render_response(
            str(model),
            req,
            bool(stream),
            metrics_out=response_metrics,
            context_limit=effective_ctx,
        )
        context_manager.record_prompt_tokens(response_metrics.get("prompt_eval_count", 0))

        # Ciclo de ejecución de herramientas (tope de 5 iteraciones)
        max_iterations = get_config('max_iterations') or 5
        iteration = 0

        while exit_code == 0 and tool_calls and iteration < max_iterations:
            iteration += 1

            # Registrar mensaje del asistente con sus tool_calls
            assistant_turn = {
                "role": "assistant",
                "content": response_content or "",
                "tool_calls": tool_calls
            }
            context.append(assistant_turn)
            if args.uuid:
                inserted_id = dataServices.insert_message({
                    "conversation_uuid": args.uuid,
                    "role": "assistant",
                    "content": response_content or "",
                    "tool_calls": tool_calls
                })
                if isinstance(inserted_id, int) and not isinstance(inserted_id, bool):
                    assistant_turn["id"] = inserted_id

            for tc in tool_calls:
                fn_info = tc.get("function", {}) if isinstance(tc, dict) else {}
                t_name = fn_info.get("name", "") if isinstance(fn_info, dict) else ""
                raw_args = fn_info.get("arguments", {}) if isinstance(fn_info, dict) else {}

                try:
                    args_parse_error = None
                    args_dict = {}
                    if isinstance(raw_args, str):
                        try:
                            parsed_args = json.loads(raw_args)
                            if isinstance(parsed_args, dict):
                                args_dict = parsed_args
                            else:
                                args_parse_error = (
                                    f"Los argumentos JSON para '{t_name}' deben ser un objeto, "
                                    f"no {type(parsed_args).__name__}."
                                )
                        except Exception as parse_err:
                            args_parse_error = f"Argumentos JSON inválidos para '{t_name}': {parse_err}"
                    elif isinstance(raw_args, dict):
                        args_dict = raw_args
                    elif raw_args is not None:
                        args_parse_error = (
                            f"Tipo de argumentos no soportado para '{t_name}': {type(raw_args).__name__}."
                        )

                    if args_parse_error:
                        exec_res = {
                            "success": False,
                            "error": args_parse_error,
                            "error_type": "InvalidArgumentsError",
                        }
                        render_tool_result(t_name or "desconocida", exec_res["error"], is_error=True)
                    elif read_only_tools and not registry.is_tool_read_only(t_name):
                        exec_res = {
                            "success": False,
                            "error": (
                                f"La herramienta '{t_name}' está bloqueada en modo planificación (solo lectura)."
                            ),
                            "error_type": "ReadOnlyModeError",
                        }
                        render_tool_result(t_name or "desconocida", exec_res["error"], is_error=True)
                    elif not registry.is_tool_enabled(t_name, tools_cfg):
                        exec_res = registry.execute_tool(t_name, args_dict, tools_config=tools_cfg)
                        render_tool_result(t_name, exec_res.get("error"), is_error=True)
                    else:
                        needs_confirm = registry.is_confirmation_required(t_name, tools_cfg)
                        if needs_confirm:
                            confirmed = ask_tool_confirmation(t_name, args_dict)
                        else:
                            confirmed = True
                            print(f"{C_TOOL}[Ejecutando herramienta: {t_name}]{C_RESET}")

                        from cremy.core.environment import env_manager
                        active_env = env_manager.get_current() if env_manager.has_active_environment() else None
                        exec_res = registry.execute_tool(
                            t_name,
                            args_dict,
                            tools_config=tools_cfg,
                            confirmed=confirmed,
                            env=active_env,
                        )
                        is_err = not exec_res.get("success", False)
                        res_display = exec_res.get("result") if not is_err else exec_res.get("error")
                        render_tool_result(t_name, res_display, is_error=is_err)
                except Exception as tool_err:
                    exec_res = {
                        "success": False,
                        "error": str(tool_err) or type(tool_err).__name__,
                        "error_type": type(tool_err).__name__,
                    }
                    try:
                        render_tool_result(t_name or "desconocida", exec_res["error"], is_error=True)
                    except Exception:
                        print(f"{C_ERROR}Error en herramienta '{t_name}': {exec_res['error']}{C_RESET}")

                raw_tool_content = json.dumps(exec_res, ensure_ascii=False, default=str)
                from cremy.core.environment import env_manager
                active_ws = (
                    env_manager.get_current().workspace_dir
                    if env_manager.has_active_environment()
                    else None
                )
                tool_content = context_manager.truncate_tool_output(
                    t_name,
                    raw_tool_content,
                    max_chars=memory_cfg.get("max_tool_output_chars"),
                    workspace_dir=active_ws,
                )
                tool_msg = {
                    "role": "tool",
                    "tool_name": t_name,
                    "content": tool_content
                }
                context.append(tool_msg)
                if args.uuid:
                    inserted_id = dataServices.insert_message({
                        "conversation_uuid": args.uuid,
                        "role": "tool",
                        "content": tool_content,
                        "tool_name": t_name
                    })
                    if isinstance(inserted_id, int) and not isinstance(inserted_id, bool):
                        tool_msg["id"] = inserted_id

            # Generar siguiente consulta a Ollama con los resultados de las herramientas
            next_messages = _build_messages_payload(
                context,
                supports_vision,
                prune_old_tools=prune_old,
            )
            next_payload = {
                "model": str(model),
                "messages": next_messages,
                "think": get_config("think"),
                "stream": stream
            }
            if active_tools:
                next_payload["tools"] = active_tools
            if options:
                next_payload["options"] = options

            next_req = urllib.request.Request(
                url,
                data=json.dumps(next_payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            response_metrics = {}
            response_content, exit_code, tool_calls = render_response(
                str(model),
                next_req,
                bool(stream),
                metrics_out=response_metrics,
                context_limit=effective_ctx,
            )
            context_manager.record_prompt_tokens(response_metrics.get("prompt_eval_count", 0))

        if iteration >= max_iterations and tool_calls:
            print(f"\n{C_WARNING}Se alcanzó el límite de {max_iterations} iteraciones de herramientas.{C_RESET}")

        if exit_code == 0 and response_content and not tool_calls:
            final_msg = {"role": "assistant", "content": response_content}
            context.append(final_msg)
            if args.uuid:
                success = dataServices.insert_message({
                    "conversation_uuid": args.uuid,
                    "role": "assistant",
                    "content": response_content
                })
                if isinstance(success, int) and not isinstance(success, bool):
                    final_msg["id"] = success
                if not success:
                    print(f"\n{C_WARNING}Advertencia:{C_RESET} No se pudo guardar la respuesta del asistente en la base de datos.")

        if isinstance(capture_response, dict):
            capture_response["content"] = response_content or ""
            capture_response["exit_code"] = exit_code

        return exit_code
    except Exception as e:
        print(f"\n{C_ERROR}Error de conexión: {e}{C_RESET}")
        print(f"{C_WARNING}Asegúrate de que Ollama está corriendo con el comando: {C_INFO}ollama serve{C_RESET}")
        return 1
