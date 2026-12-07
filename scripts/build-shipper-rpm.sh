#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-1.0.0}"
ARCH="${2:-$(uname -m)}"
ALMA_VERSION="${ALMA_VERSION:-9}"
RPM_BUILD_BACKEND="${RPM_BUILD_BACKEND:-auto}"

if [[ "${RPM_BUILD_BACKEND}" != "auto" && "${RPM_BUILD_BACKEND}" != "docker" ]]; then
  echo "RPM_BUILD_BACKEND must be auto or docker." >&2
  exit 2
fi

case "${ARCH}" in
  x86_64|amd64)
    RPM_ARCH="x86_64"
    GO_ARCH="amd64"
    DOCKER_PLATFORM="linux/amd64"
    ;;
  aarch64|arm64)
    RPM_ARCH="aarch64"
    GO_ARCH="arm64"
    DOCKER_PLATFORM="linux/arm64"
    ;;
  *)
    echo "Supported architectures: x86_64 (amd64), aarch64 (arm64)" >&2
    exit 2
    ;;
esac

if ! command -v go >/dev/null 2>&1; then
  echo "Go is required to cross-compile the bundled QUIC sender." >&2
  exit 1
fi

workdir="$(mktemp -d "${ROOT}/.rpm-work.XXXXXX")"
trap 'rm -rf "${workdir}"' EXIT
source_dir="${workdir}/log-tap-shipper-${VERSION}"
rpmbuild_root="${workdir}/rpmbuild"

mkdir -p \
  "${source_dir}/shipper" \
  "${rpmbuild_root}"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}
cp "${ROOT}/shipper/"*.py \
  "${ROOT}/shipper/shipper.toml.example" \
  "${ROOT}/shipper/log-tap-shipper.service" \
  "${source_dir}/shipper/"
mkdir -p "${source_dir}/shipper/bin"
cp "${ROOT}/shipper/bin/log-tap-shipper" "${ROOT}/shipper/bin/log-tap-setup" \
  "${source_dir}/shipper/bin/"
cp "${ROOT}/LICENSE" "${source_dir}/LICENSE"

(
  cd "${ROOT}/transport"
  CGO_ENABLED=0 GOOS=linux GOARCH="${GO_ARCH}" \
    go build -trimpath -o "${source_dir}/log-tap-quic-send" ./cmd/send
)

COPYFILE_DISABLE=1 tar --no-xattrs --no-acls -C "${workdir}" -czf \
  "${rpmbuild_root}/SOURCES/log-tap-shipper-${VERSION}.tar.gz" \
  "log-tap-shipper-${VERSION}"
cp "${ROOT}/packaging/rpm/log-tap-shipper.spec" \
  "${rpmbuild_root}/SPECS/log-tap-shipper.spec"

rpmbuild_args=(
  -ba "${rpmbuild_root}/SPECS/log-tap-shipper.spec"
  --define "_topdir ${rpmbuild_root}"
  --define "version ${VERSION}"
  --define "rpm_arch ${RPM_ARCH}"
)

if [[ "${RPM_BUILD_BACKEND}" == "auto" ]] && command -v rpmbuild >/dev/null 2>&1; then
  rpmbuild "${rpmbuild_args[@]}"
elif command -v docker >/dev/null 2>&1; then
  docker run --rm \
    --platform "${DOCKER_PLATFORM}" \
    -v "${workdir}:${workdir}" \
    "almalinux:${ALMA_VERSION}" \
    sh -c '
      set -eu
      dnf -y install rpm-build systemd-rpm-macros >/dev/null
      export HOME="$1"
      exec setpriv --reuid "$2" --regid "$3" --clear-groups \
        rpmbuild -ba "$1/rpmbuild/SPECS/log-tap-shipper.spec" \
        --define "_topdir $1/rpmbuild" \
        --define "version $4" \
        --define "rpm_arch $5"
    ' sh "${workdir}" "$(id -u)" "$(id -g)" "${VERSION}" "${RPM_ARCH}"
else
  echo "Install rpmbuild or Docker, or choose an available RPM_BUILD_BACKEND." >&2
  exit 1
fi

output="${ROOT}/dist"
mkdir -p "${output}"
cp "${rpmbuild_root}/RPMS/${RPM_ARCH}/"*.rpm "${output}/"
echo "RPM created in ${output}"
