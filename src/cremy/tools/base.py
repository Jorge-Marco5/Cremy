from abc import ABC, abstractmethod
import asyncio
from contextvars import ContextVar
import inspect
import json
from typing import Any, Dict, List, Optional

_active_tool_env: ContextVar[Optional[Any]] = ContextVar("cremy_active_tool_env", default=None)


class ToolExecutionError(Exception):
    """Excepción controlada para errores de negocio o ejecución en herramientas."""

    def __init__(self, message: str, details: Optional[Any] = None):
        super().__init__(message)
        self.details = details


def _ensure_json_serializable(value: Any) -> Any:
    """Garantiza que cualquier valor retornado por una herramienta sea serializable a JSON."""
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except Exception:
        return str(value)


class BaseTool(ABC):
    """Clase base abstracta para todas las herramientas de Cremy."""

    name: str = ""
    description: str = ""
    parameters: Dict[str, Any] = {}
    require_confirmation: bool = False
    enabled_by_default: bool = True
    read_only: bool = False
    aliases: List[str] = []
    primary_arg: Optional[str] = None
    source: str = "core"
    source_path: Optional[str] = None

    def to_ollama_tool(self) -> Dict[str, Any]:
        """Convierte la definición de la herramienta al formato compatible con la API de Ollama."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters or {
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            }
        }

    @abstractmethod
    def execute(self, **kwargs) -> Any:
        """Ejecuta la lógica de la herramienta y retorna un resultado serializable.
        
        Puede ser un método síncrono 'def execute' o asíncrono 'async def execute'.
        """
        pass

    def get_env(self) -> Any:
        """Retorna el entorno de sesión activo (workspace, project y reglas globales)."""
        env = _active_tool_env.get()
        if env is not None:
            return env
        from cremy.core.environment import SessionEnvironment, env_manager
        if env_manager.has_active_environment():
            return env_manager.get_current()
        return SessionEnvironment(ephemeral=True)

    def run(self, _env: Optional[Any] = None, **kwargs) -> Dict[str, Any]:
        """Envoltorio seguro para ejecutar la herramienta capturando excepciones.
        Soporta automáticamente funciones síncronas o corrutinas asíncronas (asyncio),
        inyecta el entorno de sesión y garantiza una respuesta siempre serializable a JSON.
        """
        token = _active_tool_env.set(_env) if _env is not None else None
        try:
            if inspect.iscoroutinefunction(self.execute):
                result = asyncio.run(self.execute(**kwargs))
            else:
                result = self.execute(**kwargs)
                if inspect.iscoroutine(result):
                    result = asyncio.run(result)

            return {
                "success": True,
                "result": _ensure_json_serializable(result)
            }
        except ToolExecutionError as e:
            error_payload: Dict[str, Any] = {
                "success": False,
                "error": str(e) or type(e).__name__,
                "error_type": type(e).__name__,
            }
            if e.details is not None:
                error_payload["details"] = _ensure_json_serializable(e.details)
            return error_payload
        except Exception as e:
            return {
                "success": False,
                "error": str(e) or type(e).__name__,
                "error_type": type(e).__name__,
            }
        finally:
            if token is not None:
                _active_tool_env.reset(token)

