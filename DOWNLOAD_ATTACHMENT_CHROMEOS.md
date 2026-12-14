# Download Attachment on a Chromebook

Enable the Linux development environment in ChromeOS. In the Linux Terminal, use `dpkg --print-architecture` to find `amd64` or `arm64`, and `(. /etc/os-release; echo "$VERSION_CODENAME")` to find the Debian suite. Download the `.deb` whose filename matches both values, and make it available in **Linux files**. Install it with `sudo apt install ./PACKAGE.deb` from that directory. Open **Download Attachment** from the Linux apps menu. Share ChromeOS folders with Linux in the Files app before using them as destinations.

The Linux queue and its encryption key are stored in the current Linux user's private application data directory. Keep that directory together if backing up the queue. Installers target Debian 12 (`bookworm`) and Debian 13 (`trixie`) on both supported architectures.

## Release and update channel

The ChromeOS build workflow publishes standalone Debian installers as a separate prerelease. To build a new version, dispatch the workflow with a semantic version or push a `release/download-attachment-chromeos-vX.Y.Z` branch containing it.

For client APT updates, provision a dedicated OpenPGP signing key. Store its protected release credential in the repository's `CHROMEOS_APT_SIGNING_KEY` Actions secret as an ASCII-armored, CI-usable signing key. Share the public key's fingerprint with administrators through a trusted channel. The workflow publishes signed flat APT repositories at `https://github.com/younis93/intersos-protection-analytics/releases/download/download-attachment-apt-bookworm/` and the corresponding `download-attachment-apt-trixie/` URL.

Administrators should verify `download-attachment-keyring.gpg` against the trusted fingerprint, install it under `/usr/share/keyrings/`, and configure an APT `deb` entry pointing to the matching suite URL with `/` as its exact suite and `signed-by` set to the installed keyring. Thereafter, clients can close the app and run `sudo apt update && sudo apt install --only-upgrade intersos-download-attachment`. The app's **Check for updates** button displays the candidate from the current local package index.
