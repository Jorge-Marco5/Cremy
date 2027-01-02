import atexit
import json
import sqlite3
from pathlib import Path
from typing import Optional
from uuid import uuid4
from cremy.core.paths import DB_FILE, LEGACY_BASE_DIR

BASE_DIR = LEGACY_BASE_DIR
file_path = DB_FILE

class DataService:
    def __init__(self):
        """Inicializa la conexión a la base de datos de historial y crea la tabla si no existe."""
        db_path = Path(file_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self._create_table()

    def close(self) -> None:
        """Cierra la conexión SQLite de forma segura."""
        if getattr(self, "conn", None) is not None:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
            self.conn = None

    def _create_table(self):
        """Crea la tabla de historial si no existe."""
        cursor = self.conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                uuid TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                model TEXT DEFAULT NULL,
                project_path TEXT DEFAULT NULL,
                memory_summary TEXT DEFAULT NULL,
                summarized_until_id INTEGER DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        try:
            cursor.execute("ALTER TABLE conversations ADD COLUMN model TEXT DEFAULT NULL;")
        except sqlite3.OperationalError:
            pass

        try:
            cursor.execute("ALTER TABLE conversations ADD COLUMN project_path TEXT DEFAULT NULL;")
        except sqlite3.OperationalError:
            pass

        try:
            cursor.execute("ALTER TABLE conversations ADD COLUMN memory_summary TEXT DEFAULT NULL;")
        except sqlite3.OperationalError:
            pass

        try:
            cursor.execute("ALTER TABLE conversations ADD COLUMN summarized_until_id INTEGER DEFAULT 0;")
        except sqlite3.OperationalError:
            pass

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_uuid TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                images TEXT DEFAULT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (conversation_uuid) REFERENCES conversations (uuid)
            );
            """
        )
        try:
            cursor.execute("ALTER TABLE messages ADD COLUMN images TEXT DEFAULT NULL;")
        except sqlite3.OperationalError:
            pass

        try:
            cursor.execute("ALTER TABLE messages ADD COLUMN tool_calls TEXT DEFAULT NULL;")
        except sqlite3.OperationalError:
            pass

        try:
            cursor.execute("ALTER TABLE messages ADD COLUMN tool_name TEXT DEFAULT NULL;")
        except sqlite3.OperationalError:
            pass

        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_conv_id ON messages (conversation_uuid, id);"
        )

        self.conn.commit()

    #Configuraciones

    def create_conversation(self, name: str, model: str = None, project_path: str = None):
        """Crea una nueva conversacion en la tabla de configuraciones."""
        cursor = self.conn.cursor()
        uuid = str(uuid4())
        cursor.execute(
            """ INSERT INTO conversations (uuid, name, model, project_path) VALUES (?, ?, ?, ?) """,
            (uuid, name, model, project_path)
        )
        self.conn.commit()

        item = self.show_one(str(uuid))
        return item[0]

    def show_all(self):
        """Obtiene todas las conversaciones de la tabla de conversaciones ordenadas de forma descendente en base a la fecha de creacion."""
        cursor = self.conn.cursor()
        cursor.execute("SELECT uuid, name, created_at, model, project_path FROM conversations ORDER BY created_at DESC")
        return cursor.fetchall()

    def show_one(self, uuid: str):
        """Obtiene una conversacion específica de la tabla de conversaciones."""
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT uuid, name, created_at, model, project_path FROM conversations WHERE uuid = ?",
            (uuid,)
        )
        return cursor.fetchone()

    def update_project_path(self, uuid: str, project_path: str = None) -> bool:
        """Actualiza o limpia la ruta de proyecto vinculada a una conversación."""
        cursor = self.conn.cursor()
        cursor.execute(
            "UPDATE conversations SET project_path = ? WHERE uuid = ?",
            (project_path, str(uuid))
        )
        self.conn.commit()
        return cursor.rowcount > 0

    def get_conversation_memory(self, uuid: str):
        """Obtiene (memory_summary, summarized_until_id) de una conversación."""
        if not uuid:
            return None, 0
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT memory_summary, summarized_until_id FROM conversations WHERE uuid = ?",
            (str(uuid),)
        )
        row = cursor.fetchone()
        if not row:
            return None, 0
        summary = row[0] if row[0] else None
        until_id = int(row[1] or 0)
        return summary, until_id

    def update_conversation_memory(self, uuid: str, summary: str, summarized_until_id: int) -> bool:
        """Guarda o actualiza el resumen compactado y el último ID de mensaje resumido."""
        if not uuid:
            return False
        cursor = self.conn.cursor()
        cursor.execute(
            """
            UPDATE conversations
            SET memory_summary = ?, summarized_until_id = ?
            WHERE uuid = ?
            """,
            (summary or None, int(summarized_until_id or 0), str(uuid))
        )
        self.conn.commit()
        return cursor.rowcount > 0

    def clear_conversation_memory(self, uuid: str) -> bool:
        """Limpia el resumen compactado de una conversación."""
        return self.update_conversation_memory(uuid, "", 0)

    def show_messages(self, uuid: str, limit: int = 20):
        """Obtiene el historial de mensajes de una conversacion específica."""
        if not uuid:
            print("No se proporcionó un UUID válido.")
            return None

        cursor = self.conn.cursor()
        cursor.execute(
            """
            SELECT id, role, content, created_at, images, tool_calls, tool_name
            FROM (
                SELECT id, role, content, created_at, images, tool_calls, tool_name
                FROM messages
                WHERE conversation_uuid = ?
                ORDER BY id DESC
                LIMIT ?
            )
            ORDER BY id ASC
            """,
            (str(uuid), int(limit))
        )
        return cursor.fetchall()

    def show_messages_after(self, uuid: str, after_id: int = 0, limit: int = None):
        """Obtiene los mensajes posteriores a `after_id` en orden cronológico."""
        if not uuid:
            return []

        cursor = self.conn.cursor()
        if limit is not None and int(limit) > 0:
            cursor.execute(
                """
                SELECT id, role, content, created_at, images, tool_calls, tool_name
                FROM (
                    SELECT id, role, content, created_at, images, tool_calls, tool_name
                    FROM messages
                    WHERE conversation_uuid = ? AND id > ?
                    ORDER BY id DESC
                    LIMIT ?
                )
                ORDER BY id ASC
                """,
                (str(uuid), int(after_id or 0), int(limit))
            )
        else:
            cursor.execute(
                """
                SELECT id, role, content, created_at, images, tool_calls, tool_name
                FROM messages
                WHERE conversation_uuid = ? AND id > ?
                ORDER BY id ASC
                """,
                (str(uuid), int(after_id or 0))
            )
        return cursor.fetchall()

    def insert_message(self, data: dict):
        """Guarda un nuevo mensaje de una conversacion."""
        cursor = self.conn.cursor()
        images_val = data.get("images")
        if isinstance(images_val, list):
            images_val = json.dumps(images_val)

        tool_calls_val = data.get("tool_calls")
        if isinstance(tool_calls_val, (list, dict)):
            tool_calls_val = json.dumps(tool_calls_val)

        tool_name_val = data.get("tool_name")
        if isinstance(tool_name_val, (list, dict)):
            tool_name_val = json.dumps(tool_name_val)

        cursor.execute("""
            INSERT INTO messages (
                conversation_uuid, role, content, images, tool_calls, tool_name
            ) VALUES (?, ?, ?, ?, ?, ?)
        """, (
            data["conversation_uuid"],
            data["role"],
            data.get("content", ""),
            images_val,
            tool_calls_val,
            tool_name_val
        ))

        self.conn.commit()
        return cursor.lastrowid or True

    def update(self, data: dict):
        """Actualiza el nombre de una conversacion."""
        cursor = self.conn.cursor()
        cursor.execute("""
            UPDATE conversations SET
                name = ?
            WHERE uuid = ?
        """, (
            data["name"],
            data["uuid"]
        ))

        self.conn.commit()

        item = self.show_one(data['uuid'])
        return item

    def delete(self, uuid: str):
        """Elimina una conversation de la tabla de configuraciones."""
        try:
            cursor = self.conn.cursor()
            cursor.execute("DELETE FROM messages WHERE conversation_uuid = ?", (uuid,))
            cursor.execute("DELETE FROM conversations WHERE uuid = ?", (uuid,))
            self.conn.commit()
            return True
        except sqlite3.Error as e:
            print(f"Error al eliminar la configuracion: {e}")
            return False


_shared_data_service: Optional[DataService] = None


def get_data_service() -> DataService:
    """Retorna la instancia compartida de DataService, creándola bajo demanda."""
    global _shared_data_service
    if _shared_data_service is None or getattr(_shared_data_service, "conn", None) is None:
        _shared_data_service = DataService()
    return _shared_data_service


def close_data_service() -> None:
    """Cierra la instancia compartida de DataService si fue inicializada."""
    global _shared_data_service
    if _shared_data_service is not None:
        _shared_data_service.close()
        _shared_data_service = None


class LazyDataServiceProxy:
    """Proxy diferido que delega a get_data_service() sin abrir SQLite al importar."""

    def __getattr__(self, name: str):
        return getattr(get_data_service(), name)


atexit.register(close_data_service)
