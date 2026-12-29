from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from cremy.gui.theme import CatppuccinMocha, console

VALID_STEP_STATUSES = {"pending", "in_progress", "done", "failed", "skipped"}
VALID_PLAN_STATUSES = {"draft", "approved", "in_progress", "completed", "cancelled"}

STATUS_ICONS = {
    "pending": "[ ]",
    "in_progress": "[>]",
    "done": "[x]",
    "failed": "[!]",
    "skipped": "[-]",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class PlanStep:
    """Representa un paso individual dentro de un plan estructurado."""

    id: int
    title: str
    description: str = ""
    files: List[str] = field(default_factory=list)
    status: str = "pending"
    result_summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": int(self.id),
            "title": str(self.title),
            "description": str(self.description or ""),
            "files": [str(f) for f in (self.files or [])],
            "status": self.status if self.status in VALID_STEP_STATUSES else "pending",
            "result_summary": str(self.result_summary or ""),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], default_id: int = 1) -> "PlanStep":
        raw_status = str(data.get("status", "pending")).lower().strip()
        status = raw_status if raw_status in VALID_STEP_STATUSES else "pending"
        raw_files = data.get("files") or []
        if isinstance(raw_files, str):
            files = [raw_files] if raw_files.strip() else []
        elif isinstance(raw_files, list):
            files = [str(f).strip() for f in raw_files if str(f).strip()]
        else:
            files = []

        return cls(
            id=int(data.get("id", default_id)),
            title=str(data.get("title") or f"Paso {default_id}").strip(),
            description=str(data.get("description") or "").strip(),
            files=files,
            status=status,
            result_summary=str(data.get("result_summary") or "").strip(),
        )


@dataclass
class TaskPlan:
    """Representa un plan de ejecución estructurado para una tarea del usuario."""

    goal: str
    steps: List[PlanStep] = field(default_factory=list)
    verification: List[str] = field(default_factory=list)
    status: str = "draft"
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goal": str(self.goal),
            "status": self.status if self.status in VALID_PLAN_STATUSES else "draft",
            "steps": [step.to_dict() for step in self.steps],
            "verification": [str(v) for v in (self.verification or [])],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TaskPlan":
        raw_status = str(data.get("status", "draft")).lower().strip()
        status = raw_status if raw_status in VALID_PLAN_STATUSES else "draft"
        raw_steps = data.get("steps") or []
        steps = [
            PlanStep.from_dict(s, default_id=idx)
            for idx, s in enumerate(raw_steps, start=1)
            if isinstance(s, dict)
        ]
        raw_verif = data.get("verification") or []
        verification = (
            [str(v).strip() for v in raw_verif if str(v).strip()]
            if isinstance(raw_verif, list)
            else ([str(raw_verif).strip()] if str(raw_verif).strip() else [])
        )
        return cls(
            goal=str(data.get("goal") or "Tarea planificada").strip(),
            steps=steps,
            verification=verification,
            status=status,
            created_at=str(data.get("created_at") or _now_iso()),
            updated_at=str(data.get("updated_at") or _now_iso()),
        )

    def get_step(self, step_id: int) -> Optional[PlanStep]:
        for step in self.steps:
            if step.id == int(step_id):
                return step
        return None

    def get_in_progress_step(self) -> Optional[PlanStep]:
        for step in self.steps:
            if step.status == "in_progress":
                return step
        return None

    def get_next_pending_step(self) -> Optional[PlanStep]:
        for step in self.steps:
            if step.status == "pending":
                return step
        return None

    def progress_counts(self) -> Tuple[int, int]:
        """Retorna (completados_o_omitidos, total)."""
        total = len(self.steps)
        completed = sum(1 for s in self.steps if s.status in ("done", "skipped"))
        return completed, total

    def mark_step(self, step_id: int, status: str, result_summary: str = "") -> bool:
        """Actualiza el estado de un paso y recalcula el estado global del plan."""
        if status not in VALID_STEP_STATUSES:
            return False
        step = self.get_step(step_id)
        if step is None:
            return False

        step.status = status
        if result_summary and result_summary.strip():
            step.result_summary = result_summary.strip()

        if status == "in_progress":
            self.status = "in_progress"
        else:
            remaining = [s for s in self.steps if s.status in ("pending", "in_progress")]
            if not remaining and self.steps:
                self.status = "completed"
            elif self.status == "draft":
                self.status = "in_progress"

        self.updated_at = _now_iso()
        return True

    def to_system_prompt_block(self) -> str:
        """Genera un bloque compacto del estado del plan para inyectar en el system prompt."""
        done_count, total = self.progress_counts()
        lines = [
            f"[Plan activo ({self.status}, {done_count}/{total}): {self.goal}]"
        ]
        for step in self.steps:
            icon = STATUS_ICONS.get(step.status, "[ ]")
            line = f"{step.id}. {icon} {step.title}"
            if step.status == "in_progress":
                line += "  <-- PASO ACTUAL"
            elif step.result_summary:
                line += f" -> {step.result_summary}"
            lines.append(line)

        if self.verification:
            lines.append("Verificación esperada: " + "; ".join(self.verification[:4]))

        return "\n".join(lines)


def build_planning_prompt(goal: str) -> str:
    """Construye el prompt de planificación en modo solo lectura."""
    return (
        f"Objetivo a planificar: {goal.strip()}\n\n"
        "Instrucciones de modo planificación:\n"
        "1. Estás en MODO PLANIFICACIÓN (solo lectura). NO modifiques archivos ni ejecutes comandos destructivos.\n"
        "2. Si necesitas contexto del proyecto, usa herramientas de solo lectura (`list_files`, `read_file`, etc.).\n"
        "3. Al finalizar, devuelve un plan concreto y accionable en un bloque JSON con este esquema exacto:\n"
        "```json\n"
        "{\n"
        '  "goal": "resumen breve del objetivo",\n'
        '  "steps": [\n'
        "    {\n"
        '      "title": "Título corto del paso",\n'
        '      "description": "Qué hacer exactamente en este paso",\n'
        '      "files": ["ruta/archivo1.py"]\n'
        "    }\n"
        "  ],\n"
        '  "verification": ["Cómo verificar que la tarea quedó bien"]\n'
        "}\n"
        "```"
    )


def build_step_execution_prompt(plan: TaskPlan, step: PlanStep) -> str:
    """Construye el prompt enfocado en ejecutar un único paso del plan activo."""
    files_hint = f"\nArchivos relacionados: {', '.join(step.files)}" if step.files else ""
    desc_hint = f"\nDetalle: {step.description}" if step.description else ""
    return (
        f"Ejecuta ÚNICAMENTE el Paso {step.id} del plan activo:\n"
        f"- Paso {step.id}: {step.title}{desc_hint}{files_hint}\n\n"
        "Realiza los cambios o verificaciones necesarios para completar este paso. "
        "No avances a pasos posteriores todavía. Al terminar, incluye un resumen breve (1-2 líneas) "
        "con lo realizado y el resultado obtenido."
    )


def extract_short_result_summary(response_text: Optional[str], max_chars: int = 240) -> str:
    """Extrae un resumen breve y limpio de la respuesta del modelo tras completar un paso."""
    if not response_text or not str(response_text).strip():
        return "Paso completado."
    cleaned_lines = [
        line.strip().lstrip("-*•# ").strip()
        for line in str(response_text).splitlines()
        if line.strip() and not line.strip().startswith("```")
    ]
    joined = " ".join(cleaned_lines[:2]).strip()
    if not joined:
        return "Paso completado."
    if len(joined) > max_chars:
        return joined[: max_chars - 3].rstrip() + "..."
    return joined


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Intenta extraer un objeto JSON válido de una respuesta (bloque fenced o texto libre)."""
    if not raw_text:
        return None

    # 1. Buscar bloques ```json ... ``` o ``` ... ```
    fenced_matches = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", raw_text, flags=re.DOTALL | re.IGNORECASE)
    for candidate in fenced_matches:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
                return parsed
        except Exception:
            continue

    # 2. Intentar parsear el texto completo como JSON
    stripped = raw_text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
                return parsed
        except Exception:
            pass

    # 3. Buscar primer objeto '{ ... }' que contenga "steps"
    first_brace = raw_text.find("{")
    last_brace = raw_text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidate = raw_text[first_brace : last_brace + 1]
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
                return parsed
        except Exception:
            pass

    return None


def _parse_markdown_steps_fallback(raw_text: str) -> List[PlanStep]:
    """Fallback tolerante: extrae pasos numerados o viñetas Markdown si el modelo no devolvió JSON."""
    steps: List[PlanStep] = []
    if not raw_text:
        return steps

    numbered_re = re.compile(r"^\s*(\d+)[\.\)]\s+(.+)$")
    for line in raw_text.splitlines():
        match = numbered_re.match(line)
        if not match:
            continue
        body = match.group(2).strip()
        body = re.sub(r"\*\*(.+?)\*\*", r"\1", body)
        body = re.sub(r"`([^`]+)`", r"\1", body)
        if ":" in body:
            title_part, desc_part = body.split(":", 1)
            title = title_part.strip()
            description = desc_part.strip()
        else:
            title = body
            description = ""
        if title:
            steps.append(
                PlanStep(
                    id=len(steps) + 1,
                    title=title[:120],
                    description=description,
                )
            )
    return steps


def parse_plan_from_response(raw_text: Optional[str], fallback_goal: str) -> TaskPlan:
    """Convierte la respuesta del modelo en un `TaskPlan` estructurado con fallback seguro."""
    text = str(raw_text or "").strip()
    clean_goal = str(fallback_goal or "Tarea planificada").strip()

    parsed_obj = _extract_json_object(text)
    if parsed_obj:
        goal = str(parsed_obj.get("goal") or clean_goal).strip()
        raw_steps = parsed_obj.get("steps") or []
        steps: List[PlanStep] = []
        for idx, item in enumerate(raw_steps, start=1):
            if isinstance(item, dict):
                steps.append(PlanStep.from_dict(item, default_id=idx))
            elif isinstance(item, str) and item.strip():
                steps.append(PlanStep(id=idx, title=item.strip()))

        raw_verif = parsed_obj.get("verification") or []
        if isinstance(raw_verif, list):
            verification = [str(v).strip() for v in raw_verif if str(v).strip()]
        elif isinstance(raw_verif, str) and raw_verif.strip():
            verification = [raw_verif.strip()]
        else:
            verification = []

        if steps:
            return TaskPlan(goal=goal, steps=steps, verification=verification, status="draft")

    # Fallback a lista numerada Markdown
    md_steps = _parse_markdown_steps_fallback(text)
    if md_steps:
        return TaskPlan(goal=clean_goal, steps=md_steps, status="draft")

    # Fallback mínimo garantizado
    return TaskPlan(
        goal=clean_goal,
        steps=[PlanStep(id=1, title=clean_goal[:120], description=text[:400])],
        status="draft",
    )


def render_plan_view(plan: TaskPlan, target_console: Console = console) -> None:
    """Renderiza el plan activo en consola usando una tabla Rich con tema Catppuccin Mocha."""
    done_count, total = plan.progress_counts()
    table = Table(
        title=f"[bold {CatppuccinMocha.MAUVE}]Plan: {plan.goal}[/] "
        f"[{CatppuccinMocha.OVERLAY1}]({plan.status} · {done_count}/{total})[/]",
        header_style=f"bold {CatppuccinMocha.BLUE}",
        border_style=CatppuccinMocha.SURFACE1,
        show_lines=False,
    )
    table.add_column("#", justify="right", style=f"bold {CatppuccinMocha.TEAL}", width=3)
    table.add_column("Estado", justify="center", width=8)
    table.add_column("Paso", justify="left")
    table.add_column("Archivos / Resultado", justify="left")

    status_styles = {
        "done": f"bold {CatppuccinMocha.GREEN}",
        "in_progress": f"bold {CatppuccinMocha.YELLOW}",
        "failed": f"bold {CatppuccinMocha.RED}",
        "skipped": CatppuccinMocha.OVERLAY0,
        "pending": CatppuccinMocha.TEXT,
    }

    for step in plan.steps:
        icon = STATUS_ICONS.get(step.status, "[ ]")
        style = status_styles.get(step.status, CatppuccinMocha.TEXT)
        step_text = f"[{style}]{step.title}[/]"
        if step.description:
            step_text += f"\n[{CatppuccinMocha.OVERLAY1}]{step.description}[/]"

        meta_parts = []
        if step.files:
            meta_parts.append(f"[{CatppuccinMocha.SKY}]{', '.join(step.files)}[/]")
        if step.result_summary:
            meta_parts.append(f"[{CatppuccinMocha.GREEN}]{step.result_summary}[/]")
        meta_text = "\n".join(meta_parts) if meta_parts else f"[{CatppuccinMocha.OVERLAY0}]-[/]"

        table.add_row(str(step.id), Text(icon, style=style), step_text, meta_text)

    target_console.print()
    target_console.print(table)

    if plan.verification:
        verif_lines = "\n".join(f"• {v}" for v in plan.verification)
        target_console.print(
            Panel(
                verif_lines,
                title=f"[bold {CatppuccinMocha.TEAL}]Criterios de verificación[/]",
                border_style=CatppuccinMocha.SURFACE2,
                expand=False,
            )
        )
    target_console.print()


class PlanManager:
    """Gestiona el ciclo de vida y persistencia de `plan.json` en el workspace."""

    PLAN_FILENAME = "plan.json"

    def __init__(self):
        self.active_plan: Optional[TaskPlan] = None

    def reset_memory(self) -> None:
        """Limpia el plan activo en memoria sin eliminar `plan.json` del disco."""
        self.active_plan = None

    def _plan_path(self, workspace_dir: Path) -> Path:
        return Path(workspace_dir) / self.PLAN_FILENAME

    def set_plan(self, plan: Optional[TaskPlan], workspace_dir: Optional[Path] = None) -> Optional[TaskPlan]:
        """Establece el plan activo en memoria y lo persiste si se proporciona `workspace_dir`."""
        self.active_plan = plan
        if plan is not None and workspace_dir is not None:
            self.save_to_workspace(workspace_dir)
        return self.active_plan

    def save_to_workspace(self, workspace_dir: Optional[Path]) -> Optional[Path]:
        """Guarda el plan activo en `<workspace_dir>/plan.json`."""
        if self.active_plan is None or workspace_dir is None:
            return None
        ws = Path(workspace_dir)
        ws.mkdir(parents=True, exist_ok=True)
        path = self._plan_path(ws)
        path.write_text(
            json.dumps(self.active_plan.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return path

    def load_from_workspace(self, workspace_dir: Optional[Path]) -> Optional[TaskPlan]:
        """Carga `<workspace_dir>/plan.json` si existe y lo activa en memoria."""
        if workspace_dir is None:
            self.active_plan = None
            return None
        path = self._plan_path(Path(workspace_dir))
        if not path.is_file():
            self.active_plan = None
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.active_plan = TaskPlan.from_dict(data)
                return self.active_plan
        except Exception:
            pass
        self.active_plan = None
        return None

    def clear(self, workspace_dir: Optional[Path] = None) -> bool:
        """Limpia el plan en memoria y elimina `<workspace_dir>/plan.json` si existe."""
        had_plan = self.active_plan is not None
        self.active_plan = None
        if workspace_dir is not None:
            path = self._plan_path(Path(workspace_dir))
            if path.is_file():
                try:
                    path.unlink()
                    return True
                except Exception:
                    return had_plan
        return had_plan

    def get_active_system_block(self) -> Optional[str]:
        """Retorna el bloque compacto del plan solo si está aprobado o en progreso."""
        if self.active_plan is None:
            return None
        if self.active_plan.status not in ("approved", "in_progress"):
            return None
        return self.active_plan.to_system_prompt_block()
