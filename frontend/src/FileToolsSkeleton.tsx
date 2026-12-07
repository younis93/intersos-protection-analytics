import type {CSSProperties} from 'react';
import type {FileToolPage} from './FileToolsRoute';
import './fileToolsSkeleton.css';

const pageLabels: Record<FileToolPage, string> = {
  downloads: 'Download Attachments',
  compress: 'Compress Files',
  pdf: 'PDF Edit',
};

function Shape({width = '100%', height = '12px'}: {width?: string; height?: string}) {
  return <span className="file-skeleton-shape" style={{'--shape-width': width, '--shape-height': height} as CSSProperties}/>;
}

function UploadPlaceholder() {
  return <div className="file-skeleton-upload">
    <Shape width="44px" height="44px"/>
    <Shape width="180px" height="15px"/>
    <Shape width="120px"/>
  </div>;
}

function QueueRows() {
  return <div className="file-skeleton-table" aria-hidden="true">
    {[0, 1, 2].map(row => <div className="file-skeleton-table-row" key={row}>
      <Shape width="15px" height="15px"/><Shape width={row === 1 ? '65%' : '85%'}/>
      <Shape width="68px" height="15px"/><Shape/><Shape width="100px" height="26px"/>
    </div>)}
  </div>;
}

export function DownloadQueueSkeleton() {
  return <div className="file-skeleton-queue" role="status" aria-label="Loading download queue" aria-busy="true">
    <QueueRows/>
  </div>;
}

export function FileToolsSkeleton({page}: {page: FileToolPage}) {
  return <section className="file-tools-skeleton" role="status" aria-label={`Loading ${pageLabels[page]}`} aria-busy="true">
    <div className="file-skeleton-layout" aria-hidden="true">
      {page === 'downloads' && <>
        <div className="glass file-skeleton-panel">
          <Shape width="120px" height="18px"/>
          <div className="file-skeleton-header">
            <div className="file-skeleton-toolbar"><Shape width="114px" height="34px"/><Shape width="101px" height="34px"/></div>
            <Shape width="132px" height="34px"/>
          </div>
          <div className="file-skeleton-import">
            <UploadPlaceholder/>
            <div className="file-skeleton-fields"><Shape height="54px"/><Shape height="54px"/></div>
          </div>
        </div>
        <div className="glass file-skeleton-panel">
          <div className="file-skeleton-header">
            <Shape width="150px" height="18px"/>
            <div className="file-skeleton-toolbar">
              <Shape width="160px" height="54px"/><Shape width="160px" height="54px"/><Shape width="96px" height="35px"/>
            </div>
          </div>
          <Shape width="175px" height="35px"/>
          <QueueRows/>
        </div>
      </>}
      {page === 'compress' && <div className="glass file-skeleton-panel">
        <div className="file-skeleton-title">
          <Shape width="42px" height="42px"/>
          <div><Shape width="135px" height="18px"/><Shape width="210px"/></div>
        </div>
        <div className="file-skeleton-cards file-skeleton-modes"><Shape height="62px"/><Shape height="62px"/></div>
        <div className="compression-file-setup">
          <UploadPlaceholder/>
          <div className="compression-file-settings"><Shape height="54px"/><Shape height="54px"/></div>
        </div>
        <div className="file-skeleton-cards">
          {[0, 1, 2, 3].map(preset => <Shape height="70px" key={preset}/>)}
        </div>
      </div>}
      {page === 'pdf' && <>
        <div className="glass file-skeleton-header file-skeleton-pdf-header">
          <div className="file-skeleton-title">
            <Shape width="43px" height="43px"/>
            <div><Shape width="105px" height="21px"/><Shape width="165px"/></div>
          </div>
          <Shape width="72px" height="34px"/>
        </div>
        <div className="glass file-skeleton-pdf-area">
          <Shape width="68px" height="68px"/>
          <Shape width="240px" height="22px"/>
          <Shape width="270px"/>
          <Shape width="104px" height="34px"/>
          <Shape width="155px" height="34px"/>
        </div>
      </>}
    </div>
  </section>;
}
