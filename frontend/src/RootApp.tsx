import {allowKoboDraftNavigation} from './koboDraftNavigation';
import {useCallback,useEffect,useRef,useState} from 'react';
import {AppUpdateDialog} from './AppUpdateDialog';
import {useAppUpdate} from './useAppUpdate';
import Welcome from './Welcome';
import KoboExportTray from './KoboExportTray';
import DownloadCloseDialog from './DownloadCloseDialog';
import {GUARDIAN_FOX_STORAGE_KEY} from './GuardianFox';
import LegalPlatform from './LazyLegalPlatform';
import KoboAnalysis from './LazyKoboAnalysis';
import StartupScreen from './StartupScreen';
import {beginProcessingCardMotion} from './processingCardMotion';
import {readStartupPage} from './startupPage';

import FileToolsRoute from './FileToolsRoute';
type Workspace='welcome'|'legal'|'kobo'|'custom'|'files';
type StartupPhase='visible'|'exiting'|'hidden';
const STARTUP_EXIT_MS=360;
const STARTUP_MAXIMUM_MS=8000;
const workspaceFromUrl=():Workspace=>{
 const hash=window.location.hash;
 if(!hash||hash==='#'||hash==='#/')return 'welcome';
 if(hash==='#/custom'||hash.startsWith('#/custom/'))return 'custom';
 if(hash==='#/kobo'||hash.startsWith('#/kobo/'))return 'kobo';
 if(/^#\/?legal\/downloads(?:\/|$)/.test(hash)){
  window.history.replaceState(null,'','#/files/downloads');
  return 'files';
 }
 if(hash==='#/files'||hash.startsWith('#/files/'))return 'files';
 if(!hash.startsWith('#/legal'))window.history.replaceState(null,'',`${window.location.pathname}${window.location.search}#/legal/overview`);
 return 'legal';
};


function WorkspaceApp(){
 // Desktop preparation belongs exclusively to the native launcher. Browser
 // launches use this root's preparation screen instead.
 const startupEpoch=Number(new URLSearchParams(window.location.search).get('startupEpoch'));
 const desktopStartup=Number.isFinite(startupEpoch)&&startupEpoch>0;
 const [{workspace,openedFromHome},setWorkspace]=useState<{workspace:Workspace;openedFromHome:boolean}>(()=>{
  if(!window.location.hash){
   const preference=readStartupPage();
   if(preference!=='home'){
    const route=preference==='legal'?'#/legal/overview':`#/${preference}`;
    window.history.replaceState(null,'',`${window.location.pathname}${window.location.search}${route}`);
    return {workspace:preference,openedFromHome:false};
   }
  }
  return {workspace:workspaceFromUrl(),openedFromHome:false};
 });
 const [startupReady,setStartupReady]=useState(false);
 const [startupPhase,setStartupPhase]=useState<StartupPhase>(()=>desktopStartup?'hidden':'visible');
 const [foxUnlocked,setFoxUnlocked]=useState(()=>{try{return localStorage.getItem(GUARDIAN_FOX_STORAGE_KEY)==='true'}catch{return false}});
 const homeUpdateBlocked=useRef(false);
 const setHomeUpdateBlocked=useCallback((blocked:boolean)=>{homeUpdateBlocked.current=blocked},[]);
 const canAutoOpenUpdate=useCallback(()=>!homeUpdateBlocked.current,[]);
 const update=useAppUpdate(canAutoOpenUpdate);
 useEffect(()=>{
  const sync=(event:HashChangeEvent)=>{
   if(!allowKoboDraftNavigation(event))return;
   const next=workspaceFromUrl();
   setWorkspace(current=>current.workspace===next?current:{
    workspace:next,openedFromHome:current.workspace==='welcome'&&next==='legal',
   });
  };
  window.addEventListener('hashchange',sync);
  return()=>window.removeEventListener('hashchange',sync);
 },[]);
 useEffect(()=>{if(desktopStartup||workspace!=='legal'||startupReady)return;const timer=window.setTimeout(()=>setStartupReady(true),STARTUP_MAXIMUM_MS);return()=>window.clearTimeout(timer)},[desktopStartup,workspace,startupReady]);
 useEffect(()=>{
  if(desktopStartup||!startupReady)return;
  let exitTimer:number|undefined;
  const revealTimer=window.setTimeout(()=>{
   if(document.querySelector('.legal-upload-overlay:not(.is-minimized)')){
    const card=document.querySelector('.app-startup-loading-card');
    if(card)beginProcessingCardMotion(card.getBoundingClientRect());
    // Processing owns the shared surface and outgoing content from this point.
    setStartupPhase('hidden');
   }else{
    setStartupPhase('exiting');
    exitTimer=window.setTimeout(()=>setStartupPhase('hidden'),STARTUP_EXIT_MS);
   }
  },0);
  return()=>{window.clearTimeout(revealTimer);if(exitTimer!==undefined)window.clearTimeout(exitTimer)};
 },[desktopStartup,startupReady]);
 const markStartupReady=useCallback(()=>setStartupReady(true),[]);
 const unlockFox=()=>{setFoxUnlocked(true);try{localStorage.setItem(GUARDIAN_FOX_STORAGE_KEY,'true')}catch{/* The fox remains available for this session. */}};
 let content;
 if(workspace==='welcome'){
  content=<Welcome foxUnlocked={foxUnlocked} onFoxUnlock={unlockFox} update={update} onUpdateBlockedChange={setHomeUpdateBlocked}/>;
 }else if(workspace==='kobo'||workspace==='custom'){
  content=<KoboAnalysis key={workspace} workspace={workspace}/>;
 }else if(workspace==='files'){
  content=<FileToolsRoute/>;
 }else{
  content=<><div className={desktopStartup?'desktop-app-content':'startup-app-content'} aria-hidden={startupPhase!=='hidden'} inert={startupPhase!=='hidden'?true:undefined}><LegalPlatform onStartupReady={markStartupReady} checkSavedSource={desktopStartup&&openedFromHome}/></div>{startupPhase!=='hidden'&&<StartupScreen phase={startupPhase}/>}</>;
 }
 return <>{content}<AppUpdateDialog {...update}/></>;
}

export default function RootApp(){return <><WorkspaceApp/><KoboExportTray/><DownloadCloseDialog/></>}
