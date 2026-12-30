from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional
import json
import urllib.request


@dataclass
class StreamEvent:
    """Evento normalizado proveniente de una respuesta de /api/chat de Ollama."""

    kind: str  # "thinking" | "content" | "tool_calls" | "done"
    text: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    eval_count: int = 0
    eval_duration: int = 0
    prompt_eval_count: int = 0


def iter_ollama_events(response, stream: bool) -> Iterator[StreamEvent]:
    """Parsea un stream NDJSON o una respuesta JSON completa de Ollama en eventos tipados."""
    if stream:
        for raw_line in response:
            if not raw_line:
                continue
            line_str = raw_line.decode("utf-8").strip()
            if not line_str:
                continue
            try:
                res = json.loads(line_str)
            except json.JSONDecodeError:
                continue

            msg_obj = res.get("message") or {}

            thinking = msg_obj.get("thinking")
            if thinking:
                yield StreamEvent(kind="thinking", text=thinking)

            content = msg_obj.get("content")
            if content:
                yield StreamEvent(kind="content", text=content)

            chunk_tools = msg_obj.get("tool_calls")
            if chunk_tools:
                yield StreamEvent(kind="tool_calls", tool_calls=chunk_tools)

            if res.get("done"):
                yield StreamEvent(
                    kind="done",
                    eval_count=res.get("eval_count", 0) or 0,
                    eval_duration=res.get("eval_duration", 0) or 0,
                    prompt_eval_count=res.get("prompt_eval_count", 0) or 0,
                )
    else:
        response_body = response.read().decode("utf-8")
        res = json.loads(response_body)
        msg_obj = res.get("message") or {}

        thinking = msg_obj.get("thinking")
        if thinking:
            yield StreamEvent(kind="thinking", text=thinking)

        content = msg_obj.get("content")
        if content:
            yield StreamEvent(kind="content", text=content)

        chunk_tools = msg_obj.get("tool_calls")
        if chunk_tools:
            yield StreamEvent(kind="tool_calls", tool_calls=chunk_tools)

        yield StreamEvent(
            kind="done",
            eval_count=res.get("eval_count", 0) or 0,
            eval_duration=res.get("eval_duration", 0) or 0,
            prompt_eval_count=res.get("prompt_eval_count", 0) or 0,
        )


def stream_ollama_chat(
    req: urllib.request.Request,
    stream: bool,
    timeout: Optional[float] = 120.0,
) -> Iterator[StreamEvent]:
    """Abre la conexión HTTP con Ollama y produce eventos tipados de la respuesta."""
    with urllib.request.urlopen(req, timeout=timeout) as response:
        yield from iter_ollama_events(response, stream=stream)


def fetch_ollama_models(url_base: str, timeout: float = 5.0) -> List[Dict[str, Any]]:
    """Consulta GET /api/tags en el servidor Ollama y devuelve la lista de modelos."""
    url = f"{url_base.rstrip('/')}/api/tags"
    req = urllib.request.Request(
        url,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        response_body = response.read().decode("utf-8")
        data = json.loads(response_body)
        models = data.get("models", [])
        return models if isinstance(models, list) else []


def chat_completion_sync(
    url_base: str,
    model: str,
    messages: List[Dict[str, Any]],
    *,
    options: Optional[Dict[str, Any]] = None,
    think: bool = False,
    timeout: float = 60.0,
) -> str:
    """Ejecuta una llamada síncrona a /api/chat sin streaming ni herramientas y retorna el contenido."""
    url = f"{url_base.rstrip('/')}/api/chat"
    payload: Dict[str, Any] = {
        "model": str(model),
        "messages": messages,
        "think": bool(think),
        "stream": False,
    }
    if options:
        payload["options"] = options

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read().decode("utf-8")
        data = json.loads(body)
        content = (data.get("message") or {}).get("content", "")
        return str(content or "").strip()

