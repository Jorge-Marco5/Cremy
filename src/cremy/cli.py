import argparse
import sys
from cremy.core.config_service import config_service
from cremy.core.config_views import config_handler, show_env
from cremy.core.models_service import (
    change_host,
    change_models,
    max_iterations,
    reset_options,
    set_option,
    show_models,
    show_options,
    show_usage,
    system_prompt,
    think_handler,
)
from cremy.core.session_service import chat, continue_chat, delete_chat, instant_req
from cremy.core.tools_service import (
    disable_tool,
    enable_tool,
    set_tool_confirmation,
    show_tools,
    toggle_tools_handler,
    web_config,
)
from cremy.gui.render import render_banner
from cremy.core.paths import ensure_app_dirs, migrate_legacy_files

_bootstrapped = False


def bootstrap_app() -> None:
    """Inicializa directorios globales, migra configuración legacy y carga custom tools."""
    global _bootstrapped
    if _bootstrapped:
        return
    ensure_app_dirs()
    migrate_legacy_files()
    config_service.ensure_initialized()

    try:
        from cremy.tools.loader import load_custom_tools
        load_custom_tools()
    except Exception:
        pass

    try:
        from extensions import init_tools
        init_tools()
    except Exception:
        pass

    _bootstrapped = True

def add_options_arguments(subparser):
    """Añade argumentos opcionales de inferencia a un subparser."""
    subparser.add_argument("--temperature", type=float, help="Temperatura de muestreo (ej. 0.2 determinista, 0.7 balanceado, 1.2 creativo)")
    subparser.add_argument("--num-ctx", dest="num_ctx", type=int, help="Tamaño de ventana de contexto en tokens (ej. 4096, 8192)")
    subparser.add_argument("--top-p", dest="top_p", type=float, help="Muestreo por núcleo top_p (ej. 0.9)")
    subparser.add_argument("--top-k", dest="top_k", type=int, help="Muestreo top_k (ej. 40)")

def main():
    try:
        bootstrap_app()
        parser = argparse.ArgumentParser(description="Herramienta CLI para usar modelos de IA locales Ollama con salida formato MD")
        subparsers = parser.add_subparsers(title="Funciones", dest="comando", help="Subcomandos disponibles")

        paper_question = subparsers.add_parser("banner", help="Muestra el paper de la aplicación")
        paper_question.set_defaults(func=render_banner)

        parser_question = subparsers.add_parser("req", help="Realizar consulta rapida a un modelo de IA local")
        parser_question.add_argument("-m", "--model", help="Nombre del modelo", nargs='?')
        parser_question.add_argument("-t", "--text", help="Texto de la consulta a enviar")
        parser_question.add_argument("-i", "--image", nargs="+", help="Ruta(s) de imagen para modelos multimodales")
        parser_question.add_argument("-p", "--project", help="Ruta del proyecto del usuario para vincular temporalmente")
        add_options_arguments(parser_question)
        parser_question.set_defaults(func=instant_req)

        parser_init_chat = subparsers.add_parser("chat", help="Iniciar un nuevo chat")
        parser_init_chat.add_argument("-m", "--model", help="Nombre del modelo", nargs='?')
        parser_init_chat.add_argument("-t", "--text", help="Texto inicial de la conversación")
        parser_init_chat.add_argument("-i", "--image", nargs="+", help="Ruta(s) de imagen inicial para modelos multimodales")
        parser_init_chat.add_argument("-p", "--project", help="Ruta del proyecto del usuario para vincular a la conversación")
        add_options_arguments(parser_init_chat)
        parser_init_chat.set_defaults(func=chat)

        parser_continue_chat = subparsers.add_parser("resume", help="Busca y continua un chat anterior")
        parser_continue_chat.add_argument("-m", "--model", help="Nombre del modelo")
        parser_continue_chat.add_argument("-p", "--project", help="Ruta del proyecto del usuario (sobreescribe el proyecto vinculado)")
        add_options_arguments(parser_continue_chat)
        parser_continue_chat.set_defaults(func=continue_chat)

        parser_delete_chat = subparsers.add_parser("delete_chat", help="Eliminar la conversacion completa de un chat")
        parser_delete_chat.set_defaults(func=delete_chat)

        parser_show_models = subparsers.add_parser("models", help="Mostrar modelos disponibles")
        parser_show_models.set_defaults(func=show_models)

        parser_default_model = subparsers.add_parser("change_model", help="Cambiar el modelo por defecto")
        parser_default_model.set_defaults(func=change_models)

        parse_change_host = subparsers.add_parser("change_host", help="Cambiar la direccion del servidor")
        parse_change_host.add_argument("-u", "--url", help="Url del servidor")
        parse_change_host.set_defaults(func=change_host)

        parse_system_prompt = subparsers.add_parser("system_prompt", help="Definir un system prompt personalizado")
        parse_system_prompt.add_argument("-t", "--text", help="System prompt personalizado envuelto en ' '")
        parse_system_prompt.set_defaults(func=system_prompt)

        parser_show_usage = subparsers.add_parser("metrics", help="Mostrar estadísticas de uso")
        parser_show_usage.add_argument("-m", "--model", help="Nombre del modelo")
        parser_show_usage.set_defaults(func=show_usage)

        parser_options = subparsers.add_parser("options", help="Mostrar parámetros de opciones configurados y soportados")
        parser_options.set_defaults(func=show_options)

        parser_set_option = subparsers.add_parser("set_option", help="Configurar un parámetro de opción de Ollama")
        parser_set_option.add_argument("-k", "--key", required=True, help="Nombre del parámetro (ej. temperature, num_ctx, top_p)")
        parser_set_option.add_argument("-v", "--value", required=True, help="Valor del parámetro (ej. 0.7, 4096)")
        parser_set_option.set_defaults(func=set_option)

        parser_think = subparsers.add_parser("think", help="Activar o desactivar el modo razonamiento")
        parser_think.set_defaults(func=think_handler)

        parser_reset_options = subparsers.add_parser("reset_options", help="Restablecer opciones de Ollama a valores por defecto")
        parser_reset_options.set_defaults(func=reset_options)

        parser_tools = subparsers.add_parser("tools", help="Mostrar herramientas de IA disponibles y su estado")
        parser_tools.set_defaults(func=show_tools)

        parser_enable_tool = subparsers.add_parser("enable_tool", help="Activar una herramienta de IA")
        parser_enable_tool.add_argument("-t", "--tool", required=True, help="Nombre de la herramienta")
        parser_enable_tool.set_defaults(func=enable_tool)

        parser_disable_tool = subparsers.add_parser("disable_tool", help="Desactivar una herramienta de IA")
        parser_disable_tool.add_argument("-t", "--tool", required=True, help="Nombre de la herramienta")
        parser_disable_tool.set_defaults(func=disable_tool)

        parser_tool_confirm = subparsers.add_parser("tool_confirm", help="Configurar si una herramienta requiere confirmación previa")
        parser_tool_confirm.add_argument("-t", "--tool", required=True, help="Nombre de la herramienta")
        parser_tool_confirm.add_argument("-v", "--value", required=True, help="true para requerir confirmación, false para auto-ejecutar")
        parser_tool_confirm.set_defaults(func=set_tool_confirmation)

        parser_toggle_tools = subparsers.add_parser("toggle_tools", help="Activar o desactivar el uso de herramientas globalmente")
        parser_toggle_tools.set_defaults(func=toggle_tools_handler)
        
        parser_max_iteratons = subparsers.add_parser("max_iterations", help="Numero maximo de llamadas e iteraciones a herramientas para evitar llamadas infinitas")
        parser_max_iteratons.add_argument("-v", "--value", help="Numero de iteraciones")
        parser_max_iteratons.set_defaults(func=max_iterations)

        parser_web_config = subparsers.add_parser("web_config", help="Configurar credenciales para búsqueda y extracción web (Tavily API Key)")
        parser_web_config.set_defaults(func=web_config)

        parser_env = subparsers.add_parser("env", help="Mostrar rutas globales de Cremy y configuración de entornos")
        parser_env.set_defaults(func=show_env)

        parser_config = subparsers.add_parser("config", help="Inspeccionar, editar, inicializar y gestionar configuración por capas")
        config_subparsers = parser_config.add_subparsers(title="Acciones de configuración", dest="config_action")

        config_categories = ["general", "options", "tools", "environment", "memory"]
        config_scopes = ["global", "project", "project_local", "workspace"]

        cfg_show = config_subparsers.add_parser("show", help="Mostrar configuración efectiva, orígenes y capas Markdown")
        cfg_show.add_argument("-p", "--project", help="Ruta del proyecto a evaluar junto con la configuración global")
        cfg_show.add_argument("-c", "--category", choices=config_categories, help="Filtrar por categoría de configuración")
        cfg_show.set_defaults(func=config_handler)

        cfg_edit = config_subparsers.add_parser("edit", help="Editar configuraciones interactivamente por categoría y ámbito")
        cfg_edit.add_argument("category", nargs="?", choices=config_categories, help="Categoría a editar directamente (opcional)")
        cfg_edit.add_argument("--scope", choices=config_scopes, default=None, help="Ámbito a editar (si se omite, pregunta interactivamente)")
        cfg_edit.add_argument("-p", "--project", help="Ruta del proyecto para ámbitos project/project_local")
        cfg_edit.set_defaults(func=config_handler)

        cfg_set = config_subparsers.add_parser("set", help="Establecer una clave de configuración (soporta dot-path, ej. memory.compact_threshold)")
        cfg_set.add_argument("key", help="Clave de configuración (ej. model, options.temperature, environment.sandbox.mode, memory.enabled)")
        cfg_set.add_argument("value", help="Nuevo valor para la clave")
        cfg_set.add_argument("--scope", choices=config_scopes, default="global", help="Ámbito donde guardar el cambio (por defecto global)")
        cfg_set.add_argument("-p", "--project", help="Ruta del proyecto para ámbitos project/project_local")
        cfg_set.set_defaults(func=config_handler)

        cfg_unset = config_subparsers.add_parser("unset", help="Eliminar un override en un ámbito o restablecer a default en global")
        cfg_unset.add_argument("key", help="Clave de configuración a restablecer o eliminar")
        cfg_unset.add_argument("--scope", choices=config_scopes, default="global", help="Ámbito donde eliminar/restablecer (por defecto global)")
        cfg_unset.add_argument("-p", "--project", help="Ruta del proyecto para ámbitos project/project_local")
        cfg_unset.set_defaults(func=config_handler)

        cfg_init = config_subparsers.add_parser("init", help="Inicializar plantilla settings.json y AGENTS.md")
        cfg_init.add_argument("--scope", choices=["global", "project", "workspace"], default="project", help="Ámbito a inicializar")
        cfg_init.add_argument("-p", "--project", help="Ruta del proyecto (por defecto directorio actual para scope=project)")
        cfg_init.set_defaults(func=config_handler)

        cfg_trust = config_subparsers.add_parser("trust", help="Marcar un proyecto como confiable para permitir overrides de seguridad")
        cfg_trust.add_argument("path", nargs="?", default=".", help="Ruta del proyecto (por defecto directorio actual)")
        cfg_trust.set_defaults(func=config_handler)

        cfg_untrust = config_subparsers.add_parser("untrust", help="Revocar confianza de un proyecto")
        cfg_untrust.add_argument("path", nargs="?", default=".", help="Ruta del proyecto (por defecto directorio actual)")
        cfg_untrust.set_defaults(func=config_handler)

        cfg_paths = config_subparsers.add_parser("paths", help="Mostrar todas las rutas de configuración, estado y caché")
        cfg_paths.set_defaults(func=config_handler)

        parser_config.set_defaults(func=config_handler)

        args = parser.parse_args()

        if not hasattr(args, "func"):
            parser.print_help()
            sys.exit(1)

        sys.exit(args.func(args))
    except KeyboardInterrupt:
        print("\nSaliendo...")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    main()