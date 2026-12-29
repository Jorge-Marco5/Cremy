import json
import urllib.error
import urllib.request
from typing import Any, Dict, List

from cremy.tools.base import BaseTool, ToolExecutionError
from cremy.utils.helpers import get_config
from cremy.core.vault import get_secret

def resolve_tavily_api_key() -> str:
    """Resuelve la API key de Tavily desde el vault (env/llavero/.env) o config.json global."""
    api_key = (
        get_secret("TAVILY_API_KEY")
        or get_config("tavily_api_key")
    )
    if not api_key or not str(api_key).strip():
        raise ToolExecutionError(
            "No se encontró la clave de API de Tavily. Ejecuta 'cremy web_config' "
            "o configura la variable de entorno 'TAVILY_API_KEY'."
        )
    return str(api_key).strip()


class WebSearchTool(BaseTool):
    name = "web_search"
    aliases = ["search", "web"]
    primary_arg = "query"
    read_only = True
    description = (
        "Busca información actualizada, hechos verificables, noticias recientes o documentación externa en la web. "
        "Úsala para eventos actuales, precios, documentación reciente o verificaciones; "
        "puedes usar los enlaces devueltos con 'web_extraction' para leer el contenido completo."
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Consulta de búsqueda clara y específica con palabras clave relevantes."
            },
            "num_results": {
                "type": "integer",
                "description": "Cantidad máxima de resultados a devolver (entre 1 y 10). Por defecto 5.",
                "default": 5,
                "minimum": 1,
                "maximum": 10
            },
            "language": {
                "type": "string",
                "description": "Código de idioma ISO 639-1 para priorizar resultados (ej. 'es', 'en').",
                "default": "es"
            },
            "time_range": {
                "type": "string",
                "enum": ["any", "day", "week", "month", "year"],
                "description": "Filtro temporal para restringir la antigüedad de los resultados.",
                "default": "any"
            }
        },
        "required": ["query"]
    }
    require_confirmation = True
    enabled_by_default = True

    def execute(self, **kwargs) -> List[Dict[str, Any]]:
        query = str(kwargs.get("query", "")).strip()
        num_results = kwargs.get("num_results")
        language = kwargs.get("language")
        time_range = kwargs.get("time_range")

        if not query:
            raise ValueError("No se proporcionó un parámetro de búsqueda en 'query'.")

        num_results = 5 if num_results is None else int(num_results)
        if num_results < 1 or num_results > 10:
            raise ValueError("num_results debe estar entre 1 y 10.")

        api_key = resolve_tavily_api_key()
        endpoint = "https://api.tavily.com/search"

        payload: Dict[str, Any] = {
            "api_key": api_key,
            "query": query,
            "max_results": num_results,
            "search_depth": "basic",
        }
        if time_range and time_range != "any":
            payload["time_range"] = time_range
        if language:
            payload["language"] = language

        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            detail = err_body or str(e.reason)
            raise ToolExecutionError(
                f"Error HTTP {e.code} al realizar la consulta en internet: {detail}"
            ) from e
        except urllib.error.URLError as e:
            raise ToolExecutionError(
                f"Error de red al realizar la consulta en internet: {e.reason}"
            ) from e

        return [
            {
                "title": item.get("title"),
                "url": item.get("url"),
                "content": item.get("content"),
            }
            for item in data.get("results", [])
        ]
