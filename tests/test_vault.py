import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import cremy.core.vault as vault


class TestVaultMultiplatform(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.secret_file = Path(self.tmp.name) / "secrets" / ".env"

    def tearDown(self):
        self.tmp.cleanup()

    def test_service_name_falls_back_to_app_name(self):
        with patch("cremy.core.vault.get_config", return_value=None):
            self.assertEqual(vault.get_service_name(), "cremy")
        with patch("cremy.core.vault.get_config", return_value="custom_cremy"):
            self.assertEqual(vault.get_service_name(), "custom_cremy")

    def test_keyring_primary_storage_and_retrieval(self):
        store = {}
        fake_kr = MagicMock()
        fake_kr.set_password.side_effect = lambda svc, k, v: store.__setitem__((svc, k), v)
        fake_kr.get_password.side_effect = lambda svc, k: store.get((svc, k))
        fake_kr.delete_password.side_effect = lambda svc, k: store.pop((svc, k), None)

        with patch.object(vault, "keyring", fake_kr), \
             patch.object(vault, "SECRET_PATH", self.secret_file), \
             patch("cremy.core.vault.get_config", return_value="cremy"), \
             patch.dict(os.environ, {}, clear=True):
            backend = vault.set_secret("TAVILY_API_KEY", "tvly-123")
            self.assertEqual(backend, "keyring")
            self.assertFalse(self.secret_file.exists())
            self.assertEqual(vault.get_secret("TAVILY_API_KEY"), "tvly-123")

            self.assertTrue(vault.delete_secret("TAVILY_API_KEY"))
            self.assertIsNone(vault.get_secret("TAVILY_API_KEY"))

    def test_termux_or_headless_fallback_to_env_file_with_strict_perms(self):
        failing_kr = MagicMock()
        failing_kr.set_password.side_effect = RuntimeError("No keyring backend available")
        failing_kr.get_password.side_effect = RuntimeError("No keyring backend available")
        failing_kr.delete_password.side_effect = RuntimeError("No keyring backend available")

        with patch.object(vault, "keyring", failing_kr), \
             patch.object(vault, "SECRET_PATH", self.secret_file), \
             patch("cremy.core.vault.get_config", return_value=None), \
             patch.dict(os.environ, {}, clear=True):
            backend = vault.set_secret("TAVILY_API_KEY", "tvly-fallback-1")
            self.assertEqual(backend, "env_file")
            self.assertTrue(self.secret_file.is_file())

            if os.name != "nt":
                mode = stat.S_IMODE(self.secret_file.stat().st_mode)
                self.assertEqual(mode, 0o600)

            # Debe leer el secreto sin contaminar os.environ
            self.assertEqual(vault.get_secret("TAVILY_API_KEY"), "tvly-fallback-1")
            self.assertNotIn("TAVILY_API_KEY", os.environ)

            # Actualizar en la misma sesión debe devolver el valor nuevo inmediatamente
            vault.set_secret("TAVILY_API_KEY", "tvly-fallback-2")
            self.assertEqual(vault.get_secret("TAVILY_API_KEY"), "tvly-fallback-2")

            # Eliminar del archivo .env
            self.assertTrue(vault.delete_secret("TAVILY_API_KEY"))
            self.assertIsNone(vault.get_secret("TAVILY_API_KEY"))

    def test_get_secret_falls_back_to_env_file_when_keyring_returns_none(self):
        empty_kr = MagicMock()
        empty_kr.get_password.return_value = None
        empty_kr.set_password.side_effect = RuntimeError("unavailable")

        with patch.object(vault, "keyring", empty_kr), \
             patch.object(vault, "SECRET_PATH", self.secret_file), \
             patch.dict(os.environ, {}, clear=True):
            vault.set_secret("MY_TOKEN", "from-file")
            # Aunque keyring no lance error y devuelva None, debe leer del .env
            self.assertEqual(vault.get_secret("MY_TOKEN"), "from-file")

    def test_env_var_takes_priority_over_keyring_and_file(self):
        fake_kr = MagicMock()
        fake_kr.get_password.return_value = "from-keyring"

        with patch.object(vault, "keyring", fake_kr), \
             patch.object(vault, "SECRET_PATH", self.secret_file), \
             patch.dict(os.environ, {"TAVILY_API_KEY": "from-env"}, clear=True):
            self.assertEqual(vault.get_secret("TAVILY_API_KEY"), "from-env")

    def test_set_secret_rejects_empty_values(self):
        with self.assertRaises(ValueError):
            vault.set_secret("TAVILY_API_KEY", "")
        with self.assertRaises(ValueError):
            vault.set_secret("TAVILY_API_KEY", None)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            vault.set_secret("", "secret")


if __name__ == "__main__":
    unittest.main()
