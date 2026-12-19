import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from tools.base import BaseTool, ToolExecutionError

_BWRAP_PROBE_CACHE: Optional[bool] = None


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


def _find_shell() -> str:
    """Encuentra el binario de bash o sh compatible con Linux PC y Android/Termux."""
    shell = shutil.which("bash") or shutil.which("sh")
    if not shell:
        raise ToolExecutionError("No se encontró un intérprete de shell ('bash' o 'sh') en el sistema.")
    return shell


class BashTool(BaseTool):
    name = "execute_bash"
    aliases = ["bash", "sh", "cmd", "exec", "sandbox"]
    primary_arg = "command"
    description = (
        "Ejecuta un comando de terminal dentro del entorno elegido ('workspace' o 'project'). "
        "En Linux PC usa aislamiento Bubblewrap (bwrap) por defecto; en entornos como Termux "
        "utiliza modo restringido al directorio objetivo."
    )
    parameters = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "El comando a ejecutar en la terminal (ej. 'ls -la', 'python3 script.py')."
            },
            "target": {
                "type": "string",
                "enum": ["workspace", "project"],
                "default": "workspace",
                "description": "Entorno objetivo donde se ejecutará el comando ('workspace' por defecto, o 'project' si hay proyecto vinculado)."
            },
            "timeout_seconds": {
                "type": "integer",
                "minimum": 1,
                "default": 15,
                "description": "Tiempo límite de ejecución en segundos."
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
    ) -> List[str]:
        argv = [
            bwrap_path,
            "--die-with-parent",
            "--new-session",
            "--unshare-pid",
            "--proc", "/proc",
            "--dev", "/dev",
            "--clearenv",
            "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin",
            "--setenv", "HOME", "/tmp",
            "--bind", str(mount_dir), str(mount_dir),
            "--bind", str(tmp_dir), "/tmp",
            "--chdir", str(workdir),
        ]
        if not allow_network:
            argv.insert(3, "--unshare-net")

        for system_dir in ("/usr", "/bin", "/lib", "/lib64", "/etc/alternatives"):
            if Path(system_dir).exists():
                argv.extend(["--ro-bind", system_dir, system_dir])

        argv.extend([shell_bin, "-c", command])
        return argv

    def _run_bwrap(
        self,
        bwrap_path: str,
        shell_bin: str,
        command: str,
        sbx_cfg: Any,
        timeout: int,
    ) -> Dict[str, Any]:
        tmp_dir = Path(tempfile.mkdtemp(prefix="cremy_sbx_", dir="/tmp"))
        argv = self._build_bwrap_argv(
            bwrap_path=bwrap_path,
            shell_bin=shell_bin,
            command=command,
            mount_dir=sbx_cfg.mount_dir,
            workdir=sbx_cfg.workdir,
            tmp_dir=tmp_dir,
            allow_network=sbx_cfg.allow_network,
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
                proc.kill()
                stdout, stderr = proc.communicate()
                return {
                    "command": command,
                    "target": sbx_cfg.target,
                    "workdir": str(sbx_cfg.workdir),
                    "isolation": "bwrap",
                    "exit_code": -1,
                    "stdout": stdout or "",
                    "stderr": stderr or "",
                    "error": f"Tiempo límite de ejecución agotado ({timeout} segundos).",
                }

            return {
                "command": command,
                "target": sbx_cfg.target,
                "workdir": str(sbx_cfg.workdir),
                "isolation": "bwrap",
                "exit_code": proc.returncode,
                "stdout": stdout,
                "stderr": stderr,
            }
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _run_restricted(
        self,
        shell_bin: str,
        command: str,
        sbx_cfg: Any,
        timeout: int,
    ) -> Dict[str, Any]:
        minimal_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(sbx_cfg.workdir),
        }
        if "PREFIX" in os.environ:
            minimal_env["PREFIX"] = os.environ["PREFIX"]
        if "TMPDIR" in os.environ:
            minimal_env["TMPDIR"] = os.environ["TMPDIR"]

        try:
            result = subprocess.run(
                command,
                shell=True,
                executable=shell_bin,
                cwd=str(sbx_cfg.workdir),
                env=minimal_env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return {
                "command": command,
                "target": sbx_cfg.target,
                "workdir": str(sbx_cfg.workdir),
                "isolation": "restricted",
                "exit_code": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
        except subprocess.TimeoutExpired as exc:
            return {
                "command": command,
                "target": sbx_cfg.target,
                "workdir": str(sbx_cfg.workdir),
                "isolation": "restricted",
                "exit_code": -1,
                "stdout": (exc.stdout or "") if isinstance(exc.stdout, str) else "",
                "stderr": (exc.stderr or "") if isinstance(exc.stderr, str) else "",
                "error": f"Tiempo límite de ejecución agotado ({timeout} segundos).",
            }

    def execute(self, **kwargs) -> Dict[str, Any]:
        command = str(kwargs.get("command", "")).strip()
        target = str(kwargs.get("target") or "workspace").strip().lower()

        if not command:
            raise ValueError("El comando bash no puede estar vacío.")

        sbx_cfg = self.get_env().get_sandbox_config(target)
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

        shell_bin = _find_shell()
        mode = sbx_cfg.mode
        bwrap_path = shutil.which("bwrap")

        if mode == "restricted":
            return self._run_restricted(shell_bin, command, sbx_cfg, timeout)

        if bwrap_path and _is_bwrap_usable(bwrap_path):
            return self._run_bwrap(bwrap_path, shell_bin, command, sbx_cfg, timeout)

        if mode == "bwrap" or sbx_cfg.require_bwrap:
            raise ToolExecutionError(
                "Bubblewrap (bwrap) no está instalado o no tiene permisos de namespaces en este entorno. "
                "Instala 'bubblewrap' o configura environment.sandbox.mode='restricted' (ej. en Termux)."
            )

        return self._run_restricted(shell_bin, command, sbx_cfg, timeout)
