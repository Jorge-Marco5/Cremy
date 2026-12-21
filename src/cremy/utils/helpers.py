import json
import os
import sys
from pathlib import Path
from cremy.core.paths import CONFIG_FILE, LEGACY_BASE_DIR

BASE_DIR = LEGACY_BASE_DIR
file_path = str(CONFIG_FILE)


def read_config():
    try:
        if not os.path.exists(file_path):
            return {}
        with open(file_path, "r") as f:
            return json.load(f)
    except json.JSONDecodeError:
        return {}

def write_config(key: str, value):
    try:
        current = read_config()
        current[key] = value
        Path(file_path).parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, "w") as f:
            json.dump(current, f, indent=4)
    except Exception as e:
        print(f"Error al guardar la configuración: {e}")


def get_config(key: str):
    try:
        current = read_config()
        return current.get(key)
    except Exception as e:
        print(f"Error al obtener la configuración: {e}")
        return None

def save_usage(model, tokens, duration):
    try:
        """Guardar o actualizar estadísticas de uso en config.json"""
        usage = get_config("usage") or {}
        if model not in usage:
            usage[model] = {}
        total_tokens = usage.get(model, {}).get("tokens", 0)
        total_duration = usage.get(model, {}).get("duration", 0)
        usage[model]["tokens"] = total_tokens + (tokens or 0)
        usage[model]["duration"] = total_duration + (duration or 0)
        write_config("usage", usage)
    except Exception as e:
        print(f"Error al guardar las estadísticas de uso: {e}")



def clear_active_line(text: str, width: int):
    """Borra la línea activa teniendo en cuenta el ancho del terminal."""
    if not text:
        return
    num_rows = (len(text) + width - 1) // width
    if num_rows > 1:
        sys.stdout.write(f"\033[{num_rows - 1}A")
    sys.stdout.write("\r\033[J")
    sys.stdout.flush()

def parse_option_value(value: str):
    """Convierte un string de la CLI al tipo adecuado (bool, int, float o str)."""
    if not isinstance(value, str):
        return value
    val_lower = value.strip().lower()
    if val_lower == "true":
        return True
    if val_lower == "false":
        return False
    # Intentar como int
    try:
        return int(value.strip())
    except ValueError:
        pass
    # Intentar como float
    try:
        return float(value.strip())
    except ValueError:
        pass
    # Intentar como JSON (para listas de stop words ej. ["stop1"])
    try:
        parsed = json.loads(value.strip())
        if isinstance(parsed, (list, dict)):
            return parsed
    except Exception:
        pass
    return value.strip()

SUPPORTED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

def encode_image(image_path: str) -> str:
    """Valida y codifica un archivo de imagen en Base64 para la API de Ollama."""
    import base64
    path = Path(image_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"No se encontró el archivo de imagen: '{image_path}'")
    if path.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
        exts = ", ".join(sorted(SUPPORTED_IMAGE_EXTENSIONS))
        raise ValueError(f"Extensión no soportada '{path.suffix}'. Formatos soportados: {exts}")
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")

def parse_interactive_image_input(user_input: str) -> tuple:
    """
    Detecta comandos interactivos como:
    /image /ruta/a/imagen.png Pregunta sobre la imagen
    /img "ruta con espacios.jpg" Otra pregunta
    Retorna (texto_pregunta, lista_de_rutas_imagenes).
    """
    stripped = user_input.strip()
    if not (stripped.startswith("/image") or stripped.startswith("/img")):
        return user_input, []

    parts = stripped.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        return "", []

    rest = parts[1].strip()
    import shlex
    try:
        tokens = shlex.split(rest)
    except ValueError:
        tokens = rest.split()

    if not tokens:
        return "", []

    img_path = tokens[0]
    if len(tokens) > 1:
        prompt = " ".join(tokens[1:])
    else:
        prompt = "¿Puedes describir y analizar esta imagen en detalle?"

    return prompt, [img_path]

def format_bytes(size_bytes: int) -> str:
    """Convierte bytes a formato legible (B, KB, MB, GB)."""
    if size_bytes is None:
        return "N/A"
    try:
        size = float(size_bytes)
    except (ValueError, TypeError):
        return "N/A"
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size < 1024.0:
            return f"{size:.2f} {unit}" if unit in ["MB", "GB", "TB"] else f"{int(size)} {unit}"
        size /= 1024.0
    return f"{size:.2f} PB"

def get_tools_config() -> dict:
    """Obtiene la configuración de herramientas asegurando valores por defecto."""
    from cremy.tools.registry import registry
    cfg = get_config("tools_config")
    default_cfg = registry.get_default_tools_config()
    if not isinstance(cfg, dict):
        cfg = default_cfg
        write_config("tools_config", cfg)
        return cfg

    tools = cfg.setdefault("tools", {})
    updated = False
    for tool_name, defaults in default_cfg["tools"].items():
        if tool_name not in tools:
            tools[tool_name] = defaults
            updated = True
    if updated:
        write_config("tools_config", cfg)
    return cfg

def update_tool_setting(tool_name: str, enabled: bool = None, require_confirmation: bool = None) -> dict:
    """Actualiza la configuración de una herramienta específica."""
    cfg = get_tools_config()
    tools = cfg.setdefault("tools", {})
    if tool_name not in tools:
        tools[tool_name] = {}
    if enabled is not None:
        tools[tool_name]["enabled"] = bool(enabled)
    if require_confirmation is not None:
        tools[tool_name]["require_confirmation"] = bool(require_confirmation)
    write_config("tools_config", cfg)
    return cfg

def toggle_tools_global(enabled: bool = None) -> bool:
    """Activa o desactiva el uso de tools globalmente."""
    cfg = get_tools_config()
    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    else:
        cfg["enabled"] = not cfg.get("enabled", True)
    write_config("tools_config", cfg)
    return cfg["enabled"]


DEFAULT_ENVIRONMENT_CONFIG = {
    "workspace_auto_cleanup_on_delete": True,
    "max_file_size_bytes": 2 * 1024 * 1024,
    "blocked_project_patterns": [
        ".git",
        ".env",
        ".env.*",
        "*.pem",
        "*.key",
        "id_rsa*",
    ],
    "sandbox": {
        "mode": "auto",
        "allow_network": False,
        "default_timeout": 15,
        "max_timeout": 120,
        "require_bwrap": False,
    },
}


def get_environment_config() -> dict:
    """Obtiene la configuración global de entornos completando valores por defecto."""
    raw_cfg = get_config("environment")
    merged = {
        "workspace_auto_cleanup_on_delete": DEFAULT_ENVIRONMENT_CONFIG["workspace_auto_cleanup_on_delete"],
        "max_file_size_bytes": DEFAULT_ENVIRONMENT_CONFIG["max_file_size_bytes"],
        "blocked_project_patterns": list(DEFAULT_ENVIRONMENT_CONFIG["blocked_project_patterns"]),
        "sandbox": dict(DEFAULT_ENVIRONMENT_CONFIG["sandbox"]),
    }
    if not isinstance(raw_cfg, dict):
        return merged

    if "workspace_auto_cleanup_on_delete" in raw_cfg:
        merged["workspace_auto_cleanup_on_delete"] = bool(raw_cfg["workspace_auto_cleanup_on_delete"])
    if isinstance(raw_cfg.get("max_file_size_bytes"), int) and raw_cfg["max_file_size_bytes"] > 0:
        merged["max_file_size_bytes"] = raw_cfg["max_file_size_bytes"]
    if isinstance(raw_cfg.get("blocked_project_patterns"), list):
        merged["blocked_project_patterns"] = [str(p) for p in raw_cfg["blocked_project_patterns"]]

    raw_sbx = raw_cfg.get("sandbox")
    if isinstance(raw_sbx, dict):
        if raw_sbx.get("mode") in ("auto", "bwrap", "restricted"):
            merged["sandbox"]["mode"] = raw_sbx["mode"]
        if "allow_network" in raw_sbx:
            merged["sandbox"]["allow_network"] = bool(raw_sbx["allow_network"])
        if isinstance(raw_sbx.get("default_timeout"), int) and raw_sbx["default_timeout"] > 0:
            merged["sandbox"]["default_timeout"] = raw_sbx["default_timeout"]
        if isinstance(raw_sbx.get("max_timeout"), int) and raw_sbx["max_timeout"] > 0:
            merged["sandbox"]["max_timeout"] = raw_sbx["max_timeout"]
        if "require_bwrap" in raw_sbx:
            merged["sandbox"]["require_bwrap"] = bool(raw_sbx["require_bwrap"])

    return merged


def update_environment_config(updates: dict) -> dict:
    """Actualiza y persiste la configuración global de entornos en config.json."""
    cfg = get_environment_config()
    for key, val in updates.items():
        if key == "sandbox" and isinstance(val, dict):
            cfg["sandbox"].update(val)
        else:
            cfg[key] = val
    write_config("environment", cfg)
    return cfg
