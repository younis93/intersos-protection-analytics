# Download Attachment releases

## Build a local Windows installer

Install the project's Python and frontend dependencies, PyInstaller 6.21.0, and Inno Setup 6. Run the following from the project root.

```powershell
./scripts/package_download_attachment.ps1 -Version 1.0.0
```

The installer is written to `release/download-attachment`. A local build is unsigned unless a signing certificate is supplied. App settings and queues live under `%LOCALAPPDATA%\Download Attachment` and are retained on upgrade.

## Publish an official update

1. Publish signed installer assets to the public [Download Attachment releases repository](https://github.com/younis93/download-attachment-releases). Keep the app source in the current source repository.
2. In the source repository, add the Actions secret `DOWNLOAD_ATTACHMENT_RELEASE_TOKEN`. Use a fine-grained token restricted to the release repository with **Contents: Read and write**. The workflow also uses the existing INTERSOS signing secrets `SIGNING_CERTIFICATE_BASE64` and `SIGNING_CERTIFICATE_PASSWORD`.
3. Update `DOWNLOAD_ATTACHMENT_RELEASE_NOTES.md`, commit the release changes, and push the standalone version tag.

```powershell
git tag download-attachment-v1.0.1
git push origin download-attachment-v1.0.1
```

The workflow signs the app and installer and publishes the installer and SHA-256 manifest together on the dedicated repository. The app checks at launch and periodically while open. It shows a popup when a newer release is available. The signing certificate must be trusted by Windows for automatic installation. On a machine without that trust, have IT provision the approved INTERSOS signing certificate or install the verified release manually. Iraq Data Analysis uses its own tags and release feed.
