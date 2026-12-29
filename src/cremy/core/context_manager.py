from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
import urllib.request

from cremy.core.config_schema import DEFAULT_MEMORY_CONFIG

DEFAULT_CONTEXT_LIMIT = 8192

COMPACTION_SYSTEM_PROMPT = (
    "Eres un compresor de memoria técnica para un agente de software. "
    "Tu trabajo es actualizar un resumen estructurado y conciso de la conversación, "
    "conservando hechos verificables, rutas de archivos, comandos ejecutados, errores, "
    "decisiones tomadas y trabajo pendiente. No inventes datos ni incluyas relleno. "
    "Responde únicamente en Markdown con estas secciones:\n"
    "## Objetivo actual\n"
    "## Acciones realizadas y resultados\n"
    "## Archivos y comandos clave\n"
    "## Decisiones y restricciones\n"
    "## Pendiente"
)


@dataclass
class CompactionResult:
    """Resultado de una operación de compactación de memoria."""

    compacted: bool
    compacted_turns: int = 0
    remaining_turns: int = 0
    tokens_before: int = 0
    tokens_after: int = 0
    summary: str = ""
    error: Optional[str] = None


def estimate_message_tokens(msg: Dict[str, Any]) -> int:
    """Estima los tokens de un mensaje usando una heurística rápida (~4 chars/token)."""
    if not isinstance(msg, dict):
        return 0
    total_chars = len(str(msg.get("content") or ""))
    if msg.get("tool_calls"):
        try:
            total_chars += len(json.dumps(msg["tool_calls"], ensure_ascii=False, default=str))
        except Exception:
            total_chars += len(str(msg["tool_calls"]))
    if msg.get("tool_name"):
        total_chars += len(str(msg["tool_name"]))
    tokens = max(4, (total_chars + 3) // 4)
    images = msg.get("images")
    if isinstance(images, list) and images:
        tokens += 256 * len(images)
    return tokens


def estimate_messages_tokens(messages: List[Dict[str, Any]], summary: str = "") -> int:
    """Estima los tokens totales de una lista de mensajes más el resumen activo."""
    total = sum(estimate_message_tokens(m) for m in messages)
    if summary and summary.strip():
        total += max(8, (len(summary) + 3) // 4)
    return total


def sanitize_window_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Elimina mensajes `tool` huérfanos al inicio de la ventana sin `assistant(tool_calls)` previo."""
    if not messages:
        return []
    start_idx = 0
    while start_idx < len(messages) and messages[start_idx].get("role") == "tool":
        start_idx += 1
    return list(messages[start_idx:])


def group_into_turns(messages: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Agrupa mensajes en turnos atómicos iniciados por `role == 'user'`.

    Esto evita cortar entre un `assistant(tool_calls)` y sus mensajes `tool`.
    """
    sanitized = sanitize_window_messages(messages)
    if not sanitized:
        return []

    turns: List[List[Dict[str, Any]]] = []
    current_turn: List[Dict[str, Any]] = []

    for msg in sanitized:
        role = msg.get("role")
        if role == "user" and current_turn:
            turns.append(current_turn)
            current_turn = [msg]
        else:
            current_turn.append(msg)

    if current_turn:
        turns.append(current_turn)

    return turns


def _summarize_tool_stub(msg: Dict[str, Any]) -> str:
    """Construye un stub compacto para un mensaje `role == 'tool'` antiguo."""
    tool_name = msg.get("tool_name") or "tool"
    raw = str(msg.get("content") or "")
    char_len = len(raw)

    status = "OK"
    extra = ""
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            if parsed.get("success") is False:
                status = "ERROR"
                err_txt = str(parsed.get("error") or "")[:120]
                if err_txt:
                    extra = f": {err_txt}"
            elif parsed.get("truncated") and parsed.get("saved_to"):
                extra = f", archivo: {parsed['saved_to']}"
    except Exception:
        pass

    return f"[tool:{tool_name} -> {status} ({char_len} chars{extra}); salida antigua podada]"


def _format_turns_for_compaction(turns: List[List[Dict[str, Any]]], max_item_chars: int = 1200) -> str:
    """Formatea turnos antiguos en texto compacto para el prompt de resumen."""
    lines: List[str] = []
    for idx, turn in enumerate(turns, start=1):
        lines.append(f"### Turno {idx}")
        for msg in turn:
            role = msg.get("role", "unknown")
            content = str(msg.get("content") or "").strip()
            if len(content) > max_item_chars:
                half = max_item_chars // 2
                content = f"{content[:half]}\n...[truncado {len(content) - max_item_chars} chars]...\n{content[-half:]}"

            if role == "assistant" and msg.get("tool_calls"):
                tc_names = []
                for tc in msg["tool_calls"]:
                    fn = tc.get("function", {}) if isinstance(tc, dict) else {}
                    tc_names.append(f"{fn.get('name', 'tool')}({json.dumps(fn.get('arguments', {}), ensure_ascii=False, default=str)[:200]})")
                calls_desc = ", ".join(tc_names)
                if content:
                    lines.append(f"- assistant: {content} [tool_calls: {calls_desc}]")
                else:
                    lines.append(f"- assistant [tool_calls]: {calls_desc}")
            elif role == "tool":
                t_name = msg.get("tool_name") or "tool"
                lines.append(f"- tool({t_name}): {content}")
            else:
                lines.append(f"- {role}: {content}")
    return "\n".join(lines)


class ContextManager:
    """Gestiona la memoria activa, poda de herramientas y compactación progresiva."""

    def __init__(self, messages_store: Optional[List[Dict[str, Any]]] = None):
        self.messages: List[Dict[str, Any]] = messages_store if messages_store is not None else []
        self.summary: str = ""
        self.summarized_until_id: int = 0
        self.last_prompt_tokens: int = 0
        self._msg_count_at_last_prompt: int = 0
        self._tool_output_seq: int = 0

    def clear(self) -> None:
        """Limpia mensajes en memoria, resumen activo y contadores."""
        self.messages.clear()
        self.summary = ""
        self.summarized_until_id = 0
        self.last_prompt_tokens = 0
        self._msg_count_at_last_prompt = 0
        self._tool_output_seq = 0

    def load_memory_state(self, summary: Optional[str], summarized_until_id: int = 0) -> None:
        """Carga el estado persistido de resumen al reanudar una conversación."""
        self.summary = (summary or "").strip()
        self.summarized_until_id = int(summarized_until_id or 0)
        self.last_prompt_tokens = 0
        self._msg_count_at_last_prompt = 0

    def record_prompt_tokens(self, prompt_tokens: int) -> None:
        """Registra el conteo real de tokens de entrada devuelto por Ollama."""
        if prompt_tokens and prompt_tokens > 0:
            self.last_prompt_tokens = int(prompt_tokens)
            self._msg_count_at_last_prompt = len(self.messages)

    def get_effective_context_limit(
        self,
        model_name: str,
        models_info: Optional[Dict[str, Any]] = None,
        options: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Determina el límite efectivo de contexto (num_ctx > model.context_length > default)."""
        if isinstance(options, dict) and options.get("num_ctx"):
            try:
                val = int(options["num_ctx"])
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass

        if isinstance(models_info, dict) and model_name in models_info:
            model_data = models_info.get(model_name)
            if isinstance(model_data, dict) and model_data.get("context_length"):
                try:
                    val = int(model_data["context_length"])
                    if val > 0:
                        return val
                except (TypeError, ValueError):
                    pass

        return DEFAULT_CONTEXT_LIMIT

    def truncate_tool_output(
        self,
        tool_name: str,
        raw_content: str,
        max_chars: Optional[int] = None,
        workspace_dir: Optional[Path] = None,
    ) -> str:
        """Trunca salidas grandes de herramientas, guardando el original en workspace si existe."""
        limit = int(max_chars or DEFAULT_MEMORY_CONFIG["max_tool_output_chars"])
        text = str(raw_content or "")
        if limit <= 0 or len(text) <= limit:
            return text

        self._tool_output_seq += 1
        saved_rel_path: Optional[str] = None
        if workspace_dir is not None:
            try:
                outputs_dir = Path(workspace_dir) / "outputs"
                outputs_dir.mkdir(parents=True, exist_ok=True)
                safe_name = re.sub(r"[^a-zA-Z0-9_.-]+", "_", tool_name or "tool")
                filename = f"tool_{self._tool_output_seq:03d}_{safe_name}.txt"
                out_file = outputs_dir / filename
                out_file.write_text(text, encoding="utf-8")
                saved_rel_path = f"outputs/{filename}"
            except Exception:
                saved_rel_path = None

        preview_budget = max(200, limit - 300)
        head_len = int(preview_budget * 0.7)
        tail_len = preview_budget - head_len
        preview = (
            f"{text[:head_len]}\n"
            f"... [truncado: {len(text) - head_len - tail_len} chars omitidos] ...\n"
            f"{text[-tail_len:]}"
        )

        # Mantener estructura JSON si el contenido original era un JSON de exec_res
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                compact_obj: Dict[str, Any] = {
                    "success": parsed.get("success", True),
                    "truncated": True,
                    "original_chars": len(text),
                    "preview": preview,
                }
                if saved_rel_path:
                    compact_obj["saved_to"] = saved_rel_path
                    compact_obj["note"] = (
                        f"Salida completa guardada en workspace '{saved_rel_path}'. "
                        "Usa read_file con scope='workspace' si necesitas inspeccionarla."
                    )
                if parsed.get("error"):
                    compact_obj["error"] = str(parsed["error"])[:500]
                return json.dumps(compact_obj, ensure_ascii=False)
        except Exception:
            pass

        suffix = f"\n[Salida completa guardada en workspace: {saved_rel_path}]" if saved_rel_path else ""
        return f"{preview}{suffix}"

    def build_active_messages(
        self,
        prune_old_tools: bool = True,
        keep_full_tool_turns: int = 2,
    ) -> List[Dict[str, Any]]:
        """Construye la lista de mensajes activa lista para enviar a Ollama (sin mutar `self.messages`)."""
        turns = group_into_turns(self.messages)
        if not turns:
            return []

        result: List[Dict[str, Any]] = []
        cutoff = max(0, len(turns) - max(1, int(keep_full_tool_turns)))

        for turn_idx, turn in enumerate(turns):
            is_old_turn = prune_old_tools and (turn_idx < cutoff)
            for msg in turn:
                if is_old_turn and msg.get("role") == "tool":
                    pruned = dict(msg)
                    pruned["content"] = _summarize_tool_stub(msg)
                    result.append(pruned)
                else:
                    result.append(dict(msg))

        return result

    def get_summary_system_block(self) -> Optional[str]:
        """Devuelve el bloque formateado de memoria resumida para inyectar en el system prompt."""
        if not self.summary or not self.summary.strip():
            return None
        return (
            "[Memoria resumida de acciones y resultados previos]\n"
            f"{self.summary.strip()}"
        )

    def get_usage_stats(self, context_limit: int = DEFAULT_CONTEXT_LIMIT) -> Dict[str, Any]:
        """Calcula métricas actuales de uso de contexto (reales + estimadas)."""
        active_msgs = self.build_active_messages(prune_old_tools=True)
        estimated = estimate_messages_tokens(active_msgs, self.summary)

        if self.last_prompt_tokens > 0 and self._msg_count_at_last_prompt <= len(self.messages):
            delta_msgs = self.messages[self._msg_count_at_last_prompt:]
            delta_tokens = sum(estimate_message_tokens(m) for m in delta_msgs)
            used_tokens = self.last_prompt_tokens + delta_tokens
        else:
            used_tokens = estimated

        safe_limit = max(1, int(context_limit or DEFAULT_CONTEXT_LIMIT))
        turns = group_into_turns(self.messages)

        return {
            "used_tokens": used_tokens,
            "estimated_tokens": estimated,
            "last_prompt_tokens": self.last_prompt_tokens,
            "context_limit": safe_limit,
            "usage_ratio": used_tokens / safe_limit,
            "message_count": len(self.messages),
            "turn_count": len(turns),
            "has_summary": bool(self.summary.strip()),
            "summary_chars": len(self.summary),
            "summarized_until_id": self.summarized_until_id,
        }

    def should_compact(
        self,
        context_limit: int,
        memory_cfg: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Indica si el contexto superó el umbral configurado y hay turnos suficientes para compactar."""
        cfg = dict(DEFAULT_MEMORY_CONFIG)
        if isinstance(memory_cfg, dict):
            cfg.update(memory_cfg)

        if not cfg.get("enabled", True):
            return False

        keep_recent = max(1, int(cfg.get("keep_recent_turns", 4)))
        threshold = float(cfg.get("compact_threshold", 0.70))

        stats = self.get_usage_stats(context_limit)
        if stats["turn_count"] <= keep_recent:
            return False

        return stats["usage_ratio"] >= threshold

    def _call_ollama_summary(
        self,
        url_base: str,
        model: str,
        user_prompt: str,
        timeout: int = 60,
    ) -> str:
        """Llama a Ollama /api/chat sin streaming ni herramientas para generar el resumen."""
        url = f"{url_base.rstrip('/')}/api/chat"
        payload = {
            "model": str(model),
            "messages": [
                {"role": "system", "content": COMPACTION_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "think": False,
            "stream": False,
            "options": {"temperature": 0.2},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            data = json.loads(body)
            content = (data.get("message") or {}).get("content", "")
            return str(content or "").strip()

    def compact(
        self,
        url_base: str,
        model: str,
        memory_cfg: Optional[Dict[str, Any]] = None,
        conversation_uuid: Optional[str] = None,
        data_service: Optional[Any] = None,
        force: bool = False,
        context_limit: int = DEFAULT_CONTEXT_LIMIT,
    ) -> CompactionResult:
        """Compacta los turnos antiguos en un resumen estructurado y recorta `self.messages`."""
        cfg = dict(DEFAULT_MEMORY_CONFIG)
        if isinstance(memory_cfg, dict):
            cfg.update(memory_cfg)

        turns = group_into_turns(self.messages)
        keep_recent = max(1, int(cfg.get("keep_recent_turns", 4)))

        if force and len(turns) <= keep_recent:
            # En compactación manual, al menos mantener el último turno si hay >= 2 turnos
            keep_recent = 1 if len(turns) >= 2 else len(turns)

        if len(turns) <= keep_recent:
            return CompactionResult(
                compacted=False,
                compacted_turns=0,
                remaining_turns=len(turns),
                tokens_before=self.get_usage_stats(context_limit)["used_tokens"],
                tokens_after=self.get_usage_stats(context_limit)["used_tokens"],
                summary=self.summary,
            )

        tokens_before = self.get_usage_stats(context_limit)["used_tokens"]
        turns_to_compact = turns[:-keep_recent]
        recent_turns = turns[-keep_recent:]

        transcript = _format_turns_for_compaction(turns_to_compact)
        prompt_parts = []
        if self.summary.strip():
            prompt_parts.append(f"Resumen previo acumulado:\n{self.summary.strip()}")
        prompt_parts.append(
            "Nuevos turnos a incorporar y comprimir en el resumen actualizado:\n"
            f"{transcript}"
        )
        compaction_prompt = "\n\n".join(prompt_parts)

        summary_model = cfg.get("summary_model") or model
        try:
            new_summary = self._call_ollama_summary(
                url_base=url_base,
                model=str(summary_model),
                user_prompt=compaction_prompt,
            )
        except Exception as exc:
            return CompactionResult(
                compacted=False,
                compacted_turns=0,
                remaining_turns=len(turns),
                tokens_before=tokens_before,
                tokens_after=tokens_before,
                summary=self.summary,
                error=str(exc),
            )

        if not new_summary:
            return CompactionResult(
                compacted=False,
                compacted_turns=0,
                remaining_turns=len(turns),
                tokens_before=tokens_before,
                tokens_after=tokens_before,
                summary=self.summary,
                error="El modelo devolvió un resumen vacío.",
            )

        # Calcular el último ID de BD compactado
        max_compacted_id = self.summarized_until_id
        for turn in turns_to_compact:
            for msg in turn:
                msg_id = msg.get("id")
                if isinstance(msg_id, int) and msg_id > max_compacted_id:
                    max_compacted_id = msg_id

        self.summary = new_summary
        self.summarized_until_id = max_compacted_id
        self.messages[:] = [msg for turn in recent_turns for msg in turn]
        self.last_prompt_tokens = 0
        self._msg_count_at_last_prompt = 0

        if conversation_uuid and data_service is not None:
            try:
                data_service.update_conversation_memory(
                    str(conversation_uuid),
                    self.summary,
                    self.summarized_until_id,
                )
            except Exception:
                pass

        tokens_after = self.get_usage_stats(context_limit)["used_tokens"]
        return CompactionResult(
            compacted=True,
            compacted_turns=len(turns_to_compact),
            remaining_turns=len(recent_turns),
            tokens_before=tokens_before,
            tokens_after=tokens_after,
            summary=self.summary,
        )
