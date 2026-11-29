import tempfile
import unittest
from pathlib import Path

from migrador.config import RuntimeConfig


class MemoryStore:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value

    def delete(self, key):
        self.values.pop(key, None)


class LegacyEnvUntouchedTest(unittest.TestCase):
    def test_import_never_modifies_previous_installation(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "v5" / ".env"
            legacy.parent.mkdir()
            original = "SOURCE_SERVER=https://origen.test\nSOURCE_PAT_VALUE=legacy-pat-value-123\nORA_PASSWORD=legacy-ora-pass\n"
            legacy.write_text(original, encoding="utf-8")
            store = MemoryStore()
            config = RuntimeConfig(Path(tmp) / "v6" / ".env", store)
            values = config.load(legacy)
            self.assertEqual(legacy.read_text(encoding="utf-8"), original)
            self.assertEqual(values["SOURCE_PAT_VALUE"], "legacy-pat-value-123")
            self.assertNotIn("legacy-pat-value-123", (Path(tmp) / "v6" / ".env").read_text(encoding="utf-8"))
            self.assertIn("legacy-pat-value-123", store.values.values())


if __name__ == "__main__":
    unittest.main()
