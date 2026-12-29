from dataclasses import dataclass, field
import fnmatch
import platform
import shutil
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from uuid import uuid4

from cremy.core.config_schema import ResolvedConfig
from cremy.core.config_service import config_service
from cremy.core.paths import EPHEMERAL_DIR, WORKSPACES_DIR, ensure_app_dirs
from cremy.tools.base import ToolExecutionError
from cremy.utils.helpers import DEFAULT_ENVIRONMENT_CONFIG, get_environment_config

EnvironmentScope = Literal["workspace", "project"]


@dataclass
class SandboxRules:
    """Reglas globales para la ejecución de comandos en el sandbox."""
    mode: str = "auto"
    allow_network: bool = False
    default_timeout: int = 15
    max_timeout: int = 300
    require_bwrap: bool = False


@dataclass
class EnvironmentRules:
    """Reglas globales de la aplicación para entornos y manejo de archivos."""
    workspace_auto_cleanup_on_delete: bool = True
    max_file_size_bytes: int = 2 * 1024 * 1024
    blocked_project_patterns: List[str] = field(
        default_factory=lambda: list(DEFAULT_ENVIRONMENT_CONFIG["blocked_project_patterns"])
    )
    sandbox: SandboxRules = field(default_factory=SandboxRules)

    @classmethod
    def from_config(cls, config: Optional[Dict[str, Any]] = None) -> "EnvironmentRules":
        cfg = config if isinstance(config, dict) else get_environment_config()
        sbx = cfg.get("sandbox") if isinstance(cfg.get("sandbox"), dict) else {}
        return cls(
            workspace_auto_cleanup_on_delete=bool(
                cfg.get(
                    "workspace_auto_cleanup_on_delete",
                    DEFAULT_ENVIRONMENT_CONFIG["workspace_auto_cleanup_on_delete"],
                )
            ),
            max_file_size_bytes=int(
                cfg.get("max_file_size_bytes", DEFAULT_ENVIRONMENT_CONFIG["max_file_size_bytes"])
            ),
            blocked_project_patterns=list(
                cfg.get(
                    "blocked_project_patterns",
                    DEFAULT_ENVIRONMENT_CONFIG["blocked_project_patterns"],
                )
            ),
            sandbox=SandboxRules(
                mode=str(sbx.get("mode", "auto")),
                allow_network=bool(sbx.get("allow_network", False)),
                default_timeout=int(sbx.get("default_timeout", 15)),
                max_timeout=int(sbx.get("max_timeout", 300)),
                require_bwrap=bool(sbx.get("require_bwrap", False)),
            ),
        )


@dataclass
class SandboxTargetConfig:
    """Configuración resuelta de montaje y límites para ejecutar un comando en sandbox."""
    target: EnvironmentScope
    mount_dir: Path
    workdir: Path
    mode: str
    allow_network: bool
    default_timeout: int
    max_timeout: int
    require_bwrap: bool


class SessionEnvironment:
    """Encapsula los entornos activos de una conversación o sesión rápida:
    - workspace: carpeta aislada de planeación y trabajo del agente.
    - project: carpeta opcional del proyecto del usuario.
    - sandbox: política de ejecución de comandos aislada por objetivo.
    """

    def __init__(
        self,
        conversation_uuid: Optional[str] = None,
        workspace_dir: Optional[Path] = None,
        project_dir: Optional[Path] = None,
        rules: Optional[EnvironmentRules] = None,
        ephemeral: bool = False,
    ):
        self.conversation_uuid = conversation_uuid
        self.ephemeral = ephemeral
        self._custom_rules = rules is not None

        if workspace_dir is not None:
            self.workspace_dir = Path(workspace_dir).expanduser().resolve()
        elif conversation_uuid:
            self.workspace_dir = (WORKSPACES_DIR / str(conversation_uuid)).resolve()
        else:
            self.ephemeral = True
            self.workspace_dir = (EPHEMERAL_DIR / f"req-{uuid4().hex[:12]}").resolve()

        self.project_dir: Optional[Path] = None
        if project_dir is not None:
            self._validate_and_set_project(str(project_dir))

        self.rules = rules if rules is not None else self._resolve_rules()

    def _validate_and_set_project(self, path: str) -> Path:
        if not path or not str(path).strip():
            raise ValueError("Debes proporcionar una ruta válida para vincular el proyecto.")
        resolved = Path(str(path).strip()).expanduser().resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"La ruta de proyecto '{path}' no existe.")
        if not resolved.is_dir():
            raise NotADirectoryError(f"La ruta '{path}' no es un directorio.")
        self.project_dir = resolved
        return self.project_dir

    def _resolve_rules(self) -> EnvironmentRules:
        resolved = config_service.resolve(
            project_dir=self.project_dir,
            workspace_dir=self.workspace_dir,
        )
        return EnvironmentRules.from_config(resolved.settings.get("environment"))

    def refresh_rules(self) -> EnvironmentRules:
        """Recalcula las reglas de entorno según las capas activas (Global -> Proyecto -> Workspace)."""
        if not self._custom_rules:
            self.rules = self._resolve_rules()
        return self.rules

    def get_resolved_config(self, cli_overrides: Optional[Dict[str, Any]] = None) -> ResolvedConfig:
        """Retorna la configuración completa resuelta para este entorno activo."""
        return config_service.resolve(
            project_dir=self.project_dir,
            workspace_dir=self.workspace_dir,
            cli_overrides=cli_overrides,
        )

    def ensure_workspace(self) -> Path:
        """Asegura que el directorio del workspace exista en disco."""
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        return self.workspace_dir

    def bind_project(self, path: str) -> Path:
        """Valida y vincula un directorio de proyecto del usuario a la sesión."""
        bound = self._validate_and_set_project(path)
        self.refresh_rules()
        return bound

    def unbind_project(self) -> None:
        """Desvincula el directorio de proyecto de la sesión actual."""
        self.project_dir = None
        self.refresh_rules()

    def get_root(self, scope: str) -> Path:
        """Retorna el directorio raíz del entorno solicitado ('workspace' o 'project')."""
        if scope == "workspace":
            return self.ensure_workspace().resolve()
        if scope == "project":
            if self.project_dir is None:
                raise ToolExecutionError(
                    "No hay ningún proyecto vinculado a esta conversación. "
                    "Indica al usuario que vincule uno con '/project <ruta>' o usa el entorno 'workspace'."
                )
            if not self.project_dir.exists() or not self.project_dir.is_dir():
                raise ToolExecutionError(
                    f"El directorio de proyecto vinculado ya no existe: '{self.project_dir}'."
                )
            return self.project_dir.resolve()
        raise ToolExecutionError(
            f"Entorno inválido '{scope}'. Los entornos válidos son 'workspace' y 'project'."
        )

    def _is_blocked_in_project(self, rel_path: Path) -> Optional[str]:
        """Verifica si una ruta relativa dentro de 'project' coincide con algún patrón bloqueado."""
        posix_rel = rel_path.as_posix()
        parts = rel_path.parts
        for pattern in self.rules.blocked_project_patterns:
            if fnmatch.fnmatch(posix_rel, pattern):
                return pattern
            for part in parts:
                if fnmatch.fnmatch(part, pattern):
                    return pattern
        return None

    def resolve_path(
        self,
        scope: str,
        relative_path: str = ".",
        *,
        allow_missing: bool = False,
        check_blocked: bool = True,
    ) -> Path:
        """Resuelve y valida una ruta dentro del entorno indicado previniendo path traversal."""
        root = self.get_root(scope)
        raw = "." if relative_path is None else str(relative_path).strip()
        if not raw:
            raw = "."

        candidate = Path(raw).expanduser()
        if candidate.is_absolute():
            resolved = candidate.resolve()
        else:
            resolved = (root / candidate).resolve()

        if not resolved.is_relative_to(root):
            raise ToolExecutionError(
                f"Acceso denegado: la ruta '{relative_path}' intenta salir del entorno '{scope}'."
            )

        if scope == "project" and check_blocked:
            rel_inside = resolved.relative_to(root)
            if rel_inside.parts:
                matched = self._is_blocked_in_project(rel_inside)
                if matched:
                    raise ToolExecutionError(
                        f"Acceso denegado en 'project': la ruta '{rel_inside.as_posix()}' "
                        f"está protegida por la regla '{matched}'."
                    )

        if not allow_missing and not resolved.exists():
            raise FileNotFoundError(
                f"La ruta '{relative_path}' no existe dentro del entorno '{scope}'."
            )

        return resolved

    def get_sandbox_config(self, target: str = "workspace") -> SandboxTargetConfig:
        """Construye la configuración de sandbox aislada para el objetivo elegido ('workspace' o 'project')."""
        if target not in ("workspace", "project"):
            raise ToolExecutionError(
                f"Objetivo de sandbox inválido '{target}'. Usa 'workspace' o 'project'."
            )
        mount_dir = self.get_root(target)
        return SandboxTargetConfig(
            target=target,  # type: ignore[arg-type]
            mount_dir=mount_dir,
            workdir=mount_dir,
            mode=self.rules.sandbox.mode,
            allow_network=self.rules.sandbox.allow_network,
            default_timeout=self.rules.sandbox.default_timeout,
            max_timeout=self.rules.sandbox.max_timeout,
            require_bwrap=self.rules.sandbox.require_bwrap,
        )

    def to_summary_dict(self) -> Dict[str, Any]:
        """Retorna un resumen estructurado del estado actual de los entornos."""
        return {
            "conversation_uuid": self.conversation_uuid,
            "ephemeral": self.ephemeral,
            "workspace_dir": str(self.workspace_dir),
            "workspace_exists": self.workspace_dir.exists(),
            "project_dir": str(self.project_dir) if self.project_dir else None,
            "sandbox": {
                "mode": self.rules.sandbox.mode,
                "allow_network": self.rules.sandbox.allow_network,
                "default_timeout": self.rules.sandbox.default_timeout,
                "max_timeout": self.rules.sandbox.max_timeout,
                "require_bwrap": self.rules.sandbox.require_bwrap,
            },
            "blocked_project_patterns": list(self.rules.blocked_project_patterns),
            "max_file_size_bytes": self.rules.max_file_size_bytes,
        }

    def to_system_prompt_block(self) -> str:
        """Genera un bloque conciso para el system prompt describiendo los entornos activos y el SO."""
        project_line = (
            f"- project: ACTIVO ({self.project_dir}). Úsalo para leer, analizar o modificar archivos del proyecto del usuario."
            if self.project_dir
            else "- project: NO VINCULADO. Si necesitas acceder a archivos de un proyecto del usuario, pídele que lo vincule con '/project <ruta>'."
        )
        net_status = "permitida" if self.rules.sandbox.allow_network else "deshabilitada"
        os_name = platform.system() or "Desconocido"
        shell_label = "desconocida"
        try:
            from cremy.tools.definitions.bash_tool import detect_platform_shell
            shell_label, _ = detect_platform_shell()
        except Exception:
            pass
        return (
            "[Entornos de trabajo disponibles]\n"
            f"- sistema: {os_name} (shell: {shell_label}). Genera comandos compatibles con esta plataforma.\n"
            f"- workspace: ACTIVO ({self.workspace_dir}). Espacio aislado de esta conversación para planes, notas, borradores y archivos temporales.\n"
            f"{project_line}\n"
            f"- sandbox (terminal): modo '{self.rules.sandbox.mode}', aislado por objetivo (target='workspace' o target='project'), red {net_status}, timeout máximo {self.rules.sandbox.max_timeout}s."
        )


class EnvironmentManager:
    """Gestor central del entorno activo de la sesión."""

    def __init__(self):
        self._current: Optional[SessionEnvironment] = None

    def get_current(self) -> SessionEnvironment:
        """Retorna el entorno activo o crea uno efímero por defecto si no hay sesión iniciada."""
        if self._current is None:
            self._current = SessionEnvironment(ephemeral=True)
        return self._current

    def has_active_environment(self) -> bool:
        return self._current is not None

    def set_current(self, env: Optional[SessionEnvironment]) -> None:
        self._current = env

    def start_conversation_env(
        self,
        conversation_uuid: str,
        project_path: Optional[str] = None,
        rules: Optional[EnvironmentRules] = None,
    ) -> SessionEnvironment:
        """Inicializa y activa el entorno para una conversación persistente."""
        ensure_app_dirs()
        env = SessionEnvironment(
            conversation_uuid=str(conversation_uuid),
            project_dir=Path(project_path) if project_path else None,
            rules=rules,
            ephemeral=False,
        )
        env.ensure_workspace()
        self._current = env
        return env

    def start_ephemeral_env(
        self,
        project_path: Optional[str] = None,
        rules: Optional[EnvironmentRules] = None,
    ) -> SessionEnvironment:
        """Inicializa y activa un entorno efímero para consultas rápidas sin conversación."""
        ensure_app_dirs()
        env = SessionEnvironment(
            conversation_uuid=None,
            project_dir=Path(project_path) if project_path else None,
            rules=rules,
            ephemeral=True,
        )
        self._current = env
        return env

    def delete_conversation_workspace(self, conversation_uuid: str) -> bool:
        """Elimina del disco el workspace asociado a una conversación."""
        if not conversation_uuid:
            return False
        target = (WORKSPACES_DIR / str(conversation_uuid)).resolve()
        workspaces_root = WORKSPACES_DIR.resolve()
        if not target.is_relative_to(workspaces_root) or target == workspaces_root:
            return False
        if target.exists() and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            return True
        return False


# Instancia singleton del gestor de entornos
env_manager = EnvironmentManager()
