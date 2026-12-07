import {Archive, ArrowLeft, ArrowRight, Download, Home, FilePenLine} from 'lucide-react';
import {startTransition, useEffect, useState} from 'react';
import {AnimatedSectionIcon} from './AnimatedNavigationIcon';
import {CompressFiles, currentFileTool, DownloadAttachments, FILE_TOOLS_LABEL, fileToolRoutes, fileToolsSidebarPreference, PdfEditor, preloadFileTool, type FileToolPage} from './FileToolsRoute';
import {invalidateImportedSpreadsheets} from './legalDownloadsApi';
import {useSidebarSelection} from './useSidebarSelection';
import {getLegalMetadata} from './api';
import {pollLegalMetadata} from './legalMetadataPolling';
import type {LegalMetadata} from './types';
import './workspace.css';
import './legalDownloads.css';
const pages = [
  {id: 'downloads', label: 'Download Attachments', Icon: Download, iconStyle: 'download'},
  {id: 'compress', label: 'Compress Files', Icon: Archive, iconStyle: 'archive'},
  {id: 'pdf', label: 'PDF Edit', Icon: FilePenLine, iconStyle: 'file-pen-line'},
] as const;
const goHome = () => {window.location.hash = '/';};
const navigate = (page: FileToolPage) => {window.location.hash = fileToolRoutes[page];};

function Downloads() {
  const [metadata, setMetadata] = useState<LegalMetadata>();
  useEffect(() => {
    const controller = new AbortController();
    void getLegalMetadata(controller.signal).then(setMetadata, () => {
      // Excel/CSV uploads and pasted links are available without Legal Platform data.
    });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (metadata?.loading && !metadata.ready) return pollLegalMetadata(next => {
      if (next.ready) invalidateImportedSpreadsheets();
      setMetadata(next);
    });
  }, [metadata?.loading, metadata?.ready]);
  return <DownloadAttachments workspaceRevision={metadata?.revision} metadata={metadata}/>;
}

export default function FileTools() {
  const [page, setPage] = useState(currentFileTool);
  const [visited, setVisited] = useState(() => new Set([currentFileTool()]));
  const {selectedPage, selectPage} = useSidebarSelection(page, navigate);
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(fileToolsSidebarPreference) === 'true');
  useEffect(() => {
    function sync() {
      const next = currentFileTool();
      startTransition(() => {
        setPage(next);
        setVisited(pages => pages.has(next) ? pages : new Set([...pages, next]));
      });
    }
    window.addEventListener('hashchange', sync);
    sync();
    return () => window.removeEventListener('hashchange', sync);
  }, []);

  const toggleLabel = collapsed ? 'Expand menu' : 'Slide menu left';
  return <div className={`app-shell legal-shell file-tools${collapsed ? ' sidebar-collapsed' : ''}`}>
    <aside className="sidebar glass">
      <div className="brand">
        <img src="/intersos-symbol-clear.png" alt="INTERSOS"/>
        <strong>{FILE_TOOLS_LABEL}</strong>
      </div>
      <div className="legal-sidebar-utilities">
        <button type="button" aria-label="Home" title="Home" onClick={goHome}><Home aria-hidden="true"/><span>Home</span></button>
        <button type="button" className="legal-menu-slide-toggle" aria-label={toggleLabel} title={toggleLabel}
          aria-expanded={!collapsed} aria-controls="file-tools-nav" onClick={() => {
            setCollapsed(!collapsed);
            localStorage.setItem(fileToolsSidebarPreference, String(!collapsed));
          }}>
          {collapsed ? <ArrowRight aria-hidden="true"/> : <ArrowLeft aria-hidden="true"/>}<span>{collapsed ? 'Expand' : 'Slide left'}</span>
        </button>
      </div>
      <nav id="file-tools-nav" aria-label="File tools">
        <button type="button" className="file-tools-mobile-home" aria-label="Home" onClick={goHome}><Home aria-hidden="true"/><span>Home</span></button>
        {pages.map(item => {
          const {id, label, Icon} = item;
          return <button type="button" key={id} className={selectedPage === id ? 'active' : ''}
          aria-label={label} title={label} aria-current={selectedPage === id ? 'page' : undefined}
          onPointerEnter={() => preloadFileTool(id, true)} onFocus={() => preloadFileTool(id, true)} onClick={() => selectPage(id)}>
          <AnimatedSectionIcon Icon={Icon} iconStyle={item.iconStyle} active={selectedPage === id}/><span>{label}</span>
        </button>;})}
      </nav>
    </aside>
    <main aria-label={FILE_TOOLS_LABEL}>
      <div className="content file-tools-content">
        {visited.has('downloads') && <div hidden={page !== 'downloads'}>
          <Downloads/>
        </div>}
        {visited.has('compress') && <div hidden={page !== 'compress'}>
          <CompressFiles/>
        </div>}
        {visited.has('pdf') && <div hidden={page !== 'pdf'}><PdfEditor/></div>}
      </div>
    </main>
  </div>;
}
