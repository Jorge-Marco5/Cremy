import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from cremy.tools.base import BaseTool, ToolExecutionError

_SENSITIVE_ENV_MARKERS = (
    "API_KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "AUTH",
)


def _build_sanitized_subprocess_env() -> Dict[str, str]:
    """Filtra variables de entorno sensibles antes de lanzar una custom tool aislada."""
    clean_env: Dict[str, str] = {}
    for key, val in os.environ.items():
        upper = key.upper()
        if any(marker in upper for marker in _SENSITIVE_ENV_MARKERS):
            continue
        clean_env[key] = val
    return clean_env


def resolve_venv_python(tool_dir: Path) -> str:
    """Resuelve el intérprete Python del entorno virtual propio de la tool si existe,
    o retorna sys.executable como respaldo multiplataforma (Windows, Linux, macOS, Termux).
    """
    if os.name == "nt":
        candidates = [
            tool_dir / ".venv" / "Scripts" / "python.exe",
            tool_dir / "venv" / "Scripts" / "python.exe",
        ]
    else:
        candidates = [
            tool_dir / ".venv" / "bin" / "python",
            tool_dir / ".venv" / "bin" / "python3",
            tool_dir / "venv" / "bin" / "python",
            tool_dir / "venv" / "bin" / "python3",
        ]

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)

    return sys.executable


class SubprocessTool(BaseTool):
    """Wrapper BaseTool para herramientas personalizadas aisladas (Nivel 2)
    definidas mediante un manifiesto tool.json y ejecutadas como subproceso JSON stdin/stdout.
    """

    source = "custom-subprocess"

    def __init__(
        self,
        *,
        name: str,
        description: str,
        command: List[str],
        tool_dir: Path,
        parameters: Optional[Dict[str, Any]] = None,
        aliases: Optional[List[str]] = None,
        primary_arg: Optional[str] = None,
        require_confirmation: bool = True,
        enabled_by_default: bool = True,
        timeout: float = 30.0,
        source_path: Optional[str] = None,
    ):
        self.name = name
        self.description = description
        self.command = list(command)
        self.tool_dir = Path(tool_dir).resolve()
        self.parameters = parameters or {
            "type": "object",
            "properties": {},
            "required": [],
        }
        self.aliases = list(aliases or [])
        self.primary_arg = primary_arg
        self.require_confirmation = bool(require_confirmation)
        self.enabled_by_default = bool(enabled_by_default)
        self.timeout = float(timeout)
        self.source = "custom-subprocess"
        self.source_path = source_path or str(self.tool_dir / "tool.json")

    @classmethod
    def from_manifest_file(cls, manifest_path: Path) -> "SubprocessTool":
        """Valida un archivo tool.json y construye una instancia de SubprocessTool."""
        manifest_path = Path(manifest_path).resolve()
        try:
            raw_text = manifest_path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except Exception as exc:
            raise ValueError(f"No se pudo leer/parsear '{manifest_path.name}': {exc}") from exc

        if not isinstance(data, dict):
            raise ValueError("El manifiesto tool.json debe ser un objeto JSON.")

        name = data.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("El manifiesto debe incluir un campo 'name' de texto no vacío.")

        description = data.get("description")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("El manifiesto debe incluir un campo 'description' de texto no vacío.")

        command = data.get("command")
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(part, str) and part.strip() for part in command)
        ):
            raise ValueError("El manifiesto debe incluir 'command' como lista no vacía de strings.")

        parameters = data.get("parameters")
        if parameters is not None and not isinstance(parameters, dict):
            raise ValueError("El campo 'parameters' del manifiesto debe ser un objeto JSON Schema.")

        aliases = data.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(a, str) for a in aliases):
            raise ValueError("El campo 'aliases' debe ser una lista de strings.")

        primary_arg = data.get("primary_arg")
        if primary_arg is not None and not isinstance(primary_arg, str):
            raise ValueError("El campo 'primary_arg' debe ser un string o null.")

        timeout = data.get("timeout", 30)
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
            raise ValueError("El campo 'timeout' debe ser un número positivo.")
        timeout = min(float(timeout), 300.0)

        return cls(
            name=name.strip(),
            description=description.strip(),
            command=command,
            tool_dir=manifest_path.parent,
            parameters=parameters,
            aliases=aliases,
            primary_arg=primary_arg,
            require_confirmation=bool(data.get("require_confirmation", True)),
            enabled_by_default=bool(data.get("enabled_by_default", True)),
            timeout=timeout,
            source_path=str(manifest_path),
        )

    def _build_argv(self) -> List[str]:
        venv_python = resolve_venv_python(self.tool_dir)
        argv: List[str] = []
        for token in self.command:
            replaced = token.replace("{venv_python}", venv_python).replace("{tool_dir}", str(self.tool_dir))
            argv.append(replaced)
        return argv

    def execute(self, **kwargs) -> Any:
        env = self.get_env()
        payload = {
            "arguments": kwargs,
            "environment": {
                "workspace_dir": str(env.workspace_dir),
                "project_dir": str(env.project_dir) if env.project_dir else None,
            },
        }
        stdin_json = json.dumps(payload, ensure_ascii=False, default=str)
        argv = self._build_argv()

        try:
            proc = subprocess.run(
                argv,
                input=stdin_json,
                cwd=str(self.tool_dir),
                env=_build_sanitized_subprocess_env(),
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise ToolExecutionError(
                f"La herramienta '{self.name}' excedió el tiempo límite de {self.timeout}s."
            ) from exc
        except FileNotFoundError as exc:
            raise ToolExecutionError(
                f"No se encontró el ejecutable '{argv[0]}' configurado para '{self.name}'."
            ) from exc
        except OSError as exc:
            raise ToolExecutionError(
                f"No se pudo iniciar el subproceso de '{self.name}': {exc}"
            ) from exc

        stdout_text = (proc.stdout or "").strip()
        stderr_text = (proc.stderr or "").strip()

        parsed_stdout: Optional[Any] = None
        if stdout_text:
            try:
                parsed_stdout = json.loads(stdout_text)
            except json.JSONDecodeError:
                parsed_stdout = None

        if proc.returncode != 0:
            if isinstance(parsed_stdout, dict) and parsed_stdout.get("error"):
                raise ToolExecutionError(str(parsed_stdout["error"]))
            detail = stderr_text or stdout_text or f"código de salida {proc.returncode}"
            raise ToolExecutionError(f"Error en '{self.name}': {detail}")

        if not stdout_text:
            return {"output": ""}

        if parsed_stdout is None:
            raise ToolExecutionError(
                f"La herramienta '{self.name}' devolvió una salida que no es JSON válido."
            )

        if isinstance(parsed_stdout, dict):
            if parsed_stdout.get("error"):
                raise ToolExecutionError(str(parsed_stdout["error"]))
            if "result" in parsed_stdout:
                return parsed_stdout["result"]

        return parsed_stdout
