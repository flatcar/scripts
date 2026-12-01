#!/usr/bin/env python3
"""Behavioral tests; all Git history and evidence are temporary."""

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import verify_release as verify

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "build_library" / "rpm"))
import generate_package_manifest as generator


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def write_json(self, filename, content):
        path = self.directory / filename
        path.write_text(json.dumps(content), encoding="utf-8")
        return path

    def manifest(self, filename, packages):
        entries = [generator.create_package(name, epoch, version, release, arch)
                   for name, epoch, version, release, arch in packages]
        document = generator.create_package_manifest("azurecontainerlinux", "1.0", entries, 0)
        return self.write_json(filename, document)

    def artifact(self, path, arch="AMD64", component="os"):
        return {"architecture": arch, "component": component, "status": "available",
                "artifact": f"verified-build/{arch}/{component}", "path": str(path),
                "provenance": "final-manifest", "evidence": "verified publication/artifact mapping"}

    def inventory(self, filename, entries):
        return self.write_json(filename, {"image": "azure", "artifacts": entries})

    def os_entries(self, version="1"):
        return [self.artifact(self.manifest(f"{arch}-{version}.json",
                     [("base", "", version, "1.azl3", rpm_arch)]), arch)
                for arch, rpm_arch in [("AMD64", "x86_64"), ("ARM64", "aarch64")]]

    def cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(Path(verify.__file__)), *map(str, args)],
                              capture_output=True, text=True, encoding="utf-8", env=env)


class JsonShapeTests(EvidenceTests):
    def assert_invalid(self, *arguments):
        process = self.cli(*arguments)
        self.assertEqual(process.returncode, 2, process.stderr)
        self.assertNotIn("Traceback", process.stderr)

    def test_inventory_roots_and_artifact_collections_require_json_shapes(self):
        for document in ([], None, 7, "inventory", {"image": "azure", "artifacts": {}},
                         {"image": "azure", "artifacts": [None]}):
            with self.subTest(document=document):
                self.assert_invalid("parity", "--inventory", self.write_json("bad.json", document))

    def test_spdx_objects_arrays_and_purl_strings_are_validated(self):
        entries = self.os_entries()
        original = verify.read_json(entries[0]["path"])
        cases = [[], {**original, "packages": [None]},
                 {**original, "relationships": [None]},
                 {**original, "relationships": {}},
                 {**original, "documentDescribes": {}}]
        for refs in ([None], {}, [{"referenceType": "purl", "referenceLocator": None}]):
            document = copy.deepcopy(original)
            document["packages"][-1]["externalRefs"] = refs
            cases.append(document)
        for document in cases:
            with self.subTest(document=document):
                entries[0]["path"] = str(self.write_json("malformed.spdx.json", document))
                self.assert_invalid("parity", "--inventory", self.inventory("bad.json", entries))

    def test_pipeline_mapping_cannot_masquerade_as_empty_file_or_ledger_array(self):
        diff = {"allChangesIncluded": True, "baseCommit": "a" * 40,
                "targetCommit": "b" * 40, "changes": []}
        ledger = {"baseCommit": "a" * 40, "targetCommit": "b" * 40, "entries": []}
        for changes, entries in (({}, []), ([{"item": None}], []), ([], {}), ([], [None])):
            with self.subTest(changes=changes, entries=entries):
                self.assert_invalid("pipeline", "--diff",
                                    self.write_json("diff.json", {**diff, "changes": changes}),
                                    "--accounting",
                                    self.write_json("ledger.json", {**ledger, "entries": entries}))

    def test_renderer_requires_component_and_change_arrays(self):
        inventory = self.inventory("valid.json", self.os_entries())
        original = verify.compare_packages(inventory, inventory)
        malformed = copy.deepcopy(original)
        malformed["components"][0]["changes"] = {}
        for document in ({**original, "components": {}}, malformed):
            with self.subTest(document=document):
                self.assert_invalid("render-packages", "--comparison",
                                    self.write_json("bad.json", document))

    def test_accounting_ledger_requires_object_entries_but_allows_empty_arrays(self):
        notes = self.directory / "notes.md"
        notes.write_text("## Pull requests and commits\n", encoding="utf-8")
        for entries in ({}, [None]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                verify.check_accounting({"commits": []},
                                        self.write_json("ledger.json", {"entries": entries}), notes)
        self.assertTrue(verify.check_accounting(
            {"commits": []}, self.write_json("ledger.json", {"entries": []}), notes)["complete"])


class ReleaseTests(EvidenceTests):
    def test_epoch_multiversion_and_metadata_normalization(self):
        before = self.manifest("before.json", [
            ("kernel", "", "6.6", "1", "x86_64"), ("kernel", "", "6.7", "1", "x86_64"),
            ("gpg-pubkey", "", "1", "1", "noarch"), ("libstdc++", "", "2", "1", "x86_64")])
        after = self.manifest("after.json", [
            ("kernel", "0", "6.7", "1", "x86_64"), ("kernel", "", "6.8", "1", "x86_64"),
            ("gpg-pubkey", "", "2", "1", "noarch"), ("libstdc++", "00", "2", "1", "x86_64")])
        document = verify.read_json(after)
        document["documentNamespace"] = "urn:changed"
        document["creationInfo"]["created"] = "2030-01-01T00:00:00Z"
        document["packages"].append(copy.deepcopy(next(
            package for package in document["packages"] if package["name"] == "kernel")))
        after = self.write_json("after.json", document)
        old, _ = verify.read_manifest(before, "AMD64")
        new, evidence = verify.read_manifest(after, "AMD64")
        self.assertEqual(len(old[("kernel", "x86_64")]), 2)
        self.assertEqual(evidence["duplicate_entries"], 1)
        self.assertEqual(evidence["package_count"], 3)
        self.assertEqual(verify.package_changes(old, new), [
            {"package": "kernel", "rpm_architecture": "x86_64", "kind": "updated",
             "before": "6.6-1", "after": "6.8-1"}])
        self.assertEqual(len(evidence["sha256"]), 64)

    def test_rpm_ordering_not_lexical_or_semver(self):
        for lower, higher in [
            ("1-1", "1-2"), ("1.9-1", "1.10-1"), ("9-1", "1:1-1"),
            ("1~rc1-1", "1-1"), ("1-1", "1^git1-1"), ("1^git1-1", "1.1-1"),
            ("1a-1", "1.1-1"), ("1-9.azl3", "1-10.azl3"),
        ]:
            with self.subTest(lower=lower, higher=higher):
                a, b = verify.EVR.parse(lower), verify.EVR.parse(higher)
                self.assertLess(verify.compare_evr(a, b), 0)
                self.assertGreater(verify.compare_evr(b, a), 0)
        self.assertEqual(verify.compare_evr(verify.EVR.parse("1.01-1"),
                                           verify.EVR.parse("1.1-1")), 0)
        for invalid in ("-1:1-1", "noepoch:1-1", "1", "1:", "1-"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                verify.EVR.parse(invalid)

    def test_transitions_keep_all_versions_and_rpm_architectures(self):
        def evrs(*versions):
            return {verify.EVR.parse(version) for version in versions}
        before = {("a", "x86_64"): evrs("1-1", "2-1", "3-1"),
                  ("b", "noarch"): evrs("2:1-1"), ("c", "noarch"): evrs("1-1"),
                  ("a", "noarch"): evrs("1-1")}
        after = {("a", "x86_64"): evrs("2-1", "4-1"),
                 ("b", "noarch"): evrs("1:99-1"), ("d", "noarch"): evrs("1-1"),
                 ("a", "noarch"): evrs("1-1")}
        changes = verify.package_changes(before, after)
        self.assertEqual([change["kind"] for change in changes],
                         ["updated", "removed", "downgraded", "removed", "added"])
        self.assertEqual(changes[2]["before"], "2:1-1")

    def test_equivalent_multiversion_pairing_is_stable_across_hash_seeds(self):
        baseline_entries = self.os_entries()
        target_entries = copy.deepcopy(baseline_entries)
        old = self.manifest("equivalent.json", [
            ("kernel", "", "1.01", "1", "x86_64"),
            ("kernel", "", "1.1", "1", "x86_64")])
        new = self.manifest("new.json", [("kernel", "", "2", "1", "x86_64")])
        baseline_entries[0] = self.artifact(old)
        target_entries[0] = self.artifact(new)
        baseline = self.inventory("baseline.json", baseline_entries)
        target = self.inventory("target.json", target_entries)
        outputs = []
        for seed in ("1", "4", "17"):
            result = self.cli("packages", "--baseline", baseline, "--target", target,
                              env={**os.environ, "PYTHONHASHSEED": seed})
            self.assertEqual(result.returncode, 0, result.stderr)
            outputs.append(result.stdout)
        self.assertEqual(len(set(outputs)), 1)
        changes = json.loads(outputs[0])["components"][0]["changes"]
        self.assertEqual([(item["kind"], item["before"]) for item in changes],
                         [("updated", "1.01-1"), ("removed", "1.1-1")])

    def test_spdx_purl_conflicts_and_wrong_architecture_fail_closed(self):
        path = self.manifest("bad.json", [("a", "", "1", "1", "x86_64")])
        with self.assertRaisesRegex(ValueError, "architecture"):
            verify.read_manifest(path, "ARM64")
        document = verify.read_json(path)
        document["packages"][1]["versionInfo"] = "2:1-1"
        self.write_json("bad.json", document)
        with self.assertRaisesRegex(ValueError, "disagree"):
            verify.read_manifest(path, "AMD64")
        document["packages"] = [document["packages"][0]]
        self.write_json("bad.json", document)
        with self.assertRaisesRegex(ValueError, "no RPM"):
            verify.read_manifest(path, "AMD64")

    def test_component_availability_is_not_a_package_removal(self):
        entries = self.os_entries() + [
            {"architecture": "ARM64", "component": "nvidia-cuda", "status": "not-built",
             "reason": "verified architecture-specific availability"}]
        baseline = self.inventory("baseline.json", entries)
        manifest = self.manifest("cuda.json", [("cuda", "", "1", "1", "x86_64")])
        target = self.inventory("target.json", entries + [self.artifact(manifest, component="nvidia-cuda")])
        result = verify.compare_packages(baseline, target)
        self.assertFalse(result["comparison_complete"])
        self.assertEqual(result["components"][0]["status"], "unverified")
        self.assertEqual(result["components"][0]["changes"], [])
        absent = {"architecture": "AMD64", "component": "nvidia-cuda",
                  "status": "not-built", "reason": "not shipped at baseline"}
        self.inventory("baseline.json", entries + [absent])
        result = verify.compare_packages(baseline, target)
        self.assertTrue(result["comparison_complete"])
        self.assertEqual(result["components"][0]["status"], "added-component")
        self.assertEqual(result["components"][0]["changes"][0]["kind"], "added")
        absent["status"] = "unavailable"
        self.inventory("baseline.json", entries + [absent])
        process = self.cli("packages", "--baseline", baseline, "--target", target)
        self.assertEqual(process.returncode, 1, process.stderr)
        self.assertFalse(json.loads(process.stdout)["comparison_complete"])

    def test_scope_and_inventory_validation(self):
        entries = self.os_entries()
        baseline = self.inventory("baseline.json", entries)
        self.assertTrue(verify.compare_packages(baseline, baseline)["comparison_complete"])
        missing_arm = self.inventory("missing-arm.json", entries[:1])
        self.assertFalse(verify.compare_packages(missing_arm, missing_arm)["comparison_complete"])
        for component in ("docker", "lisa-testing", "qemu", "nvidia-"):
            with self.subTest(component=component):
                path = self.inventory("bad.json", entries + [
                    self.artifact(entries[0]["path"], component=component)])
                with self.assertRaisesRegex(ValueError, "out-of-scope"):
                    verify.load_inventory(path)
        duplicate = self.inventory("bad.json", entries + entries[:1])
        with self.assertRaisesRegex(ValueError, "duplicate artifact"):
            verify.load_inventory(duplicate)
        entries[0]["provenance"] = "pre-cleanup-rpmdb"
        process = self.cli("packages", "--baseline", baseline,
                           "--target", self.inventory("bad.json", entries))
        self.assertEqual(process.returncode, 2)
        self.assertIn("final manifest provenance", process.stderr)

    def test_parity_reports_package_differences_not_arch_suffixes(self):
        entries = self.os_entries()
        path = self.inventory("parity.json", entries)
        self.assertEqual(verify.compare_architectures(path)["components"][0]["status"], "equal")
        arm = self.manifest("arm-new.json", [("base", "", "2", "1.azl3", "aarch64")])
        entries[1] = self.artifact(arm, "ARM64")
        path = self.inventory("parity.json", entries)
        result = verify.compare_architectures(path)
        self.assertEqual(result["components"][0]["status"], "different")
        self.assertEqual(len(result["components"][0]["differences"]), 1)


class ExportAndRenderingTests(EvidenceTests):
    def exports(self, label, version):
        entries = []
        for arch, rpm_arch in (("AMD64", "x86_64"), ("ARM64", "aarch64")):
            path = self.directory / f"{label}-{arch}.txt"
            path.write_text(f"base-{version}-1.azl3.{rpm_arch}\n", encoding="utf-8")
            entry = self.artifact(path, arch)
            entry["provenance"] = "final-rpm-export"
            entries.append(entry)
        return self.inventory(f"{label}.json", entries)

    def test_final_exports_normalize_epochs_keep_versions_and_reject_wrong_formats(self):
        path = self.directory / "export.txt"
        path.write_text("kernel-0:1-1.azl3.x86_64\nkernel-1-1.azl3.x86_64\n"
                        "kernel-2-1.azl3.x86_64\nca-certificates-1:3.0-20.azl3.noarch\n",
                        encoding="utf-8")
        packages, evidence = verify.read_rpm_export(path, "AMD64")
        self.assertEqual(len(packages[("kernel", "x86_64")]), 2)
        self.assertEqual(evidence["duplicate_entries"], 1)
        self.assertEqual(evidence["package_count"], 3)
        for invalid in ("kernel-1-1.aarch64", "kernel-1-1.src", "-1-1.x86_64",
                        "a\t1\t1\tx86_64", "", "a-x:y-1.x86_64"):
            path.write_text(invalid, encoding="utf-8")
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                verify.read_rpm_export(path, "AMD64")

    def test_supplementary_exports_never_pass_manifest_verification(self):
        before, after = self.exports("before", "1"), self.exports("after", "2")
        process = self.cli("exports", "--baseline", before, "--target", after)
        self.assertEqual(process.returncode, 1, process.stderr)
        result = json.loads(process.stdout)
        self.assertTrue(result["inventory_comparison_complete"])
        self.assertFalse(result["comparison_complete"])
        self.assertEqual(result["evidence_kind"], "rpm-export")
        self.assertEqual(result["components"][0]["changes"][0]["after"], "2-1.azl3")
        strict = self.cli("packages", "--baseline", before, "--target", after)
        self.assertEqual(strict.returncode, 2)
        self.assertIn("final manifest provenance required", strict.stderr)
        rendered = verify.render_packages(result)
        self.assertIn("**Comparison coverage:**", rendered)
        self.assertIn("not os-manifests", rendered)
        self.assertIn("- `base`: `1-1.azl3` -> `2-1.azl3` (AMD64 and ARM64).", rendered)
        self.assertNotIn(str(self.directory), rendered)
        result["comparison_complete"] = True
        with self.assertRaisesRegex(ValueError, "cannot complete"):
            verify.render_packages(result)

    def test_render_coalesces_only_identical_transitions_within_a_component(self):
        before = self.inventory("before.json", self.os_entries("1"))
        after = self.inventory("after.json", self.os_entries("2"))
        result = verify.compare_packages(before, after)
        result["components"][0]["baseline"]["evidence"] = "PRIVATE source provenance"
        result["components"][0]["changes"] += [
            {"package": "added", "before": None, "after": "1:1-1"},
            {"package": "removed", "before": "1-1", "after": None}]
        other = copy.deepcopy(result["components"][0])
        other["component"] = "oem-azure"
        other["changes"] = [{"package": "base", "before": "1-1.azl3", "after": "3-1.azl3"}]
        result["components"].append(other)
        text = verify.render_packages(result)
        self.assertIn("### OS image", text)
        self.assertIn("### `oem-azure` sysext", text)
        self.assertIn("`base`: `1-1.azl3` -> `2-1.azl3` (AMD64 and ARM64)", text)
        self.assertIn("`base`: `1-1.azl3` -> `3-1.azl3` (AMD64)", text)
        self.assertLess(text.index("`added`:"), text.index("`base`:"))
        self.assertIn("added at `1:1-1`", text)
        self.assertIn("removed; previously `1-1`", text)
        self.assertNotIn("PRIVATE", text)
        self.assertNotIn(str(self.directory), text)

    def test_render_keeps_missing_coverage_distinct_from_unchanged_exports(self):
        inventory = self.exports("same", "1")
        result = verify.compare_packages(inventory, inventory, source="rpm-export")
        text = verify.render_packages(result)
        self.assertIn("Package inventories without version changes", text)
        self.assertNotIn("Images without package changes", text)
        result["components"][1].update(status="unverified", changes=[])
        text = verify.render_packages(result)
        self.assertIn("Unverified comparison coverage", text)
        self.assertIn("`os` (ARM64)", text)
        result["components"][0]["changes"] = [
            {"package": "bad`name", "before": "1-1", "after": "2-1"}]
        with self.assertRaisesRegex(ValueError, "package name"):
            verify.render_packages(result)

    def test_verified_empty_sysext_export_is_not_an_empty_os_inventory(self):
        inventory = self.exports("same", "1")
        document = verify.read_json(inventory)
        path = self.directory / "empty.txt"
        path.write_text("", encoding="utf-8")
        entry = self.artifact(path, component="containerd")
        entry["provenance"] = "final-rpm-export"
        entry["evidence"] = "pinned logs confirm valid sysext with no unique packages, not a query failure"
        document["artifacts"].append(entry)
        self.write_json(inventory.name, document)
        entries = verify.load_inventory(inventory, source="rpm-export")
        self.assertEqual(entries[("AMD64", "containerd")][1]["package_count"], 0)
        with self.assertRaisesRegex(ValueError, "no RPM"):
            verify.read_rpm_export(path, "AMD64")

    def test_empty_export_component_additions_and_removals_remain_visible(self):
        os_inventory = self.exports("same", "1")
        before_entries = verify.read_json(os_inventory)["artifacts"]
        path = self.directory / "empty.txt"
        path.write_text("", encoding="utf-8")
        available = self.artifact(path, component="containerd")
        available.update(provenance="final-rpm-export",
                         evidence="verified empty unique-package export")
        absent = {"architecture": "AMD64", "component": "containerd",
                  "status": "not-built", "reason": "verified absent component"}
        arm_absent = {**absent, "architecture": "ARM64"}
        absent_inventory = self.inventory("absent.json", before_entries + [absent, arm_absent])
        present_inventory = self.inventory("present.json", before_entries + [available, arm_absent])
        for before, after, status, word in (
                (absent_inventory, present_inventory, "added-component", "added"),
                (present_inventory, absent_inventory, "removed-component", "removed")):
            with self.subTest(status=status):
                result = verify.compare_packages(before, after, source="rpm-export")
                component = next(entry for entry in result["components"]
                                 if entry["component"] == "containerd"
                                 and entry["architecture"] == "AMD64")
                self.assertEqual(component["status"], status)
                self.assertEqual(component["changes"], [])
                self.assertTrue(result["inventory_comparison_complete"])
                self.assertFalse(result["comparison_complete"])
                text = verify.render_packages(result)
                self.assertIn(f"`containerd`: {word} (AMD64)", text)
                self.assertIn("**Comparison coverage:**", text)
                self.assertNotIn("### `containerd` sysext", text)

    def test_supplementary_scope_is_centralized_without_suffixing_component_headings(self):
        result = verify.compare_packages(self.exports("before", "1"),
                                         self.exports("after", "2"), source="rpm-export")
        other = copy.deepcopy(result["components"][0])
        other["component"] = "oem-azure"
        result["components"].append(other)
        text = verify.render_packages(result)
        self.assertEqual(text.count("**Comparison coverage:**"), 1)
        self.assertIn("not os-manifests or verified manifest-generation inputs", text)
        self.assertIn("### OS image\n", text)
        self.assertIn("### `oem-azure` sysext\n", text)
        self.assertNotIn("build RPM export", text)
        self.assertFalse(result["comparison_complete"])

    def test_template_inserts_the_entire_generated_excerpt_without_touching_other_prose(self):
        inventory = self.exports("same", "1")
        result = verify.compare_packages(inventory, inventory, source="rpm-export")
        marker = "{{PACKAGE_COMPARISON}}"
        template = "# Release\n\n## Packages\n\nProvenance stays.\n\n" + marker + "\n\n## Changes\n\nKeep.\n"
        text = verify.render_packages(result, template)
        self.assertIn(verify.render_packages(result).strip(), text)
        self.assertTrue(text.endswith("\n\n## Changes\n\nKeep.\n"))
        self.assertIn("Provenance stays.", text)
        self.assertNotIn(marker, text)
        for invalid in (template + marker, template.replace(marker, "inline " + marker),
                        template.replace("## Packages", "## Changes")):
            with self.subTest(template=invalid), self.assertRaises(ValueError):
                verify.render_packages(result, invalid)


class PipelineAccountingTests(EvidenceTests):
    def setUp(self):
        super().setUp()
        self.diff = {"baseCommit": "a" * 40, "targetCommit": "b" * 40,
                     "allChangesIncluded": True, "changes": [
                         {"item": {"gitObjectType": "blob", "path": "/pipeline.yml"}},
                         {"item": {"gitObjectType": "blob", "path": "/script.sh"}},
                         {"item": {"gitObjectType": "tree", "path": "/folder"}}]}
        self.ledger = {"baseCommit": "a" * 40, "targetCommit": "b" * 40, "entries": [
            {"paths": ["/pipeline.yml"], "classification": "user-facing",
             "reason": "verified image selection", "evidence": "pinned diff and build logs"},
            {"paths": ["/script.sh"], "classification": "excluded",
             "reason": "does not run in the selected build", "evidence": "pinned call site"}]}

    def check(self):
        return verify.check_pipeline(self.write_json("diff.json", self.diff),
                                     self.write_json("ledger.json", self.ledger))

    def test_every_pipeline_file_requires_pinned_nonduplicate_evidence(self):
        self.assertTrue(self.check()["complete"])
        self.assertEqual(self.check()["file_count"], 2)
        self.ledger["entries"][1]["classification"] = "unverified"
        self.assertFalse(self.check()["complete"])
        self.assertEqual(self.check()["unverified_paths"], ["/script.sh"])
        self.ledger["entries"].pop()
        self.assertEqual(self.check()["unaccounted_paths"], ["/script.sh"])
        self.ledger["entries"][0]["paths"] += ["/pipeline.yml", "/outside"]
        errors = self.check()["errors"]
        self.assertTrue(any("multiply accounted" in error for error in errors))
        self.assertTrue(any("out-of-range" in error for error in errors))

    def test_truncation_stale_endpoints_and_unsupported_classifications_fail(self):
        original = copy.deepcopy(self.ledger)
        self.diff["allChangesIncluded"] = False
        with self.assertRaisesRegex(ValueError, "truncated"):
            self.check()
        self.diff["allChangesIncluded"] = True
        self.ledger["targetCommit"] = "c" * 40
        with self.assertRaisesRegex(ValueError, "endpoint"):
            self.check()
        self.ledger = copy.deepcopy(original)
        self.ledger["entries"][0]["classification"] = "scaffolding-guess"
        with self.assertRaisesRegex(ValueError, "classification"):
            self.check()
        self.ledger = original
        self.ledger["entries"][0]["evidence"] = ""
        with self.assertRaisesRegex(ValueError, "evidence"):
            self.check()


class AccountingMarkdownTests(EvidenceTests):
    def setUp(self):
        super().setUp()
        self.sha = "a" * 40
        self.url = f"https://github.com/microsoft/azure-container-linux/commit/{self.sha}"
        self.extra_url = "https://github.com/microsoft/azure-container-linux/commit/" + "f" * 40
        self.inventory = {"commits": [{"sha": self.sha}]}
        self.ledger = self.write_json("ledger.json", {
            "entries": [{"reference": self.url, "commits": [self.sha]}]})
        self.heading = "## Pull requests and commits\n\n"
        self.bullet = f"- A. ([commit]({self.url}))\n"

    def check_notes(self, text):
        notes = self.directory / "notes.md"
        notes.write_text(text, encoding="utf-8", newline="")
        return verify.check_accounting(self.inventory, self.ledger, notes)

    def test_normal_draft_and_multiple_links_remain_supported(self):
        pr_url = "https://github.com/microsoft/azure-container-linux/pull/123"
        self.write_json("ledger.json", {"entries": [
            {"reference": self.url, "commits": [self.sha]},
            {"reference": pr_url, "commits": ["b" * 40]}]})
        self.inventory["commits"].append({"sha": "b" * 40})
        notes = (
            "# Azure Container Linux 1.0\n\n## Packages\n\n"
            "### `containerd` sysext\n\n- `kernel`: `1-1` -> `2-1` (AMD64).\n\n"
            + self.heading + "Source-development range, not a shipped comparison.\n\n"
            + self.bullet.rstrip("\n") + f" ([PR #123]({pr_url}))\n\n"
            "**Compare:** [Changes since 1.0]"
            "(https://github.com/microsoft/azure-container-linux/compare/old...new)\n")
        self.assertTrue(self.check_notes(notes)["complete"])
        self.assertTrue(self.check_notes(notes.replace("\n", "\r\n"))["complete"])

    def test_html_comments_cannot_hide_bullets_or_heading(self):
        for text in (
            self.heading + "<!--\n" + self.bullet + "-->\n",
            "<!--\n" + self.heading + self.bullet + "-->\n",
            self.heading + self.bullet.replace("A.", "<!-- A. -->"),
        ):
            with self.subTest(text=text):
                result = self.check_notes(text)
                self.assertFalse(result["complete"])
                self.assertTrue(any("unsupported Markdown" in error for error in result["errors"]))

    def test_new_accounting_does_not_treat_unicode_separators_as_markdown_newlines(self):
        extra = f"- Extra. ([commit]({self.extra_url}))\n"
        for separator in ("\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e"):
            text = self.heading + self.bullet.rstrip("\n") + separator + "## Other\n" + extra
            with self.subTest(separator=repr(separator)):
                self.assertFalse(self.check_notes(text)["complete"])
        for separator in ("\n", "\r\n", "\r"):
            with self.subTest(separator=repr(separator)):
                self.assertTrue(self.check_notes(
                    (self.heading + self.bullet).replace("\n", separator))["complete"])

    def test_new_accounting_rejects_noncanonical_rendered_inventory_headings(self):
        extra = f"- Extra. ([commit]({self.extra_url}))\n\n"
        for heading in ("## Pull requests and commits ##",
                        " ## Pull requests and commits",
                        "   ## Pull requests and commits",
                        "##\tPull requests and commits",
                        "##  Pull requests and commits",
                        "## Pull  requests and commits",
                        "## Pull requests and *commits*",
                        "## Pull requests and `commits`",
                        "## Pull requests and comm&#105;ts",
                        "Pull requests and commits\n---"):
            with self.subTest(heading=heading):
                result = self.check_notes(heading + "\n\n" + extra + self.heading + self.bullet)
                self.assertFalse(result["complete"])
                self.assertTrue(any("unsupported Markdown" in error for error in result["errors"]))

    def test_review_section_boundaries_require_ascii_heading_spacing(self):
        extra = f"- Extra. ([commit]({self.extra_url}))\n"
        for separator in ("\u2028", "\u2029", "\x85", "\xa0", "\u2003", "\x0b", "\x0c"):
            text = self.heading + self.bullet + "##" + separator + "Other\n" + extra
            with self.subTest(separator=repr(separator)):
                self.assertFalse(self.check_notes(text)["complete"])

    def test_review_container_wrapped_headings_cannot_hide_a_second_inventory(self):
        for prefix in ("> ", ">> ", "- ", "1. ", "- > ", "> 1. - "):
            alias = (prefix + "## Pull requests and commits\n"
                     + prefix + f"- Extra. ([commit]({self.extra_url}))\n\n")
            for text in (alias + self.heading + self.bullet, self.heading + self.bullet + alias):
                with self.subTest(prefix=prefix, before=text.startswith(alias)):
                    self.assertFalse(self.check_notes(text)["complete"])

    def test_extra_autolinks_reference_links_and_bare_urls_fail_closed(self):
        for extra in (
            f"- Extra. <{self.extra_url}>\n",
            f"- Extra. [commit][extra]\n\n[extra]: {self.extra_url}\n",
            f"- Extra. [extra][]\n\n[extra]: {self.extra_url}\n",
            f"- Extra. [extra]\n\n[extra]: {self.extra_url}\n",
            f"- Extra. {self.extra_url}\n",
            "- Extra. www.github.com/microsoft/azure-container-linux/commit/" + "f" * 40 + "\n",
            f"- Extra. <{self.url}>\n",
            f"- Extra. [same][extra]\n\n[extra]: {self.url}\n",
        ):
            with self.subTest(extra=extra):
                self.assertFalse(self.check_notes(self.heading + self.bullet + extra)["complete"])
        outside_definition = (
            f"[extra]: {self.extra_url}\n\n" + self.heading + self.bullet + "- Extra. [commit][extra]\n")
        self.assertFalse(self.check_notes(outside_definition)["complete"])

    def test_multiline_reference_definitions_fail_closed_across_the_whole_draft(self):
        for definition in (
                "[hidden\nlabel]: https://example.com\n\n",
                "[hidden\n]: https://example.com\n\n",
                "[hidden]\n: https://example.com\n\n",
                "[`hidden`]: https://example.com\n\n",
                "[a `b`]: https://example.com\n\n",
                "> [`hidden`\n]: https://example.com\n\n",
                "- [hidden\nlabel]: https://example.com\n\n",
                "[hidden\nlabel]: https://example.com \"\n"
                + self.heading.replace("\n\n", "\n") + self.bullet + "\"\n"):
            for newline in ("\n", "\r\n", "\r"):
                with self.subTest(definition=definition, newline=repr(newline)):
                    text = definition
                    if "## Pull requests and commits" not in text:
                        text += self.heading + self.bullet
                    result = self.check_notes(text.replace("\n", newline))
                    self.assertFalse(result["complete"])
                    self.assertTrue(any("reference definitions" in error
                                        for error in result["errors"]))
        self.assertTrue(self.check_notes(
            "## Packages\n\nA package code span: `[label]: value`.\n\n"
            + self.heading + self.bullet)["complete"])

    def test_code_and_escaped_markdown_cannot_fake_visible_inventory(self):
        for text in (
            self.heading + "```\n" + self.bullet + "```\n",
            "~~~md\n" + self.heading + self.bullet + "~~~\n",
            self.heading + "    " + self.bullet,
            self.heading + "     " + self.bullet,
            self.heading + "- `" + self.bullet[2:].rstrip() + "`\n",
            self.heading + self.bullet.replace("[commit]", r"\[commit]"),
            self.heading + self.bullet.replace("[commit]", "![commit]"),
            self.heading + self.bullet.replace("[commit]", "[`commit`]"),
            self.heading + self.bullet.replace("[commit]", "[commit][label]\n\n[label]:"),
            "`unclosed\n" + self.heading + self.bullet + "`\n",
        ):
            with self.subTest(text=text):
                self.assertFalse(self.check_notes(text)["complete"])

    def test_source_links_must_be_visible_once_in_one_section(self):
        for text in (
            self.heading + self.bullet + self.bullet,
            self.heading + self.bullet + self.heading + self.bullet,
            self.heading + self.bullet + f"- Extra. [commit]({self.extra_url})\n",
            self.heading + self.bullet.replace("- ", "", 1),
            self.heading + self.bullet.replace("[commit]", "[   ]"),
            self.heading + self.bullet.replace("[commit]", "[ ]"),
            self.heading + self.bullet.replace("- A.", "- [ ] A."),
            self.heading + self.bullet.replace("- A.", "- - A."),
            self.heading + self.bullet.replace("- A.", "- 1. A."),
            self.heading + self.bullet.replace("- A.", "> - A."),
            self.heading + self.bullet.replace("https://github.com", "https://GitHub.com"),
        ):
            with self.subTest(text=text):
                self.assertFalse(self.check_notes(text)["complete"])
        # A later section cannot provide the missing inventory entry.
        self.assertFalse(self.check_notes(
            self.heading + "## Other section\n\n" + self.bullet)["complete"])


class CommitTests(EvidenceTests):
    def setUp(self):
        super().setUp()
        self.repo = self.directory / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Release Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", "")
        self.commit("base", "base")
        self.baseline = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return verify.git(self.repo, *args)

    def commit(self, filename, message):
        (self.repo / filename).write_text(message, encoding="utf-8")
        self.git("add", "--", filename)
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def test_inventory_includes_side_branch_merge_revert_bodies_and_files(self):
        direct = self.commit("direct", "Direct commit\n\nFull explanatory body")
        self.git("checkout", "-b", "side")
        side = self.commit("side", "Side change (#10)")
        self.git("checkout", "main")
        main = self.commit("main", "Main change")
        self.git("merge", "--no-ff", "side", "-m", "Merge side")
        merge = self.git("rev-parse", "HEAD").strip()
        self.git("revert", "--no-edit", direct)
        target = self.git("rev-parse", "HEAD").strip()
        inventory = verify.commit_inventory(self.repo, self.baseline, target)
        self.assertEqual(inventory["commit_count"], 5)
        commits = {commit["sha"]: commit for commit in inventory["commits"]}
        self.assertEqual(set(commits), {direct, side, main, merge, target})
        self.assertIn("Full explanatory body", commits[direct]["message"])
        self.assertEqual(len(commits[merge]["parents"]), 2)
        self.assertEqual(commits[merge]["files"], [{"status": "A", "path": "side"}])
        self.assertEqual(commits[target]["files"], [{"status": "D", "path": "direct"}])

    def test_ledger_requires_every_sha_once_and_reference_in_notes(self):
        a = self.commit("a", "A (#10)")
        b = self.commit("b", "B (#10)")
        inventory = verify.commit_inventory(self.repo, self.baseline, b)
        url = "https://github.com/microsoft/azure-container-linux/pull/10"
        ledger = self.write_json("accounting.json", {"entries": [{"commits": [a, b], "reference": url}]})
        notes = self.directory / "notes.md"
        notes.write_text(f"## Pull requests and commits\n\n- A and B. ([PR #10]({url}))\n", encoding="utf-8")
        self.assertTrue(verify.check_accounting(inventory, ledger, notes)["complete"])
        self.write_json("accounting.json", {"entries": [{"commits": [a, a, "f" * 40], "reference": url}]})
        errors = verify.check_accounting(inventory, ledger, notes)["errors"]
        self.assertTrue(any("multiply accounted" in error for error in errors))
        self.assertTrue(any("unaccounted" in error for error in errors))
        self.assertTrue(any("out-of-range" in error for error in errors))
        self.write_json("accounting.json", {"entries": [{"commits": [a, b], "reference": url}]})
        notes.write_text(f"## Changes\n\n- A and B. ([PR #10]({url}))\n\n## Pull requests and commits\n", encoding="utf-8")
        self.assertFalse(verify.check_accounting(inventory, ledger, notes)["complete"])
        process = self.cli("commits", "--repository", self.repo, "--baseline", self.baseline,
                           "--target", b, "--accounting", ledger, "--notes", notes)
        self.assertEqual(process.returncode, 1, process.stderr)

    def test_notes_cannot_add_or_repeat_unaccounted_inventory_references(self):
        sha = self.commit("a", "A")
        inventory = verify.commit_inventory(self.repo, self.baseline, sha)
        url = f"https://github.com/microsoft/azure-container-linux/commit/{sha}"
        ledger = self.write_json("ledger.json", {"entries": [{"commits": [sha], "reference": url}]})
        notes = self.directory / "notes.md"
        bullet = f"- A. ([commit]({url}))\n"
        header = "## Pull requests and commits\n\n"
        notes.write_text(header + bullet, encoding="utf-8")
        self.assertTrue(verify.check_accounting(inventory, ledger, notes)["complete"])
        extra_url = "https://github.com/microsoft/azure-container-linux/commit/" + "f" * 40
        notes.write_text(header + bullet + f"- Extra. ([commit]({extra_url}))\n", encoding="utf-8")
        errors = verify.check_accounting(inventory, ledger, notes)["errors"]
        self.assertTrue(any("unaccounted public inventory reference" in error for error in errors))
        notes.write_text(header + bullet + bullet, encoding="utf-8")
        errors = verify.check_accounting(inventory, ledger, notes)["errors"]
        self.assertTrue(any("repeated public inventory reference" in error for error in errors))
        notes.write_text("Mention ## Pull requests and commits\n\n" + bullet, encoding="utf-8")
        self.assertFalse(verify.check_accounting(inventory, ledger, notes)["complete"])
        notes.write_text(header + bullet, encoding="utf-8")
        self.write_json("ledger.json", {"entries": [{"commits": [sha], "reference": extra_url}]})
        errors = verify.check_accounting(inventory, ledger, notes)["errors"]
        self.assertTrue(any("does not match its ledger SHA" in error for error in errors))

    def test_empty_range_and_invalid_baselines(self):
        result = verify.commit_inventory(self.repo, self.baseline, self.baseline)
        self.assertEqual(result["commit_count"], 0)
        later = self.commit("later", "Later")
        with self.assertRaises(ValueError):
            verify.commit_inventory(self.repo, later, self.baseline)
        process = self.cli("commits", "--repository", self.repo, "--baseline", "missing-ref",
                           "--target", later)
        self.assertEqual(process.returncode, 2)
        self.assertIn("release verification failed", process.stderr)
        clone = self.directory / "shallow"
        verify.git(self.directory, "clone", "--depth=1", self.repo.as_uri(), str(clone))
        with self.assertRaisesRegex(ValueError, "non-shallow"):
            verify.commit_inventory(clone, "HEAD", "HEAD")

    def test_unsupported_notes_markdown_fails_the_cli_accounting_check(self):
        sha = self.commit("a", "A")
        url = f"https://github.com/microsoft/azure-container-linux/commit/{sha}"
        ledger = self.write_json("ledger.json", {"entries": [{"commits": [sha], "reference": url}]})
        notes = self.directory / "notes.md"
        notes.write_text(
            f"## Pull requests and commits\n\n<!--\n- A. ([commit]({url}))\n-->\n",
            encoding="utf-8")
        process = self.cli("commits", "--repository", self.repo, "--baseline", self.baseline,
                           "--target", sha, "--accounting", ledger, "--notes", notes)
        self.assertEqual(process.returncode, 1, process.stderr)
        accounting = json.loads(process.stdout)["accounting"]
        self.assertFalse(accounting["complete"])
        self.assertTrue(any("unsupported Markdown" in error for error in accounting["errors"]))


if __name__ == "__main__":
    unittest.main()
