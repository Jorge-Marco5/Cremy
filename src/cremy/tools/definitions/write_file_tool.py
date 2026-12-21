from typing import Any, Dict
from cremy.tools.base import BaseTool, ToolExecutionError


class WriteFileTool(BaseTool):
    name = "write_file"
    aliases = ["write"]
    primary_arg = "file_path"
    description = (
        "Crea o sobrescribe un archivo de texto dentro del entorno 'workspace' (por defecto) o 'project'. "
        "Crea automáticamente los directorios padre si no existen."
    )
    parameters = {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Ruta relativa del archivo a crear o sobrescribir dentro del entorno."
            },
            "content": {
                "type": "string",
                "description": "Contenido completo de texto UTF-8 que se escribirá en el archivo."
            },
            "scope": {
                "type": "string",
                "enum": ["workspace", "project"],
                "default": "workspace",
                "description": "Entorno destino ('workspace' por defecto para borradores/planeación, o 'project' para el proyecto del usuario)."
            },
            "overwrite": {
                "type": "boolean",
                "default": False,
                "description": "Si es false (por defecto), falla si el archivo ya existe para evitar sobrescrituras accidentales."
            }
        },
        "required": ["file_path", "content"]
    }
    require_confirmation = True
    enabled_by_default = True

    def execute(self, **kwargs) -> Dict[str, Any]:
        file_path_str = str(kwargs.get("file_path", "")).strip()
        content = kwargs.get("content")
        scope = str(kwargs.get("scope") or "workspace").strip().lower()
        overwrite = bool(kwargs.get("overwrite", False))

        if not file_path_str:
            raise ValueError("Debes proporcionar una ruta de archivo válida.")
        if content is None or not isinstance(content, str):
            raise ValueError("Debes proporcionar un contenido de texto válido en 'content'.")

        env = self.get_env()
        encoded = content.encode("utf-8")
        if len(encoded) > env.rules.max_file_size_bytes:
            raise ToolExecutionError(
                f"El contenido ({len(encoded)} bytes) excede el límite máximo permitido "
                f"({env.rules.max_file_size_bytes} bytes)."
            )

        target_path = env.resolve_path(scope, file_path_str, allow_missing=True)
        root_dir = env.get_root(scope)

        if target_path.exists():
            if target_path.is_dir():
                raise ToolExecutionError(f"'{file_path_str}' es un directorio, no un archivo.")
            if not overwrite:
                raise ToolExecutionError(
                    f"El archivo '{file_path_str}' ya existe en '{scope}'. "
                    "Usa 'edit_file' para modificarlo o pasa overwrite=true para sobrescribirlo."
                )

        existed = target_path.exists()
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(content, encoding="utf-8")

        return {
            "scope": scope,
            "file_path": str(target_path),
            "relative_path": target_path.relative_to(root_dir).as_posix(),
            "created": not existed,
            "bytes_written": len(encoded),
            "lines": content.count("\n") + (1 if content and not content.endswith("\n") else 0),
        }
