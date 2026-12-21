# Sistema de Herramientas (Tools / Function Calling) en Cremy

Este documento describe la arquitectura, el flujo de ejecución, el manejo de errores, la configuración y el proceso de creación de herramientas (**Tools**) integradas y personalizadas en **Cremy**.

> Para conocer en detalle los entornos de trabajo (`workspace`, `project`, `sandbox`) y las rutas globales (`PlatformDirs`), consulta [Entornos y Rutas Globales](./environments.md).

---

## Tabla de Contenidos

1. [Introducción](#introducción)
2. [Arquitectura y Flujo de Ejecución (Ciclo ReAct)](#arquitectura-y-flujo-de-ejecución-ciclo-react)
3. [Estructura del Proyecto y Responsabilidades](#estructura-del-proyecto-y-responsabilidades)
4. [Herramientas Integradas por Defecto](#herramientas-integradas-por-defecto)
5. [Gestión y Comandos CLI](#gestión-y-comandos-cli)
6. [Comandos Slash (`/command`) en el Prompt](#comandos-slash-command-en-el-prompt)
7. [Validación en Tiempo de Ejecución, Seguridad y Manejo de Errores](#validación-en-tiempo-de-ejecución-seguridad-y-manejo-de-errores)
8. [Persistencia en Base de Datos](#persistencia-en-base-de-datos)
9. [Cargador de Custom Tools en `DATA_DIR`](#cargador-de-custom-tools-en-data_dir)
10. [Guía: Cómo Crear una Nueva Herramienta](#guía-cómo-crear-una-nueva-herramienta)

---

## Introducción

El sistema de herramientas (**Function Calling**) permite que los modelos de lenguaje compatibles ejecutados en Ollama (como `qwen2.5`, `qwen3.5`, `llama3.1`, `llama3.2`, `mistral`, etc.) puedan solicitar la ejecución de funciones locales de Python para consultar información en tiempo real, operar sobre archivos dentro de entornos seguros, realizar búsquedas web o ejecutar comandos de terminal.

### Características Principales
- **Esquema Estándar OpenAPI/JSON Schema**: compatible de forma nativa con la API `/api/chat` de Ollama.
- **Core 100% Ligero (stdlib)**: todas las herramientas integradas funcionan sobre la biblioteca estándar de Python para facilitar la instalación en Linux, Windows, macOS y Android/Termux.
- **Integración con Entornos y Vault**: las herramientas acceden de forma segura a `workspace`/`project`/`sandbox` vía `self.get_env()` y a credenciales vía `core/vault.py` (`keyring` con respaldo en `.env`).
- **Soporte Síncrono y Asíncrono**: implementa `def execute` o `async def execute` (`asyncio`).
- **Manejo de Errores Resiliente**: toda excepción dentro de una tool se convierte en JSON seguro (`{"success": false, "error": "...", "error_type": "..."}`) y se devuelve al agente sin abortar la conversación.
- **Cargador Automático de Custom Tools**: descubre herramientas de usuario desde `~/.local/share/cremy/tools/` (Nivel 1 `.py` en proceso y Nivel 2 `tool.json` aislado por subproceso) sin permitir sobrescribir nombres existentes.
- **Control On/Off y Confirmación Interactiva**: habilitación global/individual, confirmación `[s/n]` y límite configurable de iteraciones (`max_iterations`).

---

## Arquitectura y Flujo de Ejecución (Ciclo ReAct)

Cuando el usuario realiza una consulta mediante `req`, `chat` o `resume`, Cremy orquesta el ciclo de herramientas a través de `core/chat_service.py`:

```mermaid
sequenceDiagram
    autonumber
    actor Usuario
    participant CLI as Cremy (chat_service)
    participant Registry as ToolRegistry & Env
    participant Ollama as Servidor Ollama (/api/chat)
    participant Tool as Instancia de BaseTool
    participant DB as Base de Datos (SQLite)

    Usuario->>CLI: Envía mensaje (ej: "Lee plan.md en workspace y resume")
    CLI->>Registry: Obtiene herramientas activas (enabled=True) + contexto de entornos
    CLI->>Ollama: POST /api/chat con mensajes + system prompt de entornos + schemas

    alt El modelo genera respuesta de texto directa
        Ollama-->>CLI: Mensaje de texto final
        CLI->>Usuario: Renderiza Markdown en terminal
    else El modelo solicita una o más herramientas (tool_calls)
        Ollama-->>CLI: Mensaje con lista de tool_calls
        CLI->>DB: Guarda mensaje del asistente con tool_calls

        loop Para cada tool_call (hasta max_iterations)
            CLI->>Registry: Valida argumentos JSON, estado y confirmación
            alt Requiere confirmación previa
                CLI->>Usuario: Muestra tarjeta Rich con argumentos y solicita [s/n]
                alt Usuario responde "s"
                    CLI->>Tool: Ejecuta tool.run(_env=env, **kwargs)
                    Tool-->>CLI: Retorna JSON serializable {success, result | error}
                else Usuario responde "n"
                    CLI-->>CLI: Genera {success: false, error: "Ejecución denegada..."}
                end
            else Auto-confirmada
                CLI->>Tool: Ejecuta tool.run(_env=env, **kwargs)
                Tool-->>CLI: Retorna JSON serializable {success, result | error}
            end
            CLI->>Usuario: Muestra tarjeta del resultado o error en terminal
            CLI->>DB: Guarda mensaje con role="tool" y tool_name
            CLI->>CLI: Añade {"role": "tool", "tool_name": ..., "content": ...} al contexto
        end

        CLI->>Ollama: POST /api/chat con historial actualizado
        Ollama-->>CLI: Respuesta final sintetizada integrando los resultados
        CLI->>DB: Guarda respuesta final del asistente
        CLI->>Usuario: Renderiza la respuesta en Markdown
    end
```

---

## Estructura del Proyecto y Responsabilidades

```text
Cremy/
├── tools/
│   ├── __init__.py               # Exporta BaseTool, ToolRegistry y la instancia singleton registry
│   ├── base.py                   # BaseTool, ToolExecutionError, inyección de entorno y sanitización JSON
│   ├── registry.py               # Catálogo central, validación de unicidad y ejecutor de tools
│   ├── loader.py                 # Descubrimiento y carga de custom tools (Nivel 1 y Nivel 2)
│   ├── subprocess_tool.py        # Wrapper SubprocessTool para tools aisladas con tool.json
│   └── definitions/              # Herramientas integradas por defecto (core, 100% stdlib)
│       ├── __init__.py           # Exporta las 10 herramientas integradas
│       ├── datetime_tool.py      # get_current_datetime
│       ├── calculator_tool.py    # calculator (AST seguro)
│       ├── list_files_tool.py    # list_files (workspace / project)
│       ├── read_file_tool.py     # read_file (rangos de líneas y numeración)
│       ├── write_file_tool.py    # write_file (creación/sobrescritura controlada)
│       ├── edit_file_tool.py     # edit_file (reemplazo exacto de bloques)
│       ├── delete_file_tool.py   # delete_file (solo archivos regulares)
│       ├── bash_tool.py          # execute_bash (bwrap Linux / restricted Windows & Termux)
│       ├── web_search_tool.py    # web_search (Tavily API vía urllib + Vault)
│       └── web_extraction_tool.py# web_extraction (Tavily Extract vía urllib + Vault)
├── core/
│   ├── paths.py                  # Rutas globales PlatformDirs (CONFIG, SECRET, DATA, WORKSPACES, CUSTOM_TOOLS)
│   ├── environment.py            # SessionEnvironment, EnvironmentRules y EnvironmentManager
│   ├── vault.py                  # Gestión multiplataforma de secretos (keyring + fallback .env 0600)
│   ├── chat_service.py           # Bucle ReAct, aislamiento de errores por tool e inyección de entornos
│   ├── command_service.py        # Comandos slash (/tool, /env, /project, /help...)
│   └── core_service.py           # Handlers CLI (tools, env, web_config, max_iterations...)
├── gui/
│   ├── tools_view.py             # Tarjetas Rich para confirmación y resultados
│   └── render.py                 # Captura de tool_calls en streaming/no-streaming y render de historial
├── persistence/
│   └── db.py                     # Persistencia SQLite (conversations.project_path, messages.tool_calls/tool_name)
└── utils/
    └── helpers.py                # Configuración global en ~/.config/cremy/config.json
```

---

## Herramientas Integradas por Defecto

| Herramienta | Nombre Interno | Alias | Confirmación | Estado por Defecto | Descripción |
| :--- | :--- | :--- | :---: | :---: | :--- |
| **Fecha y Hora** | `get_current_datetime` | `/datetime`, `/time`, `/date`, `/fecha`, `/hora` | Automática | Activada | Obtiene la fecha, hora, día de la semana y formato ISO local. |
| **Calculadora** | `calculator` | `/calc` | Automática | Activada | Evalúa operaciones matemáticas de forma segura mediante análisis sintáctico (`ast`), sin usar `eval()`. |
| **Listar Archivos** | `list_files` | `/ls`, `/tree` | Automática | Activada | Lista archivos y subdirectorios en `workspace` o `project` respetando `max_depth`, `max_entries` y patrones bloqueados. |
| **Leer Archivo** | `read_file` | `/read`, `/cat` | Automática | Activada | Lee archivos de texto en `workspace` o `project` con soporte de `start_line`, `max_lines` y numeración opcional (`include_line_numbers`). |
| **Escribir Archivo** | `write_file` | `/write` | Requerida | Activada | Crea o sobrescribe un archivo UTF-8 en `workspace` (por defecto) o `project`. Exige `overwrite=true` si el archivo ya existe. |
| **Editar Archivo** | `edit_file` | `/edit` | Requerida | Activada | Edita un archivo existente reemplazando un bloque exacto (`target_block` -> `replacement_block`), preservando saltos `\r\n` / `\n`. |
| **Borrar Archivo** | `delete_file` | `/rm`, `/del` | Requerida | Activada | Elimina un archivo regular en `workspace` (por defecto) o `project`. Rechaza directorios para evitar borrados recursivos. |
| **Terminal / Sandbox** | `execute_bash` | `/bash`, `/sh`, `/cmd`, `/exec`, `/sandbox` | Requerida | Desactivada | Ejecuta comandos sobre `target="workspace"` o `target="project"`. Usa Bubblewrap (`bwrap`) en Linux PC y modo `restricted` con shell nativa (`pwsh`/`powershell`/`cmd`/`bash`) en Windows y Termux. |
| **Búsqueda Web** | `web_search` | `/search`, `/web` | Requerida | Activada | Consulta la API de Tavily Search devolviendo resultados filtrados y listos para el modelo. |
| **Extracción Web** | `web_extraction` | `/extraction`, `/extract` | Requerida | Activada | Extrae contenido limpio en Markdown o texto de 1 hasta 20 URLs mediante Tavily Extract. |

> [!IMPORTANT]
> Para usar `web_search` y `web_extraction` necesitas una API Key de [Tavily](https://app.tavily.com/). Configúrala de forma segura ejecutando `python main.py web_config` (se guarda en el llavero del sistema o en `~/.config/cremy/secrets/.env` con permisos `0600`) o exportando la variable de entorno `TAVILY_API_KEY`.

---

## Gestión y Comandos CLI

### 1. Listar herramientas, origen y advertencias de carga
Muestra la tabla con todas las herramientas registradas, su **origen** (`core`, `custom`, `custom-isolated`), estado y política de confirmación. Si alguna custom tool falló al cargarse, muestra un panel de advertencias al final:
```bash
python main.py tools
```

### 2. Activar o desactivar una herramienta específica
```bash
python main.py disable_tool -t execute_bash
python main.py enable_tool -t execute_bash
```

### 3. Configurar la política de confirmación
```bash
python main.py tool_confirm -t calculator -v true
python main.py tool_confirm -t calculator -v false
```

### 4. Conmutar herramientas globalmente
```bash
python main.py toggle_tools
```

### 5. Configurar credenciales web (Vault) y límite de iteraciones
```bash
# Guardar TAVILY_API_KEY en el llavero del sistema (o fallback .env)
python main.py web_config

# Ajustar el máximo de iteraciones ReAct por turno
python main.py max_iterations -v 8

# Ver rutas globales (incluyendo Tools personalizadas) y reglas de entornos
python main.py env
```

---

## Comandos Slash (`/command`) en el Prompt

Además de la invocación automática por el modelo, Cremy permite **ejecutar herramientas manualmente** y controlar la sesión desde el prompt en `req`, `chat` y `resume`:

### Sintaxis Soportada
1. **Ejecución simple:**
   ```text
   /<comando_o_alias> <argumentos>
   ```
   *Ejemplos:* `/calc 25 * 4 + 10`, `/datetime`, `/ls`, `/read README.md`, `/bash git status`

2. **Ejecución con instrucción para el modelo (`--`):**
   ```text
   /<comando_o_alias> <argumentos> -- <instrucción para el modelo>
   ```
   *Ejemplos:*
   - `/read README.md -- Resume los 3 puntos clave del proyecto`
   - `/calc (1500 * 1.16) - 50 -- ¿Cuánto corresponde a impuestos?`
   - `/bash git status -- Explica qué cambios están pendientes`

3. **Comandos de Control de Sesión:**
   - `/help`: Muestra la guía interactiva de comandos, alias y ejemplos.
   - `/tools`: Muestra la tabla de herramientas registradas y su estado.
   - `/env`: Muestra las rutas globales, reglas activas y el estado de `workspace` y `project`.
   - `/project <ruta>` / `/project off`: Vincula, cambia o desvincula el proyecto del usuario en la conversación actual.
   - `/clear`: Limpia el historial en memoria de la conversación activa.
   - `/model [nombre]`: Consulta o cambia temporalmente el modelo en el chat.
   - `/image <ruta> [pregunta]` (`/img`): Adjunta una imagen para modelos con soporte de visión.
   - `/exit`: Termina la sesión interactiva.

---

## Validación en Tiempo de Ejecución, Seguridad y Manejo de Errores

### 4 Niveles de Validación en `registry.execute_tool(...)`
1. **Sistema Global Habilitado**: si el sistema está apagado (`toggle_tools`), toda invocación se bloquea.
2. **Existencia en el Registro**: comprueba que la herramienta exista en el catálogo.
3. **Habilitación Individual**: rechaza herramientas desactivadas (`disable_tool`) aunque el modelo intente invocarlas.
4. **Confirmación y Argumentos**: valida que `arguments` sea un objeto JSON (`dict`) y que se haya autorizado la confirmación (`[s/n]`) cuando corresponda.

### Manejo de Errores hacia el Agente (Sin Cortar la Ejecución)
- `BaseTool.run()` envuelve toda ejecución en un `try / except`, captura `ToolExecutionError` o cualquier excepción estándar y retorna siempre un diccionario JSON serializable:
  ```json
  {
    "success": false,
    "error": "Descripción clara del error",
    "error_type": "ToolExecutionError"
  }
  ```
- Si una herramienta devuelve un objeto no serializable a JSON, `_ensure_json_serializable()` lo normaliza antes de devolverlo.
- En `core/chat_service.py`, cada `tool_call` corre dentro de su propio bloque `try / except`: si el modelo envía JSON malformado en los argumentos o ocurre cualquier fallo inesperado, el error se envía de vuelta al modelo como mensaje `role: "tool"` para que pueda corregirlo o informar al usuario sin abortar la conversación.

---

## Persistencia en Base de Datos

En SQLite (`~/.local/share/cremy/database.db`):
- Tabla `conversations`: guarda `uuid`, `name`, `model`, **`project_path`** y `created_at`.
- Tabla `messages`: guarda `role` (`'user'`, `'assistant'`, `'tool'`), `content`, `images`, `tool_calls` y `tool_name`.

Al reanudar con `python main.py resume`, Cremy restaura el historial completo de herramientas, el modelo y el proyecto vinculado.

---

## Cargador de Custom Tools en `DATA_DIR`

Para usar Cremy empaquetado desde cualquier directorio (PC o Termux), las herramientas personalizadas viven en la carpeta global de datos:

- **Linux / Termux**: `~/.local/share/cremy/tools/`
- **macOS**: `~/Library/Application Support/cremy/tools/`
- **Windows**: `%LOCALAPPDATA%\cremy\tools\`

Al arrancar, [`tools/loader.py`](../tools/loader.py) escanea esta carpeta automáticamente en orden alfabético (ignorando archivos/carpetas que inicien con `.` o `_`, y `__pycache__`) soportando **dos niveles**:

### Reglas del Cargador
1. **Unicidad estricta de nombres**: ninguna custom tool puede sobrescribir el nombre de una tool del `core` ni el de otra custom tool ya cargada (comparación insensible a mayúsculas/minúsculas). Tampoco se permiten nombres vacíos o con espacios.
2. **Aislamiento de fallos**: un error de sintaxis, un `ImportError`, un `tool.json` malformado o un nombre duplicado **nunca detiene el arranque de Cremy**. El fallo se registra en `ToolLoadReport.errors` y se muestra al ejecutar `python main.py tools`.

---

## Guía: Cómo Crear una Nueva Herramienta

### Nivel 1: Custom Tool Ligera en Python (`.py` suelto o `carpeta/tool.py`)

Ideal cuando tu herramienta solo usa la biblioteca estándar de Python o utilidades del core de Cremy (`self.get_env()`, `get_secret()`, `ToolExecutionError`).

1. Crea un archivo en `~/.local/share/cremy/tools/mi_tool.py` (o `~/.local/share/cremy/tools/mi_paquete/tool.py` si necesitas módulos auxiliares locales):

```python
from typing import Any, Dict
from cremy.tools.base import BaseTool, ToolExecutionError
from cremy.core.vault import get_secret


class MiHerramientaTool(BaseTool):
    name = "mi_herramienta"
    aliases = ["mi_cmd"]
    primary_arg = "texto"
    description = "Descripción clara de qué hace la herramienta y cuándo usarla."
    parameters = {
        "type": "object",
        "properties": {
            "texto": {
                "type": "string",
                "description": "Texto de entrada a procesar."
            }
        },
        "required": ["texto"]
    }
    require_confirmation = False
    enabled_by_default = True

    def execute(self, **kwargs) -> Dict[str, Any]:
        texto = str(kwargs.get("texto", "")).strip()
        if not texto:
            raise ToolExecutionError("El parámetro 'texto' no puede estar vacío.")

        env = self.get_env()
        # Puedes acceder a env.workspace_dir, env.project_dir, env.resolve_path(...)
        # y también a secretos del vault: token = get_secret("MI_API_KEY")
        return {
            "procesado": texto.upper(),
            "workspace": str(env.workspace_dir),
        }
```

> [!TIP]
> **Soporte Asíncrono**: también puedes definir `async def execute(self, **kwargs)` y `BaseTool.run()` gestionará `asyncio` automáticamente.

---

### Nivel 2: Custom Tool Aislada con Dependencias Propias (`carpeta/tool.json`)

Ideal para herramientas que requieren librerías pesadas o con compilación nativa (`pypdf`, `beautifulsoup4`, `pandas`, `playwright`, etc.) **sin contaminar el entorno ligero de Cremy**.

1. Crea una carpeta dentro de `~/.local/share/cremy/tools/pdf_reader/` con:
   ```text
   ~/.local/share/cremy/tools/pdf_reader/
   ├── tool.json      # Manifiesto de la herramienta
   ├── run.py         # Script de entrada (JSON por stdin -> JSON por stdout)
   └── .venv/         # (Opcional) Entorno virtual propio con sus dependencias
   ```

2. Define `tool.json`:
   ```json
   {
     "name": "pdf_reader",
     "description": "Extrae texto de un archivo PDF.",
     "aliases": ["pdf"],
     "primary_arg": "file_path",
     "require_confirmation": true,
     "enabled_by_default": true,
     "timeout": 30,
     "command": ["{venv_python}", "run.py"],
     "parameters": {
       "type": "object",
       "properties": {
         "file_path": {
           "type": "string",
           "description": "Ruta del archivo PDF a leer."
         }
       },
       "required": ["file_path"]
     }
   }
   ```
   - `{venv_python}` se resuelve automáticamente de forma multiplataforma: `.venv/Scripts/python.exe` en Windows, `.venv/bin/python` en Linux/macOS/Termux, o `sys.executable` si no hay `.venv`.
   - `{tool_dir}` se reemplaza por la ruta absoluta de la carpeta de la herramienta.

3. Implementa `run.py` siguiendo el protocolo JSON `stdin` / `stdout`:
   ```python
   import json
   import sys

   payload = json.loads(sys.stdin.read())
   args = payload["arguments"]
   env = payload["environment"]  # {"workspace_dir": "...", "project_dir": "... o None"}

   file_path = args.get("file_path")
   if not file_path:
       print(json.dumps({"error": "Debes proporcionar 'file_path'."}))
       sys.exit(0)

   # Tu lógica usando dependencias instaladas en .venv...
   print(json.dumps({"result": {"file_path": file_path, "workspace": env["workspace_dir"]}}))
   ```

---

### Modalidad Core (Herramientas Oficiales del Repositorio)

Si deseas contribuir una herramienta integrada al núcleo de Cremy:
1. Guarda la clase en `tools/definitions/<nombre>_tool.py` (usando solo stdlib).
2. Expórtala en `tools/definitions/__init__.py`.
3. Regístrala en `_register_default_tools()` dentro de `tools/registry.py`.

---

### Verificar en la CLI

```bash
python main.py tools
```
Tu nueva herramienta aparecerá inmediatamente en la tabla con su origen (`custom` o `custom-isolated`), lista para invocarse por Ollama o manualmente con `/<nombre_o_alias>`.
