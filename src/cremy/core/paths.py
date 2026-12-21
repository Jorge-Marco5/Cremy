import shutil
from pathlib import Path
from typing import Dict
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
SECRET_DIR = Path(CONFIG_DIR, 'secrets')
DATA_DIR = Path(_dirs.user_data_dir)
CACHE_DIR = Path(_dirs.user_cache_dir)

CONFIG_FILE = CONFIG_DIR / "config.json"
DB_FILE = DATA_DIR / "database.db"
WORKSPACES_DIR = DATA_DIR / "workspaces"
CUSTOM_TOOLS_DIR = DATA_DIR / "tools"
EPHEMERAL_DIR = CACHE_DIR / "ephemeral"


def ensure_app_dirs() -> None:
    """Crea la estructura de directorios globales de Cremy si no existe."""
    for directory in (CONFIG_DIR, SECRET_DIR, DATA_DIR, WORKSPACES_DIR, CUSTOM_TOOLS_DIR, CACHE_DIR, EPHEMERAL_DIR):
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
        "config_file": str(CONFIG_FILE),
        "data_dir": str(DATA_DIR),
        "database_file": str(DB_FILE),
        "workspaces_dir": str(WORKSPACES_DIR),
        "custom_tools_dir": str(CUSTOM_TOOLS_DIR),
        "cache_dir": str(CACHE_DIR),
        "ephemeral_dir": str(EPHEMERAL_DIR),
    }
