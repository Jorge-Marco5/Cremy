from html import escape
from typing import Dict, List, Optional, Tuple

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style

import cremy.core.chat_service as chat_service
from cremy.core.command_service import command_service
from cremy.core.environment import SessionEnvironment, env_manager
from cremy.gui.theme import CatppuccinMocha
from cremy.utils.helpers import get_config


def get_active_scope(env: SessionEnvironment) -> str:
    """Retorna el scope activo prioritario ('project' si está vinculado, o 'workspace')."""
    return "project" if env.project_dir else "workspace"


def list_environment_dir(
    env: SessionEnvironment,
    rel_dir: str = ".",
    scope: Optional[str] = None,
    max_entries: int = 200,
) -> List[Dict[str, str]]:
    """Lista entradas inmediatas (depth=1) de rel_dir respetando las reglas del entorno activo."""
    resolved_scope = scope or get_active_scope(env)
    try:
        root_dir = env.get_root(resolved_scope)
        target_dir = env.resolve_path(resolved_scope, rel_dir or ".", allow_missing=False)
    except Exception:
        return []

    if not target_dir.is_dir():
        return []

    try:
        children = sorted(
            target_dir.iterdir(),
            key=lambda p: (not p.is_dir(), p.name.lower()),
        )
    except OSError:
        return []

    entries: List[Dict[str, str]] = []
    for child in children:
        if len(entries) >= max_entries:
            break
        try:
            resolved_child = child.resolve()
        except OSError:
            continue

        if not resolved_child.is_relative_to(root_dir):
            continue

        rel_from_root = resolved_child.relative_to(root_dir)
        if resolved_scope == "project" and env._is_blocked_in_project(rel_from_root):
            continue

        entries.append(
            {
                "name": child.name,
                "path": rel_from_root.as_posix(),
                "type": "dir" if child.is_dir() else "file",
            }
        )

    return entries


def _split_at_query(query: str) -> Tuple[str, str]:
    """Divide la consulta posterior a '@' en (directorio_padre, prefijo_a_filtrar).

    Ejemplos:
      ""         -> (".", "")
      "sr"       -> (".", "sr")
      "src/"     -> ("src", "")
      "src/cre"  -> ("src", "cre")
      "/etc/"    -> ("/etc", "")  (bloqueado luego por resolve_path)
    """
    normalized = query.replace("\\", "/")
    if "/" not in normalized:
        return ".", normalized

    parent, prefix = normalized.rsplit("/", 1)
    if normalized.startswith("/"):
        return parent or "/", prefix
    return parent or ".", prefix


historial = InMemoryHistory()
kb = KeyBindings()

PROMPT_STYLE = Style.from_dict({
    "": f"fg:{CatppuccinMocha.GREEN} bold",
    "prompt": f"{CatppuccinMocha.BLUE} bold",
    "answer": f"fg:{CatppuccinMocha.GREEN} bold",
    "bottom-toolbar": f"bg:{CatppuccinMocha.CRUST} {CatppuccinMocha.BLUE}",
    "placeholder": f"{CatppuccinMocha.GREEN}",
    "completion-menu.completion": f"bg:{CatppuccinMocha.SURFACE0} {CatppuccinMocha.GREEN}",
    "completion-menu.completion.current": f"bg:{CatppuccinMocha.MANTLE} {CatppuccinMocha.SKY}",
})


# Enter: aceptar sugerencia seleccionada o enviar mensaje
@kb.add("enter", eager=True)
def submit(event):
    buf = event.current_buffer
    if buf.complete_state and buf.complete_state.current_completion:
        buf.apply_completion(buf.complete_state.current_completion)
    else:
        buf.validate_and_handle()


# Alt + Enter (Esc, Enter): insertar salto de línea
@kb.add("escape", "enter")
def insert_newline(event):
    event.current_buffer.insert_text("\n")


@kb.add("up")
def _(event):
    if event.current_buffer.complete_state:
        event.current_buffer.complete_previous()
    else:
        event.current_buffer.history_backward()


@kb.add("down")
def _(event):
    if event.current_buffer.complete_state:
        event.current_buffer.complete_next()
    else:
        event.current_buffer.history_forward()


def _reset_prompt_history() -> None:
    """Reinicia el historial en memoria del prompt para una nueva sesión de chat."""
    historial._storage.clear()
    historial._loaded_strings.clear()


def _record_prompt_history(text) -> None:
    """Agrega una entrada al historial en memoria evitando vacíos y duplicados consecutivos."""
    if not isinstance(text, str):
        return
    cleaned = text.strip()
    if not cleaned:
        return
    existing = historial.get_strings()
    if existing and existing[-1] == cleaned:
        return
    historial.append_string(cleaned)


class CommandCompleter(Completer):
    """Autocompletado para comandos slash ('/') y archivos/carpetas ('@') del entorno activo."""

    def __init__(self, commands: Dict[str, str], env: Optional[SessionEnvironment] = None):
        self.commands = commands
        self.env = env
        self._dir_cache: Dict[Tuple[str, str], List[Dict[str, str]]] = {}

    def _get_dir_entries(self, parent_dir: str) -> Tuple[str, List[Dict[str, str]]]:
        if self.env is None:
            return "", []
        scope = get_active_scope(self.env)
        cache_key = (scope, parent_dir)
        if cache_key not in self._dir_cache:
            self._dir_cache[cache_key] = list_environment_dir(self.env, parent_dir, scope=scope)
        return scope, self._dir_cache[cache_key]

    def get_completions(self, document, complete_event):
        current_word = document.get_word_before_cursor(WORD=True)
        if not current_word:
            return

        # Autocompletado de comandos
        if current_word.startswith("/"):
            for command, description in self.commands.items():
                if command.startswith(current_word):
                    yield Completion(
                        command,
                        start_position=-len(current_word),
                        display=command,
                        display_meta=description,
                    )
            return

        # Autocompletado dinámico de archivos y carpetas del entorno activo
        if current_word.startswith("@"):
            query = current_word[1:]
            parent_dir, prefix = _split_at_query(query)
            scope, entries = self._get_dir_entries(parent_dir)
            if not entries:
                return

            if prefix:
                prefix_lower = prefix.lower()
                prefix_matches = [e for e in entries if e["name"].lower().startswith(prefix_lower)]
                substring_matches = [
                    e
                    for e in entries
                    if prefix_lower in e["name"].lower() and not e["name"].lower().startswith(prefix_lower)
                ]
                ordered_entries = prefix_matches + substring_matches
            else:
                ordered_entries = entries

            for entry in ordered_entries:
                rel_path = entry["path"]
                is_dir = entry["type"] == "dir"
                meta = f"🖿 Folder [{scope}]" if is_dir else f"🗎 File [{scope}]"
                yield Completion(
                    f"@{rel_path}",
                    start_position=-len(current_word),
                    display=f"@{rel_path}",
                    display_meta=meta,
                )


def _ask_prompt(message: str, env: Optional[SessionEnvironment] = None):
    """Solicita entrada interactiva con soporte multilínea, comandos '/' y archivos '@'."""
    active_env = (
        env
        if env is not None
        else (env_manager.get_current() if env_manager.has_active_environment() else None)
    )
    detailed = command_service.list_detailed_commands()
    session = PromptSession(
        completer=CommandCompleter(detailed, env=active_env),
        multiline=True,
        complete_while_typing=True,
        style=PROMPT_STYLE,
        history=historial,
        key_bindings=kb,
    )

    prompt_label = escape(message if message else "Usuario: ")
    model_name = escape(str(chat_service.global_model or get_config("model") or ""))
    env_label = escape(get_active_scope(active_env) if active_env is not None else 'Envia para crear entorno')

    try:
        return session.prompt(
            HTML(f"<prompt>❯ {prompt_label}</prompt>"),
            placeholder=HTML("<placeholder>Haz una pregunta</placeholder>"),
            bottom_toolbar=HTML(
                " ! shell    / commands    @ files (agrega / para buscar en folder)"
                f"    <style fg='{CatppuccinMocha.TEXT}'>Alt+Enter newline</style>"
                f"    <style fg='{CatppuccinMocha.TEXT}'>Env: {env_label}</style>"
                f"    <style fg='{CatppuccinMocha.TEXT}'>Model: {model_name}</style>"
            ),
        )
    except (KeyboardInterrupt, EOFError):
        return None
