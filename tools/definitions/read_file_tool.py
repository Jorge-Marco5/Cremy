import os
from pathlib import Path
from typing import Any, Dict
from tools.base import BaseTool, ToolExecutionError, _active_tool_env


class ReadFileTool(BaseTool):
    name = "read_file"
    aliases = ["read", "cat"]
    primary_arg = "file_path"
    description = "Lee el contenido de un archivo de texto en el sistema de archivos local."
    parameters = {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Ruta relativa dentro del entorno elegido ('workspace' o 'project')."
            },
            "scope": {
                "type": "string",
                "enum": ["workspace", "project"],
                "description": "Entorno donde buscar el archivo ('workspace' para archivos de la conversación, 'project' para el proyecto del usuario)."
            },
            "max_lines": {
                "type": "integer",
                "description": "Número máximo de líneas a leer (por defecto 200)."
            }
        },
        "required": ["file_path"]
    }
    require_confirmation = True
    enabled_by_default = False

    def execute(self, **kwargs) -> Dict[str, Any]:
        file_path_str = str(kwargs.get("file_path", "")).strip()
        scope = kwargs.get("scope")
        max_lines = kwargs.get("max_lines") or 200

        if not file_path_str:
            raise ValueError("Debes proporcionar una ruta de archivo válida.")

        from core.environment import env_manager

        explicit_env = _active_tool_env.get()
        has_env = explicit_env is not None or env_manager.has_active_environment()
        resolved_scope = None

        if scope is not None or has_env:
            env = self.get_env()
            resolved_scope = str(scope).strip().lower() if scope else ("project" if env.project_dir else "workspace")
            target_path = env.resolve_path(resolved_scope, file_path_str, allow_missing=False)
            max_bytes = env.rules.max_file_size_bytes
        else:
            from core.environment import EnvironmentRules
            target_path = Path(file_path_str).expanduser().resolve()
            if not target_path.exists():
                raise FileNotFoundError(f"El archivo '{file_path_str}' no existe.")
            max_bytes = EnvironmentRules.from_config().max_file_size_bytes

        if not target_path.is_file():
            raise ValueError(f"'{file_path_str}' no es un archivo regular.")

        file_size = target_path.stat().st_size
        if file_size > max_bytes:
            raise ToolExecutionError(
                f"El archivo '{file_path_str}' excede el límite máximo permitido ({max_bytes} bytes)."
            )

        lines = []
        truncated = False
        with open(target_path, "r", encoding="utf-8", errors="replace") as f:
            for idx, line in enumerate(f):
                if idx >= max_lines:
                    truncated = True
                    break
                lines.append(line)

        result: Dict[str, Any] = {
            "file_path": str(target_path),
            "lines_read": len(lines),
            "truncated": truncated,
            "content": "".join(lines)
        }
        if resolved_scope:
            result["scope"] = resolved_scope
        return result
