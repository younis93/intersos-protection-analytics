import { File, FileArchive } from 'lucide-react';
import { useState } from "react";
import { attachmentDisplayName, attachmentPreviewFormat, attachmentPreviewUrl, isAttachmentArchive, LegalAttachmentViewer } from "./LegalAttachmentViewer";
import {
legalAttachmentDownloadUrl
} from "./api";
import { formatTableValue } from "./dateFormat";

export const value = (input: unknown) => formatTableValue(input);

export function SecuredDocumentActions({ url }: { url: string }) {
  const [downloadState, setDownloadState] = useState<
    "idle" | "downloading" | "failed"
  >("idle");
  const [viewerOpen, setViewerOpen] = useState(false);
  const previewUrl = attachmentPreviewUrl(url);
  const format = previewUrl && attachmentPreviewFormat(previewUrl);
  const archive = isAttachmentArchive(format);
  const filename = previewUrl ? attachmentDisplayName(previewUrl) : "Secured document";

  const download = async () => {
    if (downloadState === "downloading") return;
    setDownloadState("downloading");
    try {
      const response = await fetch(legalAttachmentDownloadUrl(url));
      if (!response.ok) throw new Error("The document could not be downloaded.");
      const attachment = await response.blob();
      const disposition = response.headers.get("content-disposition") || "";
      const filename =
        disposition.match(/filename="?([^";]+)"?/i)?.[1] ||
        "secured-document";
      const objectUrl = URL.createObjectURL(attachment);
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1_000);
      setDownloadState("idle");
    } catch {
      setDownloadState("failed");
    }
  };

  return (
    <>
      <span className="attachment-actions">
        <button
          className="attachment-preview-trigger"
          type="button"
          disabled={!previewUrl}
          onClick={() => setViewerOpen(true)}
          aria-label={`Preview ${filename}`}
        >
          {archive ? <FileArchive aria-hidden="true" /> : previewUrl && (format === "pdf" ? (
            <iframe src={previewUrl.href} title="PDF thumbnail" loading="lazy" />
          ) : format ? <File aria-hidden="true" /> : (
            <img src={previewUrl.href} alt="Document thumbnail" loading="lazy" />
          ))}
          <span>Preview</span>
        </button>
        <button type="button" disabled={!previewUrl} onClick={() => setViewerOpen(true)}>
          View
        </button>
        <button
          type="button"
          onClick={download}
          disabled={downloadState === "downloading"}
          aria-busy={downloadState === "downloading"}
        >
          {downloadState === "downloading" ? (
            <>
              <span className="attachment-download-spinner" aria-hidden="true" />
              Downloading…
            </>
          ) : downloadState === "failed" ? (
            "Try again"
          ) : (
            "Download"
          )}
        </button>
      </span>
      {viewerOpen && previewUrl && <LegalAttachmentViewer url={previewUrl} onClose={() => setViewerOpen(false)}/>}
    </>
  );
}

export function renderCell(input: unknown, column = "") {
  const text = value(input);
  if (/^https?:\/\//i.test(text)) {
    const secured = /secured documents files/i.test(column),
      pdf = /\.pdf(?:\?|$)/i.test(text),
      image = !pdf && (/\.(png|jpe?g|gif|webp)(\?|$)/i.test(text) || secured);
    return (
      <span
        className={`legal-link-cell ${image || pdf ? "image-attachment" : ""}`}
      >
        {secured ? (
          <SecuredDocumentActions url={text} />
        ) : (
          <a href={text} target="_blank" rel="noreferrer">
            Open attachment
          </a>
        )}
      </span>
    );
  }
  return text;
}

export function englishOnly(input: unknown) {
  const values = String(input || "")
    .split(",")
    .map((part) =>
      (part.split(/[\u0600-\u06ff]/)[0] || "")
        .replace(/[\s,\-/–—]+$/g, "")
        .trim(),
    )
    .filter(Boolean);
  return Array.from(new Set(values)).join(", ") || "Not specified";
}
