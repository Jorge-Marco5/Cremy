# Configuración por Capas y Comportamiento del Agente en Cremy

Cremy separa la **configuración estructurada** (`settings.json`), el **comportamiento del agente** (`AGENTS.md` / `CREMY.md`), los **secretos** (`keyring` / `secrets/.env`) y el **estado/caché dinámico** (`usage.json`, `models.json`, `trusted_projects.json`), permitiendo personalizar cada proyecto o workspace sin ensuciar la configuración global.

---

## Estructura de Archivos

| Ámbito | Archivo | Propósito |
| :--- | :--- | :--- |
| **Global (Config)** | `~/.config/cremy/settings.json` | Host Ollama, modelo por defecto, opciones de inferencia, política global de tools, reglas de entorno/sandbox y memoria. |
| **Global (Comportamiento)** | `~/.config/cremy/AGENTS.md` *(también `CREMY.md` o `instructions.md`)* | Instrucciones base del agente (equivalente moderno a `system_prompt`). |
| **Global (Secretos)** | Llavero del sistema o `~/.config/cremy/secrets/.env` (`0600`) | Credenciales sensibles como `TAVILY_API_KEY` (nunca se guardan en `settings.json`). |
| **Global (Estado)** | `~/.local/share/cremy/state/usage.json` | Métricas acumuladas de tokens y duración. |
| **Global (Estado)** | `~/.local/share/cremy/state/trusted_projects.json` | Lista de rutas de proyectos marcados explícitamente como confiables. |
| **Global (Caché)** | `~/.cache/cremy/models.json` | Caché del catálogo de modelos consultado en `/api/tags`. |
| **Proyecto** | `<project>/.cremy/settings.json` | Configuración versionable en Git (modelo recomendado, opciones, memoria, patrones bloqueados extra, tools desactivadas). |
| **Proyecto Local** | `<project>/.cremy/settings.local.json` | Overrides personales para ese proyecto (recomendado añadir a `.gitignore`). |
| **Proyecto (Comportamiento)** | `<project>/AGENTS.md`, `<project>/CREMY.md`, `<project>/.cremy/instructions.md` | Convenciones, arquitectura y reglas de trabajo del repositorio. |
| **Workspace** | `<workspace>/.cremy/settings.json` y `<workspace>/.cremy/AGENTS.md` | Overrides e instrucciones específicas para una conversación. |

---

## Precedencia

### Settings (`settings.json`)
De menor a mayor prioridad:
1. Defaults integrados (`DEFAULT_SETTINGS`)
2. Global (`~/.config/cremy/settings.json`)
3. Proyecto (`<project>/.cremy/settings.json`)
4. Proyecto Local (`<project>/.cremy/settings.local.json`)
5. Workspace (`<workspace>/.cremy/settings.json`)
6. Flags CLI / Sesión (`-m`, `--temperature`, `--num-ctx`, `/model`, etc.)

### Comportamiento del Agente (Markdown)
Las instrucciones Markdown se **componen aditivamente** en el *system prompt* en este orden:
1. Global (`~/.config/cremy/AGENTS.md`)
2. Proyecto (`AGENTS.md`, `CREMY.md`, `.cremy/instructions.md`)
3. Workspace (`.cremy/AGENTS.md`, `.cremy/instructions.md`)
4. Bloque dinámico del entorno activo (`SessionEnvironment`)

---

## Categorías y Claves Editables (`settings.json`)

Todas las claves estructuradas se agrupan en **5 categorías** (`general`, `options`, `tools`, `environment`, `memory`) y se direccionan mediante notación *dot-path*.

### 1. `general` — General y Modelo
| Clave | Tipo | Valor por defecto | Reglas / Notas |
| :--- | :--- | :--- | :--- |
| `app_name` | `str` | `"cremy"` | Nombre de la app / servicio en keyring. *(Sensible a seguridad)* |
| `url` | `str` | `"http://localhost:11434"` | URL del servidor Ollama. *(Sensible a seguridad)* |
| `model` | `str` | `"ollama"` | Modelo Ollama por defecto. |
| `think` | `bool` | `false` | Activa el modo razonamiento (*thinking*). |
| `stream` | `bool` | `true` | Habilita respuestas en streaming. |
| `max_iterations` | `int` | `5` | Mínimo `1`. Máximo de iteraciones de herramientas por turno. |

### 2. `options` — Opciones de Inferencia (Ollama)
Permite configurar cualquier parámetro soportado por Ollama bajo el prefijo `options.<clave>`:
- Comunes: `options.temperature` (`float`), `options.num_ctx` (`int`), `options.top_p` (`float`), `options.top_k` (`int`), `options.num_predict` (`int`), `options.repeat_penalty` (`float`), `options.seed` (`int`).
- Personalizadas: cualquier `options.<nombre>` (se infiere automáticamente `bool`, `int`, `float`, `null`, JSON o `str`).

### 3. `tools` — Herramientas (Function Calling)
| Clave | Tipo | Valor por defecto | Reglas / Notas |
| :--- | :--- | :--- | :--- |
| `tools.enabled` | `bool` | `true` | Activa o desactiva herramientas globalmente. *(Sensible a seguridad)* |
| `tools.require_confirmation` | `bool` | `true` | Política global de confirmación interactiva. *(Sensible a seguridad)* |
| `tools.tools.<nombre>.enabled` | `bool` | *según herramienta* | Activa/desactiva una herramienta específica. *(Sensible a seguridad)* |
| `tools.tools.<nombre>.require_confirmation` | `bool` | *según herramienta* | Exige confirmación o auto-aprueba una herramienta. *(Sensible a seguridad)* |

### 4. `environment` — Entorno y Sandbox
| Clave | Tipo | Valor por defecto | Reglas / Notas |
| :--- | :--- | :--- | :--- |
| `environment.workspace_auto_cleanup_on_delete` | `bool` | `true` | Borra el workspace al eliminar la conversación. *(Sensible a seguridad)* |
| `environment.max_file_size_bytes` | `int` | `2097152` (2 MiB) | Debe ser `>= 1`. *(Sensible a seguridad)* |
| `environment.blocked_project_patterns` | `list[str]` | `[".git", ".env", ".env.*", "*.pem", "*.key", "id_rsa*"]` | Patrones glob protegidos en `project`. Acepta lista separada por comas o JSON. *(Sensible a seguridad)* |
| `environment.sandbox.mode` | `choice` | `"auto"` | Valores permitidos: `auto`, `bwrap`, `restricted`. *(Sensible a seguridad)* |
| `environment.sandbox.allow_network` | `bool` | `false` | Permite acceso a red dentro del sandbox. *(Sensible a seguridad)* |
| `environment.sandbox.default_timeout` | `int` | `15` | Segundos (`>= 1`). *(Sensible a seguridad)* |
| `environment.sandbox.max_timeout` | `int` | `300` | Segundos (`>= 1`). *(Sensible a seguridad)* |
| `environment.sandbox.require_bwrap` | `bool` | `false` | Exige `bubblewrap` y rechaza fallback restringido. *(Sensible a seguridad)* |

### 5. `memory` — Memoria y Compactación
| Clave | Tipo | Valor por defecto | Reglas / Notas |
| :--- | :--- | :--- | :--- |
| `memory.enabled` | `bool` | `true` | Habilita gestión y compactación automática de contexto. |
| `memory.compact_threshold` | `float` | `0.70` | Rango permitido: `0.1` a `0.95`. |
| `memory.keep_recent_turns` | `int` | `4` | Mínimo `1`. Turnos recientes conservados sin resumir. |
| `memory.max_tool_output_chars` | `int` | `6000` | Mínimo `200`. Máximo de caracteres conservados en salidas antiguas de tools. |
| `memory.prune_old_tool_outputs` | `bool` | `true` | Recorta salidas antiguas de herramientas para ahorrar tokens. |
| `memory.summary_model` | `nullable_str` | `null` | Modelo dedicado para resumir (`null`, `none` o vacío = usar modelo activo). |

---

## Seguridad por Defecto en Proyectos

Por defecto, un proyecto externo se trata como **no confiable**:
- **Permitido**: definir `model`, `options`, `think`, `stream`, `max_iterations`, toda la sección `memory.*`, instrucciones Markdown y **endurecer** seguridad (añadir patrones a `blocked_project_patterns`, desactivar herramientas, reducir timeouts o `max_file_size_bytes`).
- **Bloqueado automáticamente (con advertencia visible)**:
  - Sobrescribir `url` (host Ollama) o `app_name`.
  - Modificar `environment.workspace_auto_cleanup_on_delete`.
  - Habilitar `environment.sandbox.allow_network: true`.
  - Desactivar `environment.sandbox.require_bwrap: false` o debilitar `sandbox.mode`.
  - Eliminar patrones bloqueados globales (`.git`, `.env`, etc.) o aumentar `max_file_size_bytes` / timeouts.
  - Auto-aprobar herramientas (`require_confirmation: false`) o reactivar herramientas desactivadas globalmente.

> **Nota al editar proyectos no confiables:** Si editas una clave sensible en `--scope project` o `--scope project_local` mediante `config set` o `config edit`, el cambio se guarda en el archivo del proyecto, pero Cremy muestra un aviso indicando que permanecerá bloqueado si relaja restricciones globales hasta que marques el proyecto como confiable.

Si confías explícitamente en un proyecto propio, puedes habilitar sus overrides completos con:

```bash
cremy config trust /ruta/al/proyecto
# Para revocar:
cremy config untrust /ruta/al/proyecto
```

---

## Comandos CLI (`cremy config` / `python main.py config`)

> Puedes ejecutar cualquiera de estos comandos como `cremy config ...` o `python main.py config ...`.

### 1. Inspeccionar configuración
Si ejecutas `config` sin subcomando ni categoría, muestra **la configuración actual completa** (todas las categorías, origen de cada clave, capas Markdown y advertencias de seguridad):

```bash
# Mostrar la configuración efectiva completa (equivalente a `cremy config show`)
cremy config

# Mostrar configuración completa evaluando también un proyecto
cremy config show -p /ruta/al/proyecto

# Filtrar por una categoría específica (general | options | tools | environment | memory)
cremy config show -c memory
cremy config show --category environment -p /ruta/al/proyecto
```

### 2. Edición interactiva por categoría (`edit`)
Abre un asistente interactivo (`questionary`) donde eliges ámbito y categoría, visualizas el valor efectivo y su origen, editas con validación en vivo y puedes restablecer o eliminar overrides:

```bash
# Asistente completo (pregunta ámbito y categoría)
cremy config edit

# Ir directo a una categoría y/o ámbito específico
cremy config edit environment --scope global
cremy config edit tools --scope project -p /ruta/al/proyecto
cremy config edit options --scope project_local
```

### 3. Edición directa por clave (`set` y `unset`)
Permite automatizar o cambiar claves individuales mediante dot-path y `--scope` (`global`, `project`, `project_local`, `workspace`):

```bash
# General y memoria (ámbito global por defecto)
cremy config set stream true
cremy config set memory.compact_threshold 0.75
cremy config set memory.summary_model null

# Opciones de inferencia en proyecto o local
cremy config set options.temperature 0.3 --scope project -p /ruta/al/proyecto
cremy config set options.num_ctx 16384 --scope project_local

# Entorno y sandbox (listas aceptan formato separado por comas o JSON)
cremy config set environment.sandbox.mode bwrap --scope global
cremy config set environment.sandbox.default_timeout 30 --scope global
cremy config set environment.blocked_project_patterns ".git, .env, *.secret" --scope project

# Herramientas (global o por herramienta)
cremy config set tools.enabled true
cremy config set tools.tools.execute_bash.require_confirmation true --scope project

# Eliminar un override (en project/project_local/workspace vuelve a heredar; en global restablece el default)
cremy config unset options.temperature --scope project_local
cremy config unset memory.compact_threshold --scope global
```

> **Sobre los ámbitos en CLI:**
> - `--scope project` y `--scope project_local` usan el directorio indicado con `-p/--project`, o el directorio actual (`cwd`) si se omite `-p`.
> - `--scope workspace` solo puede editarse dentro de una sesión interactiva activa (con `/config`), ya que requiere un workspace asociado a la conversación.

### 4. Inicialización y rutas

```bash
# Inicializar plantilla .cremy/settings.json y AGENTS.md en un proyecto
cremy config init --scope project -p /ruta/al/proyecto

# Ver rutas globales de configuración, estado y caché
cremy config paths
```

---

## Comandos Slash en Sesión Interactiva (`/config`)

Dentro de una sesión (`chat` o `resume`), el comando `/config` ofrece las mismas capacidades de inspección y edición en vivo:

```text
/config                                         # Muestra la configuración actual completa
/config show [categoría]                        # Muestra completa o filtrada por categoría
/config memory                                  # Atajo para filtrar por categoría (general|options|tools|environment|memory)
/config edit [categoría] [--scope <ámbito>]     # Abre el asistente interactivo por categoría
/config set <clave> <valor> [--scope <ámbito>]  # Modifica una clave directamente
/config unset <clave> [--scope <ámbito>]        # Elimina override o restablece default
/config help                                    # Muestra la guía rápida de /config
```

Ejemplos en sesión:

```text
/config edit environment --scope workspace
/config set options.temperature 0.2 --scope workspace
/config set environment.blocked_project_patterns '[".git", ".env", "secrets/"]' --scope project
/config unset options.temperature --scope workspace
```

- **Aplicación en caliente**: cualquier cambio sobre `environment.*` refresca inmediatamente las reglas del entorno activo (`SessionEnvironment.refresh_rules()`).
- **Ámbitos en sesión**: `--scope project` y `--scope project_local` actúan sobre el proyecto vinculado con `/project <ruta>`, y `--scope workspace` actúa sobre el workspace de la conversación actual.

---

## Comandos de Acceso Rápido (Compatibilidad)

Los comandos clásicos de la CLI siguen funcionando con total compatibilidad y operan siempre sobre el ámbito **global**:
`change_model`, `change_host`, `think`, `max_iterations`, `options`, `set_option`, `reset_options`, `tools`, `enable_tool`, `disable_tool`, `tool_confirm`, `toggle_tools`, `system_prompt` y `web_config`.

---

## Migración Automática desde `config.json`

Si ya tenías un `~/.config/cremy/config.json` anterior, Cremy lo migra automáticamente la primera vez que arranca (de forma no destructiva e idempotente, sin borrar ni modificar el archivo original):
- Settings estructurados (`tools_config` normalizado a `tools`) → `settings.json`
- `system_prompt` → `AGENTS.md`
- `models` → `~/.cache/cremy/models.json`
- `usage` → `~/.local/share/cremy/state/usage.json`
