import os
from pathlib import Path
from typing import Optional

from dotenv import dotenv_values, set_key, unset_key

from cremy.core.paths import APP_NAME, SECRET_DIR
from cremy.utils.helpers import get_config

try:
    import keyring
except ImportError:
    keyring = None

SECRET_PATH = SECRET_DIR / ".env"


def get_service_name() -> str:
    """Retorna el nombre de servicio para el llavero, garantizando un valor no vacío."""
    configured = get_config("app_name")
    if isinstance(configured, str) and configured.strip():
        return configured.strip()
    return APP_NAME


def _apply_strict_permissions(path: Path, mode: int) -> None:
    """Restringe permisos en sistemas POSIX (Linux, macOS, Termux)."""
    if os.name != "nt":
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _ensure_secret_file(secret_path: Path) -> None:
    """Crea el directorio y archivo .env de respaldo con permisos restrictivos."""
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    _apply_strict_permissions(secret_path.parent, 0o700)
    if not secret_path.exists():
        secret_path.touch(exist_ok=True)
    _apply_strict_permissions(secret_path, 0o600)


def set_secret(key_name: str, secret: str) -> str:
    """Guarda un secreto en el llavero del sistema o, como respaldo (ej. Termux/headless),
    en SECRET_PATH (.env con permisos 0600).

    Retorna el backend utilizado: 'keyring' o 'env_file'.
    """
    if not isinstance(key_name, str) or not key_name.strip():
        raise ValueError("El nombre de la clave no puede estar vacío.")
    if not isinstance(secret, str) or not secret.strip():
        raise ValueError("El valor del secreto no puede estar vacío.")

    clean_key = key_name.strip()
    clean_secret = secret.strip()
    service = get_service_name()

    if keyring is not None:
        try:
            keyring.set_password(service, clean_key, clean_secret)
            return "keyring"
        except Exception:
            pass

    _ensure_secret_file(SECRET_PATH)
    set_key(str(SECRET_PATH), clean_key, clean_secret)
    _apply_strict_permissions(SECRET_PATH, 0o600)
    return "env_file"


def get_secret(key_name: str) -> Optional[str]:
    """Consulta un secreto respetando el orden de prioridad multiplataforma:
    1. Variable de entorno explícita (os.getenv)
    2. Llavero del sistema (keyring)
    3. Archivo local de respaldo (SECRET_PATH/.env) sin contaminar os.environ
    """
    if not isinstance(key_name, str) or not key_name.strip():
        return None

    clean_key = key_name.strip()

    # 1. Variable de entorno explícita (útil en CI o sobrescritura temporal)
    env_val = os.getenv(clean_key)
    if env_val and env_val.strip():
        return env_val.strip()

    # 2. Llavero del sistema (Windows Credential Manager, macOS Keychain, GNOME/KWallet)
    if keyring is not None:
        try:
            kr_val = keyring.get_password(get_service_name(), clean_key)
            if isinstance(kr_val, str) and kr_val.strip():
                return kr_val.strip()
        except Exception:
            pass

    # 3. Respaldo en archivo local .env (Termux / Linux headless / SSH)
    if SECRET_PATH.is_file():
        try:
            values = dotenv_values(str(SECRET_PATH))
            file_val = values.get(clean_key)
            if isinstance(file_val, str) and file_val.strip():
                return file_val.strip()
        except Exception:
            pass

    return None


def delete_secret(key_name: str) -> bool:
    """Elimina un secreto del llavero y/o del archivo .env de respaldo."""
    if not isinstance(key_name, str) or not key_name.strip():
        return False

    clean_key = key_name.strip()
    removed = False

    if keyring is not None:
        try:
            keyring.delete_password(get_service_name(), clean_key)
            removed = True
        except Exception:
            pass

    if SECRET_PATH.is_file():
        try:
            values = dotenv_values(str(SECRET_PATH))
            if clean_key in values:
                unset_key(str(SECRET_PATH), clean_key)
                removed = True
        except Exception:
            pass

    return removed
