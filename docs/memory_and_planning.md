# Memoria de Contexto y Planificación de Tareas en Cremy

Este documento describe cómo gestiona **Cremy** la memoria de contexto del agente (truncado de herramientas, poda de salidas antiguas, compactación progresiva y persistencia en SQLite) y cómo utilizar el sistema de **planificación estructurada (`/plan`)** para abordar tareas complejas de forma controlada.

---

## Tabla de Contenidos

1. [Arquitectura General](#arquitectura-general)
2. [Memoria de Contexto y Compactación](#memoria-de-contexto-y-compactación)
   - [Capas del Payload enviado al Modelo](#capas-del-payload-enviado-al-modelo)
   - [Truncado y Poda de Resultados de Herramientas](#truncado-y-poda-de-resultados-de-herramientas)
   - [Presupuesto de Tokens y Compactación Automática](#presupuesto-de-tokens-y-compactación-automática)
   - [Persistencia y Reanudación (`resume`)](#persistencia-y-reanudación-resume)
   - [Comandos `/memory` y `/compact`](#comandos-memory-y-compact)
   - [Configuración en `settings.json`](#configuración-en-settingsjson)
3. [Planificación Estructurada (`/plan`)](#planificación-estructurada-plan)
   - [Flujo Plan-then-Execute](#flujo-plan-then-execute)
   - [Modo Solo Lectura y Seguridad de Herramientas](#modo-solo-lectura-y-seguridad-de-herramientas)
   - [Referencia de Subcomandos `/plan`](#referencia-de-subcomandos-plan)
   - [Persistencia en `workspace/plan.json`](#persistencia-en-workspaceplanjson)
4. [Ejemplo de Flujo de Trabajo Completo](#ejemplo-de-flujo-de-trabajo-completo)
5. [Buenas Prácticas con Modelos Locales](#buenas-prácticas-con-modelos-locales)

---

## Arquitectura General

Para evitar que las sesiones largas o con múltiples llamadas a herramientas agoten la ventana de contexto del modelo, Cremy separa el **historial completo** (guardado en SQLite para auditoría y visualización) de la **ventana activa** que se envía en cada petición a `/api/chat`:

```mermaid
flowchart TD
    DB["SQLite (database.db)\nHistorial completo + memory_summary + summarized_until_id"]
    WS["Workspace (<workspace_dir>)\nplan.json + outputs/tool_*.txt"]
    CM["ContextManager\nPresupuesto de tokens · Poda · Compactación"]
    PM["PlanManager\nEstado del plan activo ([x] / [>] / [ ])"]

    DB -->|"Al reanudar (resume)"| CM
    WS -->|"plan.json"| PM
    CM -->|"Salidas > max_tool_output_chars"| WS

    CM -->|"Memoria resumida + Turnos recientes"| PAYLOAD["Payload a Ollama (/api/chat)"]
    PM -->|"Bloque compacto del plan"| PAYLOAD
    PAYLOAD -->|"prompt_eval_count real"| CM
```

---

## Memoria de Contexto y Compactación

### Capas del Payload enviado al Modelo

En cada turno, Cremy construye los mensajes enviados a Ollama en este orden:

1. **System Prompt base y entorno**: instrucciones globales (`AGENTS.md`), instrucciones del proyecto/workspace y bloque de `SessionEnvironment`.
2. **Memoria resumida** *(si existe)*: bloque `[Memoria resumida de acciones y resultados previos]` con el resumen estructurado de los turnos compactados.
3. **Plan activo** *(si existe un plan aprobado o en progreso)*: bloque `[Plan activo (...)]` con los pasos y el resumen breve de cada paso completado.
4. **Ventana reciente de turnos atómicos**: últimos turnos completos agrupados de forma indivisible (`user` → `assistant(tool_calls)` → `tool*` → `assistant`), evitando dejar mensajes `tool` huérfanos.

---

### Truncado y Poda de Resultados de Herramientas

Las salidas de herramientas como `read_file`, `execute_bash` o `web_extraction` suelen ser el principal motivo por el que se agota el contexto. Cremy aplica dos niveles de protección:

1. **Truncado al entrar (`max_tool_output_chars`)**:
   - Si la salida de una herramienta supera el límite configurado (por defecto **6,000 caracteres**), Cremy conserva el inicio y el final como vista previa y guarda la salida completa en `<workspace_dir>/outputs/tool_<seq>_<nombre>.txt`.
   - El agente recibe la ruta relativa en `workspace` para poder consultar partes específicas con `read_file` (`scope="workspace"`) solo si lo necesita.
2. **Poda de resultados antiguos (`prune_old_tool_outputs`)**:
   - Al construir el payload, los últimos **2 turnos** conservan las salidas de herramientas completas.
   - En turnos anteriores dentro de la ventana activa, los mensajes `role="tool"` se reemplazan en el payload por un indicador compacto (ej. `[tool:read_file -> OK (14200 chars); salida antigua podada]`) sin alterar los datos guardados en SQLite.

---

### Presupuesto de Tokens y Compactación Automática

* **Medición real**: en cada respuesta de Ollama, Cremy captura `prompt_eval_count` y muestra el uso de contexto junto a las métricas de velocidad:
  ```text
  AB: 185 tokens  ⌛︎: 2.4s  >>: 77.08 tk/s  CTX: 3420/32768 (10%)
  ```
* **Cálculo del límite efectivo**: toma `options.num_ctx` si está configurado; de lo contrario usa `context_length` reportado por el modelo en Ollama (o `8192` como respaldo).
* **Auto-compactación**: antes de enviar un nuevo turno, si el uso alcanza `compact_threshold` (por defecto **70%**) y existen más turnos que `keep_recent_turns` (por defecto **4**), Cremy comprime automáticamente los turnos más antiguos en un resumen Markdown estructurado con 5 secciones:
  * `Objetivo actual`
  * `Acciones realizadas y resultados`
  * `Archivos y comandos clave`
  * `Decisiones y restricciones`
  * `Pendiente`
* La compactación se ejecuta sin herramientas (`tools: []`) y con `think: False`. Si ocurre un error de red, Cremy muestra una advertencia y mantiene la sesión intacta sin perder mensajes.

---

### Persistencia y Reanudación (`resume`)

La tabla `conversations` en SQLite almacena:
* `memory_summary`: último resumen compactado.
* `summarized_until_id`: ID del último mensaje incorporado al resumen.

Al reanudar una conversación con `cremy resume`:
* Si existe un resumen persistido, Cremy carga `memory_summary` y trae únicamente los mensajes posteriores a `summarized_until_id` (en lugar de cargar 20 mensajes crudos a ciegas).
* Restaura correctamente `tool_name` e `id` de cada mensaje y sanea el inicio de la ventana para evitar mensajes `tool` huérfanos.

---

### Comandos `/memory` y `/compact`

Dentro de cualquier sesión interactiva (`chat` o `resume`):

| Comando | Descripción |
| :--- | :--- |
| `/memory` | Muestra un panel con el modelo activo, tokens usados vs. límite efectivo (%), mensajes y turnos en ventana, último `prompt_eval_count` real de Ollama y el resumen compactado actual. |
| `/compact` | Fuerza la compactación manual de los turnos antiguos, persiste el resumen en SQLite y muestra la reducción estimada de tokens. |
| `/clear` | Limpia la ventana de mensajes en memoria, el resumen activo y el estado en memoria del plan actual. |

---

### Configuración en `settings.json`

Puedes ajustar el comportamiento de la memoria a nivel global (`~/.config/cremy/settings.json`), de proyecto (`.cremy/settings.json`) o de workspace:

```json
{
  "memory": {
    "enabled": true,
    "compact_threshold": 0.70,
    "keep_recent_turns": 4,
    "max_tool_output_chars": 6000,
    "prune_old_tool_outputs": true,
    "summary_model": null
  }
}
```

| Clave | Por defecto | Descripción |
| :--- | :---: | :--- |
| `enabled` | `true` | Activa o desactiva la compactación automática al superar el umbral. |
| `compact_threshold` | `0.70` | Porcentaje del contexto efectivo (`0.1` a `0.95`) que dispara la auto-compactación. |
| `keep_recent_turns` | `4` | Cantidad mínima de turnos atómicos recientes que se conservan sin compactar. |
| `max_tool_output_chars` | `6000` | Máximo de caracteres por resultado de herramienta antes de truncar y respaldar en `workspace/outputs/`. |
| `prune_old_tool_outputs` | `true` | Sustituye outputs de herramientas de turnos antiguos por stubs compactos al armar el payload. |
| `summary_model` | `null` | Modelo alternativo opcional para resumir (ej. `"qwen2.5:3b"`). Si es `null`, usa el modelo activo. |

---

## Planificación Estructurada (`/plan`)

Para tareas de múltiples pasos (refactorizaciones, nuevas funcionalidades, depuración compleja), `/plan` permite separar el **análisis** de la **ejecución** y mantener un estado compacto del progreso.

### Flujo Plan-then-Execute

```mermaid
flowchart LR
    A["/plan &lt;objetivo&gt;"] --> B["Exploración en modo solo lectura"]
    B --> C["Generación y guardado de workspace/plan.json"]
    C --> D{"Selector interactivo"}
    D -->|"Aprobar y ejecutar paso 1"| E["Ejecuta Paso 1 y marca [x]"]
    D -->|"Solo aprobar"| F["Plan activo en system prompt"]
    D -->|"Descartar"| G["Elimina plan.json"]
    E --> H["/plan next para siguientes pasos"]
    F --> H
```

1. **Fase de planificación (`/plan <objetivo>`)**: el agente analiza el objetivo usando solo herramientas de lectura y devuelve un plan estructurado (JSON con `goal`, `steps` y `verification`; si un modelo pequeño responde en lista numerada Markdown, Cremy lo parsea automáticamente como respaldo).
2. **Aprobación interactiva**: Cremy renderiza el plan en una tabla Rich y ofrece 3 acciones:
   * **Aprobar y ejecutar paso 1 ahora**: marca el plan en progreso y ejecuta el primer paso con un prompt enfocado únicamente en ese paso.
   * **Solo aprobar (avanzar manualmente con `/plan next`)**: activa el plan en el system prompt y devuelve el control al usuario.
   * **Descartar plan**: elimina el borrador y `workspace/plan.json`.
3. **Ejecución paso a paso (`/plan next`)**:
   * Marca el siguiente paso pendiente como `in_progress` (`[>]`) y pide al agente ejecutar solo ese paso.
   * Al terminar, guarda un resumen corto (1–2 líneas) en `result_summary`, marca el paso como `done` (`[x]`) y actualiza `workspace/plan.json`.
   * Cuando todos los pasos terminan, el plan pasa automáticamente a estado `completed`.

---

### Modo Solo Lectura y Seguridad de Herramientas

Durante `/plan <objetivo>`, Cremy activa `read_only_tools=True` tanto en el esquema enviado a Ollama como en el bucle de ejecución:

* **Permitidas (`read_only = True`)**: `list_files`, `read_file`, `get_current_datetime`, `calculator`, `web_search`, `web_extraction`.
* **Bloqueadas en planificación (`read_only = False`)**: `write_file`, `edit_file`, `delete_file`, `execute_bash` y cualquier herramienta personalizada que no declare explícitamente `read_only = True`.

Si un modelo intenta invocar una herramienta mutadora durante la planificación, Cremy la rechaza con `ReadOnlyModeError` sin modificar ningún archivo.

---

### Referencia de Subcomandos `/plan`

| Comando | Acción |
| :--- | :--- |
| `/plan <objetivo>` | Inicia el modo planificación en solo lectura, genera el plan, lo guarda y solicita aprobación. |
| `/plan` o `/plan status` | Muestra la tabla Rich del plan activo, progreso por paso y criterios de verificación. |
| `/plan next` o `/plan run` | Ejecuta el siguiente paso pendiente (o retoma el paso `in_progress`) y registra su resultado. |
| `/plan done <n> [nota]` | Marca manualmente el paso `#n` como completado (`[x]`) con una nota opcional. |
| `/plan skip <n> [nota]` | Marca el paso `#n` como omitido (`[-]`). |
| `/plan clear` | Descarta el plan activo y elimina `workspace/plan.json`. |

---

### Persistencia en `workspace/plan.json`

El plan se guarda en `~/.local/share/cremy/workspaces/<uuid>/plan.json` con esta estructura:

```json
{
  "goal": "Refactorizar el módulo de autenticación",
  "status": "in_progress",
  "steps": [
    {
      "id": 1,
      "title": "Revisar endpoints actuales",
      "description": "Inspeccionar src/auth.py y detectar duplicaciones",
      "files": ["src/auth.py"],
      "status": "done",
      "result_summary": "Identificados 3 endpoints que repiten validación de JWT."
    },
    {
      "id": 2,
      "title": "Extraer validador de tokens",
      "description": "Crear helper reutilizable y actualizar imports",
      "files": ["src/token_validator.py", "src/auth.py"],
      "status": "pending",
      "result_summary": ""
    }
  ],
  "verification": ["Ejecutar pytest tests/test_auth.py"],
  "created_at": "2026-12-29T18:00:00+00:00",
  "updated_at": "2026-12-29T18:05:12+00:00"
}
```

Al reanudar la conversación con `cremy resume`, Cremy restaura automáticamente `plan.json` y muestra el progreso pendiente (`Plan activo restaurado: ...`), permitiéndote continuar directamente con `/plan next`.

---

## Ejemplo de Flujo de Trabajo Completo

```text
# 1. Iniciar sesión vinculada a tu proyecto
cremy chat -p /ruta/a/mi-proyecto

# 2. Planificar antes de editar (solo lectura)
Usuario: /plan Agregar soporte de exportación CSV en el módulo de reportes
  -> El agente inspecciona archivos con list_files / read_file
  -> Muestra la tabla del plan y preguntas de confirmación
  -> Eliges "Aprobar y ejecutar paso 1 ahora"

# 3. Revisar estado y avanzar paso a paso
Usuario: /plan status
Usuario: /plan next

# 4. Consultar consumo de memoria o compactar si llevas varios pasos largos
Usuario: /memory
Usuario: /compact

# 5. Salir y retomar más tarde sin perder el contexto ni el plan
Usuario: /exit
cremy resume
  -> Restaura memoria compactada (SQLite) + plan activo (workspace/plan.json)
Usuario: /plan next
```

---

## Buenas Prácticas con Modelos Locales

* **Usa `summary_model` para sesiones con modelos pesados**: si trabajas con un modelo grande (ej. 14B/32B), configurar un modelo rápido de 3B–7B en `memory.summary_model` hace que `/compact` y la auto-compactación tarden solo un par de segundos.
* **Ajusta `num_ctx` a tu VRAM**: si limitas la ventana con `set_option -k num_ctx -v 8192`, el presupuesto de `ContextManager` se adapta automáticamente a esos `8192` tokens y compacta antes de que Ollama recorte el historial silenciosamente.
* **Combina `/plan` con pasos pequeños**: cuando los pasos están bien acotados, cada `/plan next` consume pocos tokens y deja un resumen limpio en `plan.json`, permitiendo completar tareas largas incluso en modelos locales con ventanas de 8k–16k.
