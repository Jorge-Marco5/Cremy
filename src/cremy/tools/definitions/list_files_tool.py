from pathlib import Path
from typing import Any, Dict, List
from cremy.tools.base import BaseTool, ToolExecutionError


class ListFilesTool(BaseTool):
    name = "list_files"
    aliases = ["ls", "tree"]
    primary_arg = "path"
    read_only = True
    description = (
        "Lista los archivos y subdirectorios dentro del entorno 'workspace' o 'project', "
        "respetando las reglas de seguridad configuradas."
    )
    parameters = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "default": ".",
                "description": "Subdirectorio relativo a listar dentro del entorno (por defecto '.' la raíz)."
            },
            "scope": {
                "type": "string",
                "enum": ["workspace", "project"],
                "description": "Entorno a explorar ('workspace' o 'project'). Por defecto usa 'project' si hay uno vinculado, o 'workspace'."
            },
            "max_depth": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5,
                "default": 2,
                "description": "Profundidad máxima de subdirectorios a recorrer (1 a 5, por defecto 2)."
            },
            "max_entries": {
                "type": "integer",
                "minimum": 1,
                "maximum": 500,
                "default": 100,
                "description": "Cantidad máxima de entradas a devolver (por defecto 100)."
            }
        },
        "required": []
    }
    require_confirmation = False
    enabled_by_default = True

    def execute(self, **kwargs) -> Dict[str, Any]:
        env = self.get_env()
        scope_arg = kwargs.get("scope")
        resolved_scope = (
            str(scope_arg).strip().lower()
            if scope_arg
            else ("project" if env.project_dir else "workspace")
        )
        rel_dir = str(kwargs.get("path") or ".").strip() or "."
        max_depth = kwargs.get("max_depth")
        max_entries = kwargs.get("max_entries")

        max_depth = 2 if max_depth is None else int(max_depth)
        max_entries = 100 if max_entries is None else int(max_entries)
        if max_depth < 1 or max_depth > 5:
            raise ValueError("max_depth debe estar entre 1 y 5.")
        if max_entries < 1 or max_entries > 500:
            raise ValueError("max_entries debe estar entre 1 y 500.")

        target_dir = env.resolve_path(resolved_scope, rel_dir, allow_missing=False)
        if not target_dir.is_dir():
            raise ToolExecutionError(f"'{rel_dir}' no es un directorio en '{resolved_scope}'.")

        root_dir = env.get_root(resolved_scope)
        entries: List[Dict[str, Any]] = []
        truncated = False

        def _walk(current: Path, depth: int) -> None:
            nonlocal truncated
            if depth > max_depth or truncated:
                return
            try:
                children = sorted(
                    current.iterdir(),
                    key=lambda p: (not p.is_dir(), p.name.lower()),
                )
            except PermissionError:
                return

            for child in children:
                if len(entries) >= max_entries:
                    truncated = True
                    return

                try:
                    resolved_child = child.resolve()
                except OSError:
                    continue

                if not resolved_child.is_relative_to(root_dir):
                    continue

                rel_from_root = resolved_child.relative_to(root_dir)
                if resolved_scope == "project" and env._is_blocked_in_project(rel_from_root):
                    continue

                is_dir = child.is_dir()
                entry: Dict[str, Any] = {
                    "path": rel_from_root.as_posix(),
                    "type": "dir" if is_dir else "file",
                }
                if not is_dir:
                    try:
                        entry["size_bytes"] = child.stat().st_size
                    except OSError:
                        entry["size_bytes"] = None
                entries.append(entry)

                if is_dir and depth < max_depth:
                    _walk(child, depth + 1)

        _walk(target_dir, 1)

        return {
            "scope": resolved_scope,
            "path": target_dir.relative_to(root_dir).as_posix(),
            "entries": entries,
            "total_returned": len(entries),
            "truncated": truncated,
        }
