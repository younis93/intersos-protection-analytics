#!/usr/bin/env bash
set -euo pipefail
: "${CHROMEOS_APT_SIGNING_KEY:?Configure the APT signing key in GitHub Actions}"
: "${GITHUB_REPOSITORY:?Set the release repository}"
packages=$(realpath "${1:?Pass the Debian package directory}")
repo=$(mktemp -d)
trap 'rm -rf "$repo"' EXIT
export GNUPGHOME="$repo/gnupg"
install -d -m 700 "$GNUPGHOME"
printf '%s\n' "$CHROMEOS_APT_SIGNING_KEY" | gpg --batch --import
unset CHROMEOS_APT_SIGNING_KEY
fingerprint=$(gpg --batch --with-colons --list-secret-keys | awk -F: '$1=="sec" {next_key=1} $1=="fpr" && next_key {print $10; next_key=0}')
[[ "$fingerprint" =~ ^[0-9A-F]{40,64}$ ]]

for suite in bookworm trixie; do
    tag="download-attachment-apt-$suite"
    install -d "$repo/$suite"
    (
        cd "$repo/$suite"
        cp "$packages"/*_"$suite"_{amd64,arm64}.deb .
        apt-ftparchive packages . > Packages
        gpg --batch --export "$fingerprint" > download-attachment-keyring.gpg
        printf '%s\n' "$fingerprint" > signing-fingerprint.txt
        if gh release view "$tag" --repo "$GITHUB_REPOSITORY" --json tagName >/dev/null 2>&1; then
            gh release download "$tag" --repo "$GITHUB_REPOSITORY" --pattern signing-fingerprint.txt --output previous-fingerprint.txt
            cmp previous-fingerprint.txt signing-fingerprint.txt
            rm previous-fingerprint.txt
        fi
        apt-ftparchive -o 'APT::FTPArchive::Release::Origin=INTERSOS Download Attachment' \
          -o 'APT::FTPArchive::Release::Architectures=amd64 arm64' release . > "$repo/Release"
        gpg --batch --local-user "$fingerprint" --clearsign --output InRelease "$repo/Release"
        gpgv --keyring "$PWD/download-attachment-keyring.gpg" InRelease
        if gh release view "$tag" --repo "$GITHUB_REPOSITORY" --json tagName >/dev/null 2>&1; then
            gh release upload "$tag" ./*.deb Packages --repo "$GITHUB_REPOSITORY" --clobber
            gh release upload "$tag" InRelease --repo "$GITHUB_REPOSITORY" --clobber
        else
            gh release create "$tag" ./*.deb Packages InRelease download-attachment-keyring.gpg signing-fingerprint.txt \
              --repo "$GITHUB_REPOSITORY" --draft --prerelease --latest=false --title "Download Attachment APT ($suite)" \
              --notes 'Signed Debian packages for Chromebook Linux development environments.'
            gh release edit "$tag" --repo "$GITHUB_REPOSITORY" --draft=false --prerelease --latest=false
        fi
    )
done
