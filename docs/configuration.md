# Configuración por Capas y Comportamiento del Agente en Cremy

Cremy separa la **configuración estructurada** (`settings.json`), el **comportamiento del agente** (`AGENTS.md` / `CREMY.md`) y el **estado/caché dinámico** (`usage.json`, `models.json`, `trusted_projects.json`), permitiendo personalizar cada proyecto o workspace sin ensuciar la configuración global.

---

## Estructura de Archivos

| Ámbito | Archivo | Propósito |
| :--- | :--- | :--- |
| **Global (Config)** | `~/.config/cremy/settings.json` | Host Ollama, modelo por defecto, opciones, política global de tools y reglas de sandbox. |
| **Global (Comportamiento)** | `~/.config/cremy/AGENTS.md` | Instrucciones base del agente (equivalente moderno a `system_prompt`). |
| **Global (Estado)** | `~/.local/share/cremy/state/usage.json` | Métricas acumuladas de tokens y duración. |
| **Global (Estado)** | `~/.local/share/cremy/state/trusted_projects.json` | Lista de rutas de proyectos marcados explícitamente como confiables. |
| **Global (Caché)** | `~/.cache/cremy/models.json` | Caché del catálogo de modelos consultado en `/api/tags`. |
| **Proyecto** | `<project>/.cremy/settings.json` | Configuración versionable en Git (modelo recomendado, opciones, patrones bloqueados extra, tools desactivadas). |
| **Proyecto Local** | `<project>/.cremy/settings.local.json` | Overrides personales para ese proyecto (recomendado añadir a `.gitignore`). |
| **Proyecto (Comportamiento)** | `<project>/AGENTS.md`, `<project>/CREMY.md`, `<project>/.cremy/instructions.md` | Convenciones, arquitectura y reglas de trabajo del repositorio. |
| **Workspace** | `<workspace>/.cremy/settings.json` y `<workspace>/.cremy/AGENTS.md` | Overrides e instrucciones específicas para una conversación. |

---

## Precedencia

### Settings (`settings.json`)
De menor a mayor prioridad:
1. Defaults integrados
2. Global (`~/.config/cremy/settings.json`)
3. Proyecto (`<project>/.cremy/settings.json`)
4. Proyecto Local (`<project>/.cremy/settings.local.json`)
5. Workspace (`<workspace>/.cremy/settings.json`)
6. Flags CLI / Sesión (`-m`, `--temperature`, `/model`, etc.)

### Comportamiento del Agente (Markdown)
Las instrucciones Markdown se **componen aditivamente** en el *system prompt* en este orden:
1. Global (`~/.config/cremy/AGENTS.md`)
2. Proyecto (`AGENTS.md`, `CREMY.md`, `.cremy/instructions.md`)
3. Workspace (`.cremy/AGENTS.md`, `.cremy/instructions.md`)
4. Bloque dinámico del entorno activo (`SessionEnvironment`)

---

## Seguridad por Defecto en Proyectos

Por defecto, un proyecto externo se trata como **no confiable**:
- **Permitido**: definir `model`, `options`, `think`, `stream`, `max_iterations`, instrucciones Markdown y **endurecer** seguridad (añadir patrones a `blocked_project_patterns`, desactivar herramientas, reducir timeouts o `max_file_size_bytes`).
- **Bloqueado automáticamente (con advertencia visible)**:
  - Sobrescribir `url` (host Ollama) o `app_name`.
  - Habilitar `environment.sandbox.allow_network: true`.
  - Desactivar `environment.sandbox.require_bwrap: false` o debilitar `sandbox.mode`.
  - Eliminar patrones bloqueados globales (`.git`, `.env`, etc.) o aumentar límites de archivo/timeout.
  - Auto-aprobar herramientas (`require_confirmation: false`) o reactivar herramientas desactivadas globalmente.

Si confías explícitamente en un proyecto propio, puedes habilitar sus overrides completos con:

```bash
cremy config trust /ruta/al/proyecto
# Para revocar:
cremy config untrust /ruta/al/proyecto
```

---

## Comandos CLI y Slash

```bash
# Inspeccionar configuración efectiva, origen de cada clave y advertencias de seguridad
cremy config show
cremy config show -p /ruta/al/proyecto

# Inicializar plantilla .cremy/settings.json y AGENTS.md en un proyecto
cremy config init --scope project -p /ruta/al/proyecto

# Ver rutas globales de configuración, estado y caché
cremy config paths
```

Dentro de una sesión interactiva (`chat` / `resume`), usa `/config` para inspeccionar en vivo las capas activas y las advertencias de seguridad del proyecto vinculado.

---

## Migración Automática desde `config.json`

Si ya tenías un `~/.config/cremy/config.json` anterior, Cremy lo migra automáticamente la primera vez que arranca (sin borrar ni modificar el archivo original):
- Settings estructurados → `settings.json`
- `system_prompt` → `AGENTS.md`
- `models` → `~/.cache/cremy/models.json`
- `usage` → `~/.local/share/cremy/state/usage.json`
