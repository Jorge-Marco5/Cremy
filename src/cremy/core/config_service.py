import json
import os
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from cremy.core import paths
from cremy.core.config_schema import (
    DEFAULT_ENVIRONMENT_CONFIG,
    DEFAULT_SYSTEM_PROMPT,
    DEFAULT_TOOLS_CONFIG,
    InstructionLayer,
    ResolvedConfig,
    SCHEMA_VERSION,
    SecurityWarning,
    get_default_settings,
    get_default_value_for_key,
    is_valid_setting_key,
    merge_settings_layer,
    normalize_settings,
    set_nested_value,
    unset_nested_value,
    validate_and_coerce_setting,
)


def _read_json_file(file_path: Path) -> Optional[Dict[str, Any]]:
    try:
        if not file_path.is_file():
            return None
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_json_file(file_path: Path, data: Dict[str, Any]) -> None:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(file_path.parent),
            prefix=f".{file_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            json.dump(data, tmp_file, indent=4, ensure_ascii=False)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, file_path)
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def _stat_signature(file_path: Path) -> Tuple[str, Optional[int], Optional[int]]:
    try:
        st = file_path.stat()
        return (str(file_path), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(file_path), None, None)


class ConfigService:
    """Servicio central de configuración por capas, comportamiento Markdown y estado/caché.

    Precedencia de settings (menor -> mayor):
      1. Defaults integrados
      2. Global (~/.config/cremy/settings.json)
      3. Proyecto (<project>/.cremy/settings.json)
      4. Proyecto Local (<project>/.cremy/settings.local.json)
      5. Workspace de conversación (<workspace>/.cremy/settings.json)
      6. Overrides de CLI / Sesión
    """

    def __init__(
        self,
        *,
        config_dir: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        cache_dir: Optional[Path] = None,
        legacy_config_file: Optional[Path] = None,
    ):
        self._config_dir = Path(config_dir) if config_dir is not None else None
        self._data_dir = Path(data_dir) if data_dir is not None else None
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._legacy_config_file = Path(legacy_config_file) if legacy_config_file is not None else None
        self._resolve_cache: Dict[
            Tuple[Optional[str], Optional[str]],
            Tuple[Tuple[Tuple[str, Optional[int], Optional[int]], ...], ResolvedConfig],
        ] = {}

    def invalidate_cache(self) -> None:
        """Limpia la caché en memoria de resoluciones de configuración."""
        self._resolve_cache.clear()

    @property
    def config_dir(self) -> Path:
        return self._config_dir if self._config_dir is not None else paths.CONFIG_DIR

    @property
    def data_dir(self) -> Path:
        return self._data_dir if self._data_dir is not None else paths.DATA_DIR

    @property
    def state_dir(self) -> Path:
        return self.data_dir / "state"

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir if self._cache_dir is not None else paths.CACHE_DIR

    @property
    def settings_file(self) -> Path:
        return self.config_dir / "settings.json"

    @property
    def legacy_config_file(self) -> Path:
        if self._legacy_config_file is not None:
            return self._legacy_config_file
        return self.config_dir / "config.json"

    @property
    def global_instructions_file(self) -> Path:
        return self.config_dir / "AGENTS.md"

    @property
    def usage_file(self) -> Path:
        return self.state_dir / "usage.json"

    @property
    def trusted_projects_file(self) -> Path:
        return self.state_dir / "trusted_projects.json"

    @property
    def models_cache_file(self) -> Path:
        return self.cache_dir / "models.json"

    def ensure_dirs(self) -> None:
        for d in (self.config_dir, self.state_dir, self.cache_dir):
            d.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Migración no destructiva desde config.json legacy
    # ------------------------------------------------------------------

    def migrate_from_legacy_config(self) -> Dict[str, bool]:
        """Migra de forma no destructiva e idempotente config.json hacia:
        - settings.json (configuración estructurada)
        - AGENTS.md (system_prompt global)
        - state/usage.json (estadísticas de uso)
        - cache/models.json (caché de modelos Ollama)
        """
        result = {"settings": False, "instructions": False, "models": False, "usage": False}

        legacy_raw = _read_json_file(self.legacy_config_file)
        if not legacy_raw:
            return result

        self.ensure_dirs()

        if not self.settings_file.exists():
            migrated_settings = get_default_settings()
            sources: Dict[str, str] = {}
            migrated_settings = merge_settings_layer(
                migrated_settings,
                legacy_raw,
                "legacy",
                sources,
                restrict_security=False,
            )
            migrated_settings["version"] = SCHEMA_VERSION
            _write_json_file(self.settings_file, migrated_settings)
            result["settings"] = True

        sys_prompt = legacy_raw.get("system_prompt")
        if (
            isinstance(sys_prompt, str)
            and sys_prompt.strip()
            and not self._find_existing_global_instructions_file()
        ):
            self.write_global_instructions(sys_prompt.strip())
            result["instructions"] = True

        models_data = legacy_raw.get("models")
        if isinstance(models_data, dict) and models_data and not self.models_cache_file.exists():
            _write_json_file(self.models_cache_file, models_data)
            result["models"] = True

        usage_data = legacy_raw.get("usage")
        if isinstance(usage_data, dict) and usage_data and not self.usage_file.exists():
            _write_json_file(self.usage_file, usage_data)
            result["usage"] = True

        return result

    def ensure_initialized(self) -> Dict[str, bool]:
        """Asegura directorios, ejecuta migración legacy si corresponde y crea archivos base."""
        self.ensure_dirs()
        migrated = self.migrate_from_legacy_config()

        if not self.settings_file.exists():
            _write_json_file(self.settings_file, get_default_settings())

        if not self._find_existing_global_instructions_file():
            self.write_global_instructions(DEFAULT_SYSTEM_PROMPT)

        return migrated

    # ------------------------------------------------------------------
    # Lectura / escritura de settings por ámbito
    # ------------------------------------------------------------------

    def _resolve_scope_settings_path(
        self,
        scope: str,
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
    ) -> Path:
        clean_scope = scope.strip().lower()
        if clean_scope == "global":
            return self.settings_file
        if clean_scope == "project":
            if project_dir is None:
                raise ValueError("Se requiere 'project_dir' para el ámbito 'project'.")
            return paths.get_project_settings_files(Path(project_dir))[0]
        if clean_scope == "project_local":
            if project_dir is None:
                raise ValueError("Se requiere 'project_dir' para el ámbito 'project_local'.")
            return paths.get_project_settings_files(Path(project_dir))[1]
        if clean_scope == "workspace":
            if workspace_dir is None:
                raise ValueError("Se requiere 'workspace_dir' para el ámbito 'workspace'.")
            return paths.get_workspace_settings_file(Path(workspace_dir))
        raise ValueError(f"Ámbito de configuración inválido: '{scope}'.")

    def read_scope_settings(
        self,
        scope: str = "global",
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        if scope == "global" and not self.settings_file.exists() and self.legacy_config_file.is_file():
            self.migrate_from_legacy_config()
        target = self._resolve_scope_settings_path(
            scope, project_dir=project_dir, workspace_dir=workspace_dir
        )
        raw = _read_json_file(target)
        return normalize_settings(raw) if raw else {}

    def write_scope_settings(
        self,
        data: Dict[str, Any],
        scope: str = "global",
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
    ) -> Path:
        target = self._resolve_scope_settings_path(
            scope, project_dir=project_dir, workspace_dir=workspace_dir
        )
        _write_json_file(target, data)
        self.invalidate_cache()
        return target

    def update_scope_setting(
        self,
        key: str,
        value: Any,
        scope: str = "global",
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        if scope == "global":
            self.ensure_initialized()
        current = self.read_scope_settings(
            scope, project_dir=project_dir, workspace_dir=workspace_dir
        )
        if scope == "global" and not current:
            current = get_default_settings()
        target_key = "tools" if key == "tools_config" else key
        current[target_key] = value
        self.write_scope_settings(
            current, scope=scope, project_dir=project_dir, workspace_dir=workspace_dir
        )
        return current

    def set_setting(
        self,
        dot_key: str,
        raw_value: Any,
        scope: str = "global",
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
    ) -> Tuple[Path, Any]:
        """Valida, coerciona y persiste una clave dot-path en el ámbito especificado."""
        clean_key = (dot_key or "").strip()
        coerced_value = validate_and_coerce_setting(clean_key, raw_value)
        clean_scope = scope.strip().lower()

        if clean_scope == "global":
            self.ensure_initialized()

        current = self.read_scope_settings(
            clean_scope, project_dir=project_dir, workspace_dir=workspace_dir
        )
        if clean_scope == "global" and not current:
            current = get_default_settings()
        elif not current:
            current = {"version": SCHEMA_VERSION}

        updated = set_nested_value(current, clean_key, coerced_value)
        updated.setdefault("version", SCHEMA_VERSION)
        target_path = self.write_scope_settings(
            updated, scope=clean_scope, project_dir=project_dir, workspace_dir=workspace_dir
        )
        return target_path, coerced_value

    def unset_setting(
        self,
        dot_key: str,
        scope: str = "global",
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
    ) -> Tuple[Path, bool]:
        """Elimina un override en el ámbito especificado (o restablece a default en 'global')."""
        clean_key = (dot_key or "").strip()
        if not is_valid_setting_key(clean_key):
            raise ValueError(f"Clave de configuración desconocida o no editable: '{dot_key}'.")

        clean_scope = scope.strip().lower()
        target_path = self._resolve_scope_settings_path(
            clean_scope, project_dir=project_dir, workspace_dir=workspace_dir
        )

        if clean_scope == "global":
            self.ensure_initialized()
            current = self.read_scope_settings("global") or get_default_settings()
            has_default, default_val = get_default_value_for_key(clean_key)
            if has_default:
                updated = set_nested_value(current, clean_key, default_val)
                updated.setdefault("version", SCHEMA_VERSION)
                self.write_scope_settings(updated, scope="global")
                return target_path, True
            updated, removed = unset_nested_value(current, clean_key)
            if removed:
                updated.setdefault("version", SCHEMA_VERSION)
                self.write_scope_settings(updated, scope="global")
            return target_path, removed

        current = self.read_scope_settings(
            clean_scope, project_dir=project_dir, workspace_dir=workspace_dir
        )
        if not current:
            return target_path, False

        updated, removed = unset_nested_value(current, clean_key)
        if removed:
            updated.setdefault("version", SCHEMA_VERSION)
            self.write_scope_settings(
                updated, scope=clean_scope, project_dir=project_dir, workspace_dir=workspace_dir
            )
        return target_path, removed

    def init_scope(
        self,
        scope: str = "project",
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
    ) -> List[Path]:
        """Inicializa archivos plantilla (settings.json y AGENTS.md) en el ámbito elegido."""
        clean_scope = scope.strip().lower()
        created: List[Path] = []

        if clean_scope == "global":
            self.ensure_dirs()
            if not self.settings_file.exists():
                _write_json_file(self.settings_file, get_default_settings())
                created.append(self.settings_file)
            if not self._find_existing_global_instructions_file():
                self.write_global_instructions(DEFAULT_SYSTEM_PROMPT)
                created.append(self.global_instructions_file)
            return created

        if clean_scope == "project":
            if project_dir is None:
                raise ValueError("Se requiere una ruta de proyecto para inicializar el ámbito 'project'.")
            root = Path(project_dir).expanduser().resolve()
            if not root.exists() or not root.is_dir():
                raise FileNotFoundError(f"El directorio de proyecto '{project_dir}' no existe.")
            proj_settings, _ = paths.get_project_settings_files(root)
            if not proj_settings.exists():
                template = {
                    "version": SCHEMA_VERSION,
                    "options": {},
                    "tools": {},
                    "environment": {
                        "blocked_project_patterns": [],
                    },
                }
                _write_json_file(proj_settings, template)
                created.append(proj_settings)
            agents_md = root / "AGENTS.md"
            if not agents_md.exists() and not (root / "CREMY.md").exists():
                agents_md.write_text(
                    "# Instrucciones del Proyecto\n\n"
                    "Describe aquí convenciones de código, arquitectura, comandos de test y reglas para el agente.\n",
                    encoding="utf-8",
                )
                created.append(agents_md)
            return created

        if clean_scope == "workspace":
            if workspace_dir is None:
                raise ValueError("Se requiere una ruta de workspace para inicializar el ámbito 'workspace'.")
            ws_settings = paths.get_workspace_settings_file(Path(workspace_dir))
            if not ws_settings.exists():
                _write_json_file(ws_settings, {"version": SCHEMA_VERSION, "options": {}})
                created.append(ws_settings)
            ws_agents = paths.get_workspace_config_dir(Path(workspace_dir)) / "AGENTS.md"
            if not ws_agents.exists():
                ws_agents.write_text(
                    "# Notas e Instrucciones del Workspace\n\n"
                    "Instrucciones específicas para esta conversación.\n",
                    encoding="utf-8",
                )
                created.append(ws_agents)
            return created

        raise ValueError(f"Ámbito inválido '{scope}'. Usa 'global', 'project' o 'workspace'.")

    # ------------------------------------------------------------------
    # Comportamiento del agente (Markdown AGENTS.md / CREMY.md)
    # ------------------------------------------------------------------

    def _find_existing_global_instructions_file(self) -> Optional[Path]:
        for name in paths.GLOBAL_INSTRUCTION_CANDIDATES:
            candidate = self.config_dir / name
            if candidate.is_file():
                return candidate
        return None

    def get_global_instructions(self) -> str:
        if not self._find_existing_global_instructions_file() and self.legacy_config_file.is_file():
            self.migrate_from_legacy_config()
        existing = self._find_existing_global_instructions_file()
        if existing is not None:
            try:
                content = existing.read_text(encoding="utf-8").strip()
                if content:
                    return content
            except OSError:
                pass
        return DEFAULT_SYSTEM_PROMPT

    def write_global_instructions(self, text: str) -> Path:
        self.ensure_dirs()
        target = self._find_existing_global_instructions_file() or self.global_instructions_file
        clean = (text or "").strip()
        target.write_text((clean + "\n") if clean else "", encoding="utf-8")
        self.invalidate_cache()
        return target

    def resolve_instructions(
        self,
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
    ) -> List[InstructionLayer]:
        """Recopila en orden jerárquico todas las capas Markdown de comportamiento del agente."""
        layers: List[InstructionLayer] = []
        seen_realpaths = set()

        # 1. Global
        if not self._find_existing_global_instructions_file() and self.legacy_config_file.is_file():
            self.migrate_from_legacy_config()
        global_file = self._find_existing_global_instructions_file()
        if global_file is not None:
            try:
                content = global_file.read_text(encoding="utf-8").strip()
                if content:
                    layers.append(InstructionLayer(scope="global", path=global_file, content=content))
                    seen_realpaths.add(global_file.resolve())
            except OSError:
                pass
        else:
            layers.append(InstructionLayer(scope="default", path=None, content=DEFAULT_SYSTEM_PROMPT))

        # 2. Proyecto (AGENTS.md, CREMY.md, .cremy/instructions.md)
        if project_dir is not None:
            for candidate in paths.get_project_instruction_files(Path(project_dir)):
                if not candidate.is_file():
                    continue
                real = candidate.resolve()
                if real in seen_realpaths:
                    continue
                try:
                    content = candidate.read_text(encoding="utf-8").strip()
                    if content:
                        layers.append(InstructionLayer(scope="project", path=candidate, content=content))
                        seen_realpaths.add(real)
                except OSError:
                    continue

        # 3. Workspace (.cremy/AGENTS.md, .cremy/instructions.md)
        if workspace_dir is not None:
            for candidate in paths.get_workspace_instruction_files(Path(workspace_dir)):
                if not candidate.is_file():
                    continue
                real = candidate.resolve()
                if real in seen_realpaths:
                    continue
                try:
                    content = candidate.read_text(encoding="utf-8").strip()
                    if content:
                        layers.append(InstructionLayer(scope="workspace", path=candidate, content=content))
                        seen_realpaths.add(real)
                except OSError:
                    continue

        return layers

    def compose_system_prompt(
        self,
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
        env_block: Optional[str] = None,
    ) -> str:
        """Compone el system prompt final combinando las capas Markdown y el bloque de entorno."""
        layers = self.resolve_instructions(project_dir=project_dir, workspace_dir=workspace_dir)
        parts: List[str] = []

        for layer in layers:
            if layer.scope in ("default", "global"):
                parts.append(layer.content)
            elif layer.scope == "project":
                label = layer.path.name if layer.path else "project"
                parts.append(f"[Instrucciones del proyecto ({label})]\n{layer.content}")
            elif layer.scope == "workspace":
                label = layer.path.name if layer.path else "workspace"
                parts.append(f"[Instrucciones del workspace ({label})]\n{layer.content}")

        if env_block and env_block.strip():
            parts.append(env_block.strip())

        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # Resolución jerárquica de configuración
    # ------------------------------------------------------------------

    def _collect_resolve_signature(
        self,
        project_dir: Optional[Path],
        workspace_dir: Optional[Path],
    ) -> Tuple[Tuple[str, Optional[int], Optional[int]], ...]:
        watch_paths: List[Path] = [
            self.settings_file,
            self.legacy_config_file,
            self.trusted_projects_file,
        ]
        for name in paths.GLOBAL_INSTRUCTION_CANDIDATES:
            watch_paths.append(self.config_dir / name)

        if project_dir is not None:
            proj_path = Path(project_dir).expanduser().resolve()
            proj_file, proj_local_file = paths.get_project_settings_files(proj_path)
            watch_paths.extend([proj_file, proj_local_file])
            watch_paths.extend(paths.get_project_instruction_files(proj_path))

        if workspace_dir is not None:
            ws_path = Path(workspace_dir).expanduser().resolve()
            watch_paths.append(paths.get_workspace_settings_file(ws_path))
            watch_paths.extend(paths.get_workspace_instruction_files(ws_path))

        return tuple(_stat_signature(p) for p in watch_paths)

    def resolve(
        self,
        *,
        project_dir: Optional[Path] = None,
        workspace_dir: Optional[Path] = None,
        cli_overrides: Optional[Dict[str, Any]] = None,
    ) -> ResolvedConfig:
        """Resuelve la configuración efectiva combinando todas las capas con trazabilidad y seguridad."""
        if not self.settings_file.exists() and self.legacy_config_file.is_file():
            self.migrate_from_legacy_config()

        cache_key = (
            str(Path(project_dir).expanduser().resolve()) if project_dir is not None else None,
            str(Path(workspace_dir).expanduser().resolve()) if workspace_dir is not None else None,
        )
        signature: Optional[Tuple[Tuple[str, Optional[int], Optional[int]], ...]] = None
        if not cli_overrides:
            signature = self._collect_resolve_signature(project_dir, workspace_dir)
            cached = self._resolve_cache.get(cache_key)
            if cached is not None and cached[0] == signature:
                return deepcopy(cached[1])

        settings = get_default_settings()
        sources: Dict[str, str] = {
            "app_name": "default",
            "url": "default",
            "model": "default",
            "think": "default",
            "stream": "default",
            "max_iterations": "default",
            "tools.enabled": "default",
            "tools.require_confirmation": "default",
            "environment.workspace_auto_cleanup_on_delete": "default",
            "environment.max_file_size_bytes": "default",
            "environment.blocked_project_patterns": "default",
            "environment.sandbox.mode": "default",
            "environment.sandbox.allow_network": "default",
            "environment.sandbox.default_timeout": "default",
            "environment.sandbox.max_timeout": "default",
            "environment.sandbox.require_bwrap": "default",
            "memory.enabled": "default",
            "memory.compact_threshold": "default",
            "memory.keep_recent_turns": "default",
            "memory.max_tool_output_chars": "default",
            "memory.prune_old_tool_outputs": "default",
            "memory.summary_model": "default",
        }
        warnings: List[SecurityWarning] = []
        loaded_files: List[Path] = []

        # 1. Global
        if self.settings_file.is_file():
            global_raw = _read_json_file(self.settings_file)
            if global_raw:
                loaded_files.append(self.settings_file)
                settings = merge_settings_layer(
                    settings,
                    global_raw,
                    "global",
                    sources,
                    restrict_security=False,
                    source_path=self.settings_file,
                    warnings=warnings,
                )

        # 2. Proyecto y Proyecto Local
        proj_trusted = False
        if project_dir is not None:
            proj_path = Path(project_dir).expanduser().resolve()
            proj_trusted = self.is_project_trusted(proj_path)
            proj_file, proj_local_file = paths.get_project_settings_files(proj_path)

            if proj_file.is_file():
                proj_raw = _read_json_file(proj_file)
                if proj_raw:
                    loaded_files.append(proj_file)
                    settings = merge_settings_layer(
                        settings,
                        proj_raw,
                        "project",
                        sources,
                        restrict_security=not proj_trusted,
                        source_path=proj_file,
                        warnings=warnings,
                    )

            if proj_local_file.is_file():
                proj_local_raw = _read_json_file(proj_local_file)
                if proj_local_raw:
                    loaded_files.append(proj_local_file)
                    settings = merge_settings_layer(
                        settings,
                        proj_local_raw,
                        "project_local",
                        sources,
                        restrict_security=not proj_trusted,
                        source_path=proj_local_file,
                        warnings=warnings,
                    )

        # 3. Workspace (bajo control del usuario local)
        if workspace_dir is not None:
            ws_file = paths.get_workspace_settings_file(Path(workspace_dir))
            if ws_file.is_file():
                ws_raw = _read_json_file(ws_file)
                if ws_raw:
                    loaded_files.append(ws_file)
                    settings = merge_settings_layer(
                        settings,
                        ws_raw,
                        "workspace",
                        sources,
                        restrict_security=False,
                        source_path=ws_file,
                        warnings=warnings,
                    )

        # 4. CLI / Sesión
        if cli_overrides:
            settings = merge_settings_layer(
                settings,
                cli_overrides,
                "cli",
                sources,
                restrict_security=False,
                source_path=None,
                warnings=warnings,
            )

        instructions = self.resolve_instructions(
            project_dir=project_dir,
            workspace_dir=workspace_dir,
        )

        resolved_cfg = ResolvedConfig(
            settings=settings,
            sources=sources,
            instructions=instructions,
            security_warnings=warnings,
            project_trusted=proj_trusted,
            loaded_files=loaded_files,
        )
        if not cli_overrides and signature is not None:
            self._resolve_cache[cache_key] = (signature, deepcopy(resolved_cfg))
        return resolved_cfg

    # ------------------------------------------------------------------
    # Caché de modelos y estado dinámico (fuera de settings.json)
    # ------------------------------------------------------------------

    def get_models_cache(self) -> Dict[str, Any]:
        if not self.models_cache_file.exists() and self.legacy_config_file.is_file():
            self.migrate_from_legacy_config()
        data = _read_json_file(self.models_cache_file)
        return data if isinstance(data, dict) else {}

    def save_models_cache(self, models_dict: Dict[str, Any]) -> None:
        self.ensure_dirs()
        _write_json_file(self.models_cache_file, models_dict if isinstance(models_dict, dict) else {})

    def get_usage(self) -> Dict[str, Any]:
        if not self.usage_file.exists() and self.legacy_config_file.is_file():
            self.migrate_from_legacy_config()
        data = _read_json_file(self.usage_file)
        return data if isinstance(data, dict) else {}

    def save_usage_dict(self, usage_dict: Dict[str, Any]) -> None:
        self.ensure_dirs()
        _write_json_file(self.usage_file, usage_dict if isinstance(usage_dict, dict) else {})

    def record_usage(self, model: str, tokens: int, duration: float) -> Dict[str, Any]:
        usage = self.get_usage()
        entry = usage.get(model)
        if not isinstance(entry, dict):
            entry = {"tokens": 0, "duration": 0}
        entry["tokens"] = entry.get("tokens", 0) + (tokens or 0)
        entry["duration"] = entry.get("duration", 0) + (duration or 0)
        usage[model] = entry
        self.save_usage_dict(usage)
        return usage

    # ------------------------------------------------------------------
    # Proyectos de confianza (Trusted Projects)
    # ------------------------------------------------------------------

    def list_trusted_projects(self) -> List[str]:
        data = _read_json_file(self.trusted_projects_file)
        if not data:
            return []
        raw_list = data.get("trusted", [])
        if not isinstance(raw_list, list):
            return []
        return [str(p) for p in raw_list if isinstance(p, str) and p.strip()]

    def is_project_trusted(self, project_dir: Path) -> bool:
        resolved = str(Path(project_dir).expanduser().resolve())
        return resolved in self.list_trusted_projects()

    def trust_project(self, project_dir: Path) -> str:
        resolved = str(Path(project_dir).expanduser().resolve())
        trusted = self.list_trusted_projects()
        if resolved not in trusted:
            trusted.append(resolved)
            self.ensure_dirs()
            _write_json_file(self.trusted_projects_file, {"trusted": sorted(trusted)})
            self.invalidate_cache()
        return resolved

    def untrust_project(self, project_dir: Path) -> bool:
        resolved = str(Path(project_dir).expanduser().resolve())
        trusted = self.list_trusted_projects()
        if resolved not in trusted:
            return False
        trusted = [p for p in trusted if p != resolved]
        self.ensure_dirs()
        _write_json_file(self.trusted_projects_file, {"trusted": sorted(trusted)})
        self.invalidate_cache()
        return True


# Instancia singleton global
config_service = ConfigService()
