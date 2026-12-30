import unittest
import os
import tempfile
import sqlite3
from unittest.mock import patch
from cremy.persistence.db import DataService


class TestDatabaseTools(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_database.db")
        with patch("cremy.persistence.db.file_path", self.db_path):
            self.service = DataService()

    def tearDown(self):
        self.service.close()
        self.temp_dir.cleanup()

    def test_insert_and_retrieve_tool_calls(self):
        uuid = self.service.create_conversation("Test Tool Conversation", model="qwen2.5:1.5b")
        
        # Guardar mensaje de usuario
        self.service.insert_message({
            "conversation_uuid": uuid,
            "role": "user",
            "content": "¿Cuánto es 2 + 2?"
        })

        # Guardar mensaje del asistente con tool_calls
        tool_calls = [
            {
                "function": {
                    "name": "calculator",
                    "arguments": {"expression": "2 + 2"}
                }
            }
        ]
        self.service.insert_message({
            "conversation_uuid": uuid,
            "role": "assistant",
            "content": "",
            "tool_calls": tool_calls
        })

        # Guardar respuesta de la herramienta
        self.service.insert_message({
            "conversation_uuid": uuid,
            "role": "tool",
            "content": '{"result": 4}'
        })

        messages = self.service.show_messages(uuid)
        self.assertEqual(len(messages), 3)

        # Verificar mensaje del asistente
        ast_msg = messages[1]
        self.assertEqual(ast_msg[1], "assistant")
        self.assertIn("calculator", ast_msg[5])

        # Verificar mensaje de herramienta
        tool_msg = messages[2]
        self.assertEqual(tool_msg[1], "tool")
        self.assertIn('"result": 4', tool_msg[2])

    def test_show_messages_returns_latest_in_chronological_order(self):
        uuid = self.service.create_conversation("Historial Largo", model="llama3")
        for i in range(1, 6):
            self.service.insert_message({
                "conversation_uuid": uuid,
                "role": "user" if i % 2 == 1 else "assistant",
                "content": f"mensaje-{i}"
            })

        latest = self.service.show_messages(uuid, limit=2)
        self.assertEqual(len(latest), 2)
        self.assertEqual([m[2] for m in latest], ["mensaje-4", "mensaje-5"])

    def test_conversation_memory_and_show_messages_after(self):
        uuid = self.service.create_conversation("Memoria Test", model="llama3")
        ids = []
        for i in range(1, 5):
            msg_id = self.service.insert_message({
                "conversation_uuid": uuid,
                "role": "user" if i % 2 == 1 else "assistant",
                "content": f"m-{i}"
            })
            self.assertIsInstance(msg_id, int)
            ids.append(msg_id)

        summary, until_id = self.service.get_conversation_memory(uuid)
        self.assertIsNone(summary)
        self.assertEqual(until_id, 0)

        updated = self.service.update_conversation_memory(uuid, "## Resumen\nHecho m-1 y m-2", ids[1])
        self.assertTrue(updated)

        summary, until_id = self.service.get_conversation_memory(uuid)
        self.assertIn("Hecho m-1 y m-2", summary)
        self.assertEqual(until_id, ids[1])

        after = self.service.show_messages_after(uuid, after_id=until_id)
        self.assertEqual([m[2] for m in after], ["m-3", "m-4"])

        self.service.clear_conversation_memory(uuid)
        summary_after_clear, until_after_clear = self.service.get_conversation_memory(uuid)
        self.assertIsNone(summary_after_clear)
        self.assertEqual(until_after_clear, 0)

    def test_messages_index_exists_and_close_is_idempotent(self):
        cursor = self.service.conn.cursor()
        cursor.execute("PRAGMA index_list('messages');")
        index_names = [row[1] for row in cursor.fetchall()]
        self.assertIn("idx_messages_conv_id", index_names)

        self.service.close()
        self.assertIsNone(self.service.conn)
        self.service.close()  # Idempotente


if __name__ == "__main__":
    unittest.main()
