import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import questionary
from questionary import Choice

from cremy.core.config_schema import (
    COMMON_OLLAMA_OPTIONS,
    CONFIG_CATEGORIES,
    SettingField,
    get_fields_by_category,
    get_nested_value,
    is_security_sensitive_key,
    validate_and_coerce_setting,
)
from cremy.core.config_service import ConfigService, config_service
from cremy.core.environment import env_manager
from cremy.gui.theme import (
    C_ERROR,
    C_INFO,
    C_MUTED,
    C_RESET,
    C_SUCCESS,
    C_WARNING,
    QUESTIONARY_MOCHA_STYLE,
)
from cremy.tools.registry import registry

VALID_SCOPES = ("global", "project", "project_local", "workspace")
_MISSING = object()


def resolve_scope_targets(
    scope: str,
    *,
    project_arg: Optional[str] = None,
    allow_cwd_project: bool = True,
) -> Tuple[str, Optional[Path], Optional[Path]]:
    """Resuelve (clean_scope, project_dir, workspace_dir) validando disponibilidad."""
    clean_scope = (scope or "global").strip().lower()
    if clean_scope not in VALID_SCOPES:
        allowed = ", ".join(VALID_SCOPES)
        raise ValueError(f"Ámbito inválido '{scope}'. Usa uno de: {allowed}.")

    active_env = env_manager.get_current() if env_manager.has_active_environment() else None
    workspace_dir = active_env.workspace_dir if active_env is not None else None

    if clean_scope == "global":
        project_dir = (
            Path(project_arg).expanduser().resolve()
            if project_arg
            else (active_env.project_dir if active_env is not None else None)
        )
        return clean_scope, project_dir, workspace_dir

    if clean_scope in ("project", "project_local"):
        if project_arg:
            proj = Path(project_arg).expanduser().resolve()
        elif active_env is not None and active_env.project_dir is not None:
            proj = active_env.project_dir
        elif allow_cwd_project:
            proj = Path.cwd().resolve()
        else:
            raise ValueError(
                "No hay ningún proyecto vinculado a esta sesión. Vincula uno con '/project <ruta>' "
                "o especifica un ámbito distinto (--scope global|workspace)."
            )
        if not proj.exists() or not proj.is_dir():
            raise FileNotFoundError(f"La ruta de proyecto '{proj}' no existe o no es un directorio.")
        return clean_scope, proj, workspace_dir

    # workspace
    if workspace_dir is None:
        raise ValueError(
            "No hay un workspace activo. El ámbito 'workspace' solo puede editarse dentro de una sesión activa."
        )
    project_dir = (
        Path(project_arg).expanduser().resolve()
        if project_arg
        else (active_env.project_dir if active_env is not None else None)
    )
    return clean_scope, project_dir, workspace_dir


def _refresh_active_environment() -> None:
    """Actualiza las reglas del entorno activo si hay una sesión en curso."""
    if env_manager.has_active_environment():
        try:
            env_manager.get_current().refresh_rules()
        except Exception:
            pass


def _warn_if_untrusted_security_key(
    dot_key: str,
    scope: str,
    project_dir: Optional[Path],
    service: ConfigService,
) -> None:
    if scope not in ("project", "project_local") or project_dir is None:
        return
    if not is_security_sensitive_key(dot_key):
        return
    if not service.is_project_trusted(project_dir):
        print(
            f"{C_WARNING}Aviso de seguridad:{C_RESET} '{dot_key}' es una clave sensible y el proyecto "
            f"'{project_dir}' no está marcado como confiable."
        )
        print(
            f"{C_MUTED}Si relaja restricciones globales, permanecerá bloqueada hasta ejecutar: "
            f"cremy config trust \"{project_dir}\"{C_RESET}"
        )


def _format_value_preview(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, list):
        if len(val) <= 4:
            return json.dumps(val, ensure_ascii=False)
        return f"[{', '.join(repr(x) for x in val[:3])}, ... ({len(val)} items)]"
    return str(val)


def run_config_set(
    dot_key: str,
    raw_value: Any,
    *,
    scope: str = "global",
    project_arg: Optional[str] = None,
    allow_cwd_project: bool = True,
    service: Optional[ConfigService] = None,
) -> int:
    """Valida y persiste una clave de configuración en el ámbito elegido."""
    svc = service or config_service
    try:
        clean_scope, project_dir, workspace_dir = resolve_scope_targets(
            scope,
            project_arg=project_arg,
            allow_cwd_project=allow_cwd_project,
        )
        target_path, coerced = svc.set_setting(
            dot_key,
            raw_value,
            scope=clean_scope,
            project_dir=project_dir,
            workspace_dir=workspace_dir,
        )
    except Exception as exc:
        print(f"\n{C_ERROR}Error al actualizar '{dot_key}': {exc}{C_RESET}\n")
        return 1

    _refresh_active_environment()
    print(
        f"\n{C_SUCCESS}Configuración actualizada ({clean_scope}):{C_RESET} "
        f"{C_INFO}{dot_key}{C_RESET} = {C_SUCCESS}{_format_value_preview(coerced)}{C_RESET}"
    )
    print(f"{C_MUTED}Archivo: {target_path}{C_RESET}")
    _warn_if_untrusted_security_key(dot_key, clean_scope, project_dir, svc)
    print()
    return 0


def run_config_unset(
    dot_key: str,
    *,
    scope: str = "global",
    project_arg: Optional[str] = None,
    allow_cwd_project: bool = True,
    service: Optional[ConfigService] = None,
) -> int:
    """Elimina un override de configuración en el ámbito elegido (o restablece a default en global)."""
    svc = service or config_service
    try:
        clean_scope, project_dir, workspace_dir = resolve_scope_targets(
            scope,
            project_arg=project_arg,
            allow_cwd_project=allow_cwd_project,
        )
        target_path, changed = svc.unset_setting(
            dot_key,
            scope=clean_scope,
            project_dir=project_dir,
            workspace_dir=workspace_dir,
        )
    except Exception as exc:
        print(f"\n{C_ERROR}Error al restablecer '{dot_key}': {exc}{C_RESET}\n")
        return 1

    _refresh_active_environment()
    if changed:
        action_label = "restablecida al valor por defecto" if clean_scope == "global" else "eliminada del ámbito"
        print(
            f"\n{C_SUCCESS}Clave '{dot_key}' {action_label} ({clean_scope}).{C_RESET}"
        )
        print(f"{C_MUTED}Archivo: {target_path}{C_RESET}\n")
    else:
        print(
            f"\n{C_WARNING}La clave '{dot_key}' no estaba definida en el ámbito '{clean_scope}'.{C_RESET}\n"
        )
    return 0


# ------------------------------------------------------------------
# Flujo interactivo por categoría (questionary)
# ------------------------------------------------------------------


def _prompt_scope_selection(
    *,
    project_arg: Optional[str] = None,
    allow_cwd_project: bool = True,
) -> Optional[str]:
    active_env = env_manager.get_current() if env_manager.has_active_environment() else None
    choices: List[Choice] = [
        Choice(title="global        — Configuración global del usuario (~/.config/cremy/settings.json)", value="global"),
    ]

    proj_hint: Optional[Path] = None
    if project_arg:
        proj_hint = Path(project_arg).expanduser().resolve()
    elif active_env is not None and active_env.project_dir is not None:
        proj_hint = active_env.project_dir
    elif allow_cwd_project:
        proj_hint = Path.cwd().resolve()

    if proj_hint is not None:
        choices.append(
            Choice(
                title=f"project       — Proyecto ({proj_hint.name}/.cremy/settings.json)",
                value="project",
            )
        )
        choices.append(
            Choice(
                title=f"project_local — Local del proyecto ({proj_hint.name}/.cremy/settings.local.json)",
                value="project_local",
            )
        )

    if active_env is not None:
        choices.append(
            Choice(
                title="workspace     — Workspace de la sesión actual (.cremy/settings.json)",
                value="workspace",
            )
        )

    choices.append(Choice(title="Cancelar", value="__cancel__"))

    selected = questionary.select(
        "Selecciona el ámbito (scope) a editar:",
        choices=choices,
        style=QUESTIONARY_MOCHA_STYLE,
    ).ask()

    if not selected or selected == "__cancel__":
        return None
    return str(selected)


def _prompt_field_value(
    field: SettingField,
    current_value: Any,
    service: ConfigService,
) -> Tuple[bool, Any]:
    """Solicita un nuevo valor para `field`. Retorna (confirmado, valor_coercionado)."""
    print(f"\n{C_INFO}{field.key}{C_RESET} — {C_MUTED}{field.description}{C_RESET}")
    print(f"{C_MUTED}Valor efectivo actual: {_format_value_preview(current_value)}{C_RESET}")

    # Caso especial: modelo o summary_model con sugerencias desde caché de modelos
    if field.key in ("model", "memory.summary_model"):
        cached_models = list((service.get_models_cache() or {}).keys())
        if cached_models:
            choices: List[Choice] = []
            if field.value_type == "nullable_str":
                choices.append(Choice(title="(null) Usar modelo activo por defecto", value="__null__"))
            for m in cached_models:
                marker = " (actual)" if m == current_value else ""
                choices.append(Choice(title=f"{m}{marker}", value=m))
            choices.append(Choice(title="Escribir nombre manualmente...", value="__manual__"))
            choices.append(Choice(title="Cancelar", value="__cancel__"))

            picked = questionary.select(
                f"Selecciona valor para {field.key}:",
                choices=choices,
                style=QUESTIONARY_MOCHA_STYLE,
            ).ask()
            if not picked or picked == "__cancel__":
                return False, None
            if picked == "__null__":
                return True, None
            if picked != "__manual__":
                return True, validate_and_coerce_setting(field.key, picked)

    if field.value_type == "bool":
        default_bool = bool(current_value) if isinstance(current_value, bool) else False
        ans = questionary.confirm(
            f"¿Activar {field.key}?",
            default=default_bool,
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()
        if ans is None:
            return False, None
        return True, bool(ans)

    if field.value_type == "choice" and field.choices:
        choices = [
            Choice(title=f"{opt}{' (actual)' if opt == current_value else ''}", value=opt)
            for opt in field.choices
        ]
        choices.append(Choice(title="Cancelar", value="__cancel__"))
        ans = questionary.select(
            f"Selecciona valor para {field.key}:",
            choices=choices,
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()
        if not ans or ans == "__cancel__":
            return False, None
        return True, validate_and_coerce_setting(field.key, ans)

    if field.value_type == "list[str]":
        return _prompt_list_field(field, list(current_value) if isinstance(current_value, list) else [])

    default_text = "" if current_value is None else str(current_value)
    hint = " (deja vacío o escribe 'null' para usar default)" if field.value_type == "nullable_str" else ""
    while True:
        raw = questionary.text(
            f"Nuevo valor para {field.key}{hint}:",
            default=default_text,
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()
        if raw is None:
            return False, None
        try:
            coerced = validate_and_coerce_setting(field.key, raw)
            return True, coerced
        except ValueError as err:
            print(f"{C_ERROR}{err}{C_RESET}")


def _prompt_list_field(field: SettingField, current_items: List[str]) -> Tuple[bool, Any]:
    """Editor interactivo de listas de strings (ej. blocked_project_patterns)."""
    items = list(current_items)
    while True:
        print(f"\n{C_INFO}Elementos actuales ({len(items)}):{C_RESET} {', '.join(items) if items else '(vacío)'}")
        action = questionary.select(
            f"¿Cómo deseas editar {field.key}?",
            choices=[
                Choice(title="Agregar patrón", value="add"),
                Choice(title="Eliminar patrón", value="remove"),
                Choice(title="Reemplazar lista completa (separada por comas)", value="replace"),
                Choice(title="Guardar lista", value="save"),
                Choice(title="Cancelar", value="cancel"),
            ],
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()

        if not action or action == "cancel":
            return False, None
        if action == "save":
            return True, items
        if action == "add":
            new_pat = questionary.text(
                "Nuevo patrón (ej. *.secret, secrets/):",
                style=QUESTIONARY_MOCHA_STYLE,
            ).ask()
            if new_pat and new_pat.strip():
                clean = new_pat.strip()
                if clean not in items:
                    items.append(clean)
        elif action == "remove":
            if not items:
                print(f"{C_WARNING}La lista está vacía.{C_RESET}")
                continue
            rem = questionary.select(
                "Selecciona el patrón a eliminar:",
                choices=[Choice(title=it, value=it) for it in items] + [Choice(title="Volver", value="__back__")],
                style=QUESTIONARY_MOCHA_STYLE,
            ).ask()
            if rem and rem != "__back__" and rem in items:
                items.remove(rem)
        elif action == "replace":
            raw = questionary.text(
                "Lista separada por comas:",
                default=", ".join(items),
                style=QUESTIONARY_MOCHA_STYLE,
            ).ask()
            if raw is not None:
                items = validate_and_coerce_setting(field.key, raw)


def _edit_standard_category(
    category: str,
    scope: str,
    project_dir: Optional[Path],
    workspace_dir: Optional[Path],
    service: ConfigService,
) -> None:
    fields = get_fields_by_category(category)
    while True:
        resolved = service.resolve(project_dir=project_dir, workspace_dir=workspace_dir)
        scope_data = service.read_scope_settings(
            scope, project_dir=project_dir, workspace_dir=workspace_dir
        )

        choices: List[Choice] = []
        for f in fields:
            eff_val = get_nested_value(resolved.settings, f.key)
            src = resolved.sources.get(f.key, "default")
            scope_val = get_nested_value(scope_data, f.key, _MISSING)
            override_tag = f" [definido en {scope}]" if scope_val is not _MISSING else ""
            title = f"{f.key} = {_format_value_preview(eff_val)} ({src}){override_tag}"
            choices.append(Choice(title=title, value=f.key))
        choices.append(Choice(title="← Volver", value="__back__"))

        selected_key = questionary.select(
            f"[{CONFIG_CATEGORIES[category]['title']} | scope: {scope}] Selecciona una clave:",
            choices=choices,
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()

        if not selected_key or selected_key == "__back__":
            return

        field = next(f for f in fields if f.key == selected_key)
        scope_val = get_nested_value(scope_data, field.key, _MISSING)

        if scope_val is not _MISSING:
            unset_label = (
                "Restablecer al valor por defecto"
                if scope == "global"
                else f"Eliminar override de '{scope}' (heredar)"
            )
            sub_action = questionary.select(
                f"Acción para {field.key}:",
                choices=[
                    Choice(title="Editar valor", value="edit"),
                    Choice(title=unset_label, value="unset"),
                    Choice(title="Cancelar", value="cancel"),
                ],
                style=QUESTIONARY_MOCHA_STYLE,
            ).ask()
            if not sub_action or sub_action == "cancel":
                continue
            if sub_action == "unset":
                run_config_unset(
                    field.key,
                    scope=scope,
                    project_arg=str(project_dir) if project_dir else None,
                    service=service,
                )
                continue

        eff_val = get_nested_value(resolved.settings, field.key)
        ok, new_val = _prompt_field_value(field, eff_val, service)
        if ok:
            run_config_set(
                field.key,
                new_val,
                scope=scope,
                project_arg=str(project_dir) if project_dir else None,
                service=service,
            )


def _edit_options_category(
    scope: str,
    project_dir: Optional[Path],
    workspace_dir: Optional[Path],
    service: ConfigService,
) -> None:
    while True:
        resolved = service.resolve(project_dir=project_dir, workspace_dir=workspace_dir)
        scope_data = service.read_scope_settings(
            scope, project_dir=project_dir, workspace_dir=workspace_dir
        )
        eff_opts = resolved.settings.get("options") or {}
        scope_opts = scope_data.get("options") if isinstance(scope_data.get("options"), dict) else {}

        choices: List[Choice] = []
        for opt_k, opt_v in sorted(eff_opts.items()):
            src = resolved.sources.get(f"options.{opt_k}", "global")
            tag = f" [definido en {scope}]" if opt_k in scope_opts else ""
            choices.append(Choice(title=f"options.{opt_k} = {opt_v} ({src}){tag}", value=f"edit:{opt_k}"))

        choices.append(Choice(title="+ Agregar o editar opción de Ollama", value="__add__"))
        choices.append(Choice(title="← Volver", value="__back__"))

        selected = questionary.select(
            f"[Opciones de Inferencia | scope: {scope}] Selecciona una opción:",
            choices=choices,
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()

        if not selected or selected == "__back__":
            return

        if selected == "__add__":
            preset_choices = [
                Choice(title=f"{k} ({t}) — {desc}", value=k)
                for k, t, desc in COMMON_OLLAMA_OPTIONS
            ]
            preset_choices.append(Choice(title="Escribir clave personalizada...", value="__custom__"))
            preset_choices.append(Choice(title="Cancelar", value="__cancel__"))
            picked = questionary.select(
                "Selecciona una opción de Ollama:",
                choices=preset_choices,
                style=QUESTIONARY_MOCHA_STYLE,
            ).ask()
            if not picked or picked == "__cancel__":
                continue
            if picked == "__custom__":
                custom_k = questionary.text(
                    "Nombre de la opción (sin prefijo 'options.'):",
                    style=QUESTIONARY_MOCHA_STYLE,
                ).ask()
                if not custom_k or not custom_k.strip():
                    continue
                opt_name = custom_k.strip()
            else:
                opt_name = str(picked)
        else:
            opt_name = selected.split(":", 1)[1]
            if opt_name in scope_opts:
                sub = questionary.select(
                    f"Acción para options.{opt_name}:",
                    choices=[
                        Choice(title="Editar valor", value="edit"),
                        Choice(title=f"Eliminar de '{scope}'", value="unset"),
                        Choice(title="Cancelar", value="cancel"),
                    ],
                    style=QUESTIONARY_MOCHA_STYLE,
                ).ask()
                if not sub or sub == "cancel":
                    continue
                if sub == "unset":
                    run_config_unset(
                        f"options.{opt_name}",
                        scope=scope,
                        project_arg=str(project_dir) if project_dir else None,
                        service=service,
                    )
                    continue

        cur_val = eff_opts.get(opt_name, "")
        raw_val = questionary.text(
            f"Valor para options.{opt_name}:",
            default="" if cur_val == "" else str(cur_val),
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()
        if raw_val is None or not raw_val.strip():
            continue
        run_config_set(
            f"options.{opt_name}",
            raw_val.strip(),
            scope=scope,
            project_arg=str(project_dir) if project_dir else None,
            service=service,
        )


def _edit_tools_category(
    scope: str,
    project_dir: Optional[Path],
    workspace_dir: Optional[Path],
    service: ConfigService,
) -> None:
    while True:
        resolved = service.resolve(project_dir=project_dir, workspace_dir=workspace_dir)
        tools_cfg = resolved.settings.get("tools") or {}
        per_tool = tools_cfg.get("tools") if isinstance(tools_cfg.get("tools"), dict) else {}

        g_en = tools_cfg.get("enabled", True)
        g_rc = tools_cfg.get("require_confirmation", True)
        choices: List[Choice] = [
            Choice(
                title=f"tools.enabled = {_format_value_preview(g_en)} ({resolved.sources.get('tools.enabled', 'default')})",
                value="global:tools.enabled",
            ),
            Choice(
                title=f"tools.require_confirmation = {_format_value_preview(g_rc)} ({resolved.sources.get('tools.require_confirmation', 'default')})",
                value="global:tools.require_confirmation",
            ),
        ]

        for tool in registry.list_tools():
            t_cfg = per_tool.get(tool.name, {}) if isinstance(per_tool.get(tool.name), dict) else {}
            is_en = t_cfg.get("enabled", tool.enabled_by_default)
            req_c = t_cfg.get("require_confirmation", tool.require_confirmation)
            en_lbl = "ON" if is_en else "OFF"
            rc_lbl = "confirm" if req_c else "auto"
            choices.append(
                Choice(title=f"tool: {tool.name} [{en_lbl} | {rc_lbl}]", value=f"tool:{tool.name}")
            )

        choices.append(Choice(title="← Volver", value="__back__"))

        selected = questionary.select(
            f"[Herramientas | scope: {scope}] Selecciona un ajuste o herramienta:",
            choices=choices,
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()

        if not selected or selected == "__back__":
            return

        if selected.startswith("global:"):
            key = selected.split(":", 1)[1]
            cur = get_nested_value(resolved.settings, key, True)
            ans = questionary.confirm(
                f"¿Activar {key}?",
                default=bool(cur),
                style=QUESTIONARY_MOCHA_STYLE,
            ).ask()
            if ans is not None:
                run_config_set(
                    key,
                    ans,
                    scope=scope,
                    project_arg=str(project_dir) if project_dir else None,
                    service=service,
                )
            continue

        tool_name = selected.split(":", 1)[1]
        tool_obj = registry.get_tool(tool_name)
        t_cfg = per_tool.get(tool_name, {}) if isinstance(per_tool.get(tool_name), dict) else {}
        cur_en = t_cfg.get("enabled", tool_obj.enabled_by_default if tool_obj else True)
        cur_rc = t_cfg.get("require_confirmation", tool_obj.require_confirmation if tool_obj else True)

        prop = questionary.select(
            f"Herramienta '{tool_name}' (scope: {scope}):",
            choices=[
                Choice(title=f"Cambiar enabled (actual: {_format_value_preview(cur_en)})", value="enabled"),
                Choice(title=f"Cambiar require_confirmation (actual: {_format_value_preview(cur_rc)})", value="require_confirmation"),
                Choice(title="Restablecer / eliminar overrides de esta herramienta", value="unset"),
                Choice(title="← Volver", value="__back__"),
            ],
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()

        if not prop or prop == "__back__":
            continue
        if prop == "unset":
            run_config_unset(
                f"tools.tools.{tool_name}.enabled",
                scope=scope,
                project_arg=str(project_dir) if project_dir else None,
                service=service,
            )
            run_config_unset(
                f"tools.tools.{tool_name}.require_confirmation",
                scope=scope,
                project_arg=str(project_dir) if project_dir else None,
                service=service,
            )
            continue

        cur_bool = bool(cur_en if prop == "enabled" else cur_rc)
        prompt_text = (
            f"¿Habilitar la herramienta '{tool_name}'?"
            if prop == "enabled"
            else f"¿Requerir confirmación previa para '{tool_name}'?"
        )
        ans = questionary.confirm(prompt_text, default=cur_bool, style=QUESTIONARY_MOCHA_STYLE).ask()
        if ans is not None:
            run_config_set(
                f"tools.tools.{tool_name}.{prop}",
                ans,
                scope=scope,
                project_arg=str(project_dir) if project_dir else None,
                service=service,
            )


def run_interactive_config_editor(
    *,
    category: Optional[str] = None,
    scope: Optional[str] = None,
    project_arg: Optional[str] = None,
    allow_cwd_project: bool = True,
    service: Optional[ConfigService] = None,
) -> int:
    """Asistente interactivo de edición de configuraciones por categoría y ámbito."""
    svc = service or config_service

    clean_category: Optional[str] = None
    if category is not None and str(category).strip():
        clean_category = str(category).strip().lower()
        if clean_category not in CONFIG_CATEGORIES:
            allowed = ", ".join(CONFIG_CATEGORIES.keys())
            print(f"\n{C_ERROR}Categoría inválida '{category}'. Categorías disponibles: {allowed}.{C_RESET}\n")
            return 1

    if scope is None:
        chosen_scope = _prompt_scope_selection(
            project_arg=project_arg,
            allow_cwd_project=allow_cwd_project,
        )
        if not chosen_scope:
            print(f"\n{C_WARNING}Edición de configuración cancelada.{C_RESET}\n")
            return 0
    else:
        chosen_scope = scope

    try:
        clean_scope, project_dir, workspace_dir = resolve_scope_targets(
            chosen_scope,
            project_arg=project_arg,
            allow_cwd_project=allow_cwd_project,
        )
    except Exception as exc:
        print(f"\n{C_ERROR}Error al seleccionar ámbito '{chosen_scope}': {exc}{C_RESET}\n")
        return 1

    if clean_category is not None:
        _dispatch_category_editor(clean_category, clean_scope, project_dir, workspace_dir, svc)
        return 0

    while True:
        cat_choices = [
            Choice(
                title=f"{key:<12} — {meta['title']} ({meta['description']})",
                value=key,
            )
            for key, meta in CONFIG_CATEGORIES.items()
        ]
        cat_choices.append(Choice(title="Salir", value="__exit__"))

        selected_cat = questionary.select(
            f"Selecciona la categoría de configuración a editar (scope: {clean_scope}):",
            choices=cat_choices,
            style=QUESTIONARY_MOCHA_STYLE,
        ).ask()

        if not selected_cat or selected_cat == "__exit__":
            return 0

        _dispatch_category_editor(str(selected_cat), clean_scope, project_dir, workspace_dir, svc)


def _dispatch_category_editor(
    category: str,
    scope: str,
    project_dir: Optional[Path],
    workspace_dir: Optional[Path],
    service: ConfigService,
) -> None:
    if category == "options":
        _edit_options_category(scope, project_dir, workspace_dir, service)
    elif category == "tools":
        _edit_tools_category(scope, project_dir, workspace_dir, service)
    else:
        _edit_standard_category(category, scope, project_dir, workspace_dir, service)
