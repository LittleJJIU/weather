"""Memory package layout and path invariants; no external service is opened."""
import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.inspection_agent import memory
from app.services.inspection_agent.memory import chroma_memory, manager


class MemoryLayoutTest(unittest.TestCase):
    def test_public_exports_are_the_single_runtime_implementations(self):
        self.assertIs(memory.InspectionMemoryManager, manager.InspectionMemoryManager)
        self.assertIs(memory.InspectionRedisStore, manager.InspectionRedisStore)
        self.assertIs(memory.get_memory_store, manager.get_memory_store)
        self.assertIs(memory.ChineseEmbeddingFunction, chroma_memory.ChineseEmbeddingFunction)
        self.assertIs(memory.get_archive_store, chroma_memory.get_archive_store)

    def test_removed_root_modules_have_no_compatibility_copies(self):
        root = "app.services.inspection_agent."
        for name in ("chroma_memory", "conversations", "summary", "profile",
                     "maintenance", "memory_config"):
            self.assertIsNone(importlib.util.find_spec(root + name), name)

    def test_default_chroma_path_matches_pre_move_resolution(self):
        new_file = Path(chroma_memory.__file__).resolve()
        old_file = new_file.parents[1] / "chroma_memory.py"
        historical = (old_file.parents[3] / "data/inspection-chroma").resolve()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("INSPECTION_CHROMA_PATH", None)
            current = chroma_memory.default_persist_path()
        self.assertEqual(current, historical)
        self.assertEqual(current, (new_file.parents[4] / "data/inspection-chroma").resolve())


if __name__ == "__main__":
    unittest.main()
