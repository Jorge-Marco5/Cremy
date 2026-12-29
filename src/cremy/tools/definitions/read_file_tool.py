import os
from pathlib import Path
from typing import Any, Dict
from cremy.tools.base import BaseTool, ToolExecutionError, _active_tool_env


class ReadFileTool(BaseTool):
    name = "read_file"
    aliases = ["read", "cat"]
    primary_arg = "file_path"
    read_only = True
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
            "start_line": {
                "type": "integer",
                "minimum": 1,
                "default": 1,
                "description": "Línea inicial desde donde leer (inicia en 1)."
            },
            "max_lines": {
                "type": "integer",
                "minimum": 1,
                "default": 200,
                "description": "Número máximo de líneas a leer (por defecto 200)."
            },
            "include_line_numbers": {
                "type": "boolean",
                "default": False,
                "description": "Si es true, antepone el número de línea a cada línea devuelta para facilitar ediciones."
            }
        },
        "required": ["file_path"]
    }
    require_confirmation = False
    enabled_by_default = True

    def execute(self, **kwargs) -> Dict[str, Any]:
        file_path_str = str(kwargs.get("file_path", "")).strip()
        scope = kwargs.get("scope")
        start_line = kwargs.get("start_line")
        max_lines = kwargs.get("max_lines")
        include_line_numbers = bool(kwargs.get("include_line_numbers", False))

        if not file_path_str:
            raise ValueError("Debes proporcionar una ruta de archivo válida.")

        start_line = 1 if start_line is None else int(start_line)
        max_lines = 200 if max_lines is None else int(max_lines)
        if start_line < 1:
            raise ValueError("start_line debe ser mayor o igual a 1.")
        if max_lines < 1:
            raise ValueError("max_lines debe ser mayor o igual a 1.")

        from cremy.core.environment import env_manager

        explicit_env = _active_tool_env.get()
        has_env = explicit_env is not None or env_manager.has_active_environment()
        resolved_scope = None

        if scope is not None or has_env:
            env = self.get_env()
            resolved_scope = str(scope).strip().lower() if scope else ("project" if env.project_dir else "workspace")
            target_path = env.resolve_path(resolved_scope, file_path_str, allow_missing=False)
            max_bytes = env.rules.max_file_size_bytes
        else:
            from cremy.core.environment import EnvironmentRules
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

        selected_lines = []
        total_lines = 0
        truncated = False
        end_line = start_line - 1

        with open(target_path, "r", encoding="utf-8", errors="replace") as f:
            for line_num, line in enumerate(f, start=1):
                total_lines = line_num
                if line_num < start_line:
                    continue
                if len(selected_lines) >= max_lines:
                    truncated = True
                    continue
                if include_line_numbers:
                    selected_lines.append(f"{line_num}: {line}")
                else:
                    selected_lines.append(line)
                end_line = line_num

        result: Dict[str, Any] = {
            "file_path": str(target_path),
            "start_line": start_line,
            "end_line": end_line if selected_lines else start_line - 1,
            "total_lines": total_lines,
            "lines_read": len(selected_lines),
            "truncated": truncated,
            "content": "".join(selected_lines)
        }
        if resolved_scope:
            result["scope"] = resolved_scope
        return result
