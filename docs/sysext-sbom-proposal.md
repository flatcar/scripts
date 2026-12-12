# Sysext SBOM proof of concept

> Draft PoC, tested locally with Incus. Not enabled by default, in CI or through
> `build_image`.

Enable `build_sysext --generate_sbom`. After unmounting the base OS overlay,
the builder saves the extension-only Portage database before cleanup, together
with BaseOS directory aliases such as `/usr/sbin -> bin`. Syft needs these aliases
to match package ownership paths to shipped files. The base OS database and file
contents are never part of the scan.

`generate_sysext_sbom` copies the payload and database into an isolated scan
directory, using reflinks when available. Syft discovers packages and embedded
dependencies and saves its native JSON as `<name>_sbom.syft.json`.
Its arguments are `name version final-payload-root discovery-root output.json`.
The discovery root contains `var/db/pkg` and the saved aliases.

The helper uses `find` to list regular payload files and `jq` to remove other
file records and relationships to those files. Package identities, licenses,
discovery locations and package-to-package relationships are left untouched.
`syft convert` writes `<name>_sbom.json`, handling SPDX serialization and package
verification codes itself. Keep the unfiltered discovery report for auditing.

BaseOS exclusion comes from scanning only the extension's files and package
database, not from this filter. Syft legitimately reports Portage metadata files
as discovery evidence. Filtering them is an additional publication policy: the
SPDX file inventory should contain only shipped regular files.

The PoC assumes trusted build inputs and a fresh output directory for each run.
It inventories regular files only, not symlinks or archive members.
Mangle hooks can copy or move files without updating Portage's `CONTENTS`.
These files remain in the inventory but may lack package ownership links and
therefore be absent from package verification codes. Tracking hook relocations
is outside this PoC.
It requires Syft, jq, GNU findutils and coreutils, and relies on Syft's experimental
`convert` command.

## Example output

[Incus SPDX SBOM](examples/flatcar-incus.spdx.json) was generated from a local
amd64-usr/4890.0.0 build of Incus 7.5.1, not an official release build.
It contains 19 Gentoo packages, 729 Go package records and 124 regular files,
plus the source package representing the extension itself.

## Decision Log

Use final-payload membership, not directory denylists. Keep package discovery
separate from the published file inventory. Let Syft own the SPDX format.
Broader image-build integration remains deferred.
