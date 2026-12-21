from dataclasses import dataclass, field
import importlib.util
import inspect
import sys
from pathlib import Path
from typing import List, Optional

from cremy.core.paths import CUSTOM_TOOLS_DIR
from cremy.tools.base import BaseTool
from cremy.tools.registry import ToolRegistry, registry
from cremy.tools.subprocess_tool import SubprocessTool


@dataclass
class ToolLoadError:
    """Error ocurrido al cargar una herramienta personalizada."""
    source_path: str
    reason: str


@dataclass
class ToolLoadReport:
    """Resultado consolidado de la carga de herramientas personalizadas."""
    loaded: List[str] = field(default_factory=list)
    errors: List[ToolLoadError] = field(default_factory=list)


_last_load_report: ToolLoadReport = ToolLoadReport()


def get_last_load_report() -> ToolLoadReport:
    """Retorna el último reporte de carga de custom tools."""
    return _last_load_report


def _load_python_tool_file(
    py_file: Path,
    module_alias: str,
    target_registry: ToolRegistry,
    report: ToolLoadReport,
    extra_sys_path: Optional[Path] = None,
) -> None:
    """Carga un archivo .py y registra todas las subclases concretas de BaseTool definidas en él."""
    added_path = False
    if extra_sys_path is not None:
        path_str = str(extra_sys_path)
        if path_str not in sys.path:
            sys.path.insert(0, path_str)
            added_path = True

    try:
        spec = importlib.util.spec_from_file_location(module_alias, str(py_file))
        if spec is None or spec.loader is None:
            report.errors.append(ToolLoadError(str(py_file), "No se pudo crear el spec del módulo Python."))
            return

        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as exc:
        report.errors.append(ToolLoadError(str(py_file), f"{type(exc).__name__}: {exc}"))
        return
    finally:
        if added_path and extra_sys_path is not None:
            try:
                sys.path.remove(str(extra_sys_path))
            except ValueError:
                pass

    discovered_classes = [
        obj
        for _, obj in inspect.getmembers(module, inspect.isclass)
        if issubclass(obj, BaseTool)
        and obj is not BaseTool
        and obj is not SubprocessTool
        and not inspect.isabstract(obj)
        and obj.__module__ == module.__name__
    ]

    if not discovered_classes:
        report.errors.append(
            ToolLoadError(str(py_file), "No se encontró ninguna subclase concreta de BaseTool.")
        )
        return

    for cls in discovered_classes:
        try:
            instance = cls()
            instance.source = "custom"
            instance.source_path = str(py_file)
            target_registry.register(instance, allow_override=False)
            report.loaded.append(instance.name)
        except Exception as exc:
            report.errors.append(ToolLoadError(str(py_file), f"{cls.__name__}: {exc}"))


def load_custom_tools(
    tools_dir: Path = CUSTOM_TOOLS_DIR,
    target_registry: Optional[ToolRegistry] = None,
) -> ToolLoadReport:
    """Escanea tools_dir y carga herramientas personalizadas de Nivel 1 (.py) y Nivel 2 (tool.json).

    Reglas:
    - Ninguna custom tool puede sobrescribir una tool del core ni otra custom tool ya cargada.
    - Los fallos se aíslan por archivo/carpeta y se registran en report.errors sin detener el arranque.
    """
    global _last_load_report
    reg = target_registry if target_registry is not None else registry
    report = ToolLoadReport()

    target_dir = Path(tools_dir)
    if not target_dir.exists() or not target_dir.is_dir():
        if target_registry is None:
            _last_load_report = report
        return report

    entries = sorted(target_dir.iterdir(), key=lambda p: p.name.lower())
    for idx, entry in enumerate(entries):
        name = entry.name
        if name.startswith(".") or name.startswith("_") or name == "__pycache__":
            continue

        # Nivel 1a: archivo .py suelto
        if entry.is_file() and entry.suffix == ".py":
            mod_name = f"cremy_custom_tool_{idx}_{entry.stem}"
            _load_python_tool_file(entry, mod_name, reg, report)
            continue

        if not entry.is_dir():
            continue

        manifest_file = entry / "tool.json"
        py_entry_file = entry / "tool.py"

        # Nivel 2: carpeta con manifiesto tool.json (subproceso aislado)
        if manifest_file.is_file():
            try:
                sub_tool = SubprocessTool.from_manifest_file(manifest_file)
                reg.register(sub_tool, allow_override=False)
                report.loaded.append(sub_tool.name)
            except Exception as exc:
                report.errors.append(ToolLoadError(str(manifest_file), str(exc)))
            continue

        # Nivel 1b: carpeta con tool.py (en proceso)
        if py_entry_file.is_file():
            mod_name = f"cremy_custom_pkg_{idx}_{entry.name}"
            _load_python_tool_file(py_entry_file, mod_name, reg, report, extra_sys_path=entry)

    if target_registry is None:
        _last_load_report = report
    return report
