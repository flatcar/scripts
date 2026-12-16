# The packages listed here, as well as the ones for OEM sysexts, are built
# together as much as possible to reduce build time.
#
# While some packages may have conflicting subslots, it is assumed that their
# collective dependencies do not.
#
# It is also assumed that any USE flags included in the 3rd field do not affect
# any other sysext packages or dependencies unless the inverse is also
# explicitly set against those sysexts. If that changes, we will need to apply
# the USE flags in a more targetted manner using package.use.

EXTRA_SYSEXTS=(
  "overlaybd|sys-fs/overlaybd app-containers/accelerated-container-image"
  "incus|app-containers/incus"
  "nvidia-drivers-535|x11-drivers/old-nvidia-drivers:0/535|-kernel-open|amd64"
  "nvidia-drivers-535-open|x11-drivers/old-nvidia-drivers:0/535|kernel-open|amd64"
  "nvidia-drivers-550|x11-drivers/old-nvidia-drivers:0/550|-kernel-open|amd64"
  "nvidia-drivers-550-open|x11-drivers/old-nvidia-drivers:0/550|kernel-open|amd64"
  "nvidia-drivers-570|x11-drivers/old-nvidia-drivers:0/570|-kernel-open|amd64"
  "nvidia-drivers-570-open|x11-drivers/old-nvidia-drivers:0/570|kernel-open|amd64"
  "nvidia-drivers-580|x11-drivers/nvidia-drivers:0/580|-kernel-open|amd64"
  "nvidia-drivers-580-open|x11-drivers/nvidia-drivers:0/580|kernel-open|amd64"
  "podman|app-containers/podman net-misc/passt"
  "python|dev-lang/python dev-python/pip"
  "zfs|sys-fs/zfs"
)
