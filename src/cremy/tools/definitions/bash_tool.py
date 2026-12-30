import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from cremy.core.paths import SANDBOX_CACHE_DIR
from cremy.tools.base import BaseTool, ToolExecutionError

_BWRAP_PROBE_CACHE: Optional[bool] = None

# Rutas de red y certificados TLS requeridas dentro de bwrap cuando allow_network=True
_NETWORK_RO_PATHS = (
    "/etc/resolv.conf",
    "/etc/hosts",
    "/etc/nsswitch.conf",
    "/etc/ssl",
    "/etc/ca-certificates",
    "/etc/pki",
    "/etc/localtime",
)

# Raíces conocidas de toolchains de desarrollo (Python/uv, Node/nvm/fnm/pnpm/volta/bun, Rust, mise/asdf)
_HOME_TOOLCHAIN_REL_DIRS = (
    ".local/bin",
    ".local/share/uv",
    ".local/share/pnpm",
    ".local/share/fnm",
    ".local/share/mise",
    ".nvm",
    ".volta",
    ".bun",
    ".cargo",
    ".rustup",
    ".asdf",
    ".pyenv",
)

_SENSITIVE_HOME_PARTS = {".ssh", ".aws", ".gnupg", ".kube", ".docker", "secrets"}


def _is_bwrap_usable(bwrap_path: str) -> bool:
    """Comprueba si Bubblewrap puede crear namespaces en el sistema actual (cacheado)."""
    global _BWRAP_PROBE_CACHE
    if _BWRAP_PROBE_CACHE is not None:
        return _BWRAP_PROBE_CACHE

    probe_cmd = [bwrap_path, "--ro-bind", "/", "/", "--unshare-pid", "--proc", "/proc", "--dev", "/dev", "true"]
    try:
        res = subprocess.run(
            probe_cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        _BWRAP_PROBE_CACHE = res.returncode == 0
    except Exception:
        _BWRAP_PROBE_CACHE = False
    return _BWRAP_PROBE_CACHE


def _get_sandbox_cache_dir(fallback_tmp: Path) -> Path:
    """Obtiene el directorio de caché persistente para paquetes (uv, pip, npm, pnpm)."""
    try:
        SANDBOX_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        return SANDBOX_CACHE_DIR.resolve()
    except OSError:
        fallback = fallback_tmp / "cache"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback.resolve()


def _collect_host_toolchain_mounts() -> Tuple[List[Path], str]:
    """Detecta directorios de toolchains en el host (uv, node, npm, pnpm, nvm, cargo, etc.)
    para montarlos en solo lectura (--ro-bind) dentro de bwrap sin exponer $HOME ni secretos.
    """
    home = Path.home().resolve()
    system_prefixes = (Path("/usr"), Path("/bin"), Path("/lib"), Path("/lib64"))

    ro_mounts: List[Path] = []
    seen_mounts = set()

    def _add_mount(p: Path) -> None:
        try:
            resolved = p.resolve()
        except OSError:
            return
        if not resolved.exists() or not resolved.is_dir():
            return
        if resolved == home or resolved == Path("/"):
            return
        if any(resolved == sp or resolved.is_relative_to(sp) for sp in system_prefixes):
            return
        if any(part in _SENSITIVE_HOME_PARTS for part in resolved.parts):
            return
        key = str(resolved)
        if key not in seen_mounts:
            seen_mounts.add(key)
            ro_mounts.append(resolved)

    # 1. Raíces conocidas de toolchains en $HOME
    for rel in _HOME_TOOLCHAIN_REL_DIRS:
        candidate = home / rel
        if candidate.exists() and candidate.is_dir():
            _add_mount(candidate)

    # 2. Entradas existentes en PATH del host
    path_entries: List[str] = []
    seen_path = set()
    for base_dir in ("/usr/local/bin", "/usr/bin", "/bin"):
        if base_dir not in seen_path:
            seen_path.add(base_dir)
            path_entries.append(base_dir)

    host_path = os.environ.get("PATH", "")
    for raw_entry in host_path.split(os.pathsep):
        cleaned = raw_entry.strip()
        if not cleaned:
            continue
        p = Path(cleaned)
        if not p.exists() or not p.is_dir():
            continue
        try:
            resolved = p.resolve()
        except OSError:
            continue
        if resolved == home or any(part in _SENSITIVE_HOME_PARTS for part in resolved.parts):
            continue
        # Montar el directorio de PATH si no está ya cubierto por un mount padre
        if not any(resolved == sp or resolved.is_relative_to(sp) for sp in system_prefixes):
            if not any(resolved == m or resolved.is_relative_to(m) for m in ro_mounts):
                _add_mount(resolved)
        entry_str = str(resolved)
        if entry_str not in seen_path:
            seen_path.add(entry_str)
            path_entries.append(entry_str)

    return ro_mounts, ":".join(path_entries)


def detect_platform_shell() -> Tuple[str, str]:
    """Detecta el intérprete de shell adecuado para Linux, macOS, Termux o Windows.

    Retorna (shell_kind, shell_path).
    """
    if os.name == "nt":
        for candidate in ("pwsh", "powershell", "cmd"):
            found = shutil.which(candidate)
            if found:
                return candidate, found
        comspec = os.environ.get("COMSPEC")
        if comspec:
            return "cmd", comspec
        raise ToolExecutionError(
            "No se encontró un intérprete de comandos en Windows ('pwsh', 'powershell' o 'cmd')."
        )

    for candidate in ("bash", "sh"):
        found = shutil.which(candidate)
        if found:
            return candidate, found
    raise ToolExecutionError("No se encontró un intérprete de shell ('bash' o 'sh') en el sistema.")


def _build_shell_argv(shell_kind: str, shell_path: str, command: str) -> List[str]:
    """Construye el vector de argumentos nativo para ejecutar un comando según el intérprete."""
    if shell_kind in ("pwsh", "powershell"):
        return [shell_path, "-NoProfile", "-NonInteractive", "-Command", command]
    if shell_kind == "cmd":
        return [shell_path, "/d", "/s", "/c", command]
    return [shell_path, "-c", command]


def _build_restricted_env(
    workdir: Path,
    tmp_dir: Path,
    is_windows: bool,
    cache_dir: Optional[Path] = None,
) -> Dict[str, str]:
    """Construye un entorno mínimo sin filtrar secretos (API keys, tokens) del proceso padre,
    redirigiendo cachés de gestores de paquetes fuera del proyecto del usuario.
    """
    resolved_cache = cache_dir if cache_dir is not None else (tmp_dir / "cache")

    if is_windows:
        env: Dict[str, str] = {}
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT"):
            val = os.environ.get(key)
            if val:
                env[key] = val
        env["USERPROFILE"] = str(workdir)
        env["HOME"] = str(workdir)
        env["TEMP"] = str(tmp_dir)
        env["TMP"] = str(tmp_dir)
    else:
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(workdir),
            "TMPDIR": str(tmp_dir),
        }
        if "PREFIX" in os.environ:
            env["PREFIX"] = os.environ["PREFIX"]

    env["XDG_CACHE_HOME"] = str(resolved_cache)
    env["UV_CACHE_DIR"] = str(resolved_cache / "uv")
    env["PIP_CACHE_DIR"] = str(resolved_cache / "pip")
    env["NPM_CONFIG_CACHE"] = str(resolved_cache / "npm")
    env["PNPM_STORE_DIR"] = str(resolved_cache / "pnpm-store")
    return env


def _terminate_process_tree(proc: subprocess.Popen, is_windows: bool) -> None:
    """Termina el proceso y sus subprocesos hijos de forma segura en Windows y POSIX."""
    if is_windows:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            return
        except Exception:
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except Exception:
            pass

    try:
        proc.kill()
    except Exception:
        pass


class BashTool(BaseTool):
    name = "execute_bash"
    aliases = ["bash", "sh", "cmd", "exec", "sandbox"]
    primary_arg = "command"
    description = (
        "Ejecuta un comando de terminal dentro del entorno elegido ('workspace' o 'project'). "
        "Soporta gestores de proyectos y paquetes (uv, pip, npm, pnpm, node, git, etc.). "
        "Para instalar dependencias o descargar paquetes usa allow_network=true y un timeout_seconds adecuado (ej. 120)."
    )
    parameters = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "El comando a ejecutar en la terminal (adaptado al SO/shell activo)."
            },
            "target": {
                "type": "string",
                "enum": ["workspace", "project"],
                "default": "workspace",
                "description": "Entorno objetivo donde se ejecutará el comando ('workspace' por defecto, o 'project' si hay proyecto vinculado)."
            },
            "allow_network": {
                "type": "boolean",
                "default": False,
                "description": "Permite acceso a internet/DNS/TLS dentro del sandbox (usar true para uv sync, pip install, npm/pnpm install, etc.)."
            },
            "timeout_seconds": {
                "type": "integer",
                "minimum": 1,
                "default": 15,
                "description": "Tiempo límite de ejecución en segundos (usa 60-180 para instalaciones de dependencias)."
            }
        },
        "required": ["command"]
    }
    # Por seguridad, requiere confirmación obligatoria y viene desactivada por defecto
    require_confirmation = True
    enabled_by_default = False

    def _build_bwrap_argv(
        self,
        bwrap_path: str,
        shell_bin: str,
        command: str,
        mount_dir: Path,
        workdir: Path,
        tmp_dir: Path,
        allow_network: bool,
        cache_dir: Optional[Path] = None,
    ) -> List[str]:
        toolchain_mounts, sandbox_path = _collect_host_toolchain_mounts()
        effective_cache = cache_dir if cache_dir is not None else _get_sandbox_cache_dir(tmp_dir)

        argv = [
            bwrap_path,
            "--die-with-parent",
            "--new-session",
            "--unshare-pid",
            "--proc", "/proc",
            "--dev", "/dev",
            "--clearenv",
            "--setenv", "PATH", sandbox_path,
            "--setenv", "HOME", "/tmp",
            "--setenv", "XDG_CACHE_HOME", str(effective_cache),
            "--setenv", "UV_CACHE_DIR", str(effective_cache / "uv"),
            "--setenv", "PIP_CACHE_DIR", str(effective_cache / "pip"),
            "--setenv", "NPM_CONFIG_CACHE", str(effective_cache / "npm"),
            "--setenv", "PNPM_STORE_DIR", str(effective_cache / "pnpm-store"),
            "--bind", str(mount_dir), str(mount_dir),
            "--bind", str(effective_cache), str(effective_cache),
            "--bind", str(tmp_dir), "/tmp",
            "--chdir", str(workdir),
        ]
        if not allow_network:
            argv.insert(3, "--unshare-net")

        for system_dir in ("/usr", "/bin", "/lib", "/lib64", "/etc/alternatives"):
            if Path(system_dir).exists():
                argv.extend(["--ro-bind", system_dir, system_dir])

        for tc_dir in toolchain_mounts:
            argv.extend(["--ro-bind", str(tc_dir), str(tc_dir)])

        if allow_network:
            for net_path in _NETWORK_RO_PATHS:
                if Path(net_path).exists():
                    argv.extend(["--ro-bind", net_path, net_path])

        argv.extend([shell_bin, "-c", command])
        return argv

    def _run_bwrap(
        self,
        bwrap_path: str,
        shell_kind: str,
        shell_bin: str,
        command: str,
        sbx_cfg: Any,
        timeout: int,
        allow_network: bool,
    ) -> Dict[str, Any]:
        tmp_dir = Path(tempfile.mkdtemp(prefix="cremy_sbx_", dir="/tmp"))
        cache_dir = _get_sandbox_cache_dir(tmp_dir)
        argv = self._build_bwrap_argv(
            bwrap_path=bwrap_path,
            shell_bin=shell_bin,
            command=command,
            mount_dir=sbx_cfg.mount_dir,
            workdir=sbx_cfg.workdir,
            tmp_dir=tmp_dir,
            allow_network=allow_network,
            cache_dir=cache_dir,
        )
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                _terminate_process_tree(proc, is_windows=False)
                stdout, stderr = proc.communicate()
                return {
                    "command": command,
                    "target": sbx_cfg.target,
                    "workdir": str(sbx_cfg.workdir),
                    "shell": shell_kind,
                    "isolation": "bwrap",
                    "allow_network": allow_network,
                    "network_isolated": not allow_network,
                    "exit_code": -1,
                    "stdout": stdout or "",
                    "stderr": stderr or "",
                    "error": f"Tiempo límite de ejecución agotado ({timeout} segundos).",
                }

            return {
                "command": command,
                "target": sbx_cfg.target,
                "workdir": str(sbx_cfg.workdir),
                "shell": shell_kind,
                "isolation": "bwrap",
                "allow_network": allow_network,
                "network_isolated": not allow_network,
                "exit_code": proc.returncode,
                "stdout": stdout,
                "stderr": stderr,
            }
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _run_restricted(
        self,
        shell_kind: str,
        shell_bin: str,
        command: str,
        sbx_cfg: Any,
        timeout: int,
        allow_network: bool,
    ) -> Dict[str, Any]:
        is_windows = os.name == "nt"
        tmp_dir = Path(tempfile.mkdtemp(prefix="cremy_tmp_"))
        cache_dir = _get_sandbox_cache_dir(tmp_dir)
        argv = _build_shell_argv(shell_kind, shell_bin, command)
        minimal_env = _build_restricted_env(
            sbx_cfg.workdir,
            tmp_dir,
            is_windows=is_windows,
            cache_dir=cache_dir,
        )

        popen_kwargs: Dict[str, Any] = {
            "cwd": str(sbx_cfg.workdir),
            "env": minimal_env,
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
        }
        if is_windows:
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(argv, **popen_kwargs)
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                _terminate_process_tree(proc, is_windows=is_windows)
                stdout, stderr = proc.communicate()
                return {
                    "command": command,
                    "target": sbx_cfg.target,
                    "workdir": str(sbx_cfg.workdir),
                    "shell": shell_kind,
                    "isolation": "restricted",
                    "allow_network": allow_network,
                    "network_isolated": False,
                    "exit_code": -1,
                    "stdout": stdout or "",
                    "stderr": stderr or "",
                    "error": f"Tiempo límite de ejecución agotado ({timeout} segundos).",
                }

            return {
                "command": command,
                "target": sbx_cfg.target,
                "workdir": str(sbx_cfg.workdir),
                "shell": shell_kind,
                "isolation": "restricted",
                "allow_network": allow_network,
                "network_isolated": False,
                "exit_code": proc.returncode,
                "stdout": stdout,
                "stderr": stderr,
            }
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def execute(self, **kwargs) -> Dict[str, Any]:
        command = str(kwargs.get("command", "")).strip()
        target = str(kwargs.get("target") or "workspace").strip().lower()

        if not command:
            raise ValueError("El comando de terminal no puede estar vacío.")

        sbx_cfg = self.get_env().get_sandbox_config(target)
        raw_allow_net = kwargs.get("allow_network")
        allow_network = sbx_cfg.allow_network if raw_allow_net is None else bool(raw_allow_net)

        raw_timeout = kwargs.get("timeout_seconds")
        if raw_timeout is None:
            raw_timeout = kwargs.get("timeout")
        timeout = sbx_cfg.default_timeout if raw_timeout is None else raw_timeout

        if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1:
            raise ValueError("timeout_seconds debe ser un entero mayor que cero.")
        if timeout > sbx_cfg.max_timeout:
            raise ToolExecutionError(
                f"El timeout solicitado ({timeout}s) excede el máximo permitido ({sbx_cfg.max_timeout}s)."
            )

        shell_kind, shell_bin = detect_platform_shell()
        mode = sbx_cfg.mode

        if os.name == "nt":
            if mode == "bwrap" or sbx_cfg.require_bwrap:
                raise ToolExecutionError(
                    "Bubblewrap (bwrap) solo está disponible en Linux. "
                    "En Windows configura environment.sandbox.mode='auto' o 'restricted' y require_bwrap=false."
                )
            return self._run_restricted(shell_kind, shell_bin, command, sbx_cfg, timeout, allow_network)

        if mode == "restricted":
            return self._run_restricted(shell_kind, shell_bin, command, sbx_cfg, timeout, allow_network)

        bwrap_path = shutil.which("bwrap")
        if bwrap_path and _is_bwrap_usable(bwrap_path):
            return self._run_bwrap(bwrap_path, shell_kind, shell_bin, command, sbx_cfg, timeout, allow_network)

        if mode == "bwrap" or sbx_cfg.require_bwrap:
            raise ToolExecutionError(
                "Bubblewrap (bwrap) no está instalado o no tiene permisos de namespaces en este entorno. "
                "Instala 'bubblewrap' o configura environment.sandbox.mode='restricted' (ej. en Termux)."
            )

        return self._run_restricted(shell_kind, shell_bin, command, sbx_cfg, timeout, allow_network)
