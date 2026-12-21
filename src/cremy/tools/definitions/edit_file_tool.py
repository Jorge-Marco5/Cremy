from typing import Any, Dict
from cremy.tools.base import BaseTool, ToolExecutionError


class EditFileTool(BaseTool):
    name = "edit_file"
    aliases = ["edit"]
    primary_arg = "file_path"
    description = (
        "Edita un archivo existente reemplazando un bloque de texto exacto por otro "
        "dentro del entorno 'workspace' o 'project'."
    )
    parameters = {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Ruta relativa del archivo existente a modificar."
            },
            "target_block": {
                "type": "string",
                "description": "Fragmento exacto existente en el archivo (respetando espacios, indentación y saltos de línea)."
            },
            "replacement_block": {
                "type": "string",
                "description": "Nuevo bloque de texto que reemplazará a target_block (puede ser cadena vacía para eliminar)."
            },
            "scope": {
                "type": "string",
                "enum": ["workspace", "project"],
                "description": "Entorno donde se encuentra el archivo ('workspace' o 'project'). Por defecto 'project' si hay uno vinculado, o 'workspace'."
            },
            "replace_all": {
                "type": "boolean",
                "default": False,
                "description": "Si es true, reemplaza todas las apariciones de target_block. Si es false (por defecto), exige una coincidencia única."
            }
        },
        "required": ["file_path", "target_block", "replacement_block"]
    }
    require_confirmation = True
    enabled_by_default = True

    def execute(self, **kwargs) -> Dict[str, Any]:
        file_path_str = str(kwargs.get("file_path", "")).strip()
        target_block = kwargs.get("target_block")
        replacement_block = kwargs.get("replacement_block")
        scope_arg = kwargs.get("scope")
        replace_all = bool(kwargs.get("replace_all", False))

        if not file_path_str:
            raise ValueError("Debes proporcionar una ruta de archivo válida.")
        if not isinstance(target_block, str) or target_block == "":
            raise ValueError("target_block debe ser una cadena de texto no vacía.")
        if not isinstance(replacement_block, str):
            raise ValueError("replacement_block debe ser una cadena de texto.")

        env = self.get_env()
        resolved_scope = (
            str(scope_arg).strip().lower()
            if scope_arg
            else ("project" if env.project_dir else "workspace")
        )

        target_path = env.resolve_path(resolved_scope, file_path_str, allow_missing=False)
        root_dir = env.get_root(resolved_scope)

        if not target_path.is_file():
            raise ToolExecutionError(f"'{file_path_str}' no es un archivo regular.")

        if target_path.stat().st_size > env.rules.max_file_size_bytes:
            raise ToolExecutionError(
                f"El archivo '{file_path_str}' excede el límite máximo permitido "
                f"({env.rules.max_file_size_bytes} bytes)."
            )

        with open(target_path, "r", encoding="utf-8", newline="") as f:
            raw_content = f.read()
        uses_crlf = "\r\n" in raw_content

        normalized_content = raw_content.replace("\r\n", "\n")
        normalized_target = target_block.replace("\r\n", "\n")
        normalized_replacement = replacement_block.replace("\r\n", "\n")

        occurrences = normalized_content.count(normalized_target)
        if occurrences == 0:
            raise ToolExecutionError(
                "No se encontró el bloque exacto en el archivo. "
                "Lee el archivo nuevamente con 'read_file' para verificar espacios, indentación y líneas."
            )

        if occurrences > 1 and not replace_all:
            raise ToolExecutionError(
                f"El bloque aparece {occurrences} veces en el archivo. "
                "Incluye más líneas de contexto alrededor para que sea único o usa replace_all=true."
            )

        if replace_all:
            new_content = normalized_content.replace(normalized_target, normalized_replacement)
            replacements_made = occurrences
        else:
            new_content = normalized_content.replace(normalized_target, normalized_replacement, 1)
            replacements_made = 1

        if uses_crlf:
            new_content = new_content.replace("\n", "\r\n")

        encoded = new_content.encode("utf-8")
        if len(encoded) > env.rules.max_file_size_bytes:
            raise ToolExecutionError(
                f"El archivo resultante ({len(encoded)} bytes) excede el límite máximo permitido "
                f"({env.rules.max_file_size_bytes} bytes)."
            )

        with open(target_path, "w", encoding="utf-8", newline="") as f:
            f.write(new_content)

        return {
            "scope": resolved_scope,
            "file_path": str(target_path),
            "relative_path": target_path.relative_to(root_dir).as_posix(),
            "replacements": replacements_made,
            "bytes_written": len(encoded),
        }
