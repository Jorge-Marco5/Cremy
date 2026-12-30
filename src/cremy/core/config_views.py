from pathlib import Path
from rich.panel import Panel
from rich.table import Table

from cremy.core.config_schema import CONFIG_CATEGORIES
from cremy.core.config_service import config_service
from cremy.core.environment import EnvironmentRules, env_manager
from cremy.core.paths import get_app_paths_summary
from cremy.gui.theme import (
    CatppuccinMocha,
    C_ERROR,
    C_INFO,
    C_RESET,
    C_SUCCESS,
    C_WARNING,
    console,
)
from cremy.utils.helpers import format_bytes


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
        proj_label = (
            str(active.project_dir)
            if active.project_dir
            else f"[{CatppuccinMocha.OVERLAY0}]No vinculado (usa /project <ruta>)[/]"
        )
        table_active.add_row("workspace", ws_label)
        table_active.add_row("project", proj_label)
        console.print()
        console.print(table_active)

    console.print()
    return 0


def show_config(args=None, category=None):
    """Muestra la configuración efectiva fusionada, su origen por clave, capas Markdown y advertencias de seguridad."""
    cat_filter = (
        category
        if category is not None
        else (getattr(args, "category", None) if args is not None else None)
    )
    if cat_filter is not None:
        cat_filter = str(cat_filter).strip().lower()
        if cat_filter not in CONFIG_CATEGORIES:
            allowed = ", ".join(CONFIG_CATEGORIES.keys())
            print(f"\n{C_ERROR}Categoría inválida '{cat_filter}'. Categorías disponibles: {allowed}.{C_RESET}\n")
            return 1

    active_env = env_manager.get_current() if env_manager.has_active_environment() else None
    project_arg = getattr(args, "project", None) if args is not None else None
    project_dir = (
        Path(project_arg).expanduser().resolve()
        if project_arg
        else (active_env.project_dir if active_env else None)
    )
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
        trust_label = (
            f"[bold {CatppuccinMocha.GREEN}]Confiable[/]"
            if resolved.project_trusted
            else f"[bold {CatppuccinMocha.YELLOW}]No confiable (seguro por defecto)[/]"
        )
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
