#!/usr/bin/env python3
"""Network-free regressions for mount-free extraction of final os-manifests."""

from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
import unittest

import extract_manifest as extract
from test_verify_release import EvidenceTests


class ExtractionTests(EvidenceTests):
    def setUp(self):
        super().setUp()
        self.source = self.manifest("manifest.json", [("base", "", "1", "1", "x86_64")])
        self.payload = self.directory / "filesystem"

    def test_squashfs_extracts_exact_embedded_manifest_and_validates_architecture(self):
        self.payload.write_bytes(b"hsqs" + b"\0" * 100)

        def run(command, *, stdout, **kwargs):
            self.assertEqual(command, ["unsquashfs", "-cat", str(self.payload),
                                      "usr/share/os-manifests/package-manifest.containerd.spdx.json"])
            stdout.write(self.source.read_bytes())
            return SimpleNamespace(returncode=0, stderr=b"")

        with patch.object(extract.subprocess, "run", side_effect=run):
            result = extract.extract(self.payload, "containerd", "AMD64", self.directory / "out")
            self.assertEqual(result["provenance"], "final-manifest")
            self.assertEqual(result["package_count"], 1)
            self.assertFalse(result["publication_provenance_verified"])
            self.assertEqual(Path(result["path"]).read_bytes(), self.source.read_bytes())
            with self.assertRaisesRegex(ValueError, "architecture"):
                extract.extract(self.payload, "containerd", "ARM64", self.directory / "wrong")

    def test_btrfs_restores_only_manifest_without_mounting_or_restoring_links(self):
        self.payload.write_bytes(b"\0" * 0x10040 + b"_BHRfS_M")

        def run(command, **kwargs):
            self.assertEqual(command[:3], ["btrfs", "restore", "--path-regex"])
            self.assertEqual(command[3],
                             r"^/(|share(|/os-manifests(|/package-manifest[.]spdx[.]json)))$")
            restored = Path(command[-1]) / "share" / "os-manifests" / "package-manifest.spdx.json"
            restored.parent.mkdir(parents=True)
            restored.write_bytes(self.source.read_bytes())
            return SimpleNamespace(returncode=0, stderr=b"")

        with patch.object(extract.subprocess, "run", side_effect=run):
            result = extract.extract(self.payload, "os", "AMD64", self.directory / "out")
            self.assertEqual(result["filesystem"], "btrfs")
            self.assertEqual(len(result["payload_sha256"]), 64)
            self.assertEqual(Path(result["path"]).read_bytes(), self.source.read_bytes())
            with self.assertRaisesRegex(ValueError, "unsupported final filesystem"):
                extract.extract(self.payload, "containerd", "AMD64", self.directory / "bad")

    def test_missing_manifest_command_failure_and_unknown_filesystem_fail(self):
        self.payload.write_bytes(b"\0" * 0x10040 + b"_BHRfS_M")
        with patch.object(extract.subprocess, "run",
                          return_value=SimpleNamespace(returncode=0, stderr=b"")):
            with self.assertRaisesRegex(ValueError, "manifest missing"):
                extract.extract(self.payload, "os", "AMD64", self.directory / "missing")
        self.payload.write_bytes(b"hsqs")
        with patch.object(extract.subprocess, "run",
                          return_value=SimpleNamespace(returncode=1, stderr=b"bad filesystem")):
            with self.assertRaisesRegex(ValueError, "bad filesystem"):
                extract.extract(self.payload, "containerd", "AMD64", self.directory / "failed")
        self.payload.write_bytes(b"not a filesystem")
        with self.assertRaisesRegex(ValueError, "unsupported final filesystem"):
            extract.extract(self.payload, "os", "AMD64", self.directory / "unknown")

    def test_rejects_out_of_scope_components_and_public_output(self):
        for component in ("docker", "lisa-testing", "../containerd"):
            with self.subTest(component=component), self.assertRaisesRegex(ValueError, "invalid"):
                extract.extract(self.payload, component, "AMD64", self.directory / "out")
        with self.assertRaisesRegex(ValueError, "outside the source checkout"):
            extract.extract(self.payload, "os", "AMD64", Path(extract.__file__).parent / "private")

    def test_extracted_nonobject_spdx_is_cli_input_error_not_a_traceback(self):
        self.payload.write_bytes(b"hsqs")

        def run(command, *, stdout, **kwargs):
            stdout.write(b"[]")
            return SimpleNamespace(returncode=0, stderr=b"")

        arguments = ["extract_manifest.py", "--filesystem", str(self.payload),
                     "--component", "containerd", "--architecture", "AMD64",
                     "--output-directory", str(self.directory / "out")]
        errors, output = StringIO(), StringIO()
        with patch.object(extract.subprocess, "run", side_effect=run), \
                patch.object(extract.sys, "argv", arguments), \
                redirect_stderr(errors), redirect_stdout(output):
            self.assertEqual(extract.main(), 2)
        self.assertIn("expected a JSON object", errors.getvalue())
        self.assertNotIn("Traceback", errors.getvalue())
        self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
