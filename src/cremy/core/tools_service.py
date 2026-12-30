import questionary
from rich.panel import Panel
from rich.table import Table

from cremy.core.vault import set_secret
from cremy.gui.theme import (
    CatppuccinMocha,
    C_ERROR,
    C_INFO,
    C_RESET,
    C_WARNING,
    ansi_hex,
    console,
)
from cremy.tools.loader import get_last_load_report
from cremy.tools.registry import registry
from cremy.utils.helpers import (
    get_tools_config,
    parse_option_value,
    toggle_tools_global,
    update_tool_setting,
)


def show_tools(args):
    """Muestra una tabla Rich con las herramientas disponibles, estado y confirmación."""
    cfg = get_tools_config()
    global_enabled = cfg.get("enabled", True)
    tools_settings = cfg.get("tools", {})
    all_tools = registry.list_tools()

    status_badge = (
        f"[bold {CatppuccinMocha.GREEN}]Activado[/]"
        if global_enabled
        else f"[bold {CatppuccinMocha.RED}]Desactivado[/]"
    )

    table = Table(
        title=f"[bold {CatppuccinMocha.BLUE}]Herramientas de IA (Tools / Function Calling)[/]\nEstado global: {status_badge}",
        header_style=f"bold {CatppuccinMocha.YELLOW}",
        border_style=CatppuccinMocha.SURFACE1,
        show_lines=False,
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

        enabled_str = (
            f"[bold {CatppuccinMocha.GREEN}]Activada[/]"
            if is_enabled
            else f"[bold {CatppuccinMocha.RED}]Desactivada[/]"
        )
        confirm_str = (
            f"[{CatppuccinMocha.YELLOW}]Requerida[/]"
            if needs_confirm
            else f"[{CatppuccinMocha.TEAL}]Automática[/]"
        )

        table.add_row(
            f"[bold {CatppuccinMocha.TEAL}]{tool.name}[/]",
            source_str,
            enabled_str,
            confirm_str,
            tool.description,
        )

    console.print(table)

    load_report = get_last_load_report()
    if load_report.errors:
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
    print(f"  • Activar/desactivar: {C_INFO}cremy enable_tool -t <nombre>{C_RESET} / {C_INFO}disable_tool -t <nombre>{C_RESET}")
    print(f"  • Cambiar confirmación: {C_INFO}cremy tool_confirm -t <nombre> -v <true/false>{C_RESET}")
    print(f"  • Conmutar globalmente: {C_INFO}cremy toggle_tools{C_RESET}")
    return 0


def enable_tool(args):
    """Activa una herramienta específica."""
    tool_name = args.tool.strip()
    if not registry.get_tool(tool_name):
        print(f"{C_ERROR}Error:{C_RESET} La herramienta '{tool_name}' no existe en el catálogo.")
        return 1

    update_tool_setting(tool_name, enabled=True)
    print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nHerramienta '{tool_name}' activada exitosamente.{C_RESET}")
    return 0


def disable_tool(args):
    """Desactiva una herramienta específica."""
    tool_name = args.tool.strip()
    if not registry.get_tool(tool_name):
        print(f"{C_ERROR}Error:{C_RESET} La herramienta '{tool_name}' no existe en el catálogo.")
        return 1

    update_tool_setting(tool_name, enabled=False)
    print(f"{C_WARNING}\nHerramienta '{tool_name}' desactivada exitosamente.{C_RESET}")
    return 0


def set_tool_confirmation(args):
    """Configura si una herramienta requiere confirmación previa."""
    tool_name = args.tool.strip()
    if not registry.get_tool(tool_name):
        print(f"{C_ERROR}Error:{C_RESET} La herramienta '{tool_name}' no existe en el catálogo.")
        return 1

    parsed_val = parse_option_value(args.value)
    if not isinstance(parsed_val, bool):
        print(f"{C_ERROR}Error:{C_RESET} El valor debe ser 'true' o 'false'.")
        return 1

    update_tool_setting(tool_name, require_confirmation=parsed_val)
    mode_str = (
        "requerirá confirmación del usuario"
        if parsed_val
        else "se ejecutará automáticamente sin confirmación"
    )
    print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nConfiguración actualizada:{C_RESET} La herramienta '{tool_name}' {mode_str}.")
    return 0


def toggle_tools_handler(args):
    """Conmuta el uso de herramientas a nivel global."""
    new_state = toggle_tools_global()
    if new_state:
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nSistema de herramientas activado globalmente.{C_RESET}")
    else:
        print(f"{C_WARNING}\nSistema de herramientas desactivado globalmente.{C_RESET}")
    return 0


def web_config(args):
    """Configuración segura de credenciales para búsqueda y extracción web (Tavily)."""
    try:
        if not getattr(args, "auth", None):
            value = questionary.password("Ingresa tu API_KEY de Tavily:").ask()
            if not value or not value.strip():
                print(f"{C_WARNING}\nOperación cancelada: no se ingresó ninguna clave.{C_RESET}")
                return 1
            backend = set_secret("TAVILY_API_KEY", value)
            backend_label = "llavero del sistema" if backend == "keyring" else "archivo local de secretos (.env)"
            print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nCredenciales guardadas en {backend_label}.{C_RESET}")
        return 0
    except Exception as e:
        print(f"{C_ERROR}Error al guardar las credenciales: {e}{C_RESET}")
        return 1
