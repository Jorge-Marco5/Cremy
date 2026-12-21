# Sistema de Entornos y Rutas Globales en Cremy

Este documento describe la arquitectura de **entornos de trabajo**, las **rutas globales de la aplicación (`PlatformDirs`)**, las **reglas de seguridad**, los **comandos CLI / slash** y la guía para integrar nuevas herramientas (**Tools**) con los entornos en **Cremy**.

---

## Tabla de Contenidos

1. [Introducción](#introducción)
2. [Rutas Globales de la Aplicación (`PlatformDirs`)](#rutas-globales-de-la-aplicación-platformdirs)
3. [Los Tres Entornos de Trabajo](#los-tres-entornos-de-trabajo)
4. [Reglas Globales y Configuración (`config.json`)](#reglas-globales-y-configuración-configjson)
5. [Uso desde CLI y Comandos Slash](#uso-desde-cli-y-comandos-slash)
6. [Integración con el Agente (System Prompt)](#integración-con-el-agente-system-prompt)
7. [Guía para Desarrolladores de Tools](#guía-para-desarrolladores-de-tools)

---

## Introducción

Antes de ejecutar acciones sobre archivos o comandos de terminal, Cremy separa el trabajo del agente en **entornos bien delimitados** con reglas centralizadas. Esto permite:

- Mantener los archivos de planeación, notas y borradores del agente aislados del código real del usuario.
- Vincular un proyecto del usuario únicamente cuando se necesita, persistiendo esa relación por conversación.
- Ejecutar comandos en un **sandbox** (`bwrap`) restringido exclusivamente al entorno objetivo y sin acceso a red por defecto.
- Centralizar las validaciones de seguridad (anti *path traversal*, protección de archivos sensibles y límites de tamaño/timeout) en un único lugar para todas las herramientas.

```mermaid
flowchart TD
    APP["Rutas Globales (PlatformDirs)"]
    APP --> CFG["~/.config/cremy/config.json\n(Reglas globales + tools_config)"]
    APP --> DB["~/.local/share/cremy/database.db\n(Conversaciones + project_path)"]
    APP --> WS_ROOT["~/.local/share/cremy/workspaces/<uuid>/\n(Workspace persistente por conversación)"]
    APP --> CACHE["~/.cache/cremy/ephemeral/\n(Workspace efímero para req)"]

    ENV["SessionEnvironment (Sesión activa)"]
    CFG --> ENV
    WS_ROOT --> ENV
    PROJ["Directorio de Proyecto\n(Opcional: --project / /project)"] --> ENV

    ENV -->|"resolve_path(scope, path)"| FILE_TOOLS["Tools de Archivos\n(read_file, write, edit...)"]
    ENV -->|"get_sandbox_config(target)"| SBX["Terminal Sandbox (bwrap)\nMonta solo target en rw, sin red"]
    ENV -->|"to_system_prompt_block()"| AGENT["Agente (Ollama System Prompt)"]
```

---

## Rutas Globales de la Aplicación (`PlatformDirs`)

Cremy utiliza [`platformdirs`](https://pypi.org/project/platformdirs/) (`PlatformDirs(appname="cremy", appauthor=False)`) definido en [`core/paths.py`](../core/paths.py) para almacenar configuración, base de datos, workspaces y caché en las ubicaciones estándar del sistema operativo, desacoplando los datos del usuario del código fuente del repositorio.

### Ubicación por Sistema Operativo

| Recurso | Linux (XDG) | macOS | Windows |
| :--- | :--- | :--- | :--- |
| **Configuración** (`config.json`) | `~/.config/cremy/config.json` | `~/Library/Application Support/cremy/config.json` | `%APPDATA%\cremy\config.json` |
| **Base de datos** (`database.db`) | `~/.local/share/cremy/database.db` | `~/Library/Application Support/cremy/database.db` | `%LOCALAPPDATA%\cremy\database.db` |
| **Workspaces** (por conversación) | `~/.local/share/cremy/workspaces/<uuid>/` | `~/Library/Application Support/cremy/workspaces/<uuid>/` | `%LOCALAPPDATA%\cremy\workspaces\<uuid>\` |
| **Caché efímero** (`req`) | `~/.cache/cremy/ephemeral/` | `~/Library/Caches/cremy/ephemeral/` | `%LOCALAPPDATA%\cremy\Cache\ephemeral\` |

### Migración Automática (Legacy -> Global)

Al iniciar Cremy, `ensure_app_dirs()` crea los directorios necesarios y `migrate_legacy_files()` verifica si existen archivos antiguos en la raíz del repositorio (`./config.json` y `./database.db`):

- Si el archivo existe en el repositorio y **aún no existe** en la ruta global, se **copia** automáticamente conservando metadatos (`shutil.copy2`).
- La migración es **no destructiva** (no elimina los archivos originales del repositorio) e **idempotente** (si el destino ya existe, no lo sobrescribe).

### Aislamiento en Pruebas / CI

En Linux, puedes redirigir temporalmente todas las rutas globales usando variables estándar XDG sin tocar tus datos reales:

```bash
XDG_CONFIG_HOME=/tmp/cremy_cfg \
XDG_DATA_HOME=/tmp/cremy_data \
XDG_CACHE_HOME=/tmp/cremy_cache \
python main.py env
```

---

## Los Tres Entornos de Trabajo

### 1. `workspace` (Entorno de la Conversación)
- **Ubicación**: `~/.local/share/cremy/workspaces/<conversation_uuid>/` (o un directorio temporal bajo `~/.cache/cremy/ephemeral/req-<id>/` cuando se usa `req` sin conversación).
- **Propósito**: espacio privado del agente para planes, resúmenes, borradores, scripts temporales y artefactos generados durante la charla, sin modificar el proyecto del usuario.
- **Ciclo de vida**:
  - Se crea automáticamente al iniciar o reanudar una conversación.
  - Al eliminar una conversación con `delete_chat`, su carpeta de workspace se elimina automáticamente si `workspace_auto_cleanup_on_delete` está activo.

### 2. `project` (Entorno del Proyecto del Usuario)
- **Ubicación**: cualquier directorio local existente elegido por el usuario.
- **Vinculación opcional**: al iniciar `chat`, **no** hay ningún proyecto vinculado por defecto (solo está activo `workspace`). El usuario decide cuándo vincular uno mediante `--project <ruta>` o `/project <ruta>`.
- **Persistencia**: la ruta vinculada se guarda en la columna `project_path` de la tabla `conversations` en SQLite, por lo que al ejecutar `resume` se restaura automáticamente.
- **Protecciones**:
  - Validación estricta contra *path traversal* (`../`, rutas absolutas externas y *symlinks* que apunten fuera del directorio del proyecto).
  - Bloqueo automático de archivos y carpetas sensibles según `blocked_project_patterns` (por defecto `.git`, `.env`, `.env.*`, `*.pem`, `*.key`, `id_rsa*`).

### 3. `terminal` / `sandbox` (Ejecución Aislada de Comandos)
- **Aislamiento por objetivo (`target`)**: al invocar el sandbox (`execute_sandbox`), se elige explícitamente `target="workspace"` (por defecto) o `target="project"`.
- **Montaje exclusivo**: Bubblewrap (`bwrap`) monta en lectura/escritura (`--bind`) **únicamente** el directorio del `target` seleccionado más un `/tmp` efímero que se destruye al finalizar.
- **Red y timeouts**:
  - Sin acceso a red por defecto (`--unshare-net`).
  - Timeout por defecto y límite máximo controlados por la configuración global (`sandbox.default_timeout` y `sandbox.max_timeout`).
  - Si `target="project"` y no hay proyecto vinculado, la herramienta devuelve un error controlado (`ToolExecutionError`) al agente sin abortar la sesión.

---

## Reglas Globales y Configuración (`config.json`)

Las reglas globales se almacenan bajo la clave `"environment"` en `~/.config/cremy/config.json`. Si no existen en el archivo, Cremy aplica estos valores por defecto:

```json
{
  "environment": {
    "workspace_auto_cleanup_on_delete": true,
    "max_file_size_bytes": 2097152,
    "blocked_project_patterns": [
      ".git",
      ".env",
      ".env.*",
      "*.pem",
      "*.key",
      "id_rsa*"
    ],
    "sandbox": {
      "allow_network": false,
      "default_timeout": 15,
      "max_timeout": 120,
      "require_bwrap": true
    }
  }
}
```

| Opción | Tipo | Defecto | Descripción |
| :--- | :--- | :---: | :--- |
| `workspace_auto_cleanup_on_delete` | `bool` | `true` | Elimina `~/.local/share/cremy/workspaces/<uuid>` al borrar una conversación. |
| `max_file_size_bytes` | `int` | `2097152` (2 MB) | Tamaño máximo permitido para operaciones de lectura/escritura de archivos. |
| `blocked_project_patterns` | `list[str]` | `[".git", ".env", ...]` | Patrones `fnmatch` bloqueados dentro de `project` (no restringen `workspace`). |
| `sandbox.allow_network` | `bool` | `false` | Permite o bloquea acceso a red dentro del sandbox (`--unshare-net`). |
| `sandbox.default_timeout` | `int` | `15` | Tiempo límite por defecto en segundos para comandos en sandbox. |
| `sandbox.max_timeout` | `int` | `120` | Límite máximo de timeout que el agente puede solicitar. |
| `sandbox.require_bwrap` | `bool` | `true` | Exige `bwrap` instalado para ejecutar comandos en sandbox. |

---

## Uso desde CLI y Comandos Slash

### Comandos CLI

```bash
# Consultar rutas globales (PlatformDirs) y reglas configuradas
python main.py env

# Iniciar chat solo con workspace (sin proyecto vinculado)
python main.py chat

# Iniciar chat vinculando un proyecto desde el principio
python main.py chat -p /ruta/a/mi/proyecto

# Reanudar chat (restaura automáticamente el proyecto guardado, o permite sobrescribirlo)
python main.py resume
python main.py resume -p /otra/ruta/de/proyecto

# Consulta rápida con workspace efímero y proyecto temporal
python main.py req -p /ruta/a/mi/proyecto
```

### Comandos Slash Interactivos (dentro de `chat` / `resume`)

| Comando | Descripción |
| :--- | :--- |
| `/env` | Muestra en tablas Rich las rutas globales, las reglas activas y el estado actual de `workspace` y `project`. |
| `/project` | Muestra qué proyecto está vinculado actualmente y la ayuda de uso. |
| `/project <ruta>` | Valida, vincula (o cambia) el proyecto del usuario en la sesión activa y lo guarda en SQLite. |
| `/project off` | Desvincula el proyecto actual (también acepta `none`, `clear`, `--clear`), dejando activo únicamente el `workspace`. |

---

## Integración con el Agente (System Prompt)

Cuando existe una sesión activa, [`core/chat_service.py`](../core/chat_service.py) anexa automáticamente `env.to_system_prompt_block()` al mensaje `system` enviado a Ollama. De esta forma, el modelo sabe en cada turno:

- Que cuenta con un `workspace` aislado para planeación, notas y archivos temporales.
- Si existe un `project` vinculado (y su ruta) o si debe pedirle al usuario vincularlo con `/project <ruta>`.
- Las restricciones del `sandbox` (objetivo `workspace`/`project`, red y timeout máximo).

---

## Guía para Desarrolladores de Tools

Todas las clases que heredan de [`BaseTool`](../tools/base.py) reciben acceso automático al entorno activo mediante `self.get_env()` sin necesidad de cambiar la firma `execute(self, **kwargs)`.

### 1. Resolver rutas de archivos de forma segura

```python
from typing import Any, Dict
from cremy.tools.base import BaseTool, ToolExecutionError

class WriteWorkspaceFileTool(BaseTool):
    name = "write_file"
    description = "Escribe un archivo dentro del entorno 'workspace' o 'project'."
    parameters = {
        "type": "object",
        "properties": {
            "scope": {"type": "string", "enum": ["workspace", "project"], "default": "workspace"},
            "file_path": {"type": "string"},
            "content": {"type": "string"},
        },
        "required": ["file_path", "content"],
    }

    def execute(self, **kwargs) -> Dict[str, Any]:
        env = self.get_env()
        scope = kwargs.get("scope", "workspace")
        content = kwargs["content"]

        if len(content.encode("utf-8")) > env.rules.max_file_size_bytes:
            raise ToolExecutionError("El contenido excede el límite máximo configurado.")

        # Valida contención dentro del entorno y patrones bloqueados en 'project'
        target = env.resolve_path(scope, kwargs["file_path"], allow_missing=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

        return {"scope": scope, "file_path": str(target), "written_bytes": len(content.encode("utf-8"))}
```

### 2. Configurar ejecución en Sandbox

```python
sbx_cfg = self.get_env().get_sandbox_config(target=kwargs.get("target", "workspace"))
# sbx_cfg.mount_dir, sbx_cfg.workdir, sbx_cfg.allow_network,
# sbx_cfg.default_timeout, sbx_cfg.max_timeout
```

### 3. Manejo de errores hacia el agente

Cualquier `ToolExecutionError` o excepción estándar lanzada dentro de `execute()` es capturada por `BaseTool.run()`, convertida en una respuesta JSON segura (`{"success": False, "error": "...", "error_type": "..."}`) y enviada de vuelta al agente para que pueda reaccionar sin detener la conversación.
