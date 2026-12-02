"""Regression tests for review findings in the AI harness and engine preparation."""
from __future__ import annotations

import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from prepare_engine import extract_snapshot
from verify_ai_harness import valid_context7_transport


class Context7TransportTest(unittest.TestCase):
    def test_official_remote_and_pinned_local(self):
        for value in (
            {"serverUrl": "https://mcp.context7.com/mcp"},
            {"serverUrl": "https://mcp.context7.com/mcp/oauth"},
            {"command": "npx", "args": ["-y", "@upstash/context7-mcp@1.2.3"]},
            {"command": "npx", "args": ["@upstash/context7-mcp@1.2.3"]},
        ):
            with self.subTest(value=value):
                self.assertTrue(valid_context7_transport(value))

    def test_unsupported_and_ambiguous_transports(self):
        for value in (
            None, [], {}, {"command": "bash", "args": ["-c", "echo fixture"]},
            {"command": "npx", "args": []},
            {"command": "npx", "args": ["-y"]},
            {"command": "npx", "args": ["@upstash/context7-mcp@latest"]},
            {"command": "npx", "args": ["other-package@1.2.3"]},
            {"command": "npx", "args": ["--package=other-package", "@upstash/context7-mcp@1.2.3"]},
            {"command": "npx", "args": ["@upstash/context7-mcp@1.2.3.extra"]},
            {"serverUrl": "https://mcp.context7.com.example/mcp"},
            {"serverUrl": "http://mcp.context7.com/mcp"},
            {"serverUrl": "https://mcp.context7.com/mcp", "command": "bash"},
        ):
            with self.subTest(value=value):
                self.assertFalse(valid_context7_transport(value))


class ArchiveDestinationTest(unittest.TestCase):
    def test_link_is_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dest = root / "sources"
            source = dest / "uBlock-fixture"
            source.mkdir(parents=True)
            outside = root / "outside"
            outside.mkdir()
            try:
                (source / "nested").symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation unavailable")
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w:gz") as archive:
                member = tarfile.TarInfo("uBlock-fixture/nested/file.txt")
                member.size = 4
                archive.addfile(member, io.BytesIO(b"test"))
            with patch.object(tarfile.TarFile, "extractall") as extract:
                with self.assertRaisesRegex(ValueError, "destination link"):
                    extract_snapshot(data.getvalue(), dest, "fixture")
                extract.assert_not_called()
            self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
