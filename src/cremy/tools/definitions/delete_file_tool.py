from typing import Any, Dict
from cremy.tools.base import BaseTool, ToolExecutionError


class DeleteFileTool(BaseTool):
    name = "delete_file"
    aliases = ["rm", "del"]
    primary_arg = "file_path"
    description = (
        "Elimina un archivo regular dentro del entorno 'workspace' (por defecto) o 'project'. "
        "No elimina directorios para prevenir borrados recursivos accidentales."
    )
    parameters = {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Ruta relativa del archivo a eliminar dentro del entorno."
            },
            "scope": {
                "type": "string",
                "enum": ["workspace", "project"],
                "default": "workspace",
                "description": "Entorno donde se encuentra el archivo ('workspace' por defecto o 'project')."
            }
        },
        "required": ["file_path"]
    }
    require_confirmation = True
    enabled_by_default = True

    def execute(self, **kwargs) -> Dict[str, Any]:
        file_path_str = str(kwargs.get("file_path", "")).strip()
        scope = str(kwargs.get("scope") or "workspace").strip().lower()

        if not file_path_str:
            raise ValueError("Debes proporcionar una ruta de archivo válida.")

        env = self.get_env()
        target_path = env.resolve_path(scope, file_path_str, allow_missing=False)
        root_dir = env.get_root(scope)

        if target_path.is_dir():
            raise ToolExecutionError(
                f"'{file_path_str}' es un directorio. 'delete_file' solo elimina archivos individuales."
            )

        rel_path = target_path.relative_to(root_dir).as_posix()
        target_path.unlink()

        return {
            "scope": scope,
            "file_path": str(target_path),
            "relative_path": rel_path,
            "deleted": True,
        }
