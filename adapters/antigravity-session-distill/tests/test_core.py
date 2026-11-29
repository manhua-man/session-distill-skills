import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

from note_fixtures import distilled_note


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "bin" / "antigravity-session-distill.py"


def load_module():
    spec = importlib.util.spec_from_file_location("antigravity_session_distill", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AntigravitySessionDistillTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.home = Path(self.temp_dir.name)
        self.orig_env_agy = os.environ.get("AGY_HOME")
        os.environ["AGY_HOME"] = str(self.home / "antigravity-cli")
        self.module = load_module()
        self.module.AGY_HOME = self.home / "antigravity-cli"
        self.module.AGY_HOME.mkdir(parents=True, exist_ok=True)
        self.module.DISTILL_DIR = self.home / "antigravity-cli" / "session-distill"
        self.module.MANIFEST_FILE = self.module.DISTILL_DIR / "manifest.json"
        self.module.KNOWLEDGE_FILE = self.module.DISTILL_DIR / "knowledge-base.md"
        self.module.PACKETS_DIR = self.module.DISTILL_DIR / "packets"
        self.module.DISTILLED_DIR = self.module.DISTILL_DIR / "distilled" / "sessions"
        self.module.HISTORY_FILE = self.module.AGY_HOME / "history.jsonl"
        self.module.BRAIN_DIR = self.module.AGY_HOME / "brain"
        self.module.ensure_dirs()

    def tearDown(self):
        if self.orig_env_agy is None:
            os.environ.pop("AGY_HOME", None)
        else:
            os.environ["AGY_HOME"] = self.orig_env_agy
        self.temp_dir.cleanup()

    def write_history(self, session_id="conv-agy-1", prompt="整理 Antigravity 对话"):
        record = {
            "conversationId": session_id,
            "workspace": "servers",
            "display": prompt,
            "timestamp": 1_700_000_000_000,
        }
        with self.module.HISTORY_FILE.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def test_packet_contains_history_prompt(self):
        self.write_history()
        self.module.cmd_index(project_filter="servers")
        self.module.cmd_bundle(next_count=1, force=False)
        packet = (self.module.PACKETS_DIR / "conv-agy-1.md").read_text(encoding="utf-8")
        self.assertIn("整理 Antigravity 对话", packet)
        self.assertIn("Coverage: `lossless`", packet)

    def test_mark_distilled_requires_note(self):
        self.write_history()
        self.module.cmd_index(project_filter="servers")
        self.module.cmd_bundle(next_count=1, force=False)
        self.assertEqual(self.module.cmd_mark("conv-agy-1", "distilled"), 1)
        note = self.module.DISTILLED_DIR / "conv-agy-1.md"
        note.write_text(distilled_note(), encoding="utf-8")
        self.assertEqual(self.module.cmd_mark("conv-agy-1", "distilled"), 0)

    def test_parse_step_summary_with_tool_calls(self):
        step_user = {
            "type": "USER_INPUT",
            "content": "<USER_REQUEST>Fix bug in main.py</USER_REQUEST>"
        }
        summary_user = self.module.parse_step_summary(step_user)
        self.assertIn("User: Fix bug in main.py", summary_user)

        step_planner = {
            "type": "PLANNER_RESPONSE",
            "content": "Analyzing directory...",
            "tool_calls": [
                {
                    "name": "list_dir",
                    "args": {"DirectoryPath": "E:/project/app"}
                }
            ]
        }
        summary_planner = self.module.parse_step_summary(step_planner)
        self.assertIn("Analyzing directory...", summary_planner)
        self.assertIn("[Tool Call: list_dir(DirectoryPath=E:/project/app)]", summary_planner)

    def test_cleanup_distill_workspace(self):
        cleanup_script = SCRIPT_PATH.parent / "cleanup-antigravity-distill.py"
        spec = importlib.util.spec_from_file_location("cleanup_antigravity_distill", cleanup_script)
        cleanup_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cleanup_mod)

        # Create mock packet
        packet_file = self.module.PACKETS_DIR / "conv-temp-1.md"
        packet_file.write_text("# Temp Packet", encoding="utf-8")
        self.assertTrue(packet_file.exists())

        cleanup_mod.cleanup_distill_workspace("packets", distill_dir=self.module.DISTILL_DIR, dry_run=False)
        self.assertFalse(packet_file.exists())

    def test_packet_inventories_brain_artifacts_and_detects_in_repo(self):
        project_root = self.home / "repo-demo"
        (project_root / "docs").mkdir(parents=True)
        (project_root / "docs" / "archived-plan.md").write_text("# Archived\n", encoding="utf-8")

        record = {
            "conversationId": "conv-art-1",
            "workspace": str(project_root),
            "display": "整理工件测试",
            "timestamp": 1_700_000_000_000,
        }
        self.module.HISTORY_FILE.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")

        brain_dir = self.module.BRAIN_DIR / "conv-art-1"
        (brain_dir / ".system_generated" / "logs").mkdir(parents=True)
        (brain_dir / ".system_generated" / "logs" / "transcript.jsonl").write_text(
            json.dumps({"type": "USER_INPUT", "content": "test"}) + "\n",
            encoding="utf-8",
        )
        (brain_dir / "blueprint.md").write_text("# Blueprint\n" + "x" * 100, encoding="utf-8")
        (brain_dir / "blueprint.md.metadata.json").write_text(
            json.dumps({"summary": "Core commercialization blueprint", "userFacing": True}),
            encoding="utf-8",
        )
        (brain_dir / "blueprint.md.resolved.0").write_text("backup", encoding="utf-8")
        (brain_dir / "archived-plan.md").write_text("# Archived\n", encoding="utf-8")
        (brain_dir / "preview.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        self.module.cmd_index(project_filter="repo-demo")
        self.module.cmd_bundle(next_count=1, force=False)
        packet = (self.module.PACKETS_DIR / "conv-art-1.md").read_text(encoding="utf-8")

        self.assertIn("## Session Artifacts (3)", packet)
        self.assertIn("`blueprint.md` (doc,", packet)
        self.assertIn("`brain-only`", packet)
        self.assertIn("Core commercialization blueprint", packet)
        self.assertIn("`archived-plan.md` (doc,", packet)
        self.assertIn("`in-repo: `docs/archived-plan.md``", packet)
        self.assertIn("`preview.png` (media,", packet)
        self.assertIn("Unarchived Warning", packet)
        self.assertNotIn("blueprint.md.resolved.0", packet)
        self.assertNotIn("transcript.jsonl", packet)


if __name__ == "__main__":
    unittest.main()

