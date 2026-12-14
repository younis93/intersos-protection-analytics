import {CircleAlert, CircleCheck, Download, ExternalLink, RefreshCw} from "lucide-react";
import {UpdateFallbackNotice} from "./UpdateFallbackNotice";
import {formatUpdateSize, UpdateReleaseNotes} from "./UpdateReleaseNotes";
import {activeUpdatePhases, type useAppUpdate} from "./useAppUpdate";

export function AppUpdateDialog({info, status, open, checking, checkError, check, install, close, appName = "Iraq Data Analysis", releaseUrl, restartNote, aptUpdate}: ReturnType<typeof useAppUpdate> & {appName?: string; releaseUrl?: string; restartNote?: string; aptUpdate?: boolean}) {
  if (!open) return null;

  let heading = "Checking for updates…";
  if (checkError) heading = "Unable to check for updates";
  else if (info?.available) heading = `Version ${info.latestVersion} is available`;
  else if (!checking && info) heading = info.enabled ? (aptUpdate ? "No update in the local package index" : "You're up to date") : "Updates need configuration";

  const updating = status && activeUpdatePhases.includes(status.phase);
  const canInstall = !aptUpdate && info?.available && !checking && !checkError && !updating;
  const closingDisabled = status?.phase === "installing" || status?.phase === "restarting";

  const standalone = Boolean(releaseUrl);
  const Icon = checking || updating ? RefreshCw : checkError || status?.phase === "error" ? CircleAlert : info?.available ? Download : CircleCheck;
  return <div className={standalone ? "modal-backdrop" : "modal-backdrop app-update-backdrop"}>
    <section className={`update-modal glass${standalone ? " update-modal-standalone" : ""}`} role="dialog" aria-modal="true" aria-label="Application update">
      <div className="update-heading">
        <div className="update-icon" data-updating={checking || Boolean(updating)} data-error={Boolean(checkError)} aria-hidden="true">
          {standalone ? <Icon/> : <RefreshCw/>}
        </div>
        <div className="update-heading-copy">
          <span className="eyebrow">{standalone ? appName : "APPLICATION UPDATE"}</span>
          <h2>{heading}</h2>
        </div>
      </div>
      {checking && <p role="status" className="update-check-status">Looking for the latest version of {appName}.</p>}
      {checkError && <p role="alert" className="update-check-error">{checkError}</p>}
      {checkError && standalone && releaseUrl &&
        <a className="update-release-recovery" href={releaseUrl} target="_blank" rel="noopener noreferrer">
          Open GitHub releases <ExternalLink size={14} aria-hidden="true"/>
        </a>}
      {info?.available && <>
        {checkError && <p>Release notes from the last check for version {info.latestVersion}.</p>}
        <UpdateReleaseNotes notes={info.notes} sizeBytes={info.sizeBytes}/>
      </>}
      {!checking && !checkError && info && !info.available &&
        <p>{info.message || `You are using version ${info.currentVersion}.`}</p>}
      {status && status.phase !== "idle" && <div className="update-progress">
        <div><span>{status.phase}</span><strong>{status.progress}%</strong></div>
        <i><b style={{width: `${status.progress}%`}}/></i>
        {status.phase === "downloading" && <small>
          Downloaded {formatUpdateSize(status.downloadedBytes)} of {formatUpdateSize(status.totalBytes || info?.sizeBytes)}
        </small>}
        {status.error && <em>{status.error}</em>}
      </div>}
      {info?.available && restartNote && !updating && <p>{restartNote}</p>}
      {aptUpdate && !checking && info?.enabled && <p>Close the app and run this command in the Linux Terminal to refresh the package index and install the latest update. <code>sudo apt update &amp;&amp; sudo apt install --only-upgrade intersos-download-attachment</code></p>}
      {info?.available && <UpdateFallbackNotice failed={status?.phase === "error"} releaseUrl={releaseUrl}/>}
      <div className="update-actions">
        {checkError && <button className="primary" onClick={check}>Check again</button>}
        {canInstall && <button className="primary" onClick={install}>{status?.phase === "error" ? "Try again" : "Update now"}</button>}
        <button className="soft" onClick={close} disabled={closingDisabled}>{info?.available && !checkError ? "Later" : "Close"}</button>
      </div>
    </section>
  </div>;
}
