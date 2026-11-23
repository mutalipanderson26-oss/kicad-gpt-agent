"""Check the public adapter and the installer without a network call or a real installation."""
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "kicad_gpt_circuit/backend"))
import install
from gpt_netlist import _openai_model


class ModelAdapter(unittest.TestCase):
    def test_official_endpoint_model_and_json_mode(self):
        client = Mock()
        with patch.dict(sys.modules, {"langchain_openai": SimpleNamespace(ChatOpenAI=client)}), \
             patch.dict(os.environ, {"OPENAI_API_KEY": "test-only", "OPENAI_MODEL": "test-model",
                                     "OPENAI_BASE_URL": "https://invalid.example"}, clear=True):
            result = _openai_model()
        client.assert_called_once_with(model="test-model", api_key="test-only", base_url="https://api.openai.com/v1")
        client.return_value.bind.assert_called_once_with(response_format={"type": "json_object"})
        self.assertIs(result, client.return_value.bind.return_value)

    def test_missing_key_reported_before_client_creation(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
            _openai_model()


class Installation(unittest.TestCase):
    def test_safe_retry_and_known_upgrade(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            plugins = Path(tmp)
            install.install(plugins)
            package = plugins / "kicad_gpt_circuit"
            self.assertEqual({p.relative_to(package).as_posix() for p in package.rglob("*") if p.is_file()},
                             set(install.PACKAGE_FILES))
            config = package / "launcher.json"
            config.write_text('{"python":"my-interpreter"}', encoding="utf-8")
            file = package / "backend/netlist_export.py"
            current = file.read_bytes()
            file.write_bytes(b"# known previous version\r\n")
            previous = hashlib.sha256(b"# known previous version\n").hexdigest()
            with patch.dict(install.PREVIOUS, {"backend/netlist_export.py": {previous}}):
                install.install(plugins)
            self.assertEqual(file.read_bytes(), current)
            self.assertEqual(config.read_text(encoding="utf-8"), '{"python":"my-interpreter"}')
            install.install(plugins)

    def test_user_changes_block_all_updates(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            plugins = Path(tmp)
            install.install(plugins)
            package = plugins / "kicad_gpt_circuit"
            missing = package / "dialog.py"
            missing.unlink()
            edited = package / "backend/schematic_export.py"
            edited.write_bytes(b"# user's modifications\n")
            with self.assertRaises(FileExistsError):
                install.install(plugins)
            self.assertFalse(missing.exists())
            self.assertEqual(edited.read_bytes(), b"# user's modifications\n")
