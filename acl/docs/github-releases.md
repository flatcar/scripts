# GitHub releases for Azure Container Linux

The [publish-acl-release skill](../../.github/skills/publish-acl-release/SKILL.md)
helps a maintainer draft and publish a GitHub Release for each **published
image version**. A new image version still needs a release when it reuses an
earlier ACL source commit. The skill is a review procedure, not an automatic
release workflow: it does not publish on merge or on a schedule.

## Before starting

- From the published image's release record, copy the **publisher pipeline
  run URL**. Supply that link to the skill; it resolves the image version
  and ACL source commit from the run and its linked producer records. You
  need not provide both manually. Identify the intended release branch if
  the records cannot establish it.
- Have access to the exact AMD64 and ARM64 build/publisher records and
  shipped-image artifacts, including package os-manifests where available.
  Keep restricted build evidence outside this public repository.
- Authenticate `gh` to the GitHub account authorized to publish releases in
  `microsoft/azure-container-linux`. Use Git, Python, and `mdformat` to
  inspect the source range and format the draft. Missing evidence is a reason
  to stop or disclose uncertainty, not to invent release facts.

## Prepare and review

Ask a Copilot agent with this repository checked out:

> Use the publish-acl-release skill to prepare a GitHub Release draft for
> the published image associated with publisher run `<publisher run URL>`.
> Resolve and verify its version and ACL source commit from the run and
> linked producer records.
> Do not create a tag or release. Put the public draft and private evidence
> note outside the repository and show me both for review.

The publisher run URL belongs in the private evidence note, **not** in the
public release body. A successful run by itself is not proof of publication;
if the agent cannot confirm the shipped record, provide that record for
review rather than guessing.
The agent verifies the publication, source pins, version, last shipped
baseline, and package evidence before drafting. If there is no established
shipped baseline, choose one explicitly or approve an **initial release**
with no release-to-release comparison. An initial release may summarize a
clearly labeled source-development range, but must not present it as a
comparison between shipped versions. If the preceding shipped publication
cannot be resolved from the available records, provide its publisher run
link rather than guessing a baseline.

Review the draft's changes, packages for both architectures, missing
coverage, compare link, full PR/commit inventory, and any thanks to external
contributors. The public file must not contain private build records or
restricted links. The separate evidence note contains provenance and
uncertainties for the maintainer; **do not commit or publish it**.
Edit the draft directly if needed. Preparing or reviewing it does not
authorize publication.

For a retrospective comparison, explicitly request a **shadow run** for an
already-published version (or the latest non-draft/non-prerelease release).
The agent preserves the original body unchanged, independently generates a
new Markdown draft against that target's preceding shipped baseline, then
reconciles the differences in the private note. Existing tags/releases are
expected in this read-only mode; they never authorize replacement/publication.
Do not treat old release prose as missing package or runtime evidence.

## Publish after approval

In a later turn, explicitly approve the **reviewed draft file, version,
shipped baseline (or initial release), and target SHA**, for example:

> I approve publishing the reviewed file `<draft path>` as version
> `<version>` for target `<full SHA>`, compared with shipped version
> `<baseline version>`. Use the publish-acl-release skill.

For an initial release, replace the baseline clause with "initial release:
no prior shipped baseline." The agent rechecks the publication and the
reviewed file, then creates the release with `gh release create` at the
approved commit, and verifies its tag and body. If the facts or draft have
changed materially, review and approve the revised version first. Do not
approve a draft solely because its source commit matches a shipped build:
the release identifies a specific **image version**, not just source code.

The skill does not create a PR. Propose changes to the skill or this guide
through a normal PR against `aclmain`; publishing a release remains a
separate, explicit maintainer action.

## Executable verification

The skill invokes
[verify_release.py](../../.github/skills/publish-acl-release/scripts/verify_release.py)
for deterministic checks. It requires Python 3.10+ and Git, with no third-party
Python dependencies. Run the examples from the repository root. All commands
are read-only with respect to the repository, tags, releases, and input evidence;
they never fetch, switch branches, or publish. Redirect their JSON output into
the local **private evidence directory**, outside the checkout.

Exit codes are **0** for a completed comparison/accounting check, **1** for
incomplete package coverage or failed commit accounting, and **2** for invalid
input or command failure (including Git errors). Package changes and cross-arch
differences do not themselves cause failure. Exit 0 does **not** establish that
the artifacts shipped, that the inventory lists every shipped sysext, that the
packages have a particular origin, or that publication is approved.
JSON roots and collection/member types are checked explicitly. A mapping is
not accepted as an empty array, and malformed evidence is exit 2 without a
traceback, not incomplete coverage (exit 1).

### Package inventories and comparisons

For a release with a shipped baseline, begin the draft with **Release comparison**:
identify the published target and linked previous release, link the exact ACL
source range, and give its inventoried commit count. Keep detailed package
provenance under **Packages**, not in repetitive component-heading suffixes.
An initial release must instead state that no shipped comparison applies.

#### Acquire small evidence files first

Use the configured ADO tools to identify the exact Azure producer run and
artifact name. If the available tool only downloads whole artifacts, use:

```powershell
python .github/skills/publish-acl-release/scripts/fetch_artifact.py --organization <organization-url> --project <project> --build-id <pinned-build-id> --artifact-name <exact-Azure-artifact> --output-directory <new-private-directory> > <private-acquisition.json>
```

This helper requires the Azure CLI with its `azure-devops` extension and
existing authorized read access, not release/tag write permissions. It writes
only to a new private directory outside the checkout.

For `PipelineArtifact`, it reads the root index using `resource.data` as a
blob `fileId`, then downloads selected small files using each `items[].blob.id`.
It never requests the whole-artifact ZIP. It selects final
`package-manifest*.spdx.json`, supported manifest-input sidecars, and allowlisted
final `*_packages.txt` exports. VHD/raw payloads, scanned SBOMs, Docker/test
sysexts, and RPM staging inventories are excluded. The default limits are
16 MiB per selected file and 64 MiB total, checked against the index before
payload reads. Referenced/unsupported indexes, duplicate/unsafe paths, mismatched
sizes, authentication failures and unsupported storage fail explicitly.
Use a new directory for a retry, preserving failed evidence.

Metadata, file IDs, paths and SHA-256 digests are **private**. The hashes describe
the observed downloads, not an independent proof of shipment or reproducibility.
Verify finalization, publication association, architecture and actual sysext
inclusion separately. A file's absence from an export is not proof it was not
built or shipped. Individual-file access may work even when a whole-artifact
tool has no file filter; try this retrieval before declaring evidence inaccessible.

#### Extract final manifests from exact payloads

Missing standalone manifest exports are not evidence that the final files are
unavailable. The same file-index API can retrieve just the OS's final USR-A
filesystem and selected sysext files, without either VHD or whole-artifact ZIP:

```powershell
python .github/skills/publish-acl-release/scripts/fetch_artifact.py --organization <organization-url> --project <project> --build-id <pinned-build-id> --artifact-name <exact-Azure-artifact> --filesystems --output-directory <new-private-payload-directory> > <private-payload-acquisition.json>
```

This explicit opt-in selects only `acl_production_update.bin` and allowlisted
`<sysext>.raw` files, not a full disk image, testing sysext or scanned SBOM.
It defaults to 1 GiB per file and 4 GiB total; inspect the index/available disk
space before downloading. Hashes are streamed rather than loading GiB files
into memory. All original metadata, size/path checks and private-output rules
still apply. Smaller evidence acquisition remains the default.

On Linux, including an existing WSL distribution on Windows, run:

```bash
python3 .github/skills/publish-acl-release/scripts/extract_manifest.py --filesystem <local-payload> --component <os-or-sysext-name> --architecture <AMD64-or-ARM64> --output-directory <new-private-manifest-directory> > <private-extraction.json>
```

The extractor requires `unsquashfs` for SquashFS and `btrfs` for OS Btrfs
filesystems (`--unsquashfs`/`--btrfs` may select existing tool paths).
On Windows translate paths with the selected WSL distribution's `wslpath`;
do not pass Windows paths directly to Linux tools or the reverse.
It reads only the canonical embedded os-manifest: `share/os-manifests` in the
OS USR filesystem, or `usr/share/os-manifests` in a sysext. No filesystem is
mounted, no image binary is executed, and Btrfs restoration includes neither
links nor unrelated files. Missing tools/files, unsupported filesystems,
extraction failures, oversized manifests and invalid RPM identities fail with
exit 2, not empty successful inventories.

Use the extracted bytes as `final-manifest` input to the existing strict
comparison. Retain both payload and extracted-file digests, internal path,
producer identity and publication association privately. This closes a missing
export gap without relabeling NEVRA exports; standalone companion sysext
publication/inclusion still requires separate evidence.

#### Strict manifest comparison

Prepare one JSON inventory for each confirmed publication. This minimal
example includes the two OS images; add **every selected Azure sysext** from
the publication's artifact inventory as its own entry. The supported components
are `os`, `containerd`, individual `nvidia-*` names, and `oem-azure`. Other
components (including `docker`, `lisa-testing`, and QEMU companions) are rejected.
Do not filter package names within selected manifests.

```json
{
  "image": "azure",
  "artifacts": [
    {
      "architecture": "AMD64",
      "component": "os",
      "status": "available",
      "artifact": "<exact published producer artifact identity>",
      "path": "amd64/package-manifest.spdx.json",
      "provenance": "final-manifest",
      "evidence": "<private record connecting this final manifest to the publication>"
    },
    {
      "architecture": "ARM64",
      "component": "os",
      "status": "available",
      "artifact": "<exact published producer artifact identity>",
      "path": "arm64/package-manifest.spdx.json",
      "provenance": "final-manifest",
      "evidence": "<private record connecting this final manifest to the publication>"
    }
  ]
}
```

Paths are absolute or relative to the inventory file. Use the actual final
`package-manifest.spdx.json` or `package-manifest.<sysext>.spdx.json`, not a
filesystem-scanned SBOM or a pre-cleanup RPM listing. The parser accepts the
SPDX 2.2/2.3 RPM purls emitted by the manifest generator, checks names,
architectures and EVRs against `versionInfo`, and rejects unsupported evidence.
The inventory's provenance/evidence fields are **maintainer-verified assertions**,
not facts the tool can independently authenticate.

For unavailable evidence, use an entry with `architecture`, `component`,
`"status": "unavailable"` and a nonempty `reason`; omit `path`. Use
`"status": "not-built"` and a reason only for a verified unbuilt/unshipped
component/architecture, not for missing evidence. Both OS architectures are
required and cannot be `not-built`. A component present on only one side of
a comparison must have an explicit entry on the other side. A missing entry or
an unavailable manifest yields `unverified`, **not** package additions/removals
or "no changes." Sysexts omitted from both inventories cannot be detected:
verify the inventories against the publication records before running.

If final manifests are unavailable, the skill permits only **exact final
manifest-generation inputs verified as consumed by the pinned build**.
For a verified `container-manifest-2` input, convert it locally with the existing
generator, using the confirmed artifact identity/version and creation epoch:

```powershell
python build_library/rpm/generate_package_manifest.py --packages-file <verified-final-input> --manifest-file <local-derived.spdx.json> --manifest-name <artifact-name> --manifest-version <version> --created-epoch <epoch>
```

Use `"provenance": "verified-final-inputs"` and record the original input
path/digest, pinned code, and consumption evidence in `evidence` and the private
note. This conversion is not extraction from a shipped image; disclose the
indirect inventory provenance publicly. If consumption cannot be verified,
mark the component `unavailable`. Final Azure images have no rpmdb:
finalization writes the os-manifest after package cleanup, then deletes `/var`.

```powershell
python .github/skills/publish-acl-release/scripts/verify_release.py packages --baseline <baseline-inventory.json> --target <target-inventory.json> > <private-package-diff.json>
python .github/skills/publish-acl-release/scripts/verify_release.py parity --inventory <target-inventory.json> > <private-architecture-diff.json>
```

The first command compares each architecture/component independently, retaining
full RPM epoch/version/release and RPM architecture identities. Absent and
explicit zero epochs compare equally. Document metadata, the described SPDX
root, and `gpg-pubkey` entries are ignored. Distinct installed versions are
preserved; repeated identical NEVRAs are counted in `duplicate_entries` and
deduplicated, not mistaken for additional installed versions. Exact unchanged
identities are matched first. Remaining versions are paired oldest-first using
RPM ordering (including numeric segments, `~`, and `^`); excess versions are
additions/removals. RPM-equivalent spellings use a textual ordering tie-breaker
so the output is reproducible across processes. This pairing describes an inventory delta,
**not** the package manager's actual upgrade transaction. RPM-equivalent but
differently spelled EVRs are labeled `equivalent`, not upgrades/downgrades.

The output includes per-manifest SHA-256 digests, paths, unique package counts,
artifact/provenance evidence, coverage, and sorted changes. It distinguishes
verified component additions/removals, unchanged components, and missing evidence.
Use these results for the public component subsections, coalescing matching
transitions across architectures only within the same component. Do not copy
the raw JSON into public notes: paths, artifact identities, and evidence can
be private.

`parity` compares package name/EVR sets between AMD64 and ARM64, ignoring RPM
architecture suffixes only in this cross-architecture view. It reports all
differences for review and explicitly distinguishes verified
architecture-specific component availability. It does not decide which
package differences are expected, prove equal image contents, or infer CVEs.

#### Supplementary final build RPM exports

Some historical builds export only `acl_production_image_packages.txt` and
`<sysext>_packages.txt`, not their os-manifests or exact generation inputs.
These lists contain one final `name-[epoch:]version-release.arch` per line.
They must not be promoted to manifest evidence: separately verify the pinned
code queries the final root after cleanup, and keep build/shipment association
and sysext inclusion caveats explicit.

Use a **separate** inventory with the same architecture/component/status
schema, `"provenance": "final-rpm-export"`, the exact export `path`, and the
private `artifact`/`evidence` assertions. Do not pass it to `packages`/`parity`,
which continue to reject it.

```powershell
python .github/skills/publish-acl-release/scripts/verify_release.py exports --baseline <baseline-export-inventory.json> --target <target-export-inventory.json> > <private-export-diff.json>
```

This reuses RPM normalization and multiversion comparison, not a second manual
implementation. `inventory_comparison_complete` describes only export
coverage. `comparison_complete` is **always false**, with exit **1**, even
when all exports are present: the shipped os-manifest comparison is still
unverified. Do not synthesize SPDX or missing supplier/origin fields from a
NEVRA list. The observed inventory transitions may be shown in a separately
labeled shadow/review subsection, not as verified shipped package changes.
Publication still needs explicit acceptance/disclosure of the strict gap.

An empty OS export is invalid. An empty sysext export can describe a valid
sysext with no packages unique to it; mark it available only when the pinned
logs/code verify that case, not a missing database or failed query.

#### Render the package excerpt

```powershell
python .github/skills/publish-acl-release/scripts/verify_release.py render-packages --comparison <private-package-or-export-diff.json> > <public-package-excerpt.md>
```

The renderer consumes `packages` or `exports` JSON, never raw artifact metadata,
and emits only public package/component names, EVRs, affected architectures
and coverage. It alphabetizes changes, coalesces identical transitions only
within their component, includes additions/removals, and distinguishes missing
coverage from unchanged manifests or unchanged build exports. It retains the
mandatory supplementary-evidence warning for exports. Its exit code reflects
the comparison's strict completeness (0/1); malformed input is exit 2.
An explicit **Component availability changes** summary retains additions and
removals even when a verified sysext export contains no unique packages.
It describes the supplied inventory, not proof of stock-image inclusion.
This warning is centralized in one **Comparison coverage** note. Component
headings remain **OS image** and individual sysext names for either evidence
kind, without repeated "RPM build export" suffixes. The weaker unchanged-summary
label is **Package inventories without version changes**, not an unchanged-image
claim.
This is an excerpt to review under **Packages**, not a whole release or approval.
To avoid losing transitions while assembling the draft, create a local template
with exactly one standalone `{{PACKAGE_COMPARISON}}` in its **Packages**
section (after the provenance table and strict-coverage note), then run:

```powershell
python .github/skills/publish-acl-release/scripts/verify_release.py render-packages --comparison <private-package-or-export-diff.json> --template <local-template.md> > <new-public-draft.md>
```

The script replaces only that marker, retaining the rest of the template and
the complete generated excerpt. The template is not a publishable draft.
Never rerender over a maintainer-reviewed file; publication reads that file
unchanged and revalidates it rather than regenerating its contents.

### Complete commit accounting

After fetching the relevant public refs without changing the working tree:

```powershell
python .github/skills/publish-acl-release/scripts/verify_release.py commits --repository <checkout> --baseline <baseline> --target <target> > <private-commits.json>
```

The command resolves tags/refs to full commit SHAs, requires ancestry and a
non-shallow checkout, enumerates the complete `baseline..target` range, and
cross-checks `git rev-list --count`. It includes merges, side-branch commits,
reverts, direct commits, full commit bodies, parent SHAs, and first-parent
file changes (without rename detection). Equal endpoints produce an honest
zero-commit range. Invalid/divergent refs fail, rather than producing an empty
inventory. It does not choose a shipped baseline. For an approved initial
release, use only its approved, clearly labeled source-development range;
if no such range was chosen, the comparison is not applicable.

Use the skill's paginated GitHub commit-to-PR lookups to verify each association
and merged PR's authorship, body, and changed files. Create a private JSON
ledger grouping commits by verified public PR or direct commit:

```json
{
  "entries": [
    {
      "reference": "https://github.com/microsoft/azure-container-linux/pull/123",
      "commits": ["<full SHA belonging to this PR>", "<another full SHA in this PR>"]
    },
    {
      "reference": "https://github.com/microsoft/azure-container-linux/commit/<full SHA>",
      "commits": ["<same full SHA>"]
    }
  ]
}
```

```powershell
python .github/skills/publish-acl-release/scripts/verify_release.py commits --repository <checkout> --baseline <baseline> --target <target> --accounting <private-accounting.json> --notes <public-draft.md> > <private-accounting-result.json>
```

Every inventoried SHA must appear exactly once, with no out-of-range SHAs.
Each ledger entry's canonical public PR/commit URL must occur as a Markdown
link in a single-line bullet under `## Pull requests and commits`. References
in that section must also appear in the ledger, without repeated public
references or repeated ledger entries for one reference. Direct
commit URLs must match their ledger SHA. Empty ranges use `"entries": []`.

The checker deliberately accepts a **restricted Markdown grammar**, not
arbitrary rendered Markdown. Use exactly one top-level
`## Pull requests and commits` heading. The inventory ends at the next
level-one or level-two heading (or end of file). Within it, use unindented,
single-line `- ` bullets with plain-text descriptions and nonempty inline
links such as `[PR #123](https://github.com/microsoft/azure-container-linux/pull/123)`.
Each bullet must contain at least one canonical public ACL PR/commit link;
multiple distinct links in a bullet are supported. Both directions of
accounting use the same parsed destinations. Plain introductory paragraphs
and an optional inline ACL `/compare/` link are supported, but source links
must be in inventory bullets. Other link destinations, bare URLs, images,
reference-style links, inline code, escapes, nested lists, and task checkboxes
are unsupported in this section and fail accounting rather than being ignored.

To keep headings and bullets unambiguously visible, the **entire public
draft** must be free of HTML (including HTML comments), angle-bracket autolinks,
backslash escapes, reference-link definitions, and fenced/indented code blocks.
Definition-like `[label]:` syntax is rejected throughout the draft, including
labels or colons split across physical lines and definitions inside containers.
Outside the inventory section, single-backtick code spans are supported only
when opened and closed on the same line, for example package names/versions
in **Packages**. Unsupported syntax or duplicate inventory headings produces
explicit accounting errors and exit **1**, never `complete: true`.
Line boundaries are CR, LF and CRLF only, matching Markdown; Unicode separators,
NEL, form feed and other Python `splitlines()` boundaries cannot create a fake
section boundary. Use unindented ATX headings (`# Title`, `## Title`, etc.)
with one ASCII space after the hashes and no closing hashes. Level-two titles
must be plain text with single spaces, not inline formatting, links or HTML
entities. Setext headings and horizontal rules are unsupported throughout the
draft, as are headings nested in blockquotes or lists (including combined
containers). Section boundaries use the same validated ASCII heading spacing,
not Unicode whitespace. These constraints reject alternate rendered inventories before a canonical
one, rather than overlooking their PR/commit bullets. Package code spans in
level-three component headings remain supported.
These restrictions apply only to the public release draft, not this guide,
the PR description, or the separate private evidence note. If a reviewed
draft needs reformatting to pass, preserve its substantive edits and obtain
renewed approval before publication.

The tool checks exact ledger coverage and reference presence, **not** the
truth of PR membership, affiliation, prose, or links' network availability.
Those remain evidence-based agent/maintainer checks. Repeat these commands
against the reviewed files before publishing, without regenerating the draft.

### Complete pipeline-file accounting

Save every page of the exact authorized baseline/target pipeline endpoint
diff. The input must have `"allChangesIncluded": true`; do not manufacture
that flag on a truncated response. For each diff, create a private ledger:

```json
{
  "baseCommit": "<full baseline pipeline SHA>",
  "targetCommit": "<full target pipeline SHA>",
  "entries": [
    {
      "paths": ["/path/to/changed-file.yml"],
      "classification": "user-facing",
      "reason": "<verified behavior that affects this publication>",
      "evidence": "<private exact diff plus execution/artifact evidence>"
    }
  ]
}
```

Classify each changed non-directory path exactly once as `user-facing`,
`excluded`, or `unverified`; grouped paths are allowed only when the same
reason/evidence covers them. `excluded` also needs evidence, not an assumption
that a directory called tests/CI cannot affect an image. An `unverified` entry
needs a reason and keeps the check incomplete. Deletions and submodule changes
remain in scope.

```powershell
python .github/skills/publish-acl-release/scripts/verify_release.py pipeline --diff <private-endpoint-diff.json> --accounting <private-pipeline-ledger.json> > <private-pipeline-accounting.json>
```

Exit 0 means every file was accounted for without unresolved classifications;
1 identifies missing/repeated/extra paths or unresolved entries; 2 rejects
truncation, stale endpoint SHAs, missing evidence or invalid input. This checks
accounting, **not** classification truth. Review effective parameters, shared
template-resource changes, and actual execution separately; this ledger cannot
prove that a pipeline-only runtime claim is true.

### Testing the tooling

```powershell
python -m unittest discover -s .github/skills/publish-acl-release/scripts -p "test_*.py" -v
```

The tests use temporary Git repositories and manifests from the existing
generator; they do not need build credentials or release permissions. The
`Release verification tooling` GitHub workflow runs them on relevant PRs and
changes to `aclmain`. Image builds and runtime behavior are unaffected.
