import {useEffect} from 'react';
import {deferredComponent} from './DeferredComponent';
import {FileToolsSkeleton} from './FileToolsSkeleton';
import './fileTools.css';

export const FILE_TOOLS_LABEL = 'Manage Files & Download';
export const fileToolsSidebarPreference = 'file-tools-sidebar-collapsed';
export const fileToolRoutes = {downloads: '#/files/downloads', compress: '#/files/compress', pdf: '#/files/pdf'} as const;
export type FileToolPage = keyof typeof fileToolRoutes;
export const currentFileTool = (): FileToolPage =>
  (Object.keys(fileToolRoutes) as FileToolPage[]).find(page => fileToolRoutes[page] === window.location.hash) ?? 'downloads';

function FileToolsShellSkeleton() {
  const collapsed = localStorage.getItem(fileToolsSidebarPreference) === 'true';
  return <div className={`app-shell legal-shell file-tools${collapsed ? ' sidebar-collapsed' : ''}`}>
    <aside className="sidebar glass" aria-hidden="true">
      <div className="brand">
        <img src="/intersos-symbol-clear.png" alt=""/>
        <strong>{FILE_TOOLS_LABEL}</strong>
      </div>
      <div className="file-skeleton-sidebar">
        {[0, 1, 2].map(index => <span className="file-skeleton-shape" key={index}/>)}
      </div>
    </aside>
    <main aria-label={FILE_TOOLS_LABEL}><div className="content file-tools-content">
      <FileToolsSkeleton page={currentFileTool()}/>
    </div></main>
  </div>;
}

const Shell = deferredComponent(() => import('./FileTools'), <FileToolsShellSkeleton/>);
export const DownloadAttachments = deferredComponent(() => import('./LegalDownloadsPage'), <FileToolsSkeleton page="downloads"/>);
export const CompressFiles = deferredComponent(() => import('./CompressFiles'), <FileToolsSkeleton page="compress"/>);
export const PdfEditor = deferredComponent(() => import('./PdfEditor'), <FileToolsSkeleton page="pdf"/>);

export function preloadFileTool(page: FileToolPage, warmQueue = false) {
  if (page === 'pdf') {
    void PdfEditor.preload();
    return;
  }
  if (page === 'compress') {
    void CompressFiles.preload();
    return;
  }
  void DownloadAttachments.preload();
  if (warmQueue) {
    void import('./legalDownloadsApi').then(api => api.prefetchDownloadWorkspace()).catch(() => {});
  }
}

export function preloadFileTools(warmQueue = false) {
  void Shell.preload();
  preloadFileTool('downloads', warmQueue);
  preloadFileTool('compress');
}

export default function FileToolsRoute() {
  useEffect(() => {preloadFileTool(currentFileTool(), true);}, []);
  return <Shell/>;
}
