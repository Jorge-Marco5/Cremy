import io
from pathlib import Path
import tempfile
import unittest

from rich.console import Console

from cremy.core.planner import (
    PlanManager,
    PlanStep,
    TaskPlan,
    extract_short_result_summary,
    parse_plan_from_response,
    render_plan_view,
)


class TestPlannerModule(unittest.TestCase):

    def test_parse_plan_from_fenced_json(self):
        raw = (
            "Aquí tienes el plan propuesto:\n"
            "```json\n"
            '{\n'
            '  "goal": "Refactorizar autenticación",\n'
            '  "steps": [\n'
            '    {"title": "Revisar endpoints", "description": "Leer auth.py", "files": ["src/auth.py"]},\n'
            '    {"title": "Agregar tests", "description": "Cubrir login", "files": ["tests/test_auth.py"]}\n'
            '  ],\n'
            '  "verification": ["Correr pytest tests/test_auth.py"]\n'
            '}\n'
            "```\n"
        )
        plan = parse_plan_from_response(raw, fallback_goal="Fallback")
        self.assertEqual(plan.goal, "Refactorizar autenticación")
        self.assertEqual(plan.status, "draft")
        self.assertEqual(len(plan.steps), 2)
        self.assertEqual(plan.steps[0].title, "Revisar endpoints")
        self.assertEqual(plan.steps[0].files, ["src/auth.py"])
        self.assertEqual(plan.verification, ["Correr pytest tests/test_auth.py"])

    def test_parse_plan_markdown_fallback(self):
        raw = (
            "Plan sugerido:\n"
            "1. **Explorar archivos**: revisar `src/app.py`\n"
            "2. Implementar endpoint nuevo\n"
            "3. Ejecutar pruebas\n"
        )
        plan = parse_plan_from_response(raw, fallback_goal="Crear endpoint")
        self.assertEqual(plan.goal, "Crear endpoint")
        self.assertEqual(len(plan.steps), 3)
        self.assertEqual(plan.steps[0].title, "Explorar archivos")
        self.assertIn("src/app.py", plan.steps[0].description)

    def test_step_transitions_and_system_block(self):
        plan = TaskPlan(
            goal="Mejorar memoria",
            status="approved",
            steps=[
                PlanStep(id=1, title="Crear módulo"),
                PlanStep(id=2, title="Escribir pruebas"),
            ],
            verification=["Ejecutar unittest"],
        )
        self.assertEqual(plan.get_next_pending_step().id, 1)

        plan.mark_step(1, "in_progress")
        self.assertEqual(plan.status, "in_progress")
        block = plan.to_system_prompt_block()
        self.assertIn("[>] Crear módulo  <-- PASO ACTUAL", block)

        plan.mark_step(1, "done", result_summary="Módulo creado en planner.py")
        self.assertEqual(plan.status, "in_progress")
        self.assertEqual(plan.progress_counts(), (1, 2))
        self.assertIn("Módulo creado en planner.py", plan.to_system_prompt_block())

        plan.mark_step(2, "done", result_summary="10 tests OK")
        self.assertEqual(plan.status, "completed")
        self.assertEqual(plan.progress_counts(), (2, 2))

    def test_plan_manager_workspace_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            pm = PlanManager()
            plan = TaskPlan(
                goal="Probar persistencia",
                status="approved",
                steps=[PlanStep(id=1, title="Paso único")],
            )
            pm.set_plan(plan, workspace_dir=ws)
            self.assertTrue((ws / "plan.json").is_file())
            self.assertIsNotNone(pm.get_active_system_block())

            # Restaurar en una nueva instancia
            pm2 = PlanManager()
            loaded = pm2.load_from_workspace(ws)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.goal, "Probar persistencia")
            self.assertEqual(loaded.steps[0].title, "Paso único")

            # Limpiar
            self.assertTrue(pm2.clear(ws))
            self.assertFalse((ws / "plan.json").exists())
            self.assertIsNone(pm2.active_plan)

    def test_render_plan_view_and_short_summary(self):
        buf = io.StringIO()
        test_console = Console(file=buf, force_terminal=False, width=100, color_system=None)
        plan = TaskPlan(
            goal="Demo Rich",
            status="in_progress",
            steps=[PlanStep(id=1, title="Paso 1", status="done", result_summary="OK")],
            verification=["Check 1"],
        )
        render_plan_view(plan, target_console=test_console)
        out = buf.getvalue()
        self.assertIn("Demo Rich", out)
        self.assertIn("[x]", out)
        self.assertIn("Paso 1", out)
        self.assertIn("Check 1", out)

        summary = extract_short_result_summary("- Primera línea\n- Segunda línea\n- Tercera línea")
        self.assertEqual(summary, "Primera línea Segunda línea")


if __name__ == "__main__":
    unittest.main()
