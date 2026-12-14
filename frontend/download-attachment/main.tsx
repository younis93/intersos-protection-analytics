import {useEffect} from 'react';
import {createRoot} from 'react-dom/client';
import LegalDownloadsPage from '../src/LegalDownloadsPage';
import DownloadCloseDialog from '../src/DownloadCloseDialog';
import {AppUpdateDialog} from '../src/AppUpdateDialog';
import {useAppUpdate} from '../src/useAppUpdate';
import type {UpdateCheck, UpdateStatus} from '../src/types';
import logo from './download-attachment.png';
import titlebar from '../public/desktop-titlebar.js?url';
import '../src/styles.css';
import '../src/tableSelection.css';
import '../public/desktop-titlebar.css';
import './standalone.css';

type UpdateBridge = {
  check_updates(): Promise<UpdateCheck>;
  install_update(): Promise<UpdateStatus>;
  update_status(): Promise<UpdateStatus>;
};

const host = window as Window & {pywebview?: {api?: UpdateBridge}};
const params = new URLSearchParams(window.location.search);
const linux = params.get('platform') === 'linux';
function desktopReady() {
  if (host.pywebview?.api?.check_updates) return Promise.resolve();
  return new Promise<void>((resolve, reject) => {
    function ready() {
      window.clearTimeout(timer);
      resolve();
    }
    const timer = window.setTimeout(() => {
      window.removeEventListener('pywebviewready', ready);
      reject(new Error('The desktop update service is unavailable.'));
    }, 10_000);
    window.addEventListener('pywebviewready', ready, {once: true});
  });
}

const updateClient = {
  async check() {
    await desktopReady();
    if (!host.pywebview?.api?.check_updates) throw new Error('The desktop update service is unavailable.');
    return host.pywebview.api.check_updates();
  },
  status: () => host.pywebview!.api!.update_status(),
  install: () => host.pywebview!.api!.install_update(),
};

function App() {
  const update = useAppUpdate(undefined, updateClient, true);
  const {check} = update;
  useEffect(() => {
    window.addEventListener('desktopcheckupdates', check);
    return () => window.removeEventListener('desktopcheckupdates', check);
  }, [check]);
  return <main className="download-attachment-app">
    {linux && <div className="ld-actions"><button type="button" className="soft" onClick={check}>Check for updates</button></div>}
    <LegalDownloadsPage standalone/>
    <DownloadCloseDialog/>
    <AppUpdateDialog {...update} appName="Download Attachment"
      releaseUrl="https://github.com/younis93/download-attachment-releases/releases"
      aptUpdate={linux}
      restartNote={linux ? undefined : 'Active downloads will be saved so you can resume after updating.'}/>
  </main>;
}

if (params.has('session')) history.replaceState(null, '', window.location.pathname + (linux ? '?platform=linux' : ''));
document.documentElement.dataset.desktopStandalone = 'true';
if (!linux) {
  Object.assign(window, {__desktopShell: true, __desktopIcon: logo, __desktopTitle: 'Download Attachment', __desktopUpdateControl: true,
    __desktopState: {maximized: false, fullscreen: false}});
  const script = document.createElement('script');
  script.src = titlebar;
  document.body.append(script);
}
createRoot(document.getElementById('root')!).render(<App/>);
