# ACL Documentation

Detailed documentation for Azure Container Linux.

| Document                        | Description                                                                  |
| ------------------------------- | ---------------------------------------------------------------------------- |
| [Architecture](architecture.md) | Overview, relationship with Flatcar, boot flow, dm-verity, Ignition, SELinux |
| [System Extensions](sysexts.md) | Base and standalone sysexts, GPU drivers                                     |
| [Platforms](platforms.md)       | Supported platforms and OEM packages                                         |
| [Testing](testing.md)           | Kola/Mantle framework, test categories, enforcing tests                      |
| [Kdump](kdump.md)               | Enabling crash dump (kdump) collection via the UKI addon                     |
| [SELinux](selinux.md)           | Container workload domains, privilege boundaries, and selection guidance     |

## Operational Guides

| Document                                               | Description                                                           |
| ------------------------------------------------------ | --------------------------------------------------------------------- |
| [Build RPM Image](BUILD_RPM_IMAGE_README.md)           | Building ACL images from RPMs                                         |
| [Package Reports](package-reports.md)                  | Reporting and removing image packages                                 |
| [Container Image Preload](containerd-image-preload.md) | Baking OCI images into the containerd store with the Image Customizer |
| [Cherry-pick from Fork](cherry-pick-from-fork.md)      | Maintainer workflow for reviewing and validating fork contributions   |
| [GitHub Releases](github-releases.md)                  | Preparing and publishing reviewed image-version release notes         |

## Maintainer Guides

| Document                                               | Description                                |
| ------------------------------------------------------ | ------------------------------------------ |
| [Merging into release branches](maintainers/README.md) | Qualifying and merging `release/*` changes |
