import json
import urllib.error
import urllib.request
from typing import Any, Dict, List

from cremy.tools.base import BaseTool, ToolExecutionError
from cremy.tools.definitions.web_search_tool import resolve_tavily_api_key


def _normalize_urls(raw_urls: Any) -> List[str]:
    """Normaliza 'urls' (str, JSON-array en str, separadas por coma o list/tuple) a List[str]."""
    if raw_urls is None:
        raise ValueError("No se proporcionaron enlaces en 'urls' para extraer contenido.")

    items: List[str] = []

    if isinstance(raw_urls, str):
        cleaned = raw_urls.strip()
        if not cleaned:
            raise ValueError("No se proporcionaron enlaces en 'urls' para extraer contenido.")

        if cleaned.startswith("[") and cleaned.endswith("]"):
            try:
                parsed = json.loads(cleaned)
                if isinstance(parsed, list):
                    return _normalize_urls(parsed)
            except json.JSONDecodeError:
                pass

        items = [part.strip() for part in cleaned.replace("\n", ",").split(",") if part.strip()]

    elif isinstance(raw_urls, (list, tuple)):
        for entry in raw_urls:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError("Cada elemento de 'urls' debe ser una URL válida en formato texto.")
            items.append(entry.strip())
    else:
        raise ValueError(
            f"Tipo inválido para 'urls': {type(raw_urls).__name__}. Se esperaba string o lista de strings."
        )

    if not items:
        raise ValueError("No se proporcionaron enlaces válidos en 'urls'.")
    if len(items) > 20:
        raise ValueError("Se permiten como máximo 20 URLs por solicitud.")

    deduped: List[str] = []
    for url in items:
        if not url.startswith(("http://", "https://")):
            raise ValueError(f"URL inválida '{url}': debe comenzar con 'http://' o 'https://'.")
        if url not in deduped:
            deduped.append(url)

    return deduped


class WebExtractionTool(BaseTool):
    name = "web_extraction"
    aliases = ["extraction", "extract"]
    primary_arg = "urls"
    read_only = True
    description = (
        "Extrae contenido limpio de una URL o un lote de hasta 20 URLs en una sola solicitud. "
        "Las URLs exitosas aparecen en 'results' y las fallidas en 'failed_results'."
    )
    parameters = {
        "type": "object",
        "properties": {
            "urls": {
                "oneOf": [
                    {
                        "type": "string",
                        "description": "URL de la página web a extraer (ej. 'https://docs.python.org/3/')."
                    },
                    {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 20,
                        "description": "Lista de 1 a 20 URLs a extraer en una sola petición."
                    }
                ]
            },
            "query": {
                "type": "string",
                "description": "Consulta opcional para priorizar los fragmentos más relevantes del contenido extraído."
            },
            "chunks_per_source": {
                "type": "integer",
                "description": "Máximo de fragmentos relevantes por fuente (1 a 5, solo cuando se proporciona query).",
                "default": 3,
                "minimum": 1,
                "maximum": 5
            },
            "include_images": {
                "type": "boolean",
                "description": "Incluir lista de imágenes extraídas en la respuesta.",
                "default": False
            },
            "include_published_date": {
                "type": "boolean",
                "description": "Incluir fecha estimada de publicación si está disponible.",
                "default": False
            },
            "format": {
                "type": "string",
                "enum": ["markdown", "text"],
                "description": "Formato del contenido extraído ('markdown' o 'text').",
                "default": "markdown"
            },
            "timeout": {
                "type": "number",
                "description": "Tiempo máximo de espera en segundos (entre 1 y 60).",
                "minimum": 1,
                "maximum": 60
            }
        },
        "required": ["urls"]
    }
    require_confirmation = True
    enabled_by_default = True

    def execute(self, **kwargs) -> Dict[str, Any]:
        urls = _normalize_urls(kwargs.get("urls"))
        query = kwargs.get("query")
        chunks_per_source = kwargs.get("chunks_per_source")
        include_images = bool(kwargs.get("include_images", False))
        include_published_date = bool(kwargs.get("include_published_date", False))
        fmt = str(kwargs.get("format") or "markdown").strip().lower()
        timeout = kwargs.get("timeout")

        chunks_per_source = 3 if chunks_per_source is None else int(chunks_per_source)
        api_key = resolve_tavily_api_key()
        endpoint = "https://api.tavily.com/extract"

        payload: Dict[str, Any] = {
            "urls": urls,
            "include_images": include_images,
            "include_published_date": include_published_date,
            "format": fmt,
        }
        if query:
            payload["query"] = query
            payload["chunks_per_source"] = chunks_per_source
        if timeout is not None:
            payload["timeout"] = float(timeout)

        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )

        http_timeout = min(max(float(timeout), 5.0), 65.0) if timeout is not None else 20.0

        try:
            with urllib.request.urlopen(request, timeout=http_timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            detail = err_body or str(e.reason)
            raise ToolExecutionError(
                f"Error HTTP {e.code} al extraer la información: {detail}"
            ) from e
        except urllib.error.URLError as e:
            raise ToolExecutionError(
                f"Error de red al extraer la información: {e.reason}"
            ) from e

        return {
            "results": [
                {
                    "url": item.get("url"),
                    "raw_content": item.get("raw_content"),
                    "images": item.get("images") or [],
                }
                for item in data.get("results", [])
            ],
            "failed_results": [
                {
                    "url": item.get("url"),
                    "error": item.get("error"),
                }
                for item in data.get("failed_results", [])
            ],
            "response_time": data.get("response_time"),
            "request_id": data.get("request_id"),
        }