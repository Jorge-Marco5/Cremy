import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterable, List, Optional, Tuple

from rich.console import Console, Group
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.segment import Segment
from rich.syntax import Syntax
from rich.text import Text

from cremy.core.ollama_client import StreamEvent, stream_ollama_chat
from cremy.gui.theme import (
    CatppuccinMocha,
    CatppuccinMochaPygmentsStyle,
    C_ASSISTANT,
    C_ERROR,
    C_INFO,
    C_RESET,
    C_SUCCESS,
    C_SYSTEM,
    C_TOOL,
    C_USER,
    C_WARNING,
    ansi_hex,
    console,
)
from cremy.persistence.db import DataService, get_data_service
from cremy.utils.format_time import format_duration
from cremy.utils.helpers import save_usage


def render_banner(args=""):
    """
    Construcción y renderizado del banner principal en Catppuccin Mocha
    """
    # Capas de color para la mascota
    c_body = ansi_hex(CatppuccinMocha.ROSEWATER)
    c_crest = ansi_hex(CatppuccinMocha.TEXT, bold=True)
    c_eyes = ansi_hex(CatppuccinMocha.TEXT, bold=True)
    c_blush = ansi_hex(CatppuccinMocha.MAROON, bold=True)
    c_base = ansi_hex(CatppuccinMocha.OVERLAY2)

    # Texto
    c1 = ansi_hex(CatppuccinMocha.MAUVE, bold=True)
    c2 = ansi_hex(CatppuccinMocha.PINK, bold=True)
    c3 = ansi_hex(CatppuccinMocha.BLUE, bold=True)
    c4 = ansi_hex(CatppuccinMocha.TEAL, bold=True)
    c5 = ansi_hex(CatppuccinMocha.GREEN, bold=True)

    # Divisores
    c_div = ansi_hex(CatppuccinMocha.SURFACE1)

    banner_lines = [
        f"{c_crest}                      @:.                      {C_RESET}",
        f"{c_crest}                      @. @                    {C_RESET}",
        f"{c_crest}                     @....@                   {C_RESET}",
        f"{c_crest}                  .@.......@                  {C_RESET}",
        f"{c_body}               .@..........@                  {C_RESET}",
        f"{c_body}              @............{c_crest}@:@@               {C_RESET}",
        f"{c_body}            @..............{c_crest}@....@.            {C_RESET}",
        f"{c_body}           @................*{c_crest}@....@           {C_RESET}{c1}   /@@@@@@@{c2}   /@@@@@@ {c3}   /@@@@@@ {c4}  /@@@@@@/@@@@  {c5}/@@   /@@{C_RESET}",
        f"{c_body}          :@......................@           {C_RESET}{c1}  /@@_____/{c2}  /@@__  @@{c3}  /@@__  @@{c4} | @@_  @@_  @@|{c5} @@  | @@{C_RESET}",
        f"{c_body}        @...@...{c_eyes}:@@@{c_body}......{c_eyes}:@@@@{c_body}...@.          {C_RESET}{c1} | @@      {c2} | @@  \\__/{c3} | @@@@@@@@{c4} | @@ \\ @@ \\ @@|{c5} @@  | @@{C_RESET}",
        f"{c_body}       @.......{c_eyes}%@@  @{c_body}.....{c_eyes}@@@  @{c_body}.....@        {C_RESET}{c1} | @@      {c2} | @@  \\__/{c3} | @@@@@@@@{c4} | @@ \\ @@ \\ @@|{c5} @@  | @@{C_RESET}",
        f"{c_body}       @.......{c_eyes}%@@@@@{c_body}.....{c_eyes}@@@@@@{c_body}......@       {C_RESET}{c1} | @@      {c2} | @@      {c3} | @@_____/{c4} | @@ | @@ | @@|{c5} @@  | @@{C_RESET}",
        f"{c_body}      :@...........................+@.@       {C_RESET}{c1} |  @@@@@@@{c2} | @@      {c3} |  @@@@@@@{c4} | @@ | @@ | @@|{c5}  @@@@@@@{C_RESET}",
        f"{c_body}     @..@.......{c_blush}#{C_RESET}.............{c_blush}#{C_RESET}........@      {C_RESET}{c1}  \\_______/{c2} |__/      {c3}  \\_______/{c4} |__/ |__/ |__/ {c5}\\____  @@{C_RESET}",
        f"{c_body}    @.....@..............................@    {C_RESET}                                                {c5} /@@  | @@{C_RESET}",
        f"{c_body}    @.......:@...........................@   {C_RESET}{C_RESET}                                                 {c5}|  @@@@@@/{C_RESET}",
        f"{c_body}    @...........................@.......@     {C_RESET}                                                 {c5}\\______/ {C_RESET}",
        f"{c_body}     @............................@....@      {C_RESET}",
        f"{c_base}       '@@======...................@@@        {C_RESET}",
        f"{c_base}            @@@@====_________===@@@:            {C_RESET}",
    ]

    accents = [
        CatppuccinMocha.RED,
        CatppuccinMocha.MAROON,
        CatppuccinMocha.PEACH,
        CatppuccinMocha.FLAMINGO,
        CatppuccinMocha.YELLOW,
        CatppuccinMocha.ROSEWATER,
        CatppuccinMocha.GREEN,
        CatppuccinMocha.TEAL,
        CatppuccinMocha.SKY,
        CatppuccinMocha.SAPPHIRE,
        CatppuccinMocha.BLUE,
        CatppuccinMocha.LAVENDER,
        CatppuccinMocha.MAUVE,
        CatppuccinMocha.PINK,
    ]
    dots = " ".join(f"{ansi_hex(c)}●{C_RESET}" for c in accents)
    div_bar = f"{c_div}{'─' * 36}{C_RESET}"
    palette_line = f"   {div_bar} {dots} {div_bar}\n"

    print("\n" + "\n".join(banner_lines) + "\n" + palette_line)


class _TailRenderable:
    """Limita un renderable a sus últimas N líneas físicas para evitar desbordar el viewport en Rich Live."""

    def __init__(self, renderable: Any, max_lines: Optional[int] = None):
        self.renderable = renderable
        self.max_lines = max_lines

    def __rich_console__(self, target_console: Console, options):
        lines = target_console.render_lines(self.renderable, options, pad=False)
        limit = self.max_lines
        if limit is None:
            limit = max(4, target_console.size.height - 4)
        if limit > 0 and len(lines) > limit:
            lines = lines[-limit:]
        for line in lines:
            yield from line
            yield Segment.line()


def _build_thinking_panel(
    thinking_text: str,
    is_thinking: bool = False,
    max_lines: Optional[int] = None,
) -> Panel:
    """Construye el panel de razonamiento, opcionalmente acotado en altura durante streaming."""
    title = (
        f"[italic {CatppuccinMocha.MAUVE}]Pensando...[/]"
        if is_thinking
        else f"[italic {CatppuccinMocha.OVERLAY1}]Razonamiento[/]"
    )
    body: Any = Text(thinking_text.strip(), style=f"italic {CatppuccinMocha.OVERLAY1}")
    subtitle = None
    if max_lines is not None:
        body = _TailRenderable(body, max_lines=max_lines)
        subtitle = f"[{CatppuccinMocha.OVERLAY0}]se mostrará completo al finalizar[/]"

    return Panel(
        body,
        title=title,
        title_align="left",
        subtitle=subtitle,
        subtitle_align="right",
        border_style=CatppuccinMocha.SURFACE2,
        padding=(0, 1),
    )


def _build_content_markdown(
    content_text: str,
    max_lines: Optional[int] = None,
) -> Any:
    """Construye el Markdown de respuesta, opcionalmente acotado en altura durante streaming."""
    md = Markdown(content_text, code_theme=CatppuccinMochaPygmentsStyle)
    if max_lines is not None:
        return _TailRenderable(md, max_lines=max_lines)
    return md


def _build_response_renderable(
    thinking_text: str,
    content_text: str,
    is_thinking: bool = False,
) -> Group:
    """Construye el bloque Rich unificado (panel de razonamiento + Markdown nativo)."""
    renderables = []

    if thinking_text:
        renderables.append(_build_thinking_panel(thinking_text, is_thinking=is_thinking))

    if content_text:
        renderables.append(_build_content_markdown(content_text))

    return Group(*renderables)


def render_event_stream(
    events: Iterable[StreamEvent],
    stream: bool,
    spinner: Optional[Any] = None,
    target_console: Console = console,
    metrics_out: Optional[Dict[str, Any]] = None,
) -> Tuple[str, List[Dict[str, Any]], int, int, float]:
    """
    Consume eventos tipados de Ollama y los renderiza usando Rich.
    En modo streaming acota la vista en vivo al viewport del terminal (transient=True)
    y confirma cada fase completa una sola vez para evitar duplicados en el scrollback.
    Retorna (full_response_content, tool_calls, tokens, duration, tps).
    """
    thinking_text = ""
    full_response_content = ""
    tool_calls: List[Dict[str, Any]] = []
    tokens = 0
    duration = 0
    prompt_tokens = 0
    tps = 0.0
    spinner_stopped = False

    def _stop_spinner():
        nonlocal spinner_stopped
        if spinner is not None and not spinner_stopped:
            spinner.stop()
            spinner_stopped = True

    if stream:
        live: Optional[Live] = None
        active_phase: Optional[str] = None
        thinking_committed = False
        content_committed = False
        last_update_ts = 0.0
        min_update_interval = 0.06

        def _stop_live():
            nonlocal live, active_phase
            if live is not None:
                live.stop()
                live = None
            active_phase = None

        def _commit_thinking():
            nonlocal thinking_committed
            if active_phase == "thinking":
                _stop_live()
            if thinking_text and not thinking_committed:
                target_console.print(
                    _build_thinking_panel(thinking_text, is_thinking=False)
                )
                thinking_committed = True

        def _commit_content():
            nonlocal content_committed
            if active_phase == "content":
                _stop_live()
            if full_response_content and not content_committed:
                target_console.print(_build_content_markdown(full_response_content))
                content_committed = True

        try:
            for event in events:
                if event.kind == "thinking":
                    _stop_spinner()
                    thinking_text += event.text
                    now = time.monotonic()
                    if live is None:
                        max_thinking_lines = max(3, target_console.size.height - 6)
                        renderable = _build_thinking_panel(
                            thinking_text,
                            is_thinking=True,
                            max_lines=max_thinking_lines,
                        )
                        live = Live(
                            renderable,
                            console=target_console,
                            refresh_per_second=10,
                            transient=True,
                            vertical_overflow="crop",
                        )
                        live.start()
                        active_phase = "thinking"
                        last_update_ts = now
                    elif (now - last_update_ts) >= min_update_interval:
                        max_thinking_lines = max(3, target_console.size.height - 6)
                        live.update(
                            _build_thinking_panel(
                                thinking_text,
                                is_thinking=True,
                                max_lines=max_thinking_lines,
                            )
                        )
                        last_update_ts = now

                elif event.kind == "content":
                    _stop_spinner()
                    if active_phase == "thinking":
                        _commit_thinking()
                    full_response_content += event.text
                    now = time.monotonic()
                    if live is None:
                        max_content_lines = max(4, target_console.size.height - 4)
                        renderable = _build_content_markdown(
                            full_response_content,
                            max_lines=max_content_lines,
                        )
                        live = Live(
                            renderable,
                            console=target_console,
                            refresh_per_second=10,
                            transient=True,
                            vertical_overflow="crop",
                        )
                        live.start()
                        active_phase = "content"
                        last_update_ts = now
                    elif (now - last_update_ts) >= min_update_interval:
                        max_content_lines = max(4, target_console.size.height - 4)
                        live.update(
                            _build_content_markdown(
                                full_response_content,
                                max_lines=max_content_lines,
                            )
                        )
                        last_update_ts = now

                elif event.kind == "tool_calls":
                    _stop_spinner()
                    tool_calls.extend(event.tool_calls)

                elif event.kind == "done":
                    _stop_spinner()
                    tokens = event.eval_count
                    duration = event.eval_duration
                    prompt_tokens = getattr(event, "prompt_eval_count", 0) or 0
                    tps = (tokens / (duration / 1e9)) if duration > 0 else 0.0
        finally:
            _stop_live()
            _stop_spinner()
            _commit_thinking()
            _commit_content()
    else:
        try:
            for event in events:
                if event.kind == "thinking":
                    thinking_text += event.text
                elif event.kind == "content":
                    full_response_content += event.text
                elif event.kind == "tool_calls":
                    tool_calls.extend(event.tool_calls)
                elif event.kind == "done":
                    tokens = event.eval_count
                    duration = event.eval_duration
                    prompt_tokens = getattr(event, "prompt_eval_count", 0) or 0
                    tps = (tokens / (duration / 1e9)) if duration > 0 else 0.0
        finally:
            _stop_spinner()

        if thinking_text or full_response_content:
            target_console.print(
                _build_response_renderable(
                    thinking_text, full_response_content, is_thinking=False
                )
            )

    if metrics_out is not None:
        metrics_out["prompt_eval_count"] = prompt_tokens
        metrics_out["eval_count"] = tokens
        metrics_out["eval_duration"] = duration
        metrics_out["tps"] = tps

    return full_response_content, tool_calls, tokens, duration, tps


def render_response(
    agent: str,
    req: urllib.request.Request,
    stream: bool,
    target_console: Console = console,
    metrics_out: Optional[Dict[str, Any]] = None,
    context_limit: Optional[int] = None,
) -> Tuple[Optional[str], int, List[Dict[str, Any]]]:
    """
    Método para obtener y renderizar la respuesta del modelo en la terminal.
    """
    spinner = target_console.status(
        f"[{CatppuccinMocha.SKY}]Pensando...[/]",
        spinner="dots",
    )
    print(f"\n{C_ASSISTANT}Model: {agent}{C_RESET}")
    spinner.start()

    local_metrics: Dict[str, Any] = metrics_out if metrics_out is not None else {}

    try:
        events = stream_ollama_chat(req, stream=bool(stream))
        full_response_content, tool_calls, tokens, duration, tps = render_event_stream(
            events,
            stream=bool(stream),
            spinner=spinner,
            target_console=target_console,
            metrics_out=local_metrics,
        )
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ConnectionError) as e:
        spinner.stop()
        print(f"\n{C_ERROR}Error de conexión: {e}{C_RESET}")
        print(
            f"{C_WARNING}Asegúrate de que Ollama está corriendo con el comando: "
            f"{C_INFO}ollama serve{C_RESET}"
        )
        return None, 1, []
    except Exception as e:
        spinner.stop()
        print(f"\n{C_ERROR}Error al procesar o renderizar la respuesta: {e}{C_RESET}")
        return None, 1, []
    finally:
        spinner.stop()

    prompt_tokens = int(local_metrics.get("prompt_eval_count", 0) or 0)
    if tokens > 0 and duration > 0:
        ctx_suffix = ""
        if prompt_tokens > 0:
            if context_limit and context_limit > 0:
                pct = min(100, int(round((prompt_tokens / context_limit) * 100)))
                ctx_suffix = f"  {C_INFO}CTX: {C_RESET}{prompt_tokens}/{context_limit} ({pct}%)"
            else:
                ctx_suffix = f"  {C_INFO}CTX: {C_RESET}{prompt_tokens} tk"
        print(f"\n{C_SUCCESS}AB: {C_RESET}{tokens} tokens  {C_TOOL}⌛︎: {C_RESET}{format_duration(duration)}  {C_TOOL}>>: {C_RESET}{round(tps, 2)} tk/s{ctx_suffix}\n")
    save_usage(agent, tokens, duration)
    return full_response_content, 0, tool_calls


def render_message(agent: str, content: str, target_console: Console = console):
    """
    Método para renderizar un mensaje en la terminal.
    """
    print(f"\n{C_SYSTEM}{agent}{C_RESET}")
    target_console.print(Markdown(content, code_theme=CatppuccinMochaPygmentsStyle))
    return 0


def render_conversation(
    uuid: str,
    limit: int = 20,
    data_service: Optional[DataService] = None,
    target_console: Console = console,
):
    """
    Método para renderizar una conversación con los últimos mensajes en la terminal.
    """
    try:
        ds = data_service if data_service is not None else get_data_service()
        messages = ds.show_messages(uuid, limit)
        if not messages:
            print(f"\n{C_WARNING}No hay mensajes en esta conversación.{C_RESET}")
            return

        for message in messages:
            role = message[1]
            content = message[2]
            raw_imgs = message[4] if len(message) > 4 else None
            raw_tools = message[5] if len(message) > 5 else None

            if role == "user":
                print(f"{ansi_hex(CatppuccinMocha.SURFACE1)}────────────────────────────────────────────────────────────{C_RESET}")
                print(f"{ansi_hex(CatppuccinMocha.SAPPHIRE)}❯ {C_RESET}{C_USER}Usuario:{C_RESET}")
                if raw_imgs:
                    try:
                        raw_list = json.loads(raw_imgs) if isinstance(raw_imgs, str) else raw_imgs
                        if raw_list:
                            img_str = ", ".join(raw_list) if isinstance(raw_list, list) else str(raw_list)
                            print(f"{C_INFO}[Imagen adjunta: {img_str}]{C_RESET}")
                    except Exception:
                        pass
                if content:
                    render_static_message(content, target_console)
            elif role == "tool":
                print(f"\n{ansi_hex(CatppuccinMocha.SKY)}❯ {C_RESET}{C_TOOL}Herramienta (Resultado):{C_RESET}")
                try:
                    tool_json = json.loads(content)
                    syntax = Syntax(
                        json.dumps(tool_json, indent=2, ensure_ascii=False),
                        lexer="json",
                        theme=CatppuccinMochaPygmentsStyle,
                        word_wrap=True,
                    )
                    target_console.print(syntax)
                except Exception:
                    render_static_message(content, target_console)
            else:
                print(f"\n{ansi_hex(CatppuccinMocha.PINK)}❯ {C_RESET}{C_ASSISTANT}Asistente:{C_RESET}")
                if raw_tools:
                    try:
                        parsed_tools = json.loads(raw_tools) if isinstance(raw_tools, str) else raw_tools
                        if parsed_tools:
                            for tc in parsed_tools:
                                fn = tc.get("function", {})
                                fn_name = fn.get("name", "tool")
                                fn_args = fn.get("arguments", {})
                                print(
                                    f"{C_WARNING}[Llamada a {fn_name}: "
                                    f"{json.dumps(fn_args, ensure_ascii=False)}]{C_RESET}"
                                )
                    except Exception:
                        pass
                if content:
                    render_static_message(content, target_console)

    except Exception as e:
        print(f"\n{C_ERROR}Error al obtener los mensajes: {e}{C_RESET}")
        return


def render_static_message(content: str, target_console: Console = console):
    """
    Renderiza un mensaje estático usando Rich Markdown con el tema Catppuccin Mocha.
    """
    if not content:
        return
    target_console.print(Markdown(content, code_theme=CatppuccinMochaPygmentsStyle))
