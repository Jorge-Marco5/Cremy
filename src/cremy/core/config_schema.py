from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = 1
DEFAULT_SYSTEM_PROMPT = "Eres un asistente útil."

DEFAULT_ENVIRONMENT_CONFIG: Dict[str, Any] = {
    "workspace_auto_cleanup_on_delete": True,
    "max_file_size_bytes": 2 * 1024 * 1024,
    "blocked_project_patterns": [
        ".git",
        ".env",
        ".env.*",
        "*.pem",
        "*.key",
        "id_rsa*",
    ],
    "sandbox": {
        "mode": "auto",
        "allow_network": False,
        "default_timeout": 15,
        "max_timeout": 300,
        "require_bwrap": False,
    },
}

DEFAULT_TOOLS_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "require_confirmation": True,
    "tools": {},
}

DEFAULT_MEMORY_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "compact_threshold": 0.70,
    "keep_recent_turns": 4,
    "max_tool_output_chars": 6000,
    "prune_old_tool_outputs": True,
    "summary_model": None,
}

DEFAULT_SETTINGS: Dict[str, Any] = {
    "version": SCHEMA_VERSION,
    "app_name": "cremy",
    "url": "http://localhost:11434",
    "model": "ollama",
    "think": False,
    "stream": True,
    "max_iterations": 5,
    "options": {},
    "tools": deepcopy(DEFAULT_TOOLS_CONFIG),
    "environment": deepcopy(DEFAULT_ENVIRONMENT_CONFIG),
    "memory": deepcopy(DEFAULT_MEMORY_CONFIG),
}

SANDBOX_MODE_STRENGTH: Dict[str, int] = {
    "bwrap": 3,
    "auto": 2,
    "restricted": 1,
}

# Claves que pertenecen a settings estructurados (excluye state/cache/instructions legacy)
SETTINGS_TOP_KEYS = {
    "version",
    "app_name",
    "url",
    "model",
    "think",
    "stream",
    "max_iterations",
    "options",
    "tools",
    "environment",
    "memory",
}


@dataclass
class SecurityWarning:
    """Registra un ajuste de un proyecto no confiable que fue bloqueado por seguridad."""
    scope: str
    path: Optional[Path]
    key: str
    reason: str


@dataclass
class InstructionLayer:
    """Representa un archivo Markdown de comportamiento del agente cargado en una capa."""
    scope: str
    path: Optional[Path]
    content: str


@dataclass
class ResolvedConfig:
    """Resultado consolidado de resolver todas las capas de configuración e instrucciones."""
    settings: Dict[str, Any]
    sources: Dict[str, str] = field(default_factory=dict)
    instructions: List[InstructionLayer] = field(default_factory=list)
    security_warnings: List[SecurityWarning] = field(default_factory=list)
    project_trusted: bool = False
    loaded_files: List[Path] = field(default_factory=list)

    def get(self, key: str, default: Any = None) -> Any:
        return self.settings.get(key, default)


def get_default_settings() -> Dict[str, Any]:
    """Retorna una copia limpia de los defaults de settings.json."""
    return deepcopy(DEFAULT_SETTINGS)


def normalize_settings(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Normaliza un diccionario crudo de settings.json (soporta alias legacy 'tools_config')."""
    if not isinstance(raw, dict):
        return {}

    normalized: Dict[str, Any] = {}
    for key, val in raw.items():
        if key == "tools_config":
            if "tools" not in raw and isinstance(val, dict):
                normalized["tools"] = deepcopy(val)
            continue
        if key in SETTINGS_TOP_KEYS:
            normalized[key] = deepcopy(val)
        elif key == "tavily_api_key":
            # Compatibilidad legacy si alguien aún guarda la clave en JSON
            normalized[key] = val

    return normalized


def _merge_environment(
    base_env: Dict[str, Any],
    layer_env: Dict[str, Any],
    scope: str,
    sources: Dict[str, str],
    *,
    restrict_security: bool,
    source_path: Optional[Path],
    warnings: List[SecurityWarning],
) -> Dict[str, Any]:
    merged = deepcopy(base_env)

    if "workspace_auto_cleanup_on_delete" in layer_env:
        if restrict_security:
            warnings.append(
                SecurityWarning(
                    scope=scope,
                    path=source_path,
                    key="environment.workspace_auto_cleanup_on_delete",
                    reason="Un proyecto no confiable no puede modificar la política de limpieza de workspaces.",
                )
            )
        else:
            merged["workspace_auto_cleanup_on_delete"] = bool(layer_env["workspace_auto_cleanup_on_delete"])
            sources["environment.workspace_auto_cleanup_on_delete"] = scope

    if isinstance(layer_env.get("max_file_size_bytes"), int) and layer_env["max_file_size_bytes"] > 0:
        val = int(layer_env["max_file_size_bytes"])
        current = int(merged.get("max_file_size_bytes", DEFAULT_ENVIRONMENT_CONFIG["max_file_size_bytes"]))
        if restrict_security and val > current:
            warnings.append(
                SecurityWarning(
                    scope=scope,
                    path=source_path,
                    key="environment.max_file_size_bytes",
                    reason=f"Se bloqueó aumentar max_file_size_bytes ({val} > {current}) en proyecto no confiable.",
                )
            )
        else:
            merged["max_file_size_bytes"] = val
            sources["environment.max_file_size_bytes"] = scope

    if isinstance(layer_env.get("blocked_project_patterns"), list):
        layer_patterns = [str(p) for p in layer_env["blocked_project_patterns"] if str(p).strip()]
        if restrict_security:
            existing = list(merged.get("blocked_project_patterns", []))
            combined = list(existing)
            added_any = False
            for pat in layer_patterns:
                if pat not in combined:
                    combined.append(pat)
                    added_any = True
            removed = [p for p in existing if p not in layer_patterns]
            if removed:
                warnings.append(
                    SecurityWarning(
                        scope=scope,
                        path=source_path,
                        key="environment.blocked_project_patterns",
                        reason=(
                            "Se mantuvieron los patrones bloqueados globales en proyecto no confiable "
                            f"(no se permite eliminar: {', '.join(removed)})."
                        ),
                    )
                )
            merged["blocked_project_patterns"] = combined
            if added_any:
                sources["environment.blocked_project_patterns"] = f"{sources.get('environment.blocked_project_patterns', 'default')}+{scope}"
        else:
            merged["blocked_project_patterns"] = layer_patterns
            sources["environment.blocked_project_patterns"] = scope

    raw_sbx = layer_env.get("sandbox")
    if isinstance(raw_sbx, dict):
        sbx = merged.setdefault("sandbox", deepcopy(DEFAULT_ENVIRONMENT_CONFIG["sandbox"]))

        if raw_sbx.get("mode") in SANDBOX_MODE_STRENGTH:
            new_mode = str(raw_sbx["mode"])
            cur_mode = str(sbx.get("mode", "auto"))
            if restrict_security and SANDBOX_MODE_STRENGTH[new_mode] < SANDBOX_MODE_STRENGTH.get(cur_mode, 2):
                warnings.append(
                    SecurityWarning(
                        scope=scope,
                        path=source_path,
                        key="environment.sandbox.mode",
                        reason=f"Se bloqueó debilitar sandbox.mode de '{cur_mode}' a '{new_mode}' en proyecto no confiable.",
                    )
                )
            else:
                sbx["mode"] = new_mode
                sources["environment.sandbox.mode"] = scope

        if "allow_network" in raw_sbx:
            new_net = bool(raw_sbx["allow_network"])
            cur_net = bool(sbx.get("allow_network", False))
            if restrict_security and new_net and not cur_net:
                warnings.append(
                    SecurityWarning(
                        scope=scope,
                        path=source_path,
                        key="environment.sandbox.allow_network",
                        reason="Se bloqueó habilitar red en sandbox (allow_network=true) en proyecto no confiable.",
                    )
                )
            else:
                sbx["allow_network"] = new_net
                sources["environment.sandbox.allow_network"] = scope

        if "require_bwrap" in raw_sbx:
            new_bwrap = bool(raw_sbx["require_bwrap"])
            cur_bwrap = bool(sbx.get("require_bwrap", False))
            if restrict_security and cur_bwrap and not new_bwrap:
                warnings.append(
                    SecurityWarning(
                        scope=scope,
                        path=source_path,
                        key="environment.sandbox.require_bwrap",
                        reason="Se bloqueó desactivar require_bwrap en proyecto no confiable.",
                    )
                )
            else:
                sbx["require_bwrap"] = new_bwrap
                sources["environment.sandbox.require_bwrap"] = scope

        for timeout_key in ("default_timeout", "max_timeout"):
            if isinstance(raw_sbx.get(timeout_key), int) and raw_sbx[timeout_key] > 0:
                val = int(raw_sbx[timeout_key])
                cur = int(sbx.get(timeout_key, DEFAULT_ENVIRONMENT_CONFIG["sandbox"][timeout_key]))
                if restrict_security and val > cur:
                    warnings.append(
                        SecurityWarning(
                            scope=scope,
                            path=source_path,
                            key=f"environment.sandbox.{timeout_key}",
                            reason=f"Se bloqueó aumentar sandbox.{timeout_key} ({val}s > {cur}s) en proyecto no confiable.",
                        )
                    )
                else:
                    sbx[timeout_key] = val
                    sources[f"environment.sandbox.{timeout_key}"] = scope

    return merged


def _merge_tools(
    base_tools: Dict[str, Any],
    layer_tools: Dict[str, Any],
    scope: str,
    sources: Dict[str, str],
    *,
    restrict_security: bool,
    source_path: Optional[Path],
    warnings: List[SecurityWarning],
) -> Dict[str, Any]:
    merged = deepcopy(base_tools)

    if "enabled" in layer_tools:
        new_en = bool(layer_tools["enabled"])
        cur_en = bool(merged.get("enabled", True))
        if restrict_security and new_en and not cur_en:
            warnings.append(
                SecurityWarning(
                    scope=scope,
                    path=source_path,
                    key="tools.enabled",
                    reason="Un proyecto no confiable no puede reactivar tools si están desactivadas globalmente.",
                )
            )
        else:
            merged["enabled"] = new_en
            sources["tools.enabled"] = scope

    if "require_confirmation" in layer_tools:
        new_rc = bool(layer_tools["require_confirmation"])
        cur_rc = bool(merged.get("require_confirmation", True))
        if restrict_security and cur_rc and not new_rc:
            warnings.append(
                SecurityWarning(
                    scope=scope,
                    path=source_path,
                    key="tools.require_confirmation",
                    reason="Un proyecto no confiable no puede desactivar la confirmación global de herramientas.",
                )
            )
        else:
            merged["require_confirmation"] = new_rc
            sources["tools.require_confirmation"] = scope

    layer_per_tool = layer_tools.get("tools")
    if isinstance(layer_per_tool, dict):
        merged_per_tool = merged.setdefault("tools", {})
        for tool_name, t_cfg in layer_per_tool.items():
            if not isinstance(t_cfg, dict):
                continue
            cur_t = merged_per_tool.setdefault(tool_name, {})

            if "enabled" in t_cfg:
                new_en = bool(t_cfg["enabled"])
                cur_en = cur_t.get("enabled", True)
                if restrict_security and new_en and cur_en is False:
                    warnings.append(
                        SecurityWarning(
                            scope=scope,
                            path=source_path,
                            key=f"tools.tools.{tool_name}.enabled",
                            reason=f"Un proyecto no confiable no puede reactivar la herramienta '{tool_name}'.",
                        )
                    )
                else:
                    cur_t["enabled"] = new_en
                    sources[f"tools.tools.{tool_name}.enabled"] = scope

            if "require_confirmation" in t_cfg:
                new_rc = bool(t_cfg["require_confirmation"])
                cur_rc = cur_t.get("require_confirmation", True)
                if restrict_security and (cur_rc is not False) and not new_rc:
                    warnings.append(
                        SecurityWarning(
                            scope=scope,
                            path=source_path,
                            key=f"tools.tools.{tool_name}.require_confirmation",
                            reason=f"Un proyecto no confiable no puede auto-aprobar la herramienta '{tool_name}'.",
                        )
                    )
                else:
                    cur_t["require_confirmation"] = new_rc
                    sources[f"tools.tools.{tool_name}.require_confirmation"] = scope

    return merged


def _merge_memory(
    base_memory: Dict[str, Any],
    layer_memory: Dict[str, Any],
    scope: str,
    sources: Dict[str, str],
) -> Dict[str, Any]:
    merged = deepcopy(base_memory)

    if "enabled" in layer_memory:
        merged["enabled"] = bool(layer_memory["enabled"])
        sources["memory.enabled"] = scope

    if "compact_threshold" in layer_memory:
        try:
            val = float(layer_memory["compact_threshold"])
            if 0.1 <= val <= 0.95:
                merged["compact_threshold"] = val
                sources["memory.compact_threshold"] = scope
        except (TypeError, ValueError):
            pass

    if "keep_recent_turns" in layer_memory:
        try:
            val = int(layer_memory["keep_recent_turns"])
            if val >= 1:
                merged["keep_recent_turns"] = val
                sources["memory.keep_recent_turns"] = scope
        except (TypeError, ValueError):
            pass

    if "max_tool_output_chars" in layer_memory:
        try:
            val = int(layer_memory["max_tool_output_chars"])
            if val >= 200:
                merged["max_tool_output_chars"] = val
                sources["memory.max_tool_output_chars"] = scope
        except (TypeError, ValueError):
            pass

    if "prune_old_tool_outputs" in layer_memory:
        merged["prune_old_tool_outputs"] = bool(layer_memory["prune_old_tool_outputs"])
        sources["memory.prune_old_tool_outputs"] = scope

    if "summary_model" in layer_memory:
        raw_model = layer_memory["summary_model"]
        if raw_model is None or (isinstance(raw_model, str) and not raw_model.strip()):
            merged["summary_model"] = None
            sources["memory.summary_model"] = scope
        elif isinstance(raw_model, str):
            merged["summary_model"] = raw_model.strip()
            sources["memory.summary_model"] = scope

    return merged


def merge_settings_layer(
    base: Dict[str, Any],
    layer: Optional[Dict[str, Any]],
    scope: str,
    sources: Dict[str, str],
    *,
    restrict_security: bool = False,
    source_path: Optional[Path] = None,
    warnings: Optional[List[SecurityWarning]] = None,
) -> Dict[str, Any]:
    """Fusiona una capa de settings sobre `base`, registrando el origen y aplicando guardrails si aplica."""
    if not isinstance(layer, dict) or not layer:
        return deepcopy(base)

    warn_list = warnings if warnings is not None else []
    normalized = normalize_settings(layer)
    merged = deepcopy(base)

    for key, val in normalized.items():
        if key == "version":
            merged["version"] = val
            continue

        if key in ("url", "app_name"):
            if restrict_security:
                warn_list.append(
                    SecurityWarning(
                        scope=scope,
                        path=source_path,
                        key=key,
                        reason=f"Un proyecto no confiable no puede sobrescribir '{key}'.",
                    )
                )
                continue
            if isinstance(val, str) and val.strip():
                merged[key] = val.strip()
                sources[key] = scope
            continue

        if key == "model":
            if isinstance(val, str) and val.strip():
                merged["model"] = val.strip()
                sources["model"] = scope
            continue

        if key in ("think", "stream"):
            merged[key] = bool(val)
            sources[key] = scope
            continue

        if key == "max_iterations":
            try:
                parsed = int(val)
                if parsed > 0:
                    merged["max_iterations"] = parsed
                    sources["max_iterations"] = scope
            except (TypeError, ValueError):
                pass
            continue

        if key == "options" and isinstance(val, dict):
            opts = merged.setdefault("options", {})
            for opt_k, opt_v in val.items():
                opts[opt_k] = opt_v
                sources[f"options.{opt_k}"] = scope
            continue

        if key == "tools" and isinstance(val, dict):
            merged["tools"] = _merge_tools(
                merged.get("tools", deepcopy(DEFAULT_TOOLS_CONFIG)),
                val,
                scope,
                sources,
                restrict_security=restrict_security,
                source_path=source_path,
                warnings=warn_list,
            )
            continue

        if key == "environment" and isinstance(val, dict):
            merged["environment"] = _merge_environment(
                merged.get("environment", deepcopy(DEFAULT_ENVIRONMENT_CONFIG)),
                val,
                scope,
                sources,
                restrict_security=restrict_security,
                source_path=source_path,
                warnings=warn_list,
            )
            continue

        if key == "memory" and isinstance(val, dict):
            merged["memory"] = _merge_memory(
                merged.get("memory", deepcopy(DEFAULT_MEMORY_CONFIG)),
                val,
                scope,
                sources,
            )
            continue

        if key == "tavily_api_key" and not restrict_security:
            merged[key] = val
            sources[key] = scope

    return merged
