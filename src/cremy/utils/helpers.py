import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from cremy.core.config_schema import DEFAULT_ENVIRONMENT_CONFIG, DEFAULT_MEMORY_CONFIG
from cremy.core.config_service import config_service
from cremy.core.paths import LEGACY_BASE_DIR, SETTINGS_FILE

BASE_DIR = LEGACY_BASE_DIR
file_path = str(SETTINGS_FILE)


def _get_active_env_dirs() -> Tuple[Optional[Path], Optional[Path]]:
    """Obtiene (project_dir, workspace_dir) del entorno activo si existe una sesión iniciada."""
    try:
        from cremy.core.environment import env_manager

        if env_manager.has_active_environment():
            env = env_manager.get_current()
            return env.project_dir, env.workspace_dir
    except Exception:
        pass
    return None, None


def read_config() -> Dict[str, Any]:
    """Lee la configuración global consolidada (adaptador retrocompatible sobre ConfigService)."""
    try:
        resolved = config_service.resolve()
        data = deepcopy(resolved.settings)
        data["system_prompt"] = config_service.get_global_instructions()
        data["models"] = config_service.get_models_cache()
        data["usage"] = config_service.get_usage()
        data["tools_config"] = deepcopy(data.get("tools", {}))
        return data
    except Exception:
        return {}


def write_config(key: str, value: Any) -> None:
    """Persiste un valor en el almacén global correspondiente (settings, AGENTS.md, caché o estado)."""
    try:
        if key == "models":
            config_service.save_models_cache(value if isinstance(value, dict) else {})
            return
        if key == "usage":
            config_service.save_usage_dict(value if isinstance(value, dict) else {})
            return
        if key == "system_prompt":
            config_service.write_global_instructions(str(value or ""))
            return
        config_service.update_scope_setting(key, value, scope="global")
    except Exception as e:
        print(f"Error al guardar la configuración: {e}")


def get_config(key: str) -> Any:
    """Obtiene un valor de configuración respetando la jerarquía activa (Global -> Proyecto -> Workspace)."""
    try:
        if key == "models":
            return config_service.get_models_cache()
        if key == "usage":
            return config_service.get_usage()
        if key == "system_prompt":
            return config_service.get_global_instructions()

        project_dir, workspace_dir = _get_active_env_dirs()
        resolved = config_service.resolve(project_dir=project_dir, workspace_dir=workspace_dir)
        if key == "tools_config":
            return resolved.settings.get("tools")
        return resolved.settings.get(key)
    except Exception as e:
        print(f"Error al obtener la configuración: {e}")
        return None


def save_usage(model, tokens, duration):
    """Guarda o actualiza estadísticas de uso en state/usage.json."""
    try:
        config_service.record_usage(model, tokens, duration)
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
    """Obtiene la configuración efectiva de herramientas (completando defaults del registro)."""
    from cremy.tools.registry import registry

    project_dir, workspace_dir = _get_active_env_dirs()
    resolved = config_service.resolve(project_dir=project_dir, workspace_dir=workspace_dir)
    cfg = deepcopy(resolved.settings.get("tools") or {})
    default_cfg = registry.get_default_tools_config()

    cfg.setdefault("enabled", default_cfg["enabled"])
    cfg.setdefault("require_confirmation", default_cfg["require_confirmation"])
    tools = cfg.setdefault("tools", {})

    for tool_name, defaults in default_cfg["tools"].items():
        if tool_name not in tools or not isinstance(tools[tool_name], dict):
            tools[tool_name] = deepcopy(defaults)
        else:
            tools[tool_name].setdefault("enabled", defaults["enabled"])
            tools[tool_name].setdefault("require_confirmation", defaults["require_confirmation"])

    return cfg


def update_tool_setting(
    tool_name: str, enabled: bool = None, require_confirmation: bool = None
) -> dict:
    """Actualiza la configuración global de una herramienta específica en settings.json."""
    from cremy.tools.registry import registry

    global_resolved = config_service.resolve()
    cfg = deepcopy(global_resolved.settings.get("tools") or registry.get_default_tools_config())
    default_cfg = registry.get_default_tools_config()
    tools = cfg.setdefault("tools", {})
    for name, defaults in default_cfg["tools"].items():
        tools.setdefault(name, deepcopy(defaults))

    if tool_name not in tools or not isinstance(tools[tool_name], dict):
        tools[tool_name] = {}
    if enabled is not None:
        tools[tool_name]["enabled"] = bool(enabled)
    if require_confirmation is not None:
        tools[tool_name]["require_confirmation"] = bool(require_confirmation)

    config_service.update_scope_setting("tools", cfg, scope="global")
    return cfg


def toggle_tools_global(enabled: bool = None) -> bool:
    """Activa o desactiva el uso de tools globalmente en settings.json."""
    from cremy.tools.registry import registry

    global_resolved = config_service.resolve()
    cfg = deepcopy(global_resolved.settings.get("tools") or registry.get_default_tools_config())
    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    else:
        cfg["enabled"] = not cfg.get("enabled", True)
    config_service.update_scope_setting("tools", cfg, scope="global")
    return cfg["enabled"]


def get_environment_config() -> dict:
    """Obtiene la configuración efectiva de entornos (Global -> Proyecto -> Workspace)."""
    project_dir, workspace_dir = _get_active_env_dirs()
    resolved = config_service.resolve(project_dir=project_dir, workspace_dir=workspace_dir)
    return deepcopy(resolved.settings.get("environment", DEFAULT_ENVIRONMENT_CONFIG))


def get_memory_config() -> dict:
    """Obtiene la configuración efectiva de memoria y compactación (Global -> Proyecto -> Workspace)."""
    project_dir, workspace_dir = _get_active_env_dirs()
    resolved = config_service.resolve(project_dir=project_dir, workspace_dir=workspace_dir)
    cfg = deepcopy(DEFAULT_MEMORY_CONFIG)
    raw = resolved.settings.get("memory")
    if isinstance(raw, dict):
        cfg.update(raw)
    return cfg


def update_environment_config(updates: dict) -> dict:
    """Actualiza y persiste la configuración global de entornos en settings.json."""
    global_resolved = config_service.resolve()
    cfg = deepcopy(global_resolved.settings.get("environment", DEFAULT_ENVIRONMENT_CONFIG))
    for key, val in updates.items():
        if key == "sandbox" and isinstance(val, dict):
            cfg.setdefault("sandbox", {}).update(val)
        else:
            cfg[key] = val
    config_service.update_scope_setting("environment", cfg, scope="global")
    return cfg
