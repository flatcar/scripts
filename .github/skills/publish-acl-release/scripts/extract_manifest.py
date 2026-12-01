#!/usr/bin/env python3
"""Extract one final os-manifest without mounting or executing a filesystem. Output is PRIVATE."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from fetch_artifact import file_sha256
from verify_release import ARCHITECTURES, read_manifest, selected_component


def run(command, *, output=None):
    result = subprocess.run(command, stdout=output or subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=120)
    if result.returncode:
        raise ValueError(f"{command[0]} failed: {result.stderr.decode('utf-8', errors='replace').strip()}")


def extract(payload, component, architecture, output, *, btrfs="btrfs", unsquashfs="unsquashfs"):
    if architecture not in ARCHITECTURES or not selected_component(component):
        raise ValueError("invalid architecture/component")
    if output.resolve().is_relative_to(Path(__file__).resolve().parents[4]):
        raise ValueError("private release evidence must be saved outside the source checkout")
    with payload.open("rb") as stream:
        magic = stream.read(4)
        stream.seek(0x10040)
        btrfs_magic = stream.read(8)
    filename = ("package-manifest.spdx.json" if component == "os"
                else f"package-manifest.{component}.spdx.json")
    output.mkdir(parents=True, exist_ok=False)
    destination = output / filename
    internal = ("share/os-manifests/" if component == "os"
                else "usr/share/os-manifests/") + filename
    if magic == b"hsqs":
        with destination.open("wb") as stream:
            run([unsquashfs, "-cat", str(payload), internal], output=stream)
        filesystem = "squashfs"
    elif component == "os" and btrfs_magic == b"_BHRfS_M":
        # Restore only this regular file and its parents; never restore links or mount.
        regex = r"^/(|share(|/os-manifests(|/package-manifest[.]spdx[.]json)))$"
        with tempfile.TemporaryDirectory(dir=output) as temporary:
            run([btrfs, "restore", "--path-regex", regex, str(payload), temporary])
            recovered = Path(temporary) / internal
            if not recovered.is_file() or recovered.is_symlink():
                raise ValueError("final OS manifest missing from filesystem")
            recovered.replace(destination)
        filesystem = "btrfs"
    else:
        raise ValueError("unsupported final filesystem; expected SquashFS or an OS Btrfs update")
    if destination.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("extracted manifest exceeds size limit")
    _, evidence = read_manifest(destination, architecture)
    return {**evidence, "component": component, "architecture": architecture,
            "filesystem": filesystem, "internal_path": internal,
            "payload_path": str(payload.resolve()), "payload_sha256": file_sha256(payload),
            "provenance": "final-manifest", "publication_provenance_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--filesystem", type=Path, required=True)
    parser.add_argument("--component", required=True)
    parser.add_argument("--architecture", choices=ARCHITECTURES, required=True)
    parser.add_argument("--output-directory", type=Path, required=True)
    parser.add_argument("--btrfs", default="btrfs")
    parser.add_argument("--unsquashfs", default="unsquashfs")
    args = parser.parse_args()
    try:
        print(json.dumps(extract(args.filesystem, args.component, args.architecture,
                                 args.output_directory, btrfs=args.btrfs,
                                 unsquashfs=args.unsquashfs), indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print(f"release manifest extraction failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
