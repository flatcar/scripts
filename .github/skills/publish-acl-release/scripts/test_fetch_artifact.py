#!/usr/bin/env python3
"""Network-free regressions for selective, bounded evidence acquisition."""

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fetch_artifact as fetch


ROOT_ID = "a" * 64 + "01"
FILE_ID = "b" * 64 + "01"


def manifest(*paths):
    return {"manifestFormat": "1.1.0", "manifestReferences": [], "items": [
        {"path": path, "blob": {"id": FILE_ID, "size": 6}} for path in paths]}


class FetchTests(unittest.TestCase):
    def test_filesystem_opt_in_selects_only_final_os_update_and_allowlisted_sysexts(self):
        index = manifest("/build/acl_production_update.bin", "/build/containerd.raw",
                         "/build/oem-azure.raw", "/build/nvidia-driver-cuda.raw",
                         "/build/docker.raw", "/build/lisa-testing.raw",
                         "/build/acl_production_azure_image.vhd",
                         "/build/acl_production_image.bin", "/build/os.raw",
                         "/build/acl_production_image_packages.txt")
        selected = fetch.select_files(index, 100, 100, filesystems=True)
        self.assertEqual({entry["component"] for entry in selected},
                         {"os", "containerd", "oem-azure", "nvidia-driver-cuda"})
        self.assertEqual(len(selected), 4)
        with self.assertRaisesRegex(ValueError, "total"):
            fetch.select_files(index, 100, 20, filesystems=True)
        self.assertEqual(len(fetch.select_files(index, 100, 100)), 1)

    def test_selects_final_evidence_not_payloads_scanned_sboms_or_excluded_sysexts(self):
        index = manifest("/build/acl_production_image_packages.txt",
                         "/build/package-manifest.containerd.spdx.json",
                         "/build/.acl_production_image_manifest_packages.tmp",
                         "/build/.containerd_manifest_packages.tmp",
                         "/build/nvidia-driver-cuda_packages.txt",
                         "/build/oem-azure_packages.txt",
                         "/build/docker_packages.txt", "/build/lisa-testing_packages.txt",
                         "/_manifest/spdx_2.2/manifest.spdx.json",
                         "/build/acl_production_image_sbom.json",
                         "/build/acl_production_image.bin")
        index["items"][-1]["blob"]["size"] = 80_000_000_000
        selected = fetch.select_files(index, 100, 100)
        self.assertEqual(len(selected), 6)
        self.assertEqual({item["component"] for item in selected},
                         {"os", "containerd", "nvidia-driver-cuda", "oem-azure"})

    def test_fails_closed_for_unsafe_duplicate_incomplete_or_oversized_inventory(self):
        cases = [
            manifest("/../acl_production_image_packages.txt"),
            manifest("/build\\acl_production_image_packages.txt"),
            manifest("/C:/acl_production_image_packages.txt"),
            manifest("/build//acl_production_image_packages.txt"),
            manifest("/build/./acl_production_image_packages.txt"),
            manifest("/build/acl_production_image_packages.txt",
                     "/BUILD/acl_production_image_packages.txt"),
        ]
        reference = manifest("/build/acl_production_image_packages.txt")
        reference["manifestReferences"] = [{"id": ROOT_ID}]
        cases.append(reference)
        malformed = copy.deepcopy(reference)
        malformed["manifestReferences"] = []
        malformed["items"][0]["blob"]["id"] = "../wrong"
        cases.append(malformed)
        cases.extend([[], {"manifestFormat": "1.1.0", "items": {}},
                      {"manifestFormat": "1.1.0", "items": [None]},
                      {"manifestFormat": "1.1.0", "items": [
                          {"path": "/acl_production_image_packages.txt", "blob": None}]}])
        for index in cases:
            with self.subTest(index=index), self.assertRaises(ValueError):
                fetch.select_files(index, 100, 100)
        with self.assertRaisesRegex(ValueError, "size limit"):
            fetch.select_files(manifest("/acl_production_image_packages.txt"), 5, 100)
        with self.assertRaisesRegex(ValueError, "total"):
            fetch.select_files(manifest("/acl_production_image_packages.txt",
                                        "/containerd_packages.txt"), 10, 10)

    def test_fetch_uses_manifest_blob_ids_and_records_download_digests(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "evidence"
            calls = []

            def invoke(az, organization, project, build_id, name, destination, blob_id=None):
                calls.append(blob_id)
                if blob_id is None:
                    document = {"name": name, "id": 123,
                                "resource": {"type": "PipelineArtifact", "data": ROOT_ID}}
                    destination.write_text(json.dumps(document), encoding="utf-8")
                elif blob_id == ROOT_ID:
                    destination.write_text(json.dumps(manifest(
                        "/build/acl_production_image_packages.txt")), encoding="utf-8")
                else:
                    destination.write_bytes(b"abcdef")

            with patch.object(fetch.shutil, "which", return_value="az"), \
                    patch.object(fetch, "invoke", side_effect=invoke):
                result = fetch.fetch("https://dev.azure.com/example", "ACL", 1, "azure",
                                     output, 100, 100)
                self.assertEqual(calls, [None, ROOT_ID, FILE_ID])
                self.assertFalse(result["publication_provenance_verified"])
                self.assertEqual(result["files"][0]["size"], 6)
                self.assertEqual(len(result["files"][0]["sha256"]), 64)
                self.assertEqual(Path(result["files"][0]["path"]).parent, output)
                with self.assertRaises(FileExistsError):
                    fetch.fetch("https://dev.azure.com/example", "ACL", 1, "azure",
                                output, 100, 100)
            def wrong_size(*args, **kwargs):
                invoke(*args, **kwargs)
                if args[-1] == FILE_ID:
                    args[-2].write_bytes(b"bad")
            with patch.object(fetch.shutil, "which", return_value="az"), \
                    patch.object(fetch, "invoke", side_effect=wrong_size):
                with self.assertRaisesRegex(ValueError, "size differs"):
                    fetch.fetch("https://dev.azure.com/example", "ACL", 1, "azure",
                                Path(temporary) / "wrong-size", 100, 100)

    def test_cli_errors_and_unexpected_download_sizes_are_not_success(self):
        with patch.object(fetch.subprocess, "run") as run:
            run.return_value.returncode = 1
            run.return_value.stderr = "not authorized"
            with self.assertRaisesRegex(ValueError, "not authorized"):
                fetch.invoke("az", "https://dev.azure.com/example", "ACL", 1,
                             "azure", Path("result.json"))
            self.assertIn("GET", run.call_args.args[0])

    def test_private_evidence_cannot_be_written_into_the_checkout(self):
        with self.assertRaisesRegex(ValueError, "outside the source checkout"):
            fetch.fetch("https://dev.azure.com/example", "ACL", 1, "azure",
                        Path(fetch.__file__).parent / "private", 100, 100)


if __name__ == "__main__":
    unittest.main()
