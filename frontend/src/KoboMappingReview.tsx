import KoboImportSourceSummary from './KoboImportSourceSummary';
import KoboImportFooter,{importReviewStatus} from './KoboImportFooter';
import type {ReactNode} from 'react';
import {KoboImportNoteList} from './KoboImportNotes';
import {importNoteKey,reviewedNotes} from './koboImportNoteState';
import KoboUnlinkedQuestion,{sourceFitsQuestion,questionTypeLabel} from './KoboUnlinkedQuestion';
import KoboAnswerReview,{answerReviewId} from './KoboAnswerReview';
import KoboCombineNote from './KoboCombineNote';
import SourceLink from './KoboColumnActions';
import KoboChoiceReview from './KoboChoiceReview';
import KoboQuestionSetup from './KoboQuestionSetup';
import {emptyReviewConfig,reviewForm,questionExclusionCandidate} from './koboReviewConfig';
import type {KoboReviewConfig,KoboAddedQuestion} from './koboTypes';
import {useEffect,useMemo,useRef,useState} from 'react';
import {AlertTriangle,ArrowDown,ArrowRight,ArrowUp,Check,FileSpreadsheet,GitMerge,Link,Minus,RotateCcw,Search} from 'lucide-react';
import {AppSelect} from './SelectionControls';
import {koboLabel,type KoboMapping,type KoboPreview} from './koboTypes';
import {koboApi} from './koboApi';
import {ignoredLink,linkColumn,linkKey,mergedQuestions,needsLink,setMergeRule,replaceSource} from './koboImportLinks';
import KoboConfirmDialog from './KoboConfirmDialog';
import './koboMapping.css';
import './koboImportReviewLayout.css';

type ReviewTab='answers'|'review'|'added'|'matched'|'merged'|'excluded'|'all';
type Props={sourceMode?:'saved'|'uploaded'|'replacement';replaceForm?:ReactNode;sharedSettings?:ReactNode;reviewedImportNotes?:string[];onReviewedImportNotesChange?:(keys:string[])=>void;reviewConfig?:KoboReviewConfig;onReviewConfigChange?:(config:KoboReviewConfig)=>void;preview:KoboPreview;mappings:KoboMapping[];onChange:(mappings:KoboMapping[])=>void;policies:Record<string,string>;onPoliciesChange:(policies:Record<string,string>)=>void;acceptInvalid:boolean;onAcceptInvalidChange:(accept:boolean)=>void;busy:boolean;busyLabel?:string;confirmLabel?:string;confirmDisabled?:boolean;error:string;onConfirm:(reviewedKeys?:string[])=>void;onCancel?:()=>void;editing?:boolean;allowUnresolved?:boolean};

export default function KoboMappingReview({sourceMode='uploaded',replaceForm,sharedSettings,reviewedImportNotes=[],onReviewedImportNotesChange,preview:sourcePreview,reviewConfig=emptyReviewConfig,onReviewConfigChange,mappings,onChange,policies,onPoliciesChange,acceptInvalid,onAcceptInvalidChange,busy,busyLabel='Saving project…',confirmLabel,confirmDisabled=false,error,onConfirm,onCancel,editing=false,allowUnresolved=false}:Props){
 const[confirmNotes,setConfirmNotes]=useState(false);
 const preview={...sourcePreview,form:reviewForm(sourcePreview.form,reviewConfig)};
 const[exclusionNotice,setExclusionNotice]=useState('');
 const[exclusionBusy,setExclusionBusy]=useState(false),[exclusionError,setExclusionError]=useState('');
 const[newSource,setNewSource]=useState<KoboMapping|null>(null),[choiceTarget,setChoiceTarget]=useState<string|null>(null);
 const[questionLimit,setQuestionLimit]=useState(20);
 const[answerSearch,setAnswerSearch]=useState(''),[focusTarget,setFocusTarget]=useState('');
 const choiceReturn=useRef<string|null>(null);

 const[tab,setTab]=useState<ReviewTab>('review'),[search,setSearch]=useState(''),[sheet,setSheet]=useState('all'),[limit,setLimit]=useState(20);
 const[history,setHistory]=useState<{mappings:KoboMapping[];policies:Record<string,string>;config:KoboReviewConfig;view?:{tab:ReviewTab;search:string;sheet:string;limit:number}}[]>([]),[confirmExclude,setConfirmExclude]=useState(false);
 const[checked,setChecked]=useState({signature:JSON.stringify({mappings:preview.mappings,policies:preview.policies||{},reviewConfig}),warnings:sourcePreview.warnings,importNotes:sourcePreview.importNotes||[],reviewedImportNotes:sourcePreview.reviewedImportNotes||[],questionImpacts:[] as {name:string;issues:string[]}[],issues:preview.issues,examples:preview.examples,linkReview:preview.linkReview}),[checkError,setCheckError]=useState(''),[retry,setRetry]=useState(0);
 const signature=JSON.stringify({mappings,policies,reviewConfig});
 const checking=signature!==checked.signature;
 useEffect(()=>{if(!focusTarget||checking)return;document.getElementById(`kobo-mapping-tab-${tab}`)?.scrollIntoView({block:'nearest',inline:'nearest'});const element=document.getElementById(focusTarget)||document.getElementById('kobo-answer-workspace-heading');element?.scrollIntoView({block:element.classList.contains('kobo-decision-section')?'start':'center'});element?.focus({preventScroll:true});setFocusTarget('')},[focusTarget,tab,checking]);
 useEffect(()=>{
  if(!checking){setCheckError('');return}
  const controller=new AbortController();setCheckError('');
  const timer=setTimeout(()=>void koboApi.check(preview.token,mappings,policies,controller.signal,reviewConfig).then(result=>{if(!controller.signal.aborted){setChecked({...result,questionImpacts:result.questionImpacts||[],signature});setCheckError('')}}).catch(e=>{if(!controller.signal.aborted)setCheckError(e instanceof Error?e.message:String(e))}),250);
  return()=>{clearTimeout(timer);controller.abort()};
 },[preview.token,signature,retry]);
 const notes=reviewedNotes(checked.importNotes||[],reviewedImportNotes);
 const warningNotes=notes.filter(note=>note.kind==='warning'&&!note.reviewed);
 const markNotes=(keys:string[])=>onReviewedImportNotesChange?.([...new Set([...reviewedImportNotes,...keys])]);
 const confirmReview=()=>{if(warningNotes.length)setConfirmNotes(true);else onConfirm(reviewedImportNotes)};
 const current={...preview,...checked},pending=mappings.filter(needsLink).length,excluded=mappings.filter(ignoredLink).length,blockingIssues=current.issues.length>0&&!acceptInvalid;
 const merged=useMemo(()=>mergedQuestions(mappings),[mappings]);
 const questions=useMemo(()=>new Map(preview.form.questions.map(q=>[q.id,q])),[preview.form.questions]);
 const allQuestions=reviewForm(sourcePreview.form,{...reviewConfig,excludedQuestionIds:[]}).questions;
 const excludedQuestions=allQuestions.filter(q=>reviewConfig.excludedQuestionIds?.includes(q.id));
 const missing=preview.form.questions.filter(q=>!q.metadata&&!mappings.some(m=>m.question===q.id&&m.status==='matched'));
 const addedIds=new Set(reviewConfig.addedQuestions.map(q=>q.id));
 const matched=mappings.filter(m=>m.status==='matched'&&!merged.has(m.question)&&!addedIds.has(m.question)).length;
 const counts:Record<ReviewTab,number>={answers:current.issues.length,review:pending+missing.length,added:reviewConfig.addedQuestions.filter(q=>!reviewConfig.excludedQuestionIds?.includes(q.id)).length,matched,merged:merged.size,excluded:excluded+excludedQuestions.length,all:mappings.length};
 const tabs:[ReviewTab,string][]=[['review','Needs a decision'],['matched','Mapped to existing questions'],['added','Added questions'],['merged','Combined sources'],['excluded','Ignored'],['answers','Answer review'],['all','All columns']];
 useEffect(()=>setQuestionLimit(20),[search,sheet,tab]);
 const query=search.toLocaleLowerCase();
 const matches=(text:string)=>text.toLocaleLowerCase().includes(query);
 const inSheet=(m:KoboMapping)=>sheet==='all'||m.sheet===Number(sheet);
 const results=mappings.filter(m=>inSheet(m)&&matches(`${m.header} ${m.question} ${questions.get(m.question)?koboLabel(questions.get(m.question)!,'en')+' '+koboLabel(questions.get(m.question)!,'ar'):''}`)&&(tab==='all'||tab==='review'&&needsLink(m)||tab==='added'&&addedIds.has(m.question)||tab==='matched'&&m.status==='matched'&&!merged.has(m.question)&&!addedIds.has(m.question)||tab==='excluded'&&ignoredLink(m)));
 const unresolvedConflicts=Object.entries(current.linkReview?.conflicts||{}).filter(([qid])=>{const ms=merged.get(qid)||[];return !ms.length||!ms.every(m=>m.mergeMode==='priority')&&!ms.every(m=>m.mergeMode==='blank')});
 const changed=(next:KoboMapping[],nextPolicies=policies,nextConfig=reviewConfig,restoreView=false)=>{setExclusionNotice('');setHistory(h=>[...h.slice(-19),{mappings,policies,config:reviewConfig,...(restoreView?{view:{tab,search,sheet,limit}}:{})}]);onChange(next);if(nextConfig!==reviewConfig)onReviewConfigChange?.(nextConfig);if(nextPolicies!==policies)onPoliciesChange(nextPolicies);onAcceptInvalidChange(false)};
 const patch=(source:KoboMapping,update:Partial<KoboMapping>)=>changed(mappings.map(m=>linkKey(m)===linkKey(source)?{...m,...update}:m));
 const applyLink=(mapping:KoboMapping,qid:string,option:string,action:'replace'|'combine')=>{
  if(action==='replace'){changed(replaceSource(mappings,mapping,qid,option));return}
  const next=linkColumn(mappings,mapping,qid,option);
  changed(setMergeRule(next,qid,'coalesce',next.filter(m=>m.question===qid&&!m.option).map(linkKey)));
  setTab(mergedQuestions(next).has(qid)?'merged':'matched');
 };
 const undo=()=>{setExclusionNotice('');setExclusionError('');const previous=history.at(-1);if(previous){onChange(previous.mappings);onPoliciesChange(previous.policies);onReviewConfigChange?.(previous.config);if(previous.view){setTab(previous.view.tab);setSearch(previous.view.search);setSheet(previous.view.sheet);setLimit(previous.view.limit)}onAcceptInvalidChange(false);setHistory(h=>h.slice(0,-1));setFocusTarget('kobo-mapping-columns')}};
 const reviewAllIgnored=()=>{
  if(!excluded||working||checking)return;
  changed(mappings.map(m=>ignoredLink(m)?{...m,question:'',option:'',answerMap:{},mergeMode:'' as const,priority:0,status:'unmatched',reason:'Previously ignored. Choose how to use this column.'}:m),policies,reviewConfig,true);
  setTab('review');setSearch('');setSheet('all');setLimit(20);
 };
 const removeAdded=(id:string)=>{const nextConfig={...reviewConfig,addedQuestions:reviewConfig.addedQuestions.filter(q=>q.id!==id),excludedQuestionIds:reviewConfig.excludedQuestionIds?.filter(qid=>qid!==id),choiceOverrides:Object.fromEntries(Object.entries(reviewConfig.choiceOverrides).filter(([qid])=>qid!==id))};changed(mappings.map(m=>m.question===id?{...m,question:'',option:'',status:'unmatched',answerMap:{},mergeMode:'' as const,reason:'Added question removed. Choose how to use this column.'}:m),policies,nextConfig)};
 const editAdded=(q:KoboAddedQuestion)=>setNewSource(mappings.find(m=>m.question===q.id)||{sheet:q.sheet,column:q.column,header:q.label,question:q.id,option:'',status:'matched'});
 const addedDefinition=(id:string)=>{const q=reviewConfig.addedQuestions.find(q=>q.id===id);return q?{...q,choices:questions.get(id)?.choices||q.choices,separator:reviewConfig.choiceOverrides[id]?.separator||q.separator}:undefined};
 const sourceActions=(m:KoboMapping)=>({onIgnoreQuestion:m.status==='matched'&&questions.has(m.question)?()=>void setQuestionExcluded(m.question,true):undefined,onAdd:()=>setNewSource({...m,question:''}),onChoices:(id:string)=>setChoiceTarget(id),onEditAdded:addedIds.has(m.question)?()=>editAdded(addedDefinition(m.question)!):undefined,onRemoveAdded:addedIds.has(m.question)?()=>removeAdded(m.question):undefined});
 const choiceId=choiceTarget;
 const choiceConfig=reviewConfig;
 const choiceForm=reviewForm(sourcePreview.form,choiceConfig);
 const choiceQuestion=choiceForm.questions.find(q=>q.id===choiceId);
 const baseChoiceQuestion=reviewForm(sourcePreview.form,{...choiceConfig,choiceOverrides:{}}).questions.find(q=>q.id===choiceId);
 const working=busy||exclusionBusy||!!newSource||!!choiceId;
 const questionInSheet=(q:typeof missing[number])=>sheet==='all'||mappings.some(m=>inSheet(m)&&sourceFitsQuestion(m,q,preview))||(Number(sheet)===0?!q.repeat:preview.form.groups.some(g=>g.id===q.repeat&&[g.id,g.name,...Object.values(g.labels)].some(a=>a&&preview.sheets[Number(sheet)].name.trim().toLocaleLowerCase().endsWith(a.trim().toLocaleLowerCase()))));
 const visibleMissing=missing.filter(q=>questionInSheet(q)&&(matches(`${q.id} ${koboLabel(q,'en')} ${koboLabel(q,'ar')}`)||mappings.some(m=>sourceFitsQuestion(m,q,preview)&&matches(m.header))));
 const setQuestionExcluded=async(id:string,ignore:boolean)=>{
  if(working||checking)return;
  setExclusionError('');setExclusionBusy(true);
  const {config,mappings:candidate}=questionExclusionCandidate(reviewConfig,mappings,id,ignore);
  try{await koboApi.check(preview.token,candidate,policies,undefined,config);changed(candidate,policies,config);setExclusionNotice(`${koboLabel(allQuestions.find(q=>q.id===id)!,'en')} ${ignore?'ignored':'restored'}.`);setFocusTarget('kobo-exclusion-feedback')}
  catch(e){setExclusionError(e instanceof Error?e.message:String(e))}finally{setExclusionBusy(false)}
 };
 const reviewMissing=()=>{setTab('review');setSearch('');setSheet('all');setLimit(20);setQuestionLimit(20);setFocusTarget('kobo-form-question-decisions')};
 const closeChoices=()=>{setChoiceTarget(null);if(choiceReturn.current){setFocusTarget(choiceReturn.current);choiceReturn.current=null}};
 const reviewAnswerSources=(qid:string,combined:boolean)=>{setTab(combined?'merged':'all');setSearch('');setSheet('all');setLimit(mappings.length);const source=mappings.find(m=>m.question===qid);setFocusTarget(combined?`kobo-merge-${encodeURIComponent(qid)}`:source?`kobo-source-${linkKey(source)}`:'kobo-mapping-columns')};
 return <div className="kobo-mapping-review">
  {confirmNotes&&<KoboConfirmDialog title="Continue with import warnings?" confirmLabel="Accept warnings and continue" onCancel={()=>setConfirmNotes(false)} onConfirm={()=>{const keys=[...new Set([...reviewedImportNotes,...warningNotes.map(importNoteKey)])];markNotes(keys);setConfirmNotes(false);onConfirm(keys)}}><p>These notes will be marked reviewed when the import is successfully applied.</p><ul>{warningNotes.map(note=><li key={note.id}>{note.message}</li>)}</ul></KoboConfirmDialog>}
  {confirmExclude&&<KoboConfirmDialog title={`Ignore ${pending} unresolved columns?`} confirmLabel="Ignore columns" onCancel={()=>setConfirmExclude(false)} onConfirm={()=>{changed(mappings.map(m=>needsLink(m)?{...m,question:'',option:'',answerMap:{},status:'excluded'}:m));setConfirmExclude(false)}}><p>These columns will be excluded from analysis. Your source file stays unchanged. Undo restores the previous links.</p></KoboConfirmDialog>}


  <div className="kobo-mapping-content">
  {!editing&&<div className="kobo-mapping-progress-row"><ol className="kobo-import-steps" aria-label="Import progress"><li className="is-complete"><span><Check/></span>Upload files</li><li className="is-current" aria-current="step"><span>2</span>Review field links</li><li><span>3</span>Start analysis</li></ol>{sharedSettings}</div>}
  <KoboImportSourceSummary preview={sourcePreview} mode={sourceMode} replaceForm={replaceForm} compact={!!sharedSettings}/>
  {!sharedSettings&&<div className="kobo-mapping-intro"><div><span className="eyebrow">IMPORT REVIEW</span><h3>Review questions and answers</h3><p>Check column links, review answer issues, and ignore questions you do not need.</p></div></div>}
  {preview.formChanges&&<details className="kobo-form-changes" open={preview.formChanges.items.length>0||undefined}><summary>Form changes <b>{preview.formChanges.items.length}</b><span>Version {preview.formChanges.previousVersion||'unspecified'} → {preview.formChanges.uploadedVersion||'unspecified'}</span></summary>{preview.formChanges.items.length?preview.formChanges.items.map((item,i)=><p key={i}><strong dir="auto">{questions.get(item.question)?koboLabel(questions.get(item.question)!,'en'):item.question}</strong><span>{item.change}</span></p>):<p>No question schema changes detected.</p>}</details>}
  {!sharedSettings&&<div className="kobo-mapping-summary kobo-link-summary" aria-label="Field link summary">{tabs.filter(([id])=>id!=='all'&&id!=='answers').map(([id,label])=><button className={id==='review'?'is-pending':id==='excluded'?'is-excluded':'is-matched'} key={id} onClick={()=>{setTab(id);setLimit(20)}}><span className="kobo-summary-icon">{id==='review'?<AlertTriangle/>:id==='merged'?<GitMerge/>:id==='excluded'?<Minus/>:<Link/>}</span><span><strong>{counts[id]}</strong><small>{label}</small></span></button>)}</div>}
  <KoboImportNoteList notes={notes} form={preview.form} onMark={markNotes} busy={working||checking}/>
  {newSource&&<KoboQuestionSetup key={linkKey(newSource)+newSource.question} mapping={newSource} preview={{...sourcePreview,linkReview:current.linkReview}} existing={addedDefinition(newSource.question)} mappings={mappings} config={reviewConfig} policies={policies} busy={busy} onCancel={()=>setNewSource(null)} onSave={(config,next)=>{changed(next,policies,config);setNewSource(null);setTab(newSource.question?'added':'review')}}/>}
  {choiceQuestion&&baseChoiceQuestion&&<KoboChoiceReview key={choiceQuestion.id} question={choiceQuestion} baseQuestion={baseChoiceQuestion} preview={preview} mappings={mappings} config={choiceConfig} busy={busy} onCancel={closeChoices} onApply={(config,next)=>{changed(next,policies,config);closeChoices()}}/>}
  {exclusionError&&<p className="error kobo-exclusion-error" role="alert">{exclusionError}</p>}
  {exclusionNotice&&<div id="kobo-exclusion-feedback" tabIndex={-1} className="kobo-exclusion-feedback"><Check aria-hidden="true"/><span role="status">{exclusionNotice}</span><button type="button" className="soft" disabled={working||checking} onClick={undo}><RotateCcw aria-hidden="true"/>Undo</button></div>}
  <section className="kobo-mapping-workbench" aria-label="Review source columns">
   <div className="kobo-mapping-tabs" role="tablist" aria-label="Field status">{tabs.map(([id,title])=><button key={id} role="tab" aria-selected={tab===id} aria-controls="kobo-mapping-columns" id={`kobo-mapping-tab-${id}`} onClick={()=>{setTab(id);setLimit(20)}}>{title}<span>{counts[id]}</span></button>)}</div>
   <div className="kobo-mapping-tools"><label className="kobo-search"><Search/><input aria-label={tab==='answers'?'Search questions with answer issues':'Search source columns or questions'} placeholder={tab==='answers'?'Search questions…':'Search columns or questions…'} value={tab==='answers'?answerSearch:search} onChange={e=>{if(tab==='answers')setAnswerSearch(e.target.value);else setSearch(e.target.value);setLimit(20)}}/></label>{tab!=='answers'&&preview.sheets.length>1&&<AppSelect label="Worksheet" value={sheet} options={[["all","All worksheets"],...preview.sheets.map((s,i)=>[String(i),s.name] as [string,string])]} onChange={v=>{setSheet(v);setLimit(20)}}/>}<button className="soft" disabled={!history.length||working} onClick={undo}><RotateCcw/>Undo</button>{tab==='excluded'&&<button className="soft" aria-describedby="kobo-review-all-help" disabled={!excluded||working||checking} onClick={reviewAllIgnored}><RotateCcw/>Review all columns ({excluded})</button>}{tab!=='answers'&&pending>0&&<button className="soft" disabled={working} onClick={()=>setConfirmExclude(true)}>Ignore unresolved columns</button>}</div>
   {tab==='excluded'&&<p id="kobo-review-all-help">Review all columns returns every ignored column across all worksheets to Needs a decision, including automatically ignored metadata. Search and worksheet filters do not limit this action. Undo restores the previous state.</p>}
   <div id="kobo-mapping-columns" tabIndex={-1} role="tabpanel" aria-labelledby={`kobo-mapping-tab-${tab}`} className="kobo-mapping-columns">

    {!!current.questionImpacts.length&&<details className="kobo-mapping-warnings" open><summary>Saved configuration needs review ({current.questionImpacts.length})</summary>{current.questionImpacts.map((item,i)=><div key={i}><strong>{item.name}</strong>{item.issues.map((text,j)=><p key={j}>{text}</p>)}</div>)}</details>}
    {tab==='excluded'&&<><h4>Questions</h4>{excludedQuestions.filter(q=>questionInSheet(q)&&matches(`${q.id} ${koboLabel(q,'en')} ${koboLabel(q,'ar')}`)).map(q=><article className="kobo-no-source" key={q.id}><FileSpreadsheet/><div><strong dir="auto">{koboLabel(q,'en')}</strong><p>{questionTypeLabel(q)} · Excluded from this analysis project</p><button className="soft" disabled={working||checking} onClick={()=>void setQuestionExcluded(q.id,false)}>Restore question</button></div></article>)}{!excludedQuestions.length&&<p>No ignored questions.</p>}<h4>Data columns</h4></>}
    {tab==='review'?<div className="kobo-decision-workspace">
     <header className="kobo-decision-intro"><h3><AlertTriangle aria-hidden="true"/>What needs review</h3><p>Review the items below. Decide where data columns belong and how to handle form questions without linked data.</p></header>
     {pending>0&&<section id="kobo-data-column-decisions" className="kobo-decision-section" tabIndex={-1} aria-labelledby="kobo-column-decisions-title"><header><div className="kobo-decision-heading"><h4 id="kobo-column-decisions-title">Data columns needing a destination</h4><span aria-label={`${pending} columns needing a destination`}>{pending}</span></div><p>These columns exist in your data. Use each for an existing question, add a new question, or ignore it.</p></header><div className="kobo-decision-items">
      {!results.length&&<div className="kobo-decision-filter-empty"><p>No items match your filters</p><button type="button" className="soft" disabled={working} onClick={()=>{setSearch('');setSheet('all');setLimit(20);setFocusTarget('kobo-data-column-decisions')}}>Clear filters</button></div>}
      {results.slice(0,limit).map(m=><SourceLink {...sourceActions(m)} key={linkKey(m)} mapping={m} preview={current} mappings={mappings} busy={working||checking} onLink={(qid,option,action)=>applyLink(m,qid,option,action)} onIgnore={()=>patch(m,{question:'',option:'',status:'excluded',answerMap:{},mergeMode:''})} onPatch={change=>patch(m,change)}/>)}
      {results.length>limit&&<button type="button" className="soft kobo-more-columns" onClick={()=>setLimit(n=>n+20)}>Show more columns ({results.length-limit} remaining)</button>}
     </div></section>}
     {missing.length>0&&<section id="kobo-form-question-decisions" className="kobo-decision-section" tabIndex={-1} aria-labelledby="kobo-question-decisions-title"><header><div className="kobo-decision-heading"><h4 id="kobo-question-decisions-title">Form questions without linked data</h4><span aria-label={`${missing.length} form questions without linked data`}>{missing.length}</span></div><p>These questions exist in the form, but no data column is currently linked to them. Link a column or ignore the question.</p></header><div className="kobo-decision-items">
      {!visibleMissing.length&&<div className="kobo-decision-filter-empty"><p>No items match your filters</p><button type="button" className="soft" disabled={working} onClick={()=>{setSearch('');setSheet('all');setQuestionLimit(20);setFocusTarget('kobo-form-question-decisions')}}>Clear filters</button></div>}
      {visibleMissing.slice(0,questionLimit).map(q=><KoboUnlinkedQuestion key={q.id} question={q} preview={current} mappings={mappings} busy={working||checking} onIgnore={()=>void setQuestionExcluded(q.id,true)} onLink={(source,option)=>{changed(linkColumn(mappings,source,q.id,option));setFocusTarget('kobo-mapping-columns')}}/>)}
      {visibleMissing.length>questionLimit&&<button type="button" className="soft" onClick={()=>setQuestionLimit(n=>n+20)}>Show more questions ({visibleMissing.length-questionLimit} remaining)</button>}
     </div></section>}
     {!pending&&!missing.length&&<div className="kobo-mapping-empty" role="status"><Check aria-hidden="true"/><h4>All decisions are complete</h4><p>Review mapped questions, combined sources, and answer choices, then apply your changes.</p></div>}
    </div>:tab==='answers'?<KoboAnswerReview onIgnoreQuestion={id=>void setQuestionExcluded(id,true)} preview={current} search={answerSearch} busy={working} checking={checking} checkError={checkError} acceptInvalid={acceptInvalid} onAccept={onAcceptInvalidChange} onRetry={()=>setRetry(n=>n+1)} onChoices={qid=>{choiceReturn.current=answerReviewId(qid);setChoiceTarget(qid)}} onSources={reviewAnswerSources}/>:tab==='merged'?<>{[...merged].filter(([qid,ms])=>ms.some(inSheet)&&matches(`${qid} ${koboLabel(questions.get(qid)!,'en')} ${koboLabel(questions.get(qid)!,'ar')} ${ms.map(m=>m.header).join(' ')}`)).map(([qid,ms])=>{
     const conflict=current.linkReview?.conflicts?.[qid],ordered=[...ms].sort((a,b)=>(a.priority||0)-(b.priority||0)||a.column-b.column),mode=ms.every(m=>m.mergeMode===ms[0].mergeMode)?ms[0].mergeMode||'coalesce':'coalesce';
     return <section className="kobo-merge-group" key={qid} id={`kobo-merge-${encodeURIComponent(qid)}`} tabIndex={-1}><header><span className="kobo-summary-icon"><GitMerge/></span><div><h4 dir="auto">{koboLabel(questions.get(qid)!,'en')}</h4><p>{qid} · {ms.length} source columns</p></div><button type="button" className="soft kobo-ignore-question" disabled={working||checking} onClick={()=>void setQuestionExcluded(qid,true)}><Minus aria-hidden="true"/>Ignore question</button></header><KoboCombineNote/><AppSelect label="WHEN NONEMPTY ANSWERS DISAGREE" disabled={working} value={mode} options={[["coalesce","Review conflicts before applying"],["priority","Use the first nonblank answer in the displayed order"],["blank","Leave conflicting answers blank"]]} onChange={v=>changed(setMergeRule(mappings,qid,v as KoboMapping['mergeMode']&string,ordered.map(linkKey)))}/><ol className="kobo-merge-order">{ordered.map((m,index)=><li key={linkKey(m)}><span><strong dir="auto">{m.header}</strong><small>{preview.sheets[m.sheet].name} · Column {m.column+1}</small></span><button className="soft" aria-label={`Move ${m.header} earlier`} disabled={working||index===0} onClick={()=>{const order=ordered.map(linkKey);[order[index-1],order[index]]=[order[index],order[index-1]];changed(setMergeRule(mappings,qid,mode,order))}}><ArrowUp/></button><button className="soft" aria-label={`Move ${m.header} later`} disabled={working||index===ordered.length-1} onClick={()=>{const order=ordered.map(linkKey);[order[index+1],order[index]]=[order[index],order[index+1]];changed(setMergeRule(mappings,qid,mode,order))}}><ArrowDown/></button><button className="soft" disabled={working} onClick={()=>patch(m,{question:'',option:'',status:'unmatched',answerMap:{},mergeMode:'',reason:'Removed from merge. Link or ignore this column.'})}>Unlink</button></li>)}</ol><p className={conflict?.count?'kobo-conflict-count':''}>{checking?'Checking merged answers…':conflict?.count?`${conflict.count} conflicting ${conflict.count===1?'row':'rows'}${mode==='coalesce'?' - choose a decision above before applying.':mode==='priority'?' - using source priority.':' - conflicting answers will be blank.'}`:'No conflicting answers detected.'}</p>{!!conflict?.examples.length&&<details><summary>Conflicting row examples</summary>{conflict.examples.map((ex,i)=><p key={i}><strong>{ex.sheet}, row {ex.row}</strong>: {ex.values.map(v=>`${v.column}: ${String(v.value)}`).join(' · ')}</p>)}</details>}<details><summary>Edit combined source columns</summary>{ms.map(m=><SourceLink {...sourceActions(m)} key={linkKey(m)} mapping={m} preview={current} mappings={mappings} busy={working||checking} onLink={(qid,option,action)=>applyLink(m,qid,option,action)} onIgnore={()=>patch(m,{question:'',option:'',status:'excluded',answerMap:{},mergeMode:''})} onPatch={change=>patch(m,change)}/>)}</details></section>;
    })}{!merged.size&&<p>No source columns have been combined. Choose an existing destination with data, then select Combine source columns.</p>}</>:<>{tab==='added'&&reviewConfig.addedQuestions.filter(q=>!reviewConfig.excludedQuestionIds?.includes(q.id)&&!mappings.some(m=>m.question===q.id)).map(q=><article className="kobo-no-source" key={q.id}><div><strong dir="auto">{q.label}</strong><p>{q.kind} · No source data</p><button type="button" className="soft kobo-ignore-question" disabled={working||checking} onClick={()=>void setQuestionExcluded(q.id,true)}><Minus aria-hidden="true"/>Ignore question</button><button className="soft" disabled={working} onClick={()=>editAdded(addedDefinition(q.id)!)}>Edit added question</button><button className="soft" disabled={working} onClick={()=>removeAdded(q.id)}>Remove added question</button></div></article>)}{!results.length&&tab!=='added'&&<div className="kobo-mapping-empty"><Check/><h4>No columns to show</h4><p>Try another category or search.</p></div>}{results.slice(0,limit).map(m=><SourceLink {...sourceActions(m)} key={linkKey(m)} mapping={m} preview={current} mappings={mappings} busy={working||checking} onLink={(qid,option,action)=>applyLink(m,qid,option,action)} onIgnore={()=>patch(m,{question:'',option:'',status:'excluded',answerMap:{},mergeMode:''})} onPatch={change=>patch(m,change)}/>)}{results.length>limit&&<button className="soft kobo-more-columns" onClick={()=>setLimit(n=>n+20)}>Show more columns ({results.length-limit} remaining)</button>}</>}
   </div>
  </section>
  <div className="kobo-link-check-status" role="status">{checking&&!checkError?'Checking your field links…':!checking?'Field links checked':''}</div>{checkError&&<p role="alert" className="error">{checkError} <button className="soft" onClick={()=>setRetry(n=>n+1)}>Retry answer checks</button></p>}

  {!sharedSettings&&error&&<p className="error kobo-mapping-error" role="alert">{error}</p>}
  </div>
  {sharedSettings&&error&&<p className="error kobo-mapping-error" role="alert">{error}</p>}
  <KoboImportFooter status={importReviewStatus({editorOpen:!!newSource||!!choiceId,checking,checkError:!!checkError,pending,conflicts:unresolvedConflicts.length,issues:blockingIssues?current.issues.length:0,missing:missing.length,editing,confirmDisabled,busy:busy||exclusionBusy})} readyColumns={mappings.length-pending} totalColumns={mappings.length} missing={missing.length} editing={editing} busy={busy} disabled={confirmDisabled||busy||!!newSource||!!choiceId||checking||!!checkError||(pending>0&&!allowUnresolved)||unresolvedConflicts.length>0||blockingIssues||missing.length>0||exclusionBusy} reviewDisabled={working||checking} confirmLabel={confirmLabel||(editing?'Apply corrections':'Create analysis project')} busyLabel={busyLabel} onReview={()=>{if(pending){setTab('review');setSearch('');setSheet('all');setLimit(20);setFocusTarget('kobo-data-column-decisions')}else if(unresolvedConflicts.length||blockingIssues){setTab('answers');setAnswerSearch('');setFocusTarget('kobo-answer-workspace-heading')}else reviewMissing()}} onCancel={onCancel} onConfirm={confirmReview}/>

 </div>;
}
