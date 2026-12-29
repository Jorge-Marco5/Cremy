import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from cremy.core.context_manager import (
    ContextManager,
    group_into_turns,
    sanitize_window_messages,
)


class _FakeSummaryResponse:
    def __init__(self, summary_text: str):
        self._payload = json.dumps({"message": {"content": summary_text}}).encode("utf-8")

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False


class TestContextManager(unittest.TestCase):

    def test_sanitize_and_group_into_turns_drops_orphan_tools(self):
        msgs = [
            {"role": "tool", "tool_name": "read_file", "content": '{"ok": true}'},
            {"role": "user", "content": "Turno 1"},
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {}}}]},
            {"role": "tool", "tool_name": "read_file", "content": '{"data": "abc"}'},
            {"role": "assistant", "content": "Respuesta 1"},
            {"role": "user", "content": "Turno 2"},
            {"role": "assistant", "content": "Respuesta 2"},
        ]
        sanitized = sanitize_window_messages(msgs)
        self.assertEqual(sanitized[0]["role"], "user")

        turns = group_into_turns(msgs)
        self.assertEqual(len(turns), 2)
        self.assertEqual(len(turns[0]), 4)
        self.assertEqual(len(turns[1]), 2)

    def test_truncate_tool_output_saves_full_copy_to_workspace(self):
        cm = ContextManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            raw = json.dumps({"success": True, "result": "X" * 3000})
            truncated = cm.truncate_tool_output(
                "read_file",
                raw,
                max_chars=500,
                workspace_dir=ws,
            )
            parsed = json.loads(truncated)
            self.assertTrue(parsed["truncated"])
            self.assertEqual(parsed["original_chars"], len(raw))
            self.assertIn("saved_to", parsed)

            saved_path = ws / parsed["saved_to"]
            self.assertTrue(saved_path.is_file())
            self.assertEqual(saved_path.read_text(encoding="utf-8"), raw)

    def test_build_active_messages_prunes_old_tool_outputs_only(self):
        store = [
            {"role": "user", "content": "T1"},
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {}}}]},
            {"role": "tool", "tool_name": "read_file", "content": json.dumps({"success": True, "result": "A" * 500})},
            {"role": "assistant", "content": "R1"},
            {"role": "user", "content": "T2"},
            {"role": "assistant", "content": "R2"},
            {"role": "user", "content": "T3"},
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "execute_bash", "arguments": {}}}]},
            {"role": "tool", "tool_name": "execute_bash", "content": json.dumps({"success": True, "result": "B" * 500})},
            {"role": "assistant", "content": "R3"},
        ]
        cm = ContextManager(messages_store=store)
        active = cm.build_active_messages(prune_old_tools=True, keep_full_tool_turns=2)

        # Turno 1 (antiguo) debe estar podado
        self.assertIn("salida antigua podada", active[2]["content"])
        # Turno 3 (reciente) debe conservarse intacto
        self.assertIn("B" * 500, active[8]["content"])
        # El store original no debe mutarse
        self.assertIn("A" * 500, store[2]["content"])

    def test_should_compact_respects_threshold_and_turn_count(self):
        store = []
        for i in range(1, 6):
            store.append({"id": i * 2 - 1, "role": "user", "content": f"Pregunta {i} " + ("x" * 200)})
            store.append({"id": i * 2, "role": "assistant", "content": f"Respuesta {i} " + ("y" * 200)})

        cm = ContextManager(messages_store=store)
        cfg = {"enabled": True, "compact_threshold": 0.70, "keep_recent_turns": 2}

        # Sin superar umbral
        self.assertFalse(cm.should_compact(context_limit=10000, memory_cfg=cfg))

        # Simulando prompt_eval_count real sobre 70%
        cm.record_prompt_tokens(7500)
        self.assertTrue(cm.should_compact(context_limit=10000, memory_cfg=cfg))

        # Si está deshabilitado no compacta
        self.assertFalse(cm.should_compact(context_limit=10000, memory_cfg={**cfg, "enabled": False}))

    @patch("cremy.core.context_manager.urllib.request.urlopen")
    def test_compact_updates_summary_trims_messages_and_persists(self, mock_urlopen):
        mock_urlopen.return_value = _FakeSummaryResponse(
            "## Objetivo actual\nProbar memoria.\n## Acciones realizadas y resultados\n- Turnos 1 y 2 resumidos."
        )
        store = [
            {"id": 1, "role": "user", "content": "Turno 1"},
            {"id": 2, "role": "assistant", "content": "Resp 1"},
            {"id": 3, "role": "user", "content": "Turno 2"},
            {"id": 4, "role": "assistant", "content": "Resp 2"},
            {"id": 5, "role": "user", "content": "Turno 3"},
            {"id": 6, "role": "assistant", "content": "Resp 3"},
        ]
        cm = ContextManager(messages_store=store)
        fake_db = MagicMock()

        res = cm.compact(
            url_base="http://localhost:11434",
            model="qwen2.5:1.5b",
            memory_cfg={"keep_recent_turns": 1},
            conversation_uuid="conv-123",
            data_service=fake_db,
        )

        self.assertTrue(res.compacted)
        self.assertEqual(res.compacted_turns, 2)
        self.assertEqual(res.remaining_turns, 1)
        self.assertEqual(len(store), 2)
        self.assertEqual(store[0]["id"], 5)
        self.assertEqual(cm.summarized_until_id, 4)
        self.assertIn("Probar memoria", cm.summary)
        fake_db.update_conversation_memory.assert_called_once_with("conv-123", cm.summary, 4)

    @patch("cremy.core.context_manager.urllib.request.urlopen", side_effect=RuntimeError("offline"))
    def test_compact_handles_ollama_error_gracefully(self, _mock_urlopen):
        store = [
            {"id": 1, "role": "user", "content": "Turno 1"},
            {"id": 2, "role": "assistant", "content": "Resp 1"},
            {"id": 3, "role": "user", "content": "Turno 2"},
            {"id": 4, "role": "assistant", "content": "Resp 2"},
        ]
        cm = ContextManager(messages_store=store)
        res = cm.compact(
            url_base="http://localhost:11434",
            model="qwen2.5:1.5b",
            memory_cfg={"keep_recent_turns": 1},
        )
        self.assertFalse(res.compacted)
        self.assertIn("offline", res.error)
        self.assertEqual(len(store), 4)


if __name__ == "__main__":
    unittest.main()
