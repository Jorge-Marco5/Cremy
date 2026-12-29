import shutil
from pathlib import Path
from typing import Dict, List, Tuple
from platformdirs import PlatformDirs

APP_NAME = "cremy"

# Raíz del código fuente (solo referencia para migración legacy cuando corre desde el repo)
_parents = Path(__file__).resolve().parents
LEGACY_BASE_DIR = _parents[3] if len(_parents) > 3 else Path.cwd()
LEGACY_CONFIG_FILE = LEGACY_BASE_DIR / "config.json"
LEGACY_DB_FILE = LEGACY_BASE_DIR / "database.db"

_dirs = PlatformDirs(appname=APP_NAME, appauthor=False)

# --- RUTAS GLOBALES DE LA APLICACIÓN (XDG / PlatformDirs) ---
CONFIG_DIR = Path(_dirs.user_config_dir)
SECRET_DIR = Path(CONFIG_DIR, "secrets")
DATA_DIR = Path(_dirs.user_data_dir)
STATE_DIR = DATA_DIR / "state"
CACHE_DIR = Path(_dirs.user_cache_dir)

# Configuración global estructurada y comportamiento del agente
SETTINGS_FILE = CONFIG_DIR / "settings.json"
GLOBAL_INSTRUCTIONS_FILE = CONFIG_DIR / "AGENTS.md"
GLOBAL_INSTRUCTION_CANDIDATES = ("AGENTS.md", "CREMY.md", "instructions.md")

# Referencia legacy (migración no destructiva)
CONFIG_FILE = CONFIG_DIR / "config.json"

# Datos, estado dinámico y caché separados de la configuración
DB_FILE = DATA_DIR / "database.db"
USAGE_FILE = STATE_DIR / "usage.json"
TRUSTED_PROJECTS_FILE = STATE_DIR / "trusted_projects.json"
WORKSPACES_DIR = DATA_DIR / "workspaces"
CUSTOM_TOOLS_DIR = DATA_DIR / "tools"
MODELS_CACHE_FILE = CACHE_DIR / "models.json"
EPHEMERAL_DIR = CACHE_DIR / "ephemeral"
SANDBOX_CACHE_DIR = CACHE_DIR / "sandbox"

# Convenciones de nombres en Proyecto y Workspace
PROJECT_CONFIG_DIRNAME = ".cremy"
WORKSPACE_CONFIG_DIRNAME = ".cremy"


def get_project_config_dir(project_dir: Path) -> Path:
    """Retorna el directorio .cremy dentro de un proyecto del usuario."""
    return Path(project_dir).expanduser().resolve() / PROJECT_CONFIG_DIRNAME


def get_project_settings_files(project_dir: Path) -> Tuple[Path, Path]:
    """Retorna las rutas (settings.json, settings.local.json) del proyecto."""
    cfg_dir = get_project_config_dir(project_dir)
    return cfg_dir / "settings.json", cfg_dir / "settings.local.json"


def get_project_instruction_files(project_dir: Path) -> List[Path]:
    """Retorna en orden de lectura los posibles archivos Markdown de comportamiento del proyecto."""
    root = Path(project_dir).expanduser().resolve()
    cfg_dir = root / PROJECT_CONFIG_DIRNAME
    return [
        root / "AGENTS.md",
        root / "CREMY.md",
        cfg_dir / "instructions.md",
    ]


def get_workspace_config_dir(workspace_dir: Path) -> Path:
    """Retorna el directorio .cremy dentro de un workspace de conversación."""
    return Path(workspace_dir).expanduser().resolve() / WORKSPACE_CONFIG_DIRNAME


def get_workspace_settings_file(workspace_dir: Path) -> Path:
    """Retorna la ruta settings.json específica del workspace."""
    return get_workspace_config_dir(workspace_dir) / "settings.json"


def get_workspace_instruction_files(workspace_dir: Path) -> List[Path]:
    """Retorna los posibles archivos Markdown de instrucciones del workspace."""
    cfg_dir = get_workspace_config_dir(workspace_dir)
    return [
        cfg_dir / "AGENTS.md",
        cfg_dir / "instructions.md",
    ]


def ensure_app_dirs() -> None:
    """Crea la estructura de directorios globales de Cremy si no existe."""
    for directory in (
        CONFIG_DIR,
        SECRET_DIR,
        DATA_DIR,
        STATE_DIR,
        WORKSPACES_DIR,
        CUSTOM_TOOLS_DIR,
        CACHE_DIR,
        EPHEMERAL_DIR,
        SANDBOX_CACHE_DIR,
    ):
        directory.mkdir(parents=True, exist_ok=True)


def migrate_legacy_files(
    legacy_config: Path = LEGACY_CONFIG_FILE,
    target_config: Path = CONFIG_FILE,
    legacy_db: Path = LEGACY_DB_FILE,
    target_db: Path = DB_FILE,
) -> Dict[str, bool]:
    """Copia de forma no destructiva config.json y database.db desde el repo a PlatformDirs
    si existen en la ubicación legacy y todavía no existen en destino.
    """
    migrated = {"config": False, "database": False}

    if legacy_config.is_file() and not target_config.exists():
        target_config.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy_config, target_config)
        migrated["config"] = True

    if legacy_db.is_file() and not target_db.exists():
        target_db.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy_db, target_db)
        migrated["database"] = True

    return migrated


def get_app_paths_summary() -> Dict[str, str]:
    """Retorna un resumen legible de todas las rutas globales de la aplicación."""
    return {
        "config_dir": str(CONFIG_DIR),
        "settings_file": str(SETTINGS_FILE),
        "instructions_file": str(GLOBAL_INSTRUCTIONS_FILE),
        "config_file": str(CONFIG_FILE),
        "data_dir": str(DATA_DIR),
        "state_dir": str(STATE_DIR),
        "database_file": str(DB_FILE),
        "usage_file": str(USAGE_FILE),
        "trusted_projects_file": str(TRUSTED_PROJECTS_FILE),
        "workspaces_dir": str(WORKSPACES_DIR),
        "custom_tools_dir": str(CUSTOM_TOOLS_DIR),
        "cache_dir": str(CACHE_DIR),
        "models_cache_file": str(MODELS_CACHE_FILE),
        "ephemeral_dir": str(EPHEMERAL_DIR),
    }
