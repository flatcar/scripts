#!/usr/bin/env python3
"""Read-only, offline release evidence checks. JSON output is PRIVATE evidence."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from functools import cmp_to_key
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qs, unquote


ARCHITECTURES = {"AMD64": {"x86_64", "noarch"}, "ARM64": {"aarch64", "noarch"}}


def required_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: expected a nonempty string")
    return value


def require_object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label}: expected a JSON object")
    return value


def require_array(value, label):
    if not isinstance(value, list):
        raise ValueError(f"{label}: expected a JSON array")
    return value


def object_array(value, label):
    return [require_object(item, f"{label} entry") for item in require_array(value, label)]


def read_json(path):
    return require_object(json.loads(Path(path).read_text(encoding="utf-8")), str(path))


def rpmvercmp(left, right):
    """Compare RPM version/release segments, including tilde and caret."""
    while left or right:
        left = re.sub(r"^[^A-Za-z0-9~^]+", "", left)
        right = re.sub(r"^[^A-Za-z0-9~^]+", "", right)
        if left.startswith("~") or right.startswith("~"):
            if not left.startswith("~"):
                return 1
            if not right.startswith("~"):
                return -1
            left, right = left[1:], right[1:]
            continue
        if left.startswith("^") or right.startswith("^"):
            if not left:
                return -1
            if not right:
                return 1
            if not left.startswith("^"):
                return 1
            if not right.startswith("^"):
                return -1
            left, right = left[1:], right[1:]
            continue
        if not left or not right:
            break
        numeric = left[0].isdigit()
        pattern = r"^[0-9]+" if numeric else r"^[A-Za-z]+"
        a = re.match(pattern, left)
        b = re.match(pattern, right)
        if b is None:
            return 1 if numeric else -1
        a, b = a.group(), b.group()
        left, right = left[len(a):], right[len(b):]
        if numeric:
            a, b = a.lstrip("0"), b.lstrip("0")
            if len(a) != len(b):
                return (len(a) > len(b)) - (len(a) < len(b))
        if a != b:
            return (a > b) - (a < b)
    return bool(left) - bool(right)


@dataclass(frozen=True)
class EVR:
    epoch: int
    version: str
    release: str

    @classmethod
    def parse(cls, text):
        required_text(text, "RPM EVR")
        epoch, separator, vr = text.partition(":")
        if not separator:
            epoch, vr = "0", epoch
        if not re.fullmatch(r"[0-9]+", epoch):
            raise ValueError(f"invalid RPM epoch: {text!r}")
        version, separator, release = vr.rpartition("-")
        if not separator or not version or not release:
            raise ValueError(f"expected RPM version-release: {text!r}")
        if not re.fullmatch(r"[A-Za-z0-9._+~^]+", version + release):
            raise ValueError(f"unsupported RPM version-release: {text!r}")
        return cls(int(epoch), version, release)

    def __str__(self):
        return f"{str(self.epoch) + ':' if self.epoch else ''}{self.version}-{self.release}"


def compare_evr(a, b):
    return ((a.epoch > b.epoch) - (a.epoch < b.epoch)
            or rpmvercmp(a.version, b.version) or rpmvercmp(a.release, b.release))


def compare_evr_identity(a, b):
    """Make RPM-equivalent spellings sort reproducibly without changing RPM semantics."""
    return compare_evr(a, b) or ((str(a) > str(b)) - (str(a) < str(b)))


def read_manifest(path, architecture):
    raw = path.read_bytes()
    document = require_object(json.loads(raw), str(path))
    if document.get("spdxVersion") not in {"SPDX-2.2", "SPDX-2.3"}:
        raise ValueError(f"{path}: expected an SPDX 2.2/2.3 os-manifest")
    roots = {required_text(root, "described SPDX ID") for root in
             require_array(document.get("documentDescribes", []), "documentDescribes")}
    roots.update(required_text(r["relatedSpdxElement"], "related SPDX ID")
                 for r in object_array(document.get("relationships", []), "relationships")
                 if r.get("relationshipType") == "DESCRIBES"
                 and r.get("spdxElementId") == document.get("SPDXID"))
    roots.add("SPDXRef-DocumentRoot")
    packages = defaultdict(set)
    count = duplicates = 0
    for package in object_array(document["packages"], "packages"):
        name = required_text(package.get("name"), "package name")
        if package.get("SPDXID") in roots or name == "gpg-pubkey":
            continue
        evr = EVR.parse(package.get("versionInfo"))
        purls = [required_text(ref["referenceLocator"], "purl locator")
                 for ref in object_array(package.get("externalRefs", []), "externalRefs")
                 if ref.get("referenceType") == "purl"]
        if len(purls) != 1 or not purls[0].startswith("pkg:rpm/"):
            raise ValueError(f"{path}: {name}: expected one RPM purl")
        identity, _, qualifiers = purls[0].partition("?")
        identity, separator, version = identity.rpartition("@")
        query = parse_qs(qualifiers, strict_parsing=True)
        if (not separator or unquote(identity.rsplit("/", 1)[-1]) != name
                or set(query.get("arch", [])) - ARCHITECTURES[architecture]
                or len(query.get("arch", [])) != 1):
            raise ValueError(f"{path}: {name}: invalid name/architecture in purl")
        epochs = query.get("epoch", ["0"])
        if len(epochs) != 1:
            raise ValueError(f"{path}: {name}: ambiguous purl epoch")
        purl_evr = EVR.parse(f"{epochs[0]}:{unquote(version)}")
        if evr != purl_evr:
            raise ValueError(f"{path}: {name}: purl and versionInfo disagree")
        key = (name, query["arch"][0])
        duplicates += evr in packages[key]
        packages[key].add(evr)
        count += 1
    if not packages:
        raise ValueError(f"{path}: no RPM packages in os-manifest")
    return packages, {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
                      "package_count": count - duplicates, "duplicate_entries": duplicates}


def selected_component(component):
    return (component in {"os", "containerd", "oem-azure"}
            or re.fullmatch(r"nvidia-[A-Za-z0-9_.+-]+", component) is not None)


def read_rpm_export(path, architecture, *, allow_empty=False):
    """Read final NEVRA exports without pretending they are os-manifest inputs."""
    raw = path.read_bytes()
    packages = defaultdict(set)
    count = duplicates = 0
    for line in raw.decode("utf-8").splitlines():
        if not line:
            continue
        nevra, separator, arch = line.rpartition(".")
        parts = nevra.rsplit("-", 2)
        if (not separator or arch not in ARCHITECTURES[architecture] or len(parts) != 3
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", parts[0])):
            raise ValueError(f"{path}: invalid final NEVRA export: {line!r}")
        name, version, release = parts
        if name == "gpg-pubkey":
            continue
        evr = EVR.parse(f"{version}-{release}")
        key = (name, arch)
        duplicates += evr in packages[key]
        packages[key].add(evr)
        count += 1
    if not packages and not allow_empty:
        raise ValueError(f"{path}: no RPM packages in final export")
    return packages, {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
                      "package_count": count - duplicates, "duplicate_entries": duplicates}


def load_inventory(path, *, source="manifest"):
    document = read_json(path)
    if document.get("image") != "azure":
        raise ValueError(f"{path}: inventory must identify image as 'azure'")
    entries = {}
    for item in object_array(document["artifacts"], "artifacts"):
        arch, component = item["architecture"], item["component"]
        if arch not in ARCHITECTURES or not selected_component(component):
            raise ValueError(f"{path}: out-of-scope architecture/component: {arch}/{component}")
        key = (arch, component)
        if key in entries:
            raise ValueError(f"{path}: duplicate artifact: {arch}/{component}")
        status = item["status"]
        if status not in {"available", "unavailable", "not-built"}:
            raise ValueError(f"{path}: invalid artifact status: {status}")
        if component == "os" and status == "not-built":
            raise ValueError(f"{path}: both Azure OS architectures are required")
        evidence = {"status": status}
        packages = {}
        if status == "available":
            evidence["artifact"] = required_text(item.get("artifact"), "artifact identity")
            provenance = item.get("provenance")
            allowed = ({"final-manifest", "verified-final-inputs"} if source == "manifest"
                       else {"final-rpm-export"})
            if provenance not in allowed:
                label = "final manifest" if source == "manifest" else "final RPM export"
                raise ValueError(f"{path}: {arch}/{component}: {label} provenance required")
            evidence["provenance"] = provenance
            evidence["evidence"] = required_text(item.get("evidence"), "private provenance evidence")
            manifest = Path(required_text(item.get("path"), "manifest path"))
            resolved = Path(path).parent / manifest
            packages, details = (read_manifest(resolved, arch) if source == "manifest"
                                 else read_rpm_export(resolved, arch, allow_empty=component != "os"))
            evidence.update(details)
        else:
            evidence["reason"] = required_text(item.get("reason"), "availability reason")
        entries[key] = (packages, evidence)
    return entries


def package_changes(before, after):
    changes = []
    for name, arch in sorted(before.keys() | after.keys()):
        old, new = before.get((name, arch), set()), after.get((name, arch), set())
        removed = sorted(old - new, key=cmp_to_key(compare_evr_identity))
        added = sorted(new - old, key=cmp_to_key(compare_evr_identity))
        # Match unchanged NEVRAs first, then pair remaining versions oldest-first.
        for index in range(max(len(removed), len(added))):
            a = removed[index] if index < len(removed) else None
            b = added[index] if index < len(added) else None
            kind = "added" if a is None else "removed" if b is None else (
                "updated" if compare_evr(a, b) < 0 else
                "downgraded" if compare_evr(a, b) > 0 else "equivalent")
            changes.append({"package": name, "rpm_architecture": arch, "kind": kind,
                            "before": str(a) if a else None, "after": str(b) if b else None})
    return changes


def compare_packages(baseline, target, *, source="manifest"):
    before = load_inventory(baseline, source=source)
    after = load_inventory(target, source=source)
    components = {component for _, component in before.keys() | after.keys()} | {"os"}
    keys = {(arch, component) for arch in ARCHITECTURES for component in components}
    results = []
    complete = True
    for key in sorted(keys):
        old, a = before.get(key, ({}, {"status": "missing"}))
        new, b = after.get(key, ({}, {"status": "missing"}))
        result = {"architecture": key[0], "component": key[1], "baseline": a, "target": b}
        if {a["status"], b["status"]} & {"missing", "unavailable"}:
            result.update(status="unverified", changes=[])
            complete = False
        elif a["status"] == b["status"] == "not-built":
            result.update(status="not-built", changes=[])
        else:
            changes = package_changes(old, new)
            status = "added-component" if a["status"] == "not-built" else (
                "removed-component" if b["status"] == "not-built" else
                "changed" if changes else "unchanged")
            result.update(status=status, changes=changes)
        results.append(result)
    return {"evidence_kind": source, "inventory_comparison_complete": complete,
            "comparison_complete": complete and source == "manifest", "components": results}


def render_packages(result, template=None):
    """Render only public-safe identities, never private provenance or artifact paths."""
    source = result["evidence_kind"]
    if source not in {"manifest", "rpm-export"}:
        raise ValueError("unsupported package evidence kind")
    if source == "rpm-export" and result["comparison_complete"]:
        raise ValueError("supplementary exports cannot complete os-manifest verification")
    lines = []
    if source == "rpm-export":
        lines += ["**Comparison coverage:** These are final build NEVRA "
                  "exports, not os-manifests or verified manifest-generation inputs. They do "
                  "not verify shipped package contents, sysext inclusion, or payload equality.", ""]
    missing, unchanged, not_built = [], defaultdict(list), defaultdict(list)
    availability = defaultdict(list)
    changes = defaultdict(lambda: defaultdict(set))
    for entry in object_array(result["components"], "comparison components"):
        component, arch, status = entry["component"], entry["architecture"], entry["status"]
        if arch not in ARCHITECTURES or not selected_component(component):
            raise ValueError("invalid architecture/component in comparison")
        if status == "unverified":
            missing.append(f"`{component}` ({arch})")
            continue
        if status == "not-built":
            not_built[component].append(arch)
            continue
        if status == "unchanged":
            unchanged[component].append(arch)
        elif status not in {"changed", "added-component", "removed-component"}:
            raise ValueError(f"unsupported comparison status: {status}")
        if status in {"added-component", "removed-component"}:
            availability[(component, status.removesuffix("-component"))].append(arch)
        for change in object_array(entry["changes"], "package changes"):
            name, before, after = change["package"], change["before"], change["after"]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", name):
                raise ValueError("unsupported package name for public Markdown")
            before = str(EVR.parse(before)) if before is not None else None
            after = str(EVR.parse(after)) if after is not None else None
            if before is None and after is None:
                raise ValueError("package change has no before/after identity")
            changes[component][(name, before, after)].add(arch)
    if missing:
        lines += ["**Unverified comparison coverage:** " + ", ".join(sorted(missing)) + ".", ""]
    if not_built:
        lines += ["**Explicit component absence:** " + "; ".join(
            f"`{name}` ({', '.join(sorted(arches))})"
            for name, arches in sorted(not_built.items())) + ".", ""]
    if availability:
        lines += ["**Component availability changes:** " + "; ".join(
            f"`{name}`: {status} ({', '.join(sorted(arches))})"
            for (name, status), arches in sorted(availability.items())) + ".", ""]
    if unchanged:
        label = ("Images without package changes" if source == "manifest"
                 else "Package inventories without version changes")
        lines += [f"**{label}:** " + "; ".join(
            f"`{name}` ({', '.join(sorted(arches))})"
            for name, arches in sorted(unchanged.items())) + ".", ""]
    for component in sorted(changes, key=lambda name: (name != "os", name)):
        title = "OS image" if component == "os" else f"`{component}` sysext"
        lines += [f"### {title}", ""]
        for (name, before, after), arches in sorted(
                changes[component].items(), key=lambda item: tuple(value or "" for value in item[0])):
            transition = (f"added at `{after}`" if before is None else
                          f"removed; previously `{before}`" if after is None else
                          f"`{before}` -> `{after}`")
            lines.append(f"- `{name}`: {transition} ({' and '.join(sorted(arches))}).")
        lines.append("")
    rendered = "\n".join(lines).rstrip() + "\n"
    if template is not None:
        marker = "{{PACKAGE_COMPARISON}}"
        if template.count(marker) != 1 or marker not in re.split(r"\r\n|\r|\n", template):
            raise ValueError("template requires exactly one standalone {{PACKAGE_COMPARISON}}")
        headings = re.findall(r"^## (.+)$", template.split(marker)[0], flags=re.MULTILINE)
        if not headings or headings[-1].rstrip("\r") != "Packages":
            raise ValueError("package template marker must be in the Packages section")
        rendered = template.replace(marker, rendered.rstrip("\n"))
    return rendered


def compare_architectures(inventory):
    entries = load_inventory(inventory)
    components = {component for _, component in entries} | {"os"}
    results = []
    complete = True
    for component in sorted(components):
        a, before = entries.get(("AMD64", component), ({}, {"status": "missing"}))
        b, after = entries.get(("ARM64", component), ({}, {"status": "missing"}))
        result = {"component": component, "AMD64": before, "ARM64": after}
        if {before["status"], after["status"]} & {"missing", "unavailable"}:
            result.update(status="unverified", differences=[])
            complete = False
        elif before["status"] == after["status"] == "not-built":
            result.update(status="not-built", differences=[])
        elif "not-built" in {before["status"], after["status"]}:
            result.update(status="architecture-specific", differences=[])
        else:
            def without_arch(packages):
                result = defaultdict(set)
                for (name, _), versions in packages.items():
                    result[(name, "cross-architecture")].update(versions)
                return result
            differences = package_changes(without_arch(a), without_arch(b))
            result.update(status="different" if differences else "equal", differences=differences)
        results.append(result)
    return {"comparison_complete": complete, "components": results}


def git(repository, *arguments):
    process = subprocess.run(
        ["git", "-C", str(repository), "--no-pager", *arguments],
        capture_output=True, encoding="utf-8", errors="strict",
    )
    if process.returncode:
        raise ValueError(f"git {' '.join(arguments)}: {process.stderr.strip()}")
    return process.stdout


def commit_inventory(repository, baseline, target):
    if git(repository, "rev-parse", "--is-shallow-repository").strip() != "false":
        raise ValueError("complete commit accounting requires a non-shallow repository")
    baseline = git(repository, "rev-parse", "--verify", f"{baseline}^{{commit}}").strip()
    target = git(repository, "rev-parse", "--verify", f"{target}^{{commit}}").strip()
    git(repository, "merge-base", "--is-ancestor", baseline, target)
    range_spec = f"{baseline}..{target}"
    shas = git(repository, "rev-list", "--reverse", "--topo-order", range_spec).splitlines()
    count = int(git(repository, "rev-list", "--count", range_spec))
    if len(shas) != count or len(set(shas)) != count:
        raise ValueError("commit enumeration does not match git rev-list --count")
    commits = []
    for sha in shas:
        parents = git(repository, "show", "-s", "--format=%P", sha).strip().split()
        message = git(repository, "show", "-s", "--format=%B", sha).rstrip("\n")
        if parents:
            files = git(repository, "diff", "--name-status", "--no-renames", "-z",
                        parents[0], sha, "--")
        else:
            files = git(repository, "diff-tree", "--root", "--no-commit-id", "-r",
                        "--name-status", "--no-renames", "-z", sha, "--")
        parts = files.rstrip("\0").split("\0") if files else []
        commits.append({"sha": sha, "parents": parents, "message": message,
                        "files": [{"status": parts[i], "path": parts[i + 1]}
                                  for i in range(0, len(parts), 2)]})
    return {"baseline": baseline, "target": target, "commit_count": count, "commits": commits}


PUBLIC_SOURCE_REFERENCE = re.compile(
    r"https://github\.com/microsoft/azure-container-linux/"
    r"(?:pull/[1-9][0-9]*|commit/(?P<sha>[0-9a-f]{40}|[0-9a-f]{64}))"
)


def accounting_references(text):
    """Validate a narrow Markdown grammar instead of guessing at rendered visibility."""
    errors = []
    lines = re.split(r"\r\n|\r|\n", text)
    without_code_lines = [re.sub(r"`[^`\r\n]+`", "", line) for line in lines]
    if re.search(r"\[[^\[\]]*\][ \t]*(?:\n[ \t]*)?:", "\n".join(without_code_lines)):
        errors.append("unsupported Markdown: no reference definitions, including multiline labels/colons")
    # These constructs can hide a heading/bullet or change link interpretation
    # across section boundaries. Reject them throughout the public draft.
    for number, (line, without_code) in enumerate(zip(lines, without_code_lines), 1):
        if ("<" in line or "\\" in line or "`" in without_code
                or re.match(r"^(?: {4}|\t)\s*\S|^\s*(?:`{3,}|~{3,})", line)):
            errors.append(f"unsupported Markdown at notes line {number}: "
                          "no HTML/autolinks, escapes, block/multiline code, or reference definitions")
        heading = re.fullmatch(r"( {0,3})(#{1,6})([ \t]+|$)(.*)", line)
        if heading:
            indent, level, spacing, title = heading.groups()
            title = title.rstrip(" \t")
            if (indent or spacing != " " or re.search(r"[ \t]+#+$", title)
                    or (level == "##" and (
                        title != " ".join(title.split())
                        or re.search(r"[`*_\[\]]|&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z0-9]+);", title)))):
                errors.append(f"unsupported Markdown heading at notes line {number}: "
                              "use unindented ATX headings, one space after '#', no closing hashes, "
                              "and plain single-spaced level-two titles")
        if re.fullmatch(r" {0,3}(?:=+|-+)[ \t]*", line):
            errors.append(f"unsupported Markdown at notes line {number}: "
                          "use ATX headings, not Setext headings or horizontal rules")
        nested = line
        while prefix := re.match(
                r"^ {0,3}(?:>[ \t]*|(?:[-+*]|[0-9]{1,9}[.)])[ \t]+)", nested):
            nested = nested[prefix.end():]
        if nested != line and (
                re.match(r"^ {0,3}#{1,6}(?:[ \t]|$)", nested)
                or re.fullmatch(r" {0,3}(?:=+|-+)[ \t]*", nested)):
            errors.append(f"unsupported Markdown heading at notes line {number}: "
                          "no headings inside blockquotes or lists")
    headings = [index for index, line in enumerate(lines)
                if re.fullmatch(r"## Pull requests and commits[ \t]*", line)]
    if len(headings) != 1:
        errors.append("notes require exactly one '## Pull requests and commits' heading")
    if errors:
        return [], errors
    start = headings[0] + 1
    # Match the validated ATX grammar, not Unicode whitespace accepted by \s.
    end = next((index for index in range(start, len(lines))
                if re.match(r"^#{1,2} ", lines[index])), len(lines))
    inline_link = re.compile(
        r"\[([^\[\]`\\<>!&\r\n]+)\]\((https://[^\s()<>`\\]+)\)"
    )
    references = []
    for index in range(start, end):
        line = lines[index]
        if not line.strip():
            continue
        bullet = line.startswith("- ")
        content = line[2:] if bullet else line
        links = list(inline_link.finditer(content))
        remainder = inline_link.sub("", content)
        if (re.search(r"[\[\]`\\<>&!]|https?://|www\.", remainder, flags=re.IGNORECASE)
                or content[:1].isspace()
                or re.match(r"^(?:#{1,6}|[>*+~-]|[0-9]+[.)])(?:\s|$)", content)):
            errors.append(f"unsupported Markdown at notes line {index + 1}: "
                          "use plain text and inline links in flat '- ' inventory bullets")
        source_links = []
        for link in links:
            label, destination = link.groups()
            if not label.strip():
                errors.append(f"empty link label at notes line {index + 1}")
            if PUBLIC_SOURCE_REFERENCE.fullmatch(destination):
                if not bullet:
                    errors.append(f"source reference outside an inventory bullet: {destination}")
                source_links.append(destination)
            elif not re.fullmatch(
                    r"https://github\.com/microsoft/azure-container-linux/compare/[A-Za-z0-9_.%/-]+",
                    destination):
                errors.append(f"unsupported inventory link destination: {destination}")
        if bullet and not source_links:
            errors.append(f"inventory bullet lacks a canonical source reference at notes line {index + 1}")
        references.extend(source_links)
    return references, errors


def check_accounting(inventory, ledger, notes):
    expected = {commit["sha"] for commit in inventory["commits"]}
    seen = set()
    public_references, errors = accounting_references(Path(notes).read_text(encoding="utf-8"))
    ledger_references = set()
    entries = object_array(read_json(ledger)["entries"], "accounting entries")
    for entry in entries:
        reference = required_text(entry.get("reference"), "public accounting reference")
        match = PUBLIC_SOURCE_REFERENCE.fullmatch(reference)
        if not match:
            raise ValueError(f"not a canonical public ACL PR/commit URL: {reference}")
        if reference in ledger_references:
            errors.append(f"repeated ledger reference; group its commits in one entry: {reference}")
        ledger_references.add(reference)
        shas = entry["commits"]
        if not isinstance(shas, list) or not shas:
            raise ValueError(f"{reference}: expected a nonempty commit list")
        if match["sha"] and shas != [match["sha"]]:
            errors.append(f"direct commit reference does not match its ledger SHA: {reference}")
        if reference not in public_references:
            errors.append(f"reference missing from a single-line inventory bullet: {reference}")
        for sha in shas:
            sha = required_text(sha, "accounted commit SHA")
            if sha not in expected:
                errors.append(f"out-of-range commit: {sha}")
            if sha in seen:
                errors.append(f"multiply accounted commit: {sha}")
            seen.add(sha)
    errors.extend(f"unaccounted commit: {sha}" for sha in sorted(expected - seen))
    for reference in sorted(set(public_references)):
        if reference not in ledger_references:
            errors.append(f"unaccounted public inventory reference: {reference}")
        if public_references.count(reference) != 1:
            errors.append(f"repeated public inventory reference: {reference}")
    return {"complete": not errors, "errors": errors}


def check_pipeline(diff_path, ledger_path):
    diff, ledger = read_json(diff_path), read_json(ledger_path)
    if diff.get("allChangesIncluded") is not True:
        raise ValueError("pipeline endpoint diff is truncated or its completeness is unknown")
    for key in ("baseCommit", "targetCommit"):
        if (not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", diff.get(key, ""))
                or ledger.get(key) != diff[key]):
            raise ValueError("pipeline ledger must match the exact diff endpoint SHAs")
    expected = set()
    for change in object_array(diff["changes"], "pipeline changes"):
        item = require_object(change["item"], "pipeline item")
        kind = item.get("gitObjectType")
        if kind == "tree":
            continue
        if kind not in {"blob", "commit"}:
            raise ValueError("unsupported pipeline diff object type")
        path = required_text(item.get("path"), "pipeline file path")
        if path in expected:
            raise ValueError(f"duplicate pipeline diff path: {path}")
        expected.add(path)
    seen, unverified, errors = set(), set(), []
    for entry in object_array(ledger["entries"], "pipeline accounting entries"):
        classification = entry["classification"]
        if classification not in {"user-facing", "excluded", "unverified"}:
            raise ValueError("unsupported pipeline classification")
        required_text(entry.get("reason"), "pipeline classification reason")
        if classification != "unverified":
            required_text(entry.get("evidence"), "pipeline classification evidence")
        paths = entry["paths"]
        if not isinstance(paths, list) or not paths:
            raise ValueError("pipeline ledger entry requires file paths")
        for path in paths:
            path = required_text(path, "accounted pipeline path")
            if path not in expected:
                errors.append(f"out-of-range pipeline path: {path}")
            if path in seen:
                errors.append(f"multiply accounted pipeline path: {path}")
            seen.add(path)
            if classification == "unverified":
                unverified.add(path)
    missing = sorted(expected - seen)
    errors.extend(f"unaccounted pipeline path: {path}" for path in missing)
    return {"baseCommit": diff["baseCommit"], "targetCommit": diff["targetCommit"],
            "file_count": len(expected), "unaccounted_paths": missing,
            "unverified_paths": sorted(unverified), "errors": errors,
            "complete": not errors and not unverified}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    packages = commands.add_parser("packages", help="compare two explicit Azure artifact inventories")
    packages.add_argument("--baseline", required=True, type=Path)
    packages.add_argument("--target", required=True, type=Path)
    exports = commands.add_parser("exports", help="supplementary final NEVRA exports; never manifest proof")
    exports.add_argument("--baseline", required=True, type=Path)
    exports.add_argument("--target", required=True, type=Path)
    render = commands.add_parser("render-packages", help="render a public-safe package comparison excerpt")
    render.add_argument("--comparison", required=True, type=Path)
    render.add_argument("--template", type=Path,
                        help="public draft template with one standalone {{PACKAGE_COMPARISON}}")
    pipeline = commands.add_parser("pipeline", help="account for every endpoint-diff file privately")
    pipeline.add_argument("--diff", required=True, type=Path)
    pipeline.add_argument("--accounting", required=True, type=Path)
    parity = commands.add_parser("parity", help="compare AMD64/ARM64 package EVRs in one inventory")
    parity.add_argument("--inventory", required=True, type=Path)
    commits = commands.add_parser("commits", help="inventory every commit, optionally check a draft ledger")
    commits.add_argument("--repository", type=Path, default=Path.cwd())
    commits.add_argument("--baseline", required=True)
    commits.add_argument("--target", required=True)
    commits.add_argument("--accounting", type=Path)
    commits.add_argument("--notes", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "render-packages":
            result = read_json(args.comparison)
            template = args.template.read_text(encoding="utf-8") if args.template else None
            print(render_packages(result, template), end="")
            return 0 if result["comparison_complete"] else 1
        if args.command == "pipeline":
            result = check_pipeline(args.diff, args.accounting)
            success = result["complete"]
        elif args.command == "exports":
            result = compare_packages(args.baseline, args.target, source="rpm-export")
            success = False
        elif args.command in {"packages", "parity"}:
            result = (compare_packages(args.baseline, args.target) if args.command == "packages"
                      else compare_architectures(args.inventory))
            success = result["comparison_complete"]
        else:
            if bool(args.accounting) != bool(args.notes):
                raise ValueError("--accounting and --notes must be supplied together")
            result = commit_inventory(args.repository, args.baseline, args.target)
            success = True
            if args.accounting:
                result["accounting"] = check_accounting(result, args.accounting, args.notes)
                success = result["accounting"]["complete"]
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if success else 1
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"release verification failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
