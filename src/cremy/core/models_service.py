import json
import urllib.error
import questionary
from rich.table import Table

from cremy.core.ollama_client import fetch_ollama_models
from cremy.gui.theme import (
    CatppuccinMocha,
    C_ASSISTANT,
    C_ERROR,
    C_INFO,
    C_RESET,
    C_SUCCESS,
    C_TEXT,
    C_USER,
    C_WARNING,
    QUESTIONARY_MOCHA_STYLE,
    ansi_hex,
    console,
)
from cremy.utils.format_time import format_duration
from cremy.utils.helpers import format_bytes, get_config, parse_option_value, write_config


def show_models(args):
    """Consulta y muestra una tabla Rich con los modelos disponibles en Ollama y sus capacidades."""
    url_base = get_config("url")

    try:
        with console.status(
            f"[{CatppuccinMocha.SKY}]Consultando modelos en {url_base}...[/]",
            spinner="dots",
        ):
            models = fetch_ollama_models(url_base, timeout=5.0)

        models_dict = {}

        if not models:
            print(f"\n{C_WARNING}No se encontraron modelos instalados en tu servidor Ollama.{C_RESET}")
            print(f"{C_INFO}Puedes descargar un modelo ejecutando por ejemplo:")
            print("  ollama run qwen3.5:2b (visión y razonamiento)")
            print(f"  ollama run llama3.2:1b (ligero y rápido){C_RESET}")
            return 0

        current_default = get_config("model")

        table = Table(
            title=f"[bold {CatppuccinMocha.MAUVE}]Modelos de IA Disponibles en Ollama[/bold {CatppuccinMocha.MAUVE}]\n[{CatppuccinMocha.OVERLAY0}]{url_base}[/]",
            header_style=f"bold {CatppuccinMocha.BLUE}",
            border_style=CatppuccinMocha.SURFACE1,
            show_lines=False,
        )
        table.add_column("Modelo", style="bold", min_width=22)
        table.add_column("Parámetros", justify="center")
        table.add_column("Cuantización", justify="center")
        table.add_column("Tamaño", justify="right")
        table.add_column("Contexto", justify="center")
        table.add_column("Capacidades Detectadas", justify="left")

        sorted_models = sorted(
            models,
            key=lambda obj: (obj.get("details") or {}).get("context_length") or 0,
            reverse=True,
        )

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

            if not raw_caps:
                if any(vf in families or vf == family for vf in ["clip", "mllama", "vision", "qwen35"]) or any(
                    vn in name_lower for vn in ["vision", "llava", "minicpm-v", "moondream", "vl"]
                ):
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

            if model_name == current_default:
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
                "context_length": ctx_len,
            }

        write_config("models", models_dict)
        print()
        console.print(table)
        print(f"\n{C_ASSISTANT}Modelo activo por defecto:{C_RESET} {C_SUCCESS}{current_default}{C_RESET}")
        print(f"{C_WARNING}Tip: Cambia el modelo por defecto con: {C_INFO}cremy change_model{C_RESET}")
        return 0

    except urllib.error.HTTPError as e:
        print(f"{C_ERROR}\nError HTTP del servidor ({e.code}): {e.reason}{C_RESET}")
        print(f"{C_WARNING}Verifica que la URL del servidor Ollama sea correcta: {C_USER}{url_base}{C_RESET}")
        return 1
    except urllib.error.URLError as e:
        print(f"{C_ERROR}\nError de conexión con Ollama: {e.reason}{C_RESET}")
        print(f"{C_WARNING}No se pudo contactar al servidor en: {C_USER}{url_base}{C_RESET}")
        print(f"{C_WARNING}Verifica que el servicio esté corriendo con: {C_USER}ollama serve{C_RESET}")
        print(f"{C_WARNING}O cambia la URL configurada con: {C_USER}cremy change_host -u <url>{C_RESET}")
        return 1
    except TimeoutError:
        print(f"{C_ERROR}\nTiempo de espera agotado al conectar con Ollama en {url_base}.{C_RESET}")
        return 1
    except json.JSONDecodeError:
        print(f"{C_ERROR}\nError: La respuesta del servidor no es un JSON válido.{C_RESET}")
        return 1
    except Exception as e:
        print(f"{C_ERROR}\nError inesperado: {e}{C_RESET}")
        return 1


def change_models(args):
    """Permite seleccionar interactivamente el modelo por defecto."""
    print(f"\n{ansi_hex(CatppuccinMocha.GREEN)}Modelo actual: {ansi_hex(CatppuccinMocha.SAPPHIRE)}{get_config('model')}\n{C_RESET}")
    models = get_config("models")
    if not models:
        print(f"{C_WARNING}No tienes modelos guardados en la configuración. Consulta con 'models' primero.{C_RESET}")
        return 1

    model = questionary.select(
        "Selecciona un modelo de IA:",
        choices=models,
        style=QUESTIONARY_MOCHA_STYLE,
    ).ask()

    if model not in models:
        show_models(args)
        print(f"{C_ERROR}\nModelo '{model}' no encontrado, verifica el nombre.{C_RESET}")
        return 1

    write_config("model", model)
    print(f"{ansi_hex(CatppuccinMocha.GREEN, True)}\nModelo default cambiado exitosamente a: {ansi_hex(CatppuccinMocha.SAPPHIRE)}{get_config('model')}{C_RESET}")
    return 0


def save_usage(model, tokens, duration):
    from cremy.utils.helpers import save_usage as _save

    return _save(model, tokens, duration)


def show_usage(args):
    """Muestra estadísticas de uso (tokens y duración) por modelo."""
    usage = get_config("usage")
    if not usage:
        print(f"{C_WARNING}No hay estadísticas de uso disponibles.{C_RESET}")
        return
    if not args.model:
        usage = dict(sorted(usage.items(), key=lambda item: item[1]["tokens"], reverse=True))
        for model, data in usage.items():
            print(f"{C_SUCCESS}\n• {model}:{C_RESET}")
            print(f"{C_USER}     Tokens totales: {C_RESET}{data['tokens']}")
            print(f"{C_USER}     Tiempo de actividad: {C_RESET}{format_duration(data['duration'])}")
        return

    if args.model not in usage:
        print(f"{C_WARNING}No hay estadísticas de uso para el modelo '{args.model}'.{C_RESET}")
        return
    print(f"{C_SUCCESS}\n• {args.model}:{C_RESET}")
    print(f"{C_USER}     Tokens totales: {C_RESET}{usage[args.model]['tokens']}")
    print(f"{C_USER}     Tiempo de actividad: {C_RESET}{format_duration(usage[args.model]['duration'])}")
    print("\n")


def change_host(args):
    """Actualiza la URL base del servidor Ollama."""
    try:
        if not args.url:
            print(f"\nHost actual: {get_config('url')}\n")
            print(f"{C_WARNING}Ingresa la URL del host.{C_RESET}")
            return 1

        write_config("url", args.url)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nURL del host cambiada exitosamente a: {get_config('url')}{C_RESET}")
        return 0
    except Exception as e:
        print(f"{C_ERROR}Error al cambiar la URL del host: {e}{C_RESET}")
        return 1


def system_prompt(args):
    """Muestra o actualiza el system prompt global (AGENTS.md)."""
    try:
        if not args.text:
            print(f"\n{ansi_hex(CatppuccinMocha.GREEN)}System prompt actual: {ansi_hex(CatppuccinMocha.SAPPHIRE)}{get_config('system_prompt')}{C_RESET}\n")
            print(f"{C_WARNING}No se ingreso un nuevo system prompt.{C_RESET}")
            return 1
        write_config("system_prompt", args.text)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nSystem prompt cambiado exitosamente.{C_RESET}")
        return 0
    except Exception as e:
        print(f"{C_ERROR}Error al cambiar el system prompt: {e}{C_RESET}")
        return 1


def show_options(args):
    """Muestra los parámetros de inferencia de Ollama configurados y soportados."""
    options = get_config("options") or {}
    print(f"{C_ASSISTANT}\nParámetros de opciones configurados:{C_RESET}")
    if not options:
        print(f"{C_WARNING}  (Ninguna opción personalizada configurada. Se usan los valores por defecto del modelo en Ollama){C_RESET}")
    else:
        for key, val in options.items():
            print(f"{C_USER}  • {key}: {C_SUCCESS}{val} {C_TEXT}({type(val).__name__}){C_RESET}")

    print(f"{C_ASSISTANT}\nOpciones comunes soportadas por Ollama:{C_TEXT}")
    print(f"{C_TEXT}  • {C_USER}temperature{C_TEXT} (float): Creatividad / aleatoriedad (ej. 0.2 factual, 0.7 balanceado, 1.2 creativo)")
    print(f"{C_TEXT}  • {C_USER}num_ctx{C_TEXT} (int): Tamaño de ventana de contexto en tokens (ej. 2048, 4096, 8192, 32768)")
    print(f"{C_TEXT}  • {C_USER}top_p{C_TEXT} (float): Muestreo por núcleo (ej. 0.9)")
    print(f"{C_TEXT}  • {C_USER}top_k{C_TEXT} (int): Limita a los K tokens más probables (ej. 40)")
    print(f"{C_TEXT}  • {C_USER}num_predict{C_TEXT} (int): Máximo de tokens a generar (-1 para ilimitado)")
    print(f"{C_TEXT}  • {C_USER}repeat_penalty{C_TEXT} (float): Penalización por repetición (ej. 1.1)")
    print(f"{C_TEXT}  • {C_USER}seed{C_TEXT} (int): Semilla para reproducibilidad de respuestas{C_RESET}")
    print(f"\n{C_WARNING}Tip: Modifica una opción con {C_USER}cremy set_option -k <clave> -v <valor>{C_RESET}")
    return 0


def set_option(args):
    """Configura un parámetro de inferencia de Ollama en el ámbito global."""
    if not args.key or args.value is None:
        print(f"{C_WARNING}Uso requerido: set_option -k <clave> -v <valor>{C_RESET}")
        return 1

    options = get_config("options") or {}
    parsed_value = parse_option_value(args.value)
    options[args.key] = parsed_value
    write_config("options", options)
    print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nOpción configurada exitosamente:{C_RESET}")
    print(f"{C_USER}  • {args.key}: {C_SUCCESS}{parsed_value} {C_TEXT}({type(parsed_value).__name__}){C_RESET}")
    return 0


def reset_options(args):
    """Restablece las opciones de inferencia de Ollama a sus valores por defecto."""
    write_config("options", {})
    print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nOpciones restablecidas exitosamente. Ahora se usan los valores por defecto de Ollama.{C_RESET}")
    return 0


def think_handler(args):
    """Activa o desactiva el modo razonamiento (think)."""
    think_enabled = get_config("think")
    if think_enabled:
        write_config("think", False)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nModo razonamiento desactivado exitosamente.{C_RESET}")
    else:
        write_config("think", True)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nModo razonamiento activado exitosamente.{C_RESET}")
    return 0


def max_iterations(args):
    """Configura el número máximo de iteraciones en llamadas a herramientas."""
    try:
        if not args.value:
            print(f"\n{ansi_hex(CatppuccinMocha.GREEN)}Maximo de iteraciones actualmente: {ansi_hex(CatppuccinMocha.SAPPHIRE)}{get_config('max_iterations')}{C_RESET}\n")
            print(f"{C_WARNING}No se ingreso un valor.{C_RESET}")
            return 1
        write_config("max_iterations", int(args.value) or 5)
        print(f"{ansi_hex(CatppuccinMocha.GREEN)}\nMaximo de iteraciones actualizado a {ansi_hex(CatppuccinMocha.SAPPHIRE)}{args.value}.{C_RESET}")
        return 0
    except Exception as e:
        print(f"{C_ERROR}Error al cambiar el maximo de iteraciones: {e}{C_RESET}")
        return 1
