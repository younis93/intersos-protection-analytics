import {Bookmark, CheckCircle2, ChevronDown, ChevronUp, CircleAlert, Copy, Database, Download, FileArchive, FileSpreadsheet, FileText, Files, FolderOpen, Hash, History, Image as ImageIcon, Link2, List, ListChecks, Pencil, Plus, SlidersHorizontal, Trash2, Upload, UserRound, WandSparkles, X} from 'lucide-react';
import {useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type DragEvent} from 'react';
import {createPortal} from 'react-dom';
import {AppSelect} from './SelectionControls';
import LegalDownloadNaming, {automaticParts, separatorValues, type NamingPart, type SeparatorPreset} from './LegalDownloadNaming';
import LegalDownloadFolders from './LegalDownloadFolders';
import LegalAttachmentColumns, {type AttachmentColumnChoice} from './LegalAttachmentColumns';
import LegalDownloadCompression from './LegalDownloadCompression';
import {cachedImportedSpreadsheets, invalidateImportedSpreadsheets} from './legalDownloadsApi';
import LegalDownloadBulkRename, {initialBulkRename, previewBulkRename, type BulkRenameDraft} from './LegalDownloadBulkRename';
import {attachmentPreviewFormat, attachmentPreviewUrl, isAttachmentArchive, LegalAttachmentViewer} from './LegalAttachmentViewer';
import {AttachmentCaseLink, caseIdentifier, type AttachmentCaseSelection} from './LegalDownloadCase';
import {AnimatedActionIcon} from './AnimatedActionIcon';
import {canQueueDownload, downloadFilterFields, downloadReviewStatus, filterDownloadRows, LegalDownloadFilterDrawer, reviewStatusKey, type DownloadFilters, type SourceColumnState} from './LegalDownloadFilters';
import {pageCount, Pager, RowSelectionCheckbox, TableState} from './TableControls';
import {ValueTable} from './ValueTable';
import {useKoboCopy} from './koboClipboard';
import {attachmentPreviewKey as previewRowKey, desktopDownloads, formatDownloadSize, importedSpreadsheets, inspectDownloads, measurementKey, previewDownloads, previewPastedLinks, previewSourceValues, savedBatchSettings, downloadProfiles, saveDownloadProfile, deleteDownloadProfile, selectImportedSpreadsheet, type AttachmentSelection, type BatchSource, type DownloadProfile, type SpreadsheetDownloadSetup, type ResumableBatch, type CompressionMode, type CompressionPreview, type ConversionFormat, type Field, type ImportedSpreadsheet, type Mapping, type PasteSetup, type PreviewRow, type Sheet, type SourceRow, type SpreadsheetDetails} from './legalDownloadsApi';

const fields: {key: Field; label: string; icon: typeof Hash}[] = [
  {key: 'url', label: 'URL', icon: Link2},
  {key: 'caseId', label: 'Case ID', icon: Hash},
  {key: 'name', label: 'Name', icon: UserRound},
];
const pageSize = 5;
const emptyMapping: Mapping = {caseId: null, name: null, url: null};
const beneficiaryNameColumn = -1;
const defaultPasteSetup: PasteSetup = {grouping: 'none', subfolder: '', naming: 'original', prefix: 'Attachment', skipDuplicates: true};
const pasteGroupOptions: [PasteSetup['grouping'], string][] = [['none', 'One folder'], ['website', 'By website'], ['custom', 'Custom subfolder']];
const pasteNameOptions: [PasteSetup['naming'], string][] = [['original', 'Keep original names'], ['sequence', 'Prefix and sequence']];
const displayName = (source: ImportedSpreadsheet) => source.displayName || source.name;

function editedFilenameStem(value: string, extension = '') {
  let stem = value.trim().normalize('NFC');
  if (extension && stem.toLowerCase().endsWith(extension.toLowerCase())) stem = stem.slice(0, -extension.length);
  stem = stem.replace(/[<>:"/\\|?*\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, '_').replace(/^[. ]+|[. ]+$/g, '');
  stem = stem.slice(0, 100).replace(/[. ]+$/g, '');
  if (/^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9\u00b9\u00b2\u00b3])$/i.test(stem.split('.', 1)[0].trimEnd())) {
    stem = ('_' + stem).slice(0, 100).replace(/[. ]+$/g, '');
  }
  return stem === '-' ? '' : stem;
}

function remapProfile(profile: DownloadProfile, sheet: Sheet): SpreadsheetDownloadSetup {
  const sameHeaders = profile.headers.length === sheet.headers.length && profile.headers.every((header, index) =>
    header.index === sheet.headers[index].index && header.label === sheet.headers[index].label);
  const columns = new Map<string, number[]>();
  for (const {index, label} of sheet.headers) {
    const key = label.trim().toLowerCase();
    columns.set(key, [...(columns.get(key) ?? []), index]);
  }
  const original = new Map(profile.headers.map(({index, label}) => [index, label]));
  const originalCounts = new Map<string, number>();
  for (const label of original.values()) {
    const key = label.trim().toLowerCase();
    originalCounts.set(key, (originalCounts.get(key) ?? 0) + 1);
  }
  function resolve(index: number): number {
    const label = original.get(index);
    if (label === undefined) throw new Error('This profile refers to a column that is no longer available.');
    if (sameHeaders) return index;
    const key = label.trim().toLowerCase();
    const matches = columns.get(key);
    if (matches?.length !== 1 || originalCounts.get(key) !== 1) throw new Error('The profile needs a unique column named "' + label + '".');
    return matches[0];
  }
  const {mapping, attachments, pattern, groupColumns, ...setup} = profile.setup;
  return {...setup,
    mapping: {
      caseId: mapping.caseId === null ? null : resolve(mapping.caseId),
      name: mapping.name === null ? null : resolve(mapping.name),
      url: mapping.url === null ? null : resolve(mapping.url),
    },
    attachments: attachments && {...attachments, columns: attachments.columns.map(column => ({...column, column: resolve(column.column)}))},
    pattern: {...pattern, parts: pattern.parts.map(part => part.kind === 'column' ? {...part, column: resolve(part.column)} : part)},
    groupColumns: (groupColumns ?? []).map(index => index === attachmentFieldGroup ? index : resolve(index)),
  };
}

const attachmentFieldGroup = -2;

function previewFilename(row: PreviewRow, extension?: string) {
  const stem = row.filenameStem ?? (row.extension ? row.filename.slice(0, -row.extension.length) : row.filename);
  return extension && stem ? stem + extension : row.filename;
}

export default function LegalDownloadImport({standalone = false, disabled: queueBusy, busy, setBusy, onQueue, workspaceRevision, onCase, queueCount, onShowQueue, onShowPaused, batches, restoreBatch, onResumeBatch, onStartNewSession}: {
  standalone?: boolean; disabled: boolean; busy: boolean; setBusy: (value: boolean) => void; onQueue: (folder: string, rows: SourceRow[], batch: BatchSource) => Promise<boolean>;
  batches: ResumableBatch[]; restoreBatch?: ResumableBatch; onResumeBatch: (id: string) => Promise<boolean>; onStartNewSession: () => void;
  workspaceRevision?: string; onCase: (selection: AttachmentCaseSelection) => void; queueCount: number; onShowQueue: (moveFocus?: boolean) => void; onShowPaused: () => void;
}) {
  const [inputMode, setInputMode] = useState<'spreadsheet' | 'links'>('spreadsheet');
  const [pastedLinks, setPastedLinks] = useState('');
  const [pasteSetup, setPasteSetup] = useState(defaultPasteSetup);
  const [duplicatesOnly, setDuplicatesOnly] = useState(false);
  const [source, setSource] = useState<ImportedSpreadsheet>();
  const [imported, setImported] = useState<ImportedSpreadsheet[]>(() => cachedImportedSpreadsheets() ?? []);
  const [loadingImported, setLoadingImported] = useState(() => !cachedImportedSpreadsheets());
  const previousWorkspaceRevision = useRef(workspaceRevision);
  const [importedError, setImportedError] = useState(false);
  const [sheets, setSheets] = useState<Sheet[]>([]);
  const [sheetIndex, setSheetIndex] = useState<number>();
  const [mapping, setMapping] = useState<Mapping>(emptyMapping);
  const [custom, setCustom] = useState(false);
  const [attachmentChoices, setAttachmentChoices] = useState<AttachmentColumnChoice[]>([]);
  const [includeFieldOverride, setIncludeFieldOverride] = useState<boolean>();
  const [autoParts, setAutoParts] = useState<NamingPart[]>(automaticParts);
  const [manualParts, setManualParts] = useState<NamingPart[]>([]);
  const [separatorPreset, setSeparatorPreset] = useState<SeparatorPreset>('dash');
  const [customSeparator, setCustomSeparator] = useState('');
  const [groupColumns, setGroupColumns] = useState<number[]>([]);
  const [showProfiles, setShowProfiles] = useState(false);
  const profileDialog = useRef<HTMLDialogElement>(null);
  const [appliedProfile, setAppliedProfile] = useState('');
  const [profiles, setProfiles] = useState<DownloadProfile[]>([]);
  const [loadingProfiles, setLoadingProfiles] = useState(false);
  const [profileName, setProfileName] = useState('');
  const [profileFolder, setProfileFolder] = useState('');
  const [selectedProfile, setSelectedProfile] = useState('');
  const [confirmProfileDelete, setConfirmProfileDelete] = useState(false);
  const [profileNotice, setProfileNotice] = useState('');
  const [profileError, setProfileError] = useState('');
  const [profileBusy, setProfileBusy] = useState(false);
  const [previewRows, setPreviewRows] = useState<PreviewRow[]>([]);
  const [previewCollapsed, setPreviewCollapsed] = useState(false);
  const [sourceColumns, setSourceColumns] = useState<Record<number, SourceColumnState>>({});
  const columnRequests = useRef(new Map<number, AbortController>());
  const [manualNames, setManualNames] = useState<Record<string, string>>({});
  const [automaticNames, setAutomaticNames] = useState<Record<string, string>>({});
  const [bulkNames, setBulkNames] = useState<Record<string, string>>({});
  const [bulkRenameDraft, setBulkRenameDraft] = useState<BulkRenameDraft>();
  const showBulkRename = bulkRenameDraft !== undefined;
  const [renameNotice, setRenameNotice] = useState('');
  const [draft, setDraft] = useState<{key: string; value: string}>();
  const [selectionChoices, setSelectionChoices] = useState<Map<string, boolean>>(new Map());
  const [sampleChoice, setSampleChoice] = useState<{key: string; acrossPages: boolean}>();
  const [sessionChoiceMade, setSessionChoiceMade] = useState(false);
  const [pendingRestore, setPendingRestore] = useState<ResumableBatch>();
  const [restoreNotice, setRestoreNotice] = useState('');
  const [settingsRestored, setSettingsRestored] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const restoreRequest = useRef<AbortController | null>(null);
  const [editedNameKey, setEditedNameKey] = useState<string>();
  const [attachmentPreview, setAttachmentPreview] = useState<{url: URL; filename?: string; extension?: string}>();
  const [folder, setFolder] = useState('');
  const [compress, setCompress] = useState(true);
  const [allowLargeFiles, setAllowLargeFiles] = useState(false);
  const [keepOriginal, setKeepOriginal] = useState(false);
  const [compressionMode, setCompressionMode] = useState<CompressionMode>('smaller');
  const [convertTo, setConvertTo] = useState<ConversionFormat>();
  const [measurements, setMeasurements] = useState<Record<string, CompressionPreview>>({});
  const onMeasure = useCallback((key: string, value: CompressionPreview) => {
    setMeasurements(current => ({...current, [key]: value}));
  }, []);
  const [picking, setPicking] = useState(false);
  const disabled = queueBusy || picking || restoring;
  const [error, setError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [message, setMessage] = useState('');
  const [page, setPage] = useState(0);
  const [filters, setFilters] = useState<DownloadFilters>({});
  const [skippedOnly, setSkippedOnly] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [desktopReady, setDesktopReady] = useState(() => Boolean(desktopDownloads()?.choose_legal_download_folder));
  const chooser = useRef<HTMLInputElement>(null);
  const inspection = useRef<AbortController | null>(null);
  const focusQueueAfterSubmit = useRef(false);
  const dragDepth = useRef(0);
  const filterButton = useRef<HTMLButtonElement>(null);
  const bulkRenameButton = useRef<HTMLButtonElement>(null);
  const pastedBulkRenameButton = useRef<HTMLButtonElement>(null);
  const {copy, notification: copyNotification} = useKoboCopy();
  const sheet = sheetIndex === undefined ? undefined : sheets[sheetIndex];
  const sourceId = source?.id;
  const recoverableBatch = !sessionChoiceMade ? batches.find(batch => batch.resumable) : undefined;
  const direct = inputMode === 'links';
  const {grouping, subfolder, naming, prefix, skipDuplicates} = pasteSetup;
  const cleanSubfolder = subfolder.trim();
  const cleanPrefix = editedFilenameStem(prefix);
  const invalidSubfolder = grouping === 'custom' && (!cleanSubfolder || editedFilenameStem(cleanSubfolder) !== cleanSubfolder);
  const invalidPrefix = naming === 'sequence' && !cleanPrefix;
  const pasteSetupProblem = invalidSubfolder ? 'Enter a valid subfolder name, such as Case attachments.'
    : invalidPrefix ? 'Enter a filename prefix.' : '';
  const hasDraft = Boolean(source || pastedLinks.trim() || grouping !== 'none' || subfolder || naming !== 'original' || prefix !== defaultPasteSetup.prefix || !skipDuplicates || folder || !compress || keepOriginal || allowLargeFiles || convertTo || compressionMode !== 'smaller' || busy);
  useEffect(() => {
    if (!restoreBatch) {
      restoreRequest.current?.abort();
      setPendingRestore(undefined);
      setRestoring(false);
      return;
    }
    if (hasDraft) setPendingRestore(restoreBatch);
    else void restoreSettings(restoreBatch);
    return () => restoreRequest.current?.abort();
  }, [restoreBatch]);
  useEffect(() => {
    if (previewCollapsed && focusQueueAfterSubmit.current) {
      focusQueueAfterSubmit.current = false;
      onShowQueue(!standalone);
    }
  }, [previewCollapsed, onShowQueue, standalone]);
  const editableFilename = direct || custom;
  const modeNames = editableFilename ? manualNames : automaticNames;
  const nameOverrides = useMemo(() => ({...bulkNames, ...modeNames}), [bulkNames, modeNames]);
  const setNameOverrides = editableFilename ? setManualNames : setAutomaticNames;
  const namingParts = custom ? manualParts : autoParts;
  const separator = separatorPreset === 'custom' ? customSeparator : separatorValues[separatorPreset];
  const invalidSeparator = /[<>:"/\\|?*\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(separator);
  const applyNameOverride = useCallback((row: PreviewRow) => {
    const key = previewRowKey(row);
    const stem = nameOverrides[key];
    if (stem === undefined || row.error) return row;
    return {...row, filenameStem: stem, filename: stem ? stem + (row.extension || '') : ''};
  }, [nameOverrides]);
  const duplicateCount = useMemo(() => direct ? previewRows.filter(row => row.duplicate).length : 0, [direct, previewRows]);
  const rows = useMemo(() => {
    if (!direct) return previewRows.map(applyNameOverride);
    let sequence = 0;
    return previewRows.map(row => {
      if (row.error && (!row.duplicate || skipDuplicates)) return row;
      sequence += 1;
      const filenameStem = naming === 'sequence' && cleanPrefix
        ? cleanPrefix + '-' + String(sequence).padStart(3, '0') : row.filenameStem;
      const groupFolder = grouping === 'website' ? row.websiteFolder || undefined
        : grouping === 'custom' ? cleanSubfolder || undefined : undefined;
      return applyNameOverride({...row, error: '', filenameStem, groupFolder,
        filename: filenameStem ? filenameStem + (row.extension || '') : ''});
    });
  }, [previewRows, applyNameOverride, direct, naming, cleanPrefix, grouping, cleanSubfolder, skipDuplicates]);
  const canQueue = useCallback((row: PreviewRow) => canQueueDownload(row, editableFilename), [editableFilename]);
  const isSelected = useCallback((row: PreviewRow) => selectionChoices.get(previewRowKey(row)) ?? (canQueue(row) && !row.alreadyDownloaded), [selectionChoices, canQueue]);
  const selected = useMemo(() => new Set(rows.filter(isSelected).map(previewRowKey)), [rows, isSelected]);
  const filterFields = useMemo(() => downloadFilterFields(direct ? undefined : sheet, direct, editableFilename, sourceColumns), [sheet, direct, editableFilename, sourceColumns]);
  const savedOptions = useMemo<Array<[string, string]>>(() => imported.filter(item => item.origin !== 'workspace').map(item => {
    const detail = item.importedAt ? new Date(item.importedAt).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'medium'}) : '';
    return [item.id, [displayName(item), detail].filter(Boolean).join(' · ')];
  }), [imported]);
  const workspaceOptions = useMemo<Array<[string, string]>>(() => imported.filter(item => item.origin === 'workspace').map(item => [item.id, item.name]), [imported]);
  const sheetOptions = useMemo<Array<[string, string]>>(() => [
    ...(sheetIndex === undefined ? [['', 'Choose a sheet'] as [string, string]] : []),
    ...sheets.map((value, index): [string, string] => [String(index), value.name]),
  ], [sheets, sheetIndex]);
  const columnOptions = useMemo<Array<[string, string]>>(() => [
    ['', 'Choose a column'],
    ...(sheet?.headers.map(({index, label}): [string, string] => [String(index), index === beneficiaryNameColumn ? label : `${label} · Column ${index + 1}`]) ?? []),
  ], [sheet]);
  const supportsAttachmentColumns = sheet?.attachmentColumns !== undefined;
  const attachments = useMemo<AttachmentSelection | undefined>(() => {
    if (!supportsAttachmentColumns) return undefined;
    const columns = attachmentChoices.filter(choice => choice.included).map(({column, label}) => ({column, label: label ?? ''}));
    return {columns, includeField: includeFieldOverride ?? columns.length > 1};
  }, [supportsAttachmentColumns, attachmentChoices, includeFieldOverride]);
  const attachmentFields = useMemo(() => {
    const headers = new Map(sheet?.headers.map(header => [header.index, header.label]));
    const columns = (attachments?.columns ?? []).map(({column, label}) => ({
      column, label: label.trim() || headers.get(column) || 'Column ' + (column + 1),
    })).sort((left, right) => left.column - right.column);
    const counts = new Map<string, number>();
    for (const {label} of columns) {
      const key = label.toLocaleLowerCase();
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    return columns.map(({column, label}) => ({
      column, label: counts.get(label.toLocaleLowerCase()) === 1 ? label : label + ' \u00b7 Column ' + (column + 1),
    }));
  }, [sheet, attachments]);
  const attachmentLabels = useMemo(() => new Map(attachmentFields.map(({column, label}) => [column, label])), [attachmentFields]);
  const groupedPreview = !direct && attachmentFields.length > 1;
  const attachmentIndexes = new Set(attachments ? attachments.columns.map(choice => choice.column) : mapping.url === null ? [] : [mapping.url]);
  const filenameColumns = manualParts.flatMap(part => part.kind === 'column' ? [part.column] : []);
  const assigned = [mapping.caseId, mapping.name].filter(index => index !== null);
  const linkedName = mapping.name === beneficiaryNameColumn || (custom && filenameColumns.includes(beneficiaryNameColumn));
  const mapped = attachmentIndexes.size > 0 && new Set(assigned).size === assigned.length &&
    !assigned.some(index => attachmentIndexes.has(index)) && (!linkedName || mapping.caseId !== null) &&
    (custom ? !filenameColumns.some(index => attachmentIndexes.has(index)) : assigned.length === 2);
  const availableFilenameColumns: Array<[string, string]> = [['', 'Choose a column'],
    ...columnOptions.slice(1).filter(([value]) => !attachmentIndexes.has(Number(value)) && !filenameColumns.includes(Number(value)))];
  const folderHeaders = sheet?.headers.filter(({index}) => !attachmentIndexes.has(index) && index !== beneficiaryNameColumn) ?? [];
  if (supportsAttachmentColumns) folderHeaders.unshift({index: attachmentFieldGroup, label: 'Attachment field'});
  const pattern = useMemo(() => ({parts: namingParts.map(({id: _id, ...part}) => part), separator}), [namingParts, separator]);
  const urlColumnKey = [...attachmentIndexes].sort((a, b) => a - b).join(',');
  useEffect(() => {
    setSourceColumns({});
    setFilters(current => Object.fromEntries(Object.entries(current).filter(([key]) => !key.startsWith('source:'))));
    const pending = columnRequests.current;
    return () => {for (const request of pending.values()) request.abort(); pending.clear();};
  }, [sourceId, sheet?.name, mapping.caseId, urlColumnKey, workspaceRevision]);

  const loadSourceColumn = useCallback((column: number, retry = false) => {
    if (!sourceId || !sheet || sourceColumns[column]?.values || (!retry && sourceColumns[column]?.error) || columnRequests.current.has(column)) return;
    const controller = new AbortController();
    columnRequests.current.set(column, controller);
    setSourceColumns(current => ({...current, [column]: {}}));
    const role = urlColumnKey.split(',').includes(String(column)) ? 'url' : mapping.caseId === column ? 'caseId' : null;
    void previewSourceValues(sourceId, sheet.name, column, role, controller.signal).then(({values}) => {
      if (!controller.signal.aborted) setSourceColumns(current => ({...current, [column]: {values}}));
    }).catch(reason => {
      if (!controller.signal.aborted) setSourceColumns(current => ({...current, [column]: {error: String((reason as Error).message)}}));
    }).finally(() => {
      if (columnRequests.current.get(column) === controller) columnRequests.current.delete(column);
    });
  }, [sourceId, sheet, sourceColumns, urlColumnKey, mapping.caseId]);

  useEffect(() => {
    const controller = new AbortController();
    if (previousWorkspaceRevision.current !== undefined && previousWorkspaceRevision.current !== workspaceRevision) {
      invalidateImportedSpreadsheets();
    }
    previousWorkspaceRevision.current = workspaceRevision;
    setLoadingImported(!cachedImportedSpreadsheets());
    void importedSpreadsheets().then(result => {
      if (!controller.signal.aborted) {
        const ids = new Set(result.sources.map(item => item.id));
        setImported(current => [...result.sources, ...current.filter(item => item.origin !== 'workspace' && !ids.has(item.id))]);
        setImportedError(false);
      }
    }).catch(() => {
      if (!controller.signal.aborted) setImportedError(true);
    }).finally(() => {
      if (!controller.signal.aborted) setLoadingImported(false);
    });
    return () => controller.abort();
  }, [workspaceRevision]);

  useEffect(() => {
    const ready = () => setDesktopReady(Boolean(desktopDownloads()?.choose_legal_download_folder));
    window.addEventListener('pywebviewready', ready);
    return () => {
      window.removeEventListener('pywebviewready', ready);
      inspection.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (direct || !sourceId || !sheet || !mapped || invalidSeparator) {
      if (!direct && sourceId && sheet) setBusy(false);
      return;
    }
    const controller = new AbortController();
    setBusy(true);
    setError('');
    setMessage('');
    const timer = window.setTimeout(async () => {
      try {
        const result = await previewDownloads(sourceId, sheet.name, mapping, controller.signal, pattern, custom, groupColumns, attachments);
        if (controller.signal.aborted) return;
        acceptPreview(result.rows);
      } catch (reason) {
        if (!controller.signal.aborted) setError(String((reason as Error).message));
      } finally {
        if (!controller.signal.aborted) setBusy(false);
      }
    }, 160);
    return () => {window.clearTimeout(timer); controller.abort();};
  }, [direct, sourceId, sheet, mapped, mapping, custom, pattern, invalidSeparator, groupColumns, attachments, workspaceRevision, setBusy]);

  function acceptPreview(items: PreviewRow[]) {
    setPreviewRows(items.filter(item => item.url.trim()));
  }

  function resetPreview(keepOverrides = false) {
    setAttachmentPreview(undefined);
    setBulkRenameDraft(undefined);
    setRenameNotice('');
    setPreviewRows([]);
    setPreviewCollapsed(false);
    setDraft(undefined);
    if (!keepOverrides) {
      setManualNames({});
      setAutomaticNames({});
      setBulkNames({});
    }
    setSelectionChoices(new Map());
    setSampleChoice(undefined);
    setEditedNameKey(undefined);
    setError('');
    setSaveError('');
    setMessage('');
    setPage(0);
    setFilters({});
    setSkippedOnly(false);
    setDuplicatesOnly(false);
    setShowFilters(false);
    setBusy(false);
  }

  useEffect(() => {
    if (!source || source.origin !== 'workspace' || loadingImported || importedError || imported.some(item => item.id === source.id)) return;
    if (inputMode === 'spreadsheet') resetPreview();
    setShowProfiles(false);
    setSource(undefined);
    setSheets([]);
    if (inputMode === 'spreadsheet') setError('The Legal Platform data source changed. Choose a spreadsheet from the current source.');
  }, [source, loadingImported, importedError, imported, inputMode]);

  function applySheet(next: Sheet, keepManual = false) {
    setAppliedProfile('');
    const detected = next.attachmentColumns ?? (next.mapping.url === null ? [] : [next.mapping.url]);
    const suggested = next.filenameColumn;
    const {caseId, name, url} = next.mapping;
    const safeCaseId = detected.includes(caseId ?? -1) ? null : caseId;
    const safeName = detected.includes(name ?? -1) ? null : name;
    const useColumns = suggested != null || safeCaseId === null || safeName === null;
    const initial = suggested ?? (useColumns ? safeCaseId ?? safeName : null);
    setMapping({caseId: safeCaseId, name: safeName, url: next.attachmentColumns ? null : url});
    setAttachmentChoices(detected.map(column => ({column, included: true})));
    setIncludeFieldOverride(undefined);
    setCustom(keepManual || useColumns);
    setAutoParts(automaticParts);
    setManualParts(initial != null && !detected.includes(initial) ? [{kind: 'column', column: initial, id: 'column-' + initial}] : []);
    setGroupColumns([]);
  }

  async function restoreSettings(batch: ResumableBatch) {
    restoreRequest.current?.abort();
    const controller = new AbortController();
    const {signal} = controller;
    restoreRequest.current = controller;
    setRestoring(true);
    setRestoreNotice('');
    try {
      const settings = await savedBatchSettings(batch.id, signal);
      let workbook: SpreadsheetDetails | undefined;
      let restoredRows: PreviewRow[] = [];
      const restoredNames: Record<string, string> = {};
      const text = settings.links?.map(link => link.url).join('\n') ?? '';
      if (settings.links) {
        const {rows} = await previewPastedLinks(text, signal);
        restoredRows = rows;
        for (const row of rows) {
          const stem = settings.links[row.row - 1]?.stem;
          if (stem) restoredNames[previewRowKey(row)] = stem;
        }
      } else if (settings.sourceId) {
        try {
          const opened = await selectImportedSpreadsheet(settings.sourceId, signal);
          if ((!settings.sourceFingerprint || opened.fingerprint === settings.sourceFingerprint) && opened.sheets.some(item => item.name === settings.sheet)) workbook = opened;
        } catch {
          // Keep the settings that can be applied even if the original source is gone.
        }
      }
      if (signal.aborted) return;
      inspection.current?.abort();
      resetPreview();
      setSettingsRestored(true);
      setAppliedProfile('');
      setPendingRestore(undefined);
      setInputMode(settings.links ? 'links' : 'spreadsheet');
      setPastedLinks(text);
      setPasteSetup(settings.pasteSetup ?? defaultPasteSetup);
      setSource(workbook);
      if (workbook) {
        const opened = workbook;
        setImported(current => current.some(item => item.id === opened.id) ? current : [opened, ...current]);
      }
      setSheets(workbook?.sheets ?? []);
      const index = workbook?.sheets.findIndex(item => item.name === settings.sheet) ?? -1;
      setSheetIndex(index >= 0 ? index : undefined);
      setFolder(settings.folder ?? '');
      setCompress(settings.compress ?? true);
      setCompressionMode(settings.compressionMode ?? 'smaller');
      setKeepOriginal(settings.keepOriginal ?? false);
      setAllowLargeFiles(settings.allowLargeFiles ?? false);
      setConvertTo(settings.convertTo ?? undefined);
      setMeasurements({});
      setSeparatorPreset('dash');
      setCustomSeparator('');
      if (settings.links) {
        acceptPreview(restoredRows);
        setManualNames(restoredNames);
      } else if (workbook && index >= 0) {
        const originalSheet = workbook.sheets[index];
        applySheet(originalSheet);
        const setup = settings.setup;
        if (setup) {
          const parts = setup.pattern.parts.map((part, partIndex) => ({...part, id: `restored-${partIndex}`}));
          const preset = (Object.keys(separatorValues) as Array<keyof typeof separatorValues>).find(key => separatorValues[key] === setup.pattern.separator);
          setSeparatorPreset(preset ?? 'custom');
          setCustomSeparator(preset ? '' : setup.pattern.separator);
          setMapping(setup.mapping);
          setCustom(setup.manual);
          if (setup.manual) setManualParts(parts);
          else setAutoParts(parts);
          setGroupColumns(setup.groupColumns ?? (setup.groupBy == null ? [] : [setup.groupBy]));
          if (setup.attachments) {
            setAttachmentChoices(setup.attachments.columns.filter(({column}) => originalSheet.attachmentColumns?.includes(column))
              .map(column => ({...column, included: true})));
            setIncludeFieldOverride(setup.attachments.includeField);
          }
          if (settings.names) {
            const restoreNames = setup.manual ? setManualNames : setAutomaticNames;
            restoreNames(Object.fromEntries(settings.names.map(name => [previewRowKey({...name, caseId: '', name: ''}), name.stem])));
          }
        } else if (originalSheet.attachmentColumns && settings.attachmentColumns?.length) {
          setAttachmentChoices(settings.attachmentColumns.filter(({column}) => originalSheet.attachmentColumns?.includes(column))
            .map(column => ({...column, included: true})));
        }
      }
      const incomplete = !settings.folder || [settings.compress, settings.compressionMode, settings.keepOriginal, settings.convertTo, settings.allowLargeFiles].some(value => value === undefined);
      setRestoreNotice(!settings.links && !workbook ? `Saved settings restored. The original source ${settings.source ? `(${settings.source}) ` : ''}is unavailable or has changed.`
        : !settings.links && !settings.setup ? 'Saved settings restored. This older batch did not record its full filename and column setup.'
        : incomplete ? 'Saved settings restored. Settings that varied by file use the form defaults.' : 'Saved settings restored.');
    } catch (reason) {
      if (!signal.aborted) {
        setPendingRestore(batch);
        setRestoreNotice((reason as Error).message);
      }
    } finally {
      if (!signal.aborted) setRestoring(false);
    }
  }

  useEffect(() => {
    if (!showProfiles) return;
    const dialog = profileDialog.current;
    dialog?.showModal();
    const controller = new AbortController();
    setLoadingProfiles(true);
    void downloadProfiles(controller.signal).then(setProfiles).catch(reason => {
      if (!controller.signal.aborted) setProfileError((reason as Error).message);
    }).finally(() => {
      if (!controller.signal.aborted) setLoadingProfiles(false);
    });
    return () => {
      controller.abort();
      dialog?.close();
    };
  }, [showProfiles]);

  function openProfiles() {
    setSelectedProfile(appliedProfile);
    setConfirmProfileDelete(false);
    setProfileName('');
    setProfileFolder(folder);
    setProfileNotice('');
    setProfileError('');
    setShowProfiles(true);
  }

  function applyProfile() {
    const profile = profiles.find(item => item.name === selectedProfile);
    if (!profile || !sheet) return;
    setProfileError('');
    setProfileNotice('');
    try {
      const setup = remapProfile(profile, sheet);
      const parts = setup.pattern.parts.map((part, index) => ({...part, id: 'profile-' + index}));
      const preset = (Object.keys(separatorValues) as Array<keyof typeof separatorValues>)
        .find(key => separatorValues[key] === setup.pattern.separator);
      resetPreview();
      setMapping(setup.mapping);
      setCustom(setup.manual);
      if (setup.manual) setManualParts(parts);
      else setAutoParts(parts);
      setSeparatorPreset(preset ?? 'custom');
      setCustomSeparator(preset ? '' : setup.pattern.separator);
      setGroupColumns(setup.groupColumns ?? []);
      setAttachmentChoices((setup.attachments?.columns ?? []).filter(({column}) => sheet.attachmentColumns?.includes(column))
        .map(column => ({...column, included: true})));
      setIncludeFieldOverride(setup.attachments?.includeField);
      setFolder(profile.folder);
      setCompress(profile.compress);
      setCompressionMode(profile.compressionMode);
      setKeepOriginal(profile.keepOriginal);
      setConvertTo(profile.convertTo ?? undefined);
      setAllowLargeFiles(profile.allowLargeFiles);
      setAppliedProfile(profile.name);
      setShowProfiles(false);
    } catch (reason) {
      setProfileError((reason as Error).message);
    }
  }

  async function storeProfile() {
    if (!sheet || !profileName.trim() || !mapped || invalidSeparator || disabled || loadingProfiles || profileBusy || confirmProfileDelete) return;
    setProfileBusy(true);
    setProfileError('');
    setProfileNotice('');
    const profile: DownloadProfile = {name: profileName.trim(), headers: sheet.headers,
      setup: {mapping, manual: custom, pattern, groupColumns, attachments},
      folder: profileFolder, compress, compressionMode, keepOriginal, convertTo, allowLargeFiles};
    try {
      await saveDownloadProfile(profile);
      setProfiles(current => [...current, profile].sort((left, right) => left.name.localeCompare(right.name)));
      setSelectedProfile(profile.name);
      setProfileName('');
      setProfileNotice('Saved ' + profile.name + '.');
    } catch (reason) {
      setProfileError((reason as Error).message);
    } finally {
      setProfileBusy(false);
    }
  }

  async function removeProfile() {
    setProfileBusy(true);
    setProfileError('');
    setProfileNotice('');
    try {
      await deleteDownloadProfile(selectedProfile);
      setProfiles(current => current.filter(profile => profile.name !== selectedProfile));
      if (appliedProfile === selectedProfile) setAppliedProfile('');
      setSelectedProfile('');
      setConfirmProfileDelete(false);
      setProfileNotice('Profile deleted.');
    } catch (reason) {
      setProfileError((reason as Error).message);
    } finally {
      setProfileBusy(false);
    }
  }

  async function chooseProfileFolder() {
    const choose = desktopDownloads()?.choose_legal_download_folder;
    if (!choose) return;
    setPicking(true);
    setProfileError('');
    try {
      const path = await choose(profileFolder);
      if (path) setProfileFolder(path);
    } catch {
      setProfileError('Unable to open the folder picker. Try again.');
    } finally {
      setPicking(false);
    }
  }

  function changeAttachmentChoices(next: AttachmentColumnChoice[]) {
    setAttachmentChoices(next);
    const active = new Set(next.filter(choice => choice.included).map(choice => choice.column));
    if (!active.size) {
      setPreviewRows([]);
      setSelectionChoices(new Map());
    }
    setManualParts(current => current.some(part => part.kind === 'column' && active.has(part.column))
      ? current.filter(part => part.kind !== 'column' || !active.has(part.column)) : current);
    setGroupColumns(current => current.filter(column => !active.has(column)));
  }

  async function openSpreadsheet(load: (signal: AbortSignal) => Promise<SpreadsheetDetails>) {
    inspection.current?.abort();
    const controller = new AbortController();
    inspection.current = controller;
    resetPreview();
    setAppliedProfile('');
    setSource(undefined);
    setSheets([]);
    setBusy(true);
    try {
      const result = await load(controller.signal);
      if (controller.signal.aborted) return;
      const {id, name, displayName, importedAt, origin, fingerprint} = result;
      const opened = {id, name, displayName, importedAt, origin, fingerprint};
      setSource(opened);
      setImported(current => current.some(item => item.id === id) ? current : [opened, ...current]);
      setImportedError(false);
      setSheets(result.sheets);
      setSheetIndex(result.sheets.length === 1 ? 0 : undefined);
      if (result.sheets.length === 1) applySheet(result.sheets[0]);
    } catch (reason) {
      if (!controller.signal.aborted) setError(String((reason as Error).message));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function importFile(file: File) {
    if (!/\.(xlsx|csv)$/i.test(file.name)) {
      setError('Choose an Excel workbook (.xlsx) or CSV file.');
      return;
    }
    void openSpreadsheet(signal => inspectDownloads(file, signal));
  }

  function changeInputMode(mode: 'spreadsheet' | 'links') {
    if (mode === inputMode) return;
    inspection.current?.abort();
    resetPreview();
    setInputMode(mode);
  }

  async function reviewLinks() {
    if (!pastedLinks.trim()) return;
    inspection.current?.abort();
    const controller = new AbortController();
    inspection.current = controller;
    resetPreview();
    setBusy(true);
    try {
      const result = await previewPastedLinks(pastedLinks, controller.signal);
      if (!controller.signal.aborted) acceptPreview(result.rows);
    } catch (reason) {
      if (!controller.signal.aborted) setError((reason as Error).message);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function dropSpreadsheet(event: DragEvent<HTMLElement>) {
    if (!event.dataTransfer.types.includes('Files')) return;
    event.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    if (disabled) return;
    if (event.dataTransfer.files.length !== 1) {
      setError('Import one spreadsheet at a time.');
      return;
    }
    importFile(event.dataTransfer.files[0]);
  }

  async function downloadSelected() {
    const choose = desktopDownloads()?.choose_legal_download_folder;
    if (!choose || disabled || busy || pendingStems.size || renamePreview.invalid || !selectedRows.length || (direct && pasteSetupProblem) || (!direct && (!source || !sheet || !mapped || invalidSeparator || error))) return;
    setPicking(true);
    setSaveError('');
    let path: string | null;
    try {
      path = await choose(folder);
    } catch {
      setSaveError('Unable to open the folder picker. Try again.');
      return;
    } finally {
      setPicking(false);
    }
    if (!path) return;
    setMessage('');
    const batch = selectedRows.map(item => {
      const {row, caseId, name, url, filenameStem, groupFolder, attachmentColumn, attachmentField, fieldScoped} = item;
      const nameOverridden = !editableFilename && nameOverrides[previewRowKey(item)] !== undefined;
      return {row, caseId, name, url, filenameStem, groupFolder, attachmentColumn, attachmentField, fieldScoped,
        ...(nameOverridden && {nameOverridden}),
        attachmentLabel: attachmentColumn === undefined ? undefined : attachmentLabels.get(attachmentColumn)?.slice(0, 32_767)};
    });
    const queuedKeys = new Set(batch.map(previewRowKey));
    const skipped = rows.filter(row => !queuedKeys.has(previewRowKey(row))).map(item => ({
      row: item.row, caseId: item.caseId.slice(0, 1024), attachmentField: ((item.attachmentColumn === undefined ? undefined : attachmentLabels.get(item.attachmentColumn)) ?? item.attachmentField ?? '').slice(0, 32_767),
      filename: item.filename, reason: item.error.slice(0, 1024) ||
        (!canQueue(item) ? 'Filename required' : item.alreadyDownloaded ? 'Already downloaded' : 'Not selected'),
    }));
    if (await onQueue(path, batch, {source: inputMode === 'links' ? 'Pasted URLs' : displayName(source!), sheet: inputMode === 'links' ? '' : sheet!.name,
      sourceFingerprint: inputMode === 'links' ? undefined : source?.fingerprint,
      sourceOrigin: inputMode === 'spreadsheet' ? source?.origin : undefined,
      pasteSetup: direct ? pasteSetup : undefined,
      skipped,
      importSetup: !direct && sourceId ? {sourceId, mapping, manual: custom, pattern, groupColumns, attachments} : undefined,
      ...(compress ? {compress, keepOriginal, compressionMode} : {}), ...(convertTo ? {convertTo, keepOriginal} : {}),
      ...(allowLargeFiles ? {allowLargeFiles: true} : {})})) {
      setFolder(path);
      setSelectionChoices(current => {
        const next = new Map(current);
        batch.forEach(row => next.set(previewRowKey(row), false));
        return next;
      });
      setMessage(`${batch.length.toLocaleString()} ${batch.length === 1 ? 'file added' : 'files added'} to the download queue.`);
      focusQueueAfterSubmit.current = true;
      setPreviewCollapsed(true);
    }
  }

  const effectiveFilters = useMemo(() => skippedOnly ? {...filters, [reviewStatusKey]: ['Skipped']} : filters, [filters, skippedOnly]);
  const filtered = useMemo(() => filterDownloadRows(duplicatesOnly ? rows.filter(row => row.duplicate) : rows, filterFields, effectiveFilters),
    [rows, filterFields, effectiveFilters, duplicatesOnly]);
  const activeFilters = Object.keys(effectiveFilters).length + Number(duplicatesOnly);
  const selectionDescription = direct ? '' : activeFilters ? 'Selection covers matching files across the sheet.' : 'Selection covers the entire sheet.';
  const matchingFiles = useMemo(() => filtered.filter(canQueue), [filtered, canQueue]);
  const selectedRows = useMemo(() => matchingFiles.filter(isSelected), [matchingFiles, isSelected]);
  const ready = useMemo(() => matchingFiles.filter(row => !row.alreadyDownloaded), [matchingFiles]);
  const issues = useMemo(() => {
    const {[reviewStatusKey]: _review, ...otherFilters} = filters;
    return filterDownloadRows(rows, filterFields, otherFilters).filter(row => downloadReviewStatus(row, editableFilename) === 'Skipped').length;
  }, [rows, filterFields, filters, editableFilename]);
  const matchedRecords = useMemo(() => {
    if (!groupedPreview) return [];
    const records = new Map<number, {record: PreviewRow; files: Map<number, PreviewRow>}>();
    for (const file of filtered) {
      if (file.attachmentColumn === undefined) continue;
      let record = records.get(file.row);
      if (!record) {
        record = {record: file, files: new Map()};
        records.set(file.row, record);
      }
      record.files.set(file.attachmentColumn, file);
    }
    return [...records.values()];
  }, [filtered, groupedPreview]);
  const unfilteredFields = useMemo(() => {
    const keys = new Set<string>();
    if (groupedPreview) for (const file of rows) keys.add(file.row + ':' + file.attachmentColumn);
    return keys;
  }, [groupedPreview, rows]);
  const previewCount = groupedPreview ? matchedRecords.length : filtered.length;
  const currentPage = Math.min(page, Math.max(0, Math.ceil(previewCount / pageSize) - 1));
  const visibleRecords = matchedRecords.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  const visible = groupedPreview ? visibleRecords.flatMap(record => [...record.files.values()])
    : filtered.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  const preferredSample = (sampleChoice && (sampleChoice.acrossPages || visible.some(row => previewRowKey(row) === sampleChoice.key))
    ? selectedRows.find(row => previewRowKey(row) === sampleChoice.key) : undefined)
    ?? visible.find(row => canQueue(row) && selected.has(previewRowKey(row))) ?? selectedRows[0];
  const sampleRows = selectedRows.slice(0, 100);
  const sampleKeys = new Set(sampleRows.map(previewRowKey));
  for (const row of [...visible, ...(preferredSample ? [preferredSample] : [])]) {
    const key = previewRowKey(row);
    if (canQueue(row) && selected.has(key) && !sampleKeys.has(key)) {sampleRows.push(row); sampleKeys.add(key);}
  }
  const hasPreviewName = (row: PreviewRow) => canQueue(row) && Boolean(row.filename);
  const exampleRow = (custom && !showBulkRename ? filtered.find(row => previewRowKey(row) === editedNameKey && hasPreviewName(row)) : undefined)
    ?? (preferredSample && hasPreviewName(preferredSample) ? preferredSample : visible.find(hasPreviewName) ?? filtered.find(hasPreviewName));
  const exampleRowsByField = new Map<number, PreviewRow>();
  if (attachmentFields.length) {
    for (const row of filtered) {
      if (row.attachmentColumn === undefined || !hasPreviewName(row)) continue;
      const previous = exampleRowsByField.get(row.attachmentColumn);
      const selectedForRename = showBulkRename && selected.has(previewRowKey(row));
      const previousSelected = showBulkRename && previous && selected.has(previewRowKey(previous));
      if (!previous || (selectedForRename === previousSelected ? row.row === exampleRow?.row : selectedForRename)) {
        exampleRowsByField.set(row.attachmentColumn, row);
      }
    }
  }
  const renamePreview = useMemo(() => previewBulkRename(bulkRenameDraft ? selectedRows : [], bulkRenameDraft ?? initialBulkRename, editedFilenameStem),
    [selectedRows, bulkRenameDraft]);
  const pendingStems = useMemo(() => new Map<string, string>(renamePreview.invalid ? [] : renamePreview.changes.map(({key, stem}) => [key, stem])),
    [renamePreview]);
  function examplePath(row: PreviewRow) {
    const extension = (compress || convertTo) ? measurements[measurementKey(row.url, compress, compressionMode, convertTo, allowLargeFiles)]?.outputExtension : undefined;
    const pendingStem = pendingStems.get(previewRowKey(row));
    const name = pendingStem === undefined ? previewFilename(row, extension) : pendingStem + (extension ?? row.extension ?? '');
    return row.groupFolder ? row.groupFolder.replaceAll('/', '\\') + '\\' + name : name;
  }
  const previewUnavailable = !direct && (!mapped || invalidSeparator || Boolean(error));
  const bulkRenameDisabled = !selectedRows.length || disabled || busy || previewUnavailable;
  const bulkRenamePanel = bulkRenameDraft && <LegalDownloadBulkRename
    count={selectedRows.length} draft={bulkRenameDraft} preview={renamePreview} showExamples={direct}
    disabled={bulkRenameDisabled} notice={renameNotice} onChange={setBulkRenameDraft}
    filenameFiltered={Boolean(filters['preview:filename']?.length)}
    onClose={() => {
      setBulkRenameDraft(undefined);
      (direct ? pastedBulkRenameButton : bulkRenameButton).current?.focus();
    }} onApply={() => {
      if (bulkRenameDisabled) return;
      const overrides = Object.fromEntries(pendingStems);
      function withoutRenamedNames(current: Record<string, string>) {
        return Object.fromEntries(Object.entries(current).filter(([key]) => !pendingStems.has(key)));
      }
      setManualNames(withoutRenamedNames);
      setAutomaticNames(withoutRenamedNames);
      setBulkNames(current => ({...current, ...overrides}));
      setDraft(undefined);
      const count = pendingStems.size;
      setRenameNotice(`Renamed ${count.toLocaleString()} ${count === 1 ? 'file' : 'files'}.`);
      setBulkRenameDraft(undefined);
      (direct ? pastedBulkRenameButton : bulkRenameButton).current?.focus();
    }}/>;
  const matchingRepeats = matchingFiles.filter(row => row.alreadyDownloaded);
  const showingRepeats = isReviewFilter('Already downloaded');
  const bulkFiles = showingRepeats ? matchingRepeats : ready;
  const bulkSelected = bulkFiles.filter(isSelected).length;
  const allBulkSelected = bulkFiles.length > 0 && bulkSelected === bulkFiles.length && selectedRows.length === bulkSelected;
  const bulkLabel = showingRepeats ? 'Select all repeat downloads' : 'Select all ready';

  function changeFilters(next: DownloadFilters) {
    setFilters(next);
    setMessage('');
    setPage(0);
  }

  function isReviewFilter(status: string) {
    return effectiveFilters[reviewStatusKey]?.length === 1 && effectiveFilters[reviewStatusKey][0] === status;
  }

  function selectRows(items: PreviewRow[], checked: boolean, clearRepeats = false) {
    setMessage('');
    setSelectionChoices(current => {
      const next = new Map(current);
      if (clearRepeats) matchingRepeats.forEach(row => next.set(previewRowKey(row), false));
      for (const row of items) {
        next.set(previewRowKey(row), checked);
      }
      return next;
    });
  }

  function fieldContext(item: PreviewRow) {
    if (!groupedPreview || item.attachmentColumn === undefined) return '';
    const label = attachmentLabels.get(item.attachmentColumn) || item.attachmentField || 'attachment';
    return ' (' + label + ', column ' + (item.attachmentColumn + 1) + ')';
  }

  function recordCaseLink(item: PreviewRow) {
    const id = caseIdentifier(item.caseId);
    if (standalone) return id ? <bdi>{id}</bdi> : null;
    return <AttachmentCaseLink value={id} onClick={() => onCase({id, rows: rows.filter(candidate => caseIdentifier(candidate.caseId) === id).map(candidate => ({
      row: candidate.row, name: candidate.name, filename: candidate.filename,
      attachmentLabel: candidate.attachmentColumn === undefined ? candidate.attachmentField : attachmentLabels.get(candidate.attachmentColumn) || candidate.attachmentField,
      detail: candidate.error || candidate.warning || (candidate.alreadyDownloaded ? 'Already downloaded' : 'Ready'),
    }))})}/>;
  }

  function fileCheckbox(item: PreviewRow) {
    const key = previewRowKey(item);
    const eligible = canQueue(item);
    return <input type="checkbox" aria-label={`Select ${inputMode === 'links' ? 'link' : 'spreadsheet row'} ${item.row}${fieldContext(item)}`} disabled={!eligible || disabled || busy || previewUnavailable} checked={eligible && selected.has(key)} onChange={event => {
      const checked = event.target.checked;
      setMessage('');
      if (checked) setSampleChoice({key, acrossPages: false});
      setSelectionChoices(current => new Map(current).set(key, checked));
    }}/>;
  }

  function fileReview(item: PreviewRow) {
    const eligible = canQueue(item);
    const detail = item.error || (!eligible ? 'Enter a filename' : item.alreadyDownloaded ? 'Already downloaded' : 'Ready');
    return <>{eligible ? <span className={`ld-status ${item.alreadyDownloaded ? '' : 'ld-status-completed'}`}>{detail}</span> : <span className="ld-preview-issue ld-error-text"><CircleAlert aria-hidden="true"/>{detail}</span>}{item.warning && <div className="ld-item-message">{item.warning}</div>}</>;
  }

  function fileName(item: PreviewRow) {
    const key = previewRowKey(item);
    const hasOverride = nameOverrides[key] !== undefined;
    const measured = item.error ? undefined : measurements[measurementKey(item.url, compress, compressionMode, convertTo, allowLargeFiles)];
    const difference = measured ? measured.originalBytes - measured.savedBytes : 0;
    const percentage = measured?.originalBytes ? Math.round(Math.abs(difference) * 1000 / measured.originalBytes) / 10 : 0;
    const sizeChange = difference ? `${percentage || '<0.1'}% ${difference > 0 ? 'smaller' : 'larger'}` : 'Same size';
    const renderedExtension = (compress || convertTo) ? measured?.outputExtension : undefined;
    const filename = previewFilename(item, renderedExtension);
    const link = attachmentPreviewUrl(item.url);
    const sourceExtension = item.extension || measured?.outputExtension;
    const format = link && attachmentPreviewFormat(link, sourceExtension);
    const PreviewIcon = isAttachmentArchive(format) ? FileArchive : format ? FileText : ImageIcon;
    const field = item.attachmentColumn === undefined ? item.attachmentField : attachmentLabels.get(item.attachmentColumn) || item.attachmentField;
    return <div className="ld-preview-file">
      {!groupedPreview && <span className="ld-preview-mobile-case">{recordCaseLink(item)}</span>}
      {editableFilename && !item.error ? <label className="ld-preview-name"><input type="text" aria-label={`Filename for ${direct ? 'link' : 'spreadsheet row'} ${item.row}${fieldContext(item)}`}
        value={(draft?.key === key ? draft.value : item.filenameStem) ?? ''} placeholder="Enter filename" maxLength={105}
        disabled={disabled || busy || previewUnavailable} onChange={event => {
          const value = event.target.value;
          const stem = editedFilenameStem(value, renderedExtension || item.extension);
          setDraft({key, value});
          setNameOverrides(current => ({...current, [key]: stem}));
          if (!direct) setEditedNameKey(key);
          if (stem && !item.filenameStem && !item.alreadyDownloaded) setSelectionChoices(current => new Map(current).set(key, true));
          setMessage('');
        }} onBlur={() => setDraft(undefined)}/>
        {(renderedExtension || item.extension) && <bdi>{renderedExtension || item.extension}</bdi>}
      </label> : <bdi className="ld-preview-filename" title={filename || undefined}>{filename || (!groupedPreview && [item.caseId, item.name].filter(Boolean).join(' \u00b7 '))}</bdi>}
      {hasOverride && <button className="soft ld-reset-name" type="button" disabled={disabled || busy || previewUnavailable}
        aria-label={`Reset filename for ${direct ? 'link' : 'spreadsheet row'} ${item.row}${fieldContext(item)} to pattern`} onClick={() => {
          setNameOverrides(current => {
            const next = {...current};
            delete next[key];
            return next;
          });
          if (bulkNames[key] !== undefined) setBulkNames(current => {
            const next = {...current};
            delete next[key];
            return next;
          });
          setEditedNameKey(undefined);
        }}>Reset to pattern</button>}
      <div className="ld-preview-file-details">
      {!groupedPreview && field && <bdi className="ld-preview-link" title={field}>{field}</bdi>}
      {link && <div className="ld-preview-link-actions">
        <button type="button" className="soft ld-preview-url" aria-label={'Copy URL for row ' + item.row + fieldContext(item)} title="Copy attachment URL"
          onClick={event => void copy(item.url, event.currentTarget, 'Attachment URL copied')}><Copy aria-hidden="true"/>Copy URL</button>
        <button type="button" className="soft ld-preview-url ld-preview-open" aria-label={'Preview attachment for row ' + item.row + fieldContext(item)} title="Preview attachment"
          onClick={() => setAttachmentPreview({url: link, filename: item.filename || undefined, extension: sourceExtension})}><PreviewIcon aria-hidden="true"/></button>
      </div>}
      {direct && !link && <bdi className="ld-preview-link" title={item.url}>{item.url}</bdi>}
      {groupedPreview && fileReview(item)}
      </div>
      {item.groupFolder && <div className="ld-preview-folder" title={item.groupFolder}><FolderOpen aria-hidden="true"/><bdi className="ld-preview-link ld-preview-group" aria-label={`Folder ${item.groupFolder}`}>{item.groupFolder}</bdi></div>}
      {(compress || convertTo) && measured && <span className="ld-preview-size" aria-label={`Original ${formatDownloadSize(measured.originalBytes)}, output ${formatDownloadSize(measured.savedBytes)}`}>{formatDownloadSize(measured.originalBytes)} <span aria-hidden="true">→</span> {formatDownloadSize(measured.savedBytes)} <span className="ld-preview-size-change">{sizeChange}</span></span>}
    </div>;
  }

  const selectAllFiles = <RowSelectionCheckbox label="Select all matching files across pages" total={matchingFiles.length}
    selectedCount={selectedRows.length} disabled={!matchingFiles.length || disabled || busy || previewUnavailable}
    onChange={checked => selectRows(matchingFiles, checked)}/>;

  const sheetControl = <AppSelect label="Sheet" icon={Files} value={sheetIndex === undefined ? '' : String(sheetIndex)} options={sheetOptions} preserveOrder disabled={disabled} onChange={value => {
    if (!value) return;
    const next = Number(value);
    if (next === sheetIndex) return;
    resetPreview();
    setSheetIndex(next);
    applySheet(sheets[next], custom);
  }}/>;
  const mappingControls = <>
    <div className="ld-mapping">
      {sheets.length === 1 && sheetControl}
      {fields.filter(field => !supportsAttachmentColumns || field.key !== 'url').map(({key, label, icon}) => <AppSelect key={key} label={custom && key !== 'url' ? `${label} (optional)` : label} ariaLabel={label} icon={icon} value={mapping[key] === null ? '' : String(mapping[key])} options={columnOptions.filter(([value]) => value === '' ||
        ((key === 'name' || value !== String(beneficiaryNameColumn)) && (!supportsAttachmentColumns || !attachmentIndexes.has(Number(value)))))} preserveOrder searchable disabled={disabled} onChange={value => {
        const next = value === '' ? null : Number(value);
        if (next === mapping[key]) return;
        resetPreview(true);
        setMapping(current => ({...current, [key]: next}));
        if (key === 'url' && next !== null) {
          setManualParts(current => current.filter(part => part.kind !== 'column' || part.column !== next));
          setGroupColumns(current => current.filter(column => column !== next));
        }
      }}/>)}
    </div>
    {linkedName && <p className="ld-note">Names are matched by Case ID from the current Beneficiaries source.</p>}
    {!mapped && <p className="ld-note ld-mapping-note" role="status">{linkedName && mapping.caseId === null ? 'Choose a Case ID column to match beneficiary names.' : supportsAttachmentColumns && !attachmentIndexes.size ? 'Select at least one attachment column.' : custom ? (supportsAttachmentColumns ? 'Use different columns for each mapped field.' : 'Choose a URL column and use different columns for each mapped field.') : 'Choose a different column for each required field.'}</p>}
  </>;

  const startSessionButton = <button type="button" className="soft ld-new-session" disabled={disabled || (!queueCount && !hasDraft && !direct)} onClick={onStartNewSession}><Plus aria-hidden="true"/>Start new session</button>;
  const downloadBlocker = picking ? 'Finish choosing a save folder.'
    : restoring || busy || queueBusy ? 'Wait for the current operation to finish.'
    : !direct && !source ? 'Upload or choose a spreadsheet to preview its attachments.'
    : !direct && !sheet ? 'Choose the sheet that contains your attachments.'
    : error ? 'Resolve the preview error above before downloading.'
    : direct && pasteSetupProblem ? pasteSetupProblem
    : direct && !rows.length ? 'Paste attachment URLs, then select Review links.'
    : !direct && invalidSeparator ? 'Choose a valid filename separator.'
    : !direct && !mapped ? 'Choose the attachment and naming columns to prepare the preview.'
    : pendingStems.size || renamePreview.invalid ? 'Apply or close Bulk Rename to confirm the filenames.'
    : !rows.some(canQueue) ? 'The preview has no ready files. Check the skipped rows and correct their links or filenames.'
    : !selectedRows.length ? 'Select at least one ready file in the preview.'
    : !desktopReady ? 'Open the Windows app to choose a save folder and start downloading.' : '';
  const downloadControl = <div className="ld-submit-scope">
    <button type="button" className="primary ld-queue-submit" aria-describedby={downloadBlocker ? 'ld-download-blocker' : selectionDescription ? 'ld-download-range-description' : undefined}
      onClick={() => void downloadSelected()} disabled={Boolean(downloadBlocker)}>
      {picking ? <><span className="button-spinner"/>Choosing folder…</> : <><Download aria-hidden="true"/>{selectedRows.length ? `Download ${selectedRows.length.toLocaleString()} ${selectedRows.length === 1 ? 'file' : 'files'}` : 'Download files'}</>}
    </button>
    {downloadBlocker ? <span id="ld-download-blocker" className="ld-download-blocker" role="status">{downloadBlocker}</span>
      : selectionDescription && <span id="ld-download-range-description">{selectionDescription}</span>}
  </div>;
  return <div className="ld-import-panel">
    <section className="glass ld-panel ld-source-panel" aria-labelledby="ld-import-title">
    <header className="ld-panel-heading ld-source-heading">
      <h2 id="ld-import-title">Import files</h2>
      {queueCount > 0 && <div className="ld-actions">
        <button type="button" className="soft ld-queue-link" onClick={() => onShowQueue()}><List aria-hidden="true"/>View queue <span>{queueCount.toLocaleString()}</span></button>
      </div>}
    </header>
    {(restoring || restoreNotice) && <p className="ld-note" role="status">{restoring ? 'Restoring saved settings…' : restoreNotice}</p>}
    {pendingRestore && <p className="ld-note">
      <button type="button" className="soft" disabled={disabled} onClick={() => void restoreSettings(pendingRestore)}>Restore saved settings</button>{' '}
      <bdi>{pendingRestore.source}</bdi>
    </p>}
    {recoverableBatch && <div className="ld-resume-batch">
      <div><strong>Resume your last session?</strong><p>{recoverableBatch.sourceOrigin === 'workspace' && <>Data source · </>}<bdi>{recoverableBatch.source || 'Source unavailable'}</bdi>{recoverableBatch.sheet && <> · Sheet <bdi>{recoverableBatch.sheet}</bdi></>} · {recoverableBatch.resumable.toLocaleString()} unfinished {recoverableBatch.resumable === 1 ? 'file' : 'files'}.</p></div>
      <div className="ld-actions">
        <button type="button" className="soft" onClick={onShowPaused}><List aria-hidden="true"/>View paused downloads</button>
        <button type="button" className="primary" disabled={disabled} onClick={async () => {
          if (await onResumeBatch(recoverableBatch.id)) {setSessionChoiceMade(true); onShowQueue(!standalone);}
        }}>Resume downloads</button>
      </div>
    </div>}
    <div className="ld-source-controls">
      <div className="ld-source-modes" role="group" aria-label="Attachment source">
        <button type="button" className="soft" aria-pressed={inputMode === 'spreadsheet'} disabled={disabled} onClick={() => changeInputMode('spreadsheet')}><FileSpreadsheet aria-hidden="true"/>Spreadsheet</button>
        <button type="button" className="soft" aria-pressed={inputMode === 'links'} disabled={disabled} onClick={() => changeInputMode('links')}><Link2 aria-hidden="true"/>Paste URLs</button>
      </div>
      {startSessionButton}
    </div>
    {inputMode === 'links' ? <><form className="ld-paste-links" onSubmit={event => {event.preventDefault(); void reviewLinks();}}>
      <label>Attachment URLs<textarea value={pastedLinks} rows={5} placeholder="https://example.com/attachment.pdf" maxLength={8 * 1024 * 1024} disabled={disabled} onChange={event => {
        inspection.current?.abort(); resetPreview(); setPastedLinks(event.target.value);
      }}/></label>
        <p className="ld-paste-help">Paste one link per line. Files without a name get an editable name like Attachment 001.</p>
      <details className="ld-paste-settings">
        <summary><span className="ld-paste-settings-icon"><SlidersHorizontal aria-hidden="true"/></span><span>More settings</span><ChevronDown className="ld-paste-settings-chevron" aria-hidden="true"/></summary>
        <div className="ld-paste-settings-body">
          <div className="ld-paste-setting">
            <AppSelect label="Group files" icon={FolderOpen} value={grouping} options={pasteGroupOptions} preserveOrder disabled={disabled || busy}
              onChange={value => setPasteSetup(current => ({...current, grouping: value as PasteSetup['grouping']}))}/>
            {grouping === 'custom' && <label className="ld-paste-field">Subfolder name
              <input type="text" value={subfolder} maxLength={100} placeholder="Case attachments" disabled={disabled || busy}
                aria-invalid={invalidSubfolder} aria-describedby={invalidSubfolder ? 'ld-paste-folder-error' : undefined}
                onChange={event => setPasteSetup(current => ({...current, subfolder: event.target.value}))}/>
              {invalidSubfolder && <small id="ld-paste-folder-error" className="ld-paste-setting-warning">Enter a valid folder name.</small>}
            </label>}
          </div>
          <div className="ld-paste-setting">
            <AppSelect label="Filename pattern" icon={FileText} value={naming} options={pasteNameOptions} preserveOrder disabled={disabled || busy}
              onChange={value => setPasteSetup(current => ({...current, naming: value as PasteSetup['naming']}))}/>
            {naming === 'sequence' && <div className="ld-paste-name-detail">
              <label className="ld-paste-field">Filename prefix
                <input type="text" value={prefix} maxLength={80} placeholder="Attachment" disabled={disabled || busy}
                  aria-invalid={invalidPrefix} aria-describedby="ld-paste-name-example"
                  onChange={event => setPasteSetup(current => ({...current, prefix: event.target.value}))}/>
              </label>
              <div id="ld-paste-name-example" className="ld-paste-name-example">
                {cleanPrefix ? <><span>Example filename</span><bdi>{cleanPrefix}-001.pdf</bdi></>
                  : <small className="ld-paste-setting-warning">Enter a filename prefix.</small>}
              </div>
            </div>}
          </div>
          <label className="ld-paste-duplicates">
            <span className="ld-paste-settings-icon"><Copy aria-hidden="true"/></span>
            <span className="ld-paste-duplicates-copy">Skip duplicate links<small id="ld-paste-duplicates-help">Keep the first occurrence of each exact URL.</small></span>
            <input type="checkbox" aria-label="Skip duplicate links" aria-describedby="ld-paste-duplicates-help" checked={skipDuplicates} disabled={disabled || busy} onChange={event => {
              setPasteSetup(current => ({...current, skipDuplicates: event.target.checked})); setPage(0);
            }}/>
          </label>
        </div>
      </details>
      <div className="ld-paste-review">
        {duplicateCount > 0 && <span role="status">{duplicateCount.toLocaleString()} {duplicateCount === 1 ? 'duplicate link' : 'duplicate links'} {skipDuplicates ? 'skipped' : 'included'}</span>}
        {rows.length > 0 && <button ref={pastedBulkRenameButton} type="button" className="soft" aria-expanded={showBulkRename}
          aria-controls={showBulkRename ? 'ld-bulk-rename' : undefined} disabled={disabled || busy}
          onClick={() => setBulkRenameDraft(current => current ? undefined : initialBulkRename)}><Pencil aria-hidden="true"/>Bulk rename</button>}
        <button type="submit" className="primary" disabled={disabled || busy || !pastedLinks.trim()}><ListChecks aria-hidden="true"/>Review links</button>
      </div>
    </form>
    {bulkRenamePanel}
    {!showBulkRename && renameNotice && <p className="ld-note" role="status">{renameNotice}</p>}
    </> : <>
    <input ref={chooser} hidden type="file" aria-label="Import download spreadsheet" accept=".xlsx,.csv" onChange={event => {
      const next = event.target.files?.[0];
      event.target.value = '';
      if (next) importFile(next);
    }}/>
    <div className={`ld-source-grid${source ? ' has-source' : ''}`}>
    <div className={`ld-upload${source ? ' has-file' : ''}${sheet ? ' has-profile-action' : ''}${dragging ? ' is-dragging' : ''}`} onDragEnter={event => {
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();
      dragDepth.current += 1;
      if (!disabled) setDragging(true);
    }} onDragOver={event => {
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = disabled ? 'none' : 'copy';
    }} onDragLeave={event => {
      if (!event.dataTransfer.types.includes('Files')) return;
      dragDepth.current = Math.max(0, dragDepth.current - 1);
      if (!dragDepth.current) setDragging(false);
    }} onDrop={dropSpreadsheet}>
      <button type="button" className="ld-upload-trigger" aria-label="Upload spreadsheet" aria-describedby="ld-upload-details" disabled={disabled} onClick={() => chooser.current?.click()}>
        <span className="ld-upload-icon">{source ? <FileSpreadsheet aria-hidden="true"/> : <Upload aria-hidden="true"/>}</span>
        <span className="ld-upload-copy" id="ld-upload-details">
          <strong>{source ? <bdi>{displayName(source)}</bdi> : 'Drop an Excel or CSV file here'}</strong>
          <span>{source ? `${sheets.length} ${sheets.length === 1 ? 'sheet' : 'sheets'}` : '.xlsx or .csv'}</span>
          {appliedProfile && <span className="ld-applied-profile" role="status">Applied profile <bdi>{appliedProfile}</bdi></span>}
        </span>
        <span className="ld-upload-action" aria-hidden="true">Upload spreadsheet</span>
      </button>
      {sheet && <button type="button" className="soft ld-profiles-trigger" aria-haspopup="dialog" aria-expanded={showProfiles}
        disabled={disabled} onClick={openProfiles}><Bookmark aria-hidden="true"/>Profiles</button>}
    </div>
    <div className="ld-source-pickers">
      <div className="ld-source-picker">
        <AppSelect label="Imported spreadsheets" ariaLabel="Choose imported spreadsheet" icon={History} value={source?.origin !== 'workspace' ? sourceId ?? '' : ''}
          options={[[ '', loadingImported ? 'Loading spreadsheets…' : importedError ? 'Unable to load imported files' : savedOptions.length ? 'Choose an imported spreadsheet' : 'No imported spreadsheets yet'], ...savedOptions]}
          searchable preserveOrder disabled={disabled || loadingImported || !savedOptions.length} onChange={id => {
            if (id && id !== source?.id) void openSpreadsheet(signal => selectImportedSpreadsheet(id, signal));
          }}/>
      </div>
      {!standalone && <div className="ld-source-picker">
        <AppSelect label="Import from data source" icon={Database} value={source?.origin === 'workspace' ? source.id : ''}
          options={[[ '', loadingImported ? 'Loading datasets…' : importedError ? 'Unable to load datasets' : workspaceOptions.length ? 'Choose a dataset' : 'No data source loaded'], ...workspaceOptions]}
          searchable preserveOrder disabled={disabled || loadingImported || !workspaceOptions.length} onChange={id => {
            if (id && id !== sourceId) void openSpreadsheet(signal => selectImportedSpreadsheet(id, signal));
          }}/>
      </div>}
    </div>
    </div>
    {source && sheets.length > 1 && <div className="ld-source-sheet">{sheetControl}</div>}
    {source && sheet && attachments && <LegalAttachmentColumns headers={sheet.headers} detectedColumns={sheet.attachmentColumns ?? []} choices={attachmentChoices}
      includeField={attachments.includeField} reservedColumns={assigned} disabled={disabled}
      onChange={changeAttachmentChoices} onIncludeFieldChange={setIncludeFieldOverride}/>}
    {showProfiles && source && sheet && <dialog ref={profileDialog} className="glass ld-profiles-dialog" aria-labelledby="ld-profiles-title"
      onCancel={event => {event.preventDefault(); if (!picking && !profileBusy) setShowProfiles(false);}}>
      <div className="ld-profiles-content">
        <header className="ld-profiles-heading">
          <span className="ld-folder-icon"><Bookmark aria-hidden="true"/></span>
          <div><h2 id="ld-profiles-title">Download profiles</h2><bdi>{displayName(source)}</bdi></div>
          <button type="button" className="soft ld-profiles-close" aria-label="Close profiles" autoFocus disabled={picking || profileBusy}
            onClick={() => setShowProfiles(false)}><X aria-hidden="true"/></button>
        </header>
        <section className="ld-profile-section" aria-labelledby="ld-profile-use">
          <h3 id="ld-profile-use">Use a saved profile</h3>
          {profiles.length ? <>
            <AppSelect label="Profile" placeholder="Choose a profile" value={selectedProfile}
              options={profiles.map(({name}): [string, string] => [name, name])}
              searchable preserveOrder disabled={disabled || loadingProfiles || profileBusy || confirmProfileDelete}
              onChange={name => {setSelectedProfile(name); setProfileError(''); setProfileNotice('');}}/>
            {confirmProfileDelete ? <div className="ld-profile-delete">
              <p>Delete <strong><bdi>{selectedProfile}</bdi></strong>?</p>
              <div className="ld-profile-actions">
                <button type="button" className="soft" disabled={profileBusy} onClick={() => setConfirmProfileDelete(false)}>Cancel</button>
                <button type="button" className="soft ld-profile-danger" disabled={profileBusy} onClick={() => void removeProfile()}>Delete profile</button>
              </div>
            </div> : <div className="ld-profile-actions">
              <button type="button" className="soft ld-profile-delete-trigger" disabled={!selectedProfile || disabled || loadingProfiles || profileBusy}
                onClick={() => {setConfirmProfileDelete(true); setProfileNotice(''); setProfileError('');}}><Trash2 aria-hidden="true"/>Delete</button>
              <button type="button" className="primary" disabled={!selectedProfile || disabled || busy || loadingProfiles || profileBusy} onClick={applyProfile}>Apply profile</button>
            </div>}
          </> : <p className="ld-note">{loadingProfiles ? 'Loading profiles' : profileError ? 'Profiles are unavailable.' : 'No saved profiles yet.'}</p>}
        </section>
        <form className="ld-profile-section" aria-labelledby="ld-profile-save" onSubmit={event => {event.preventDefault(); void storeProfile();}}>
          <h3 id="ld-profile-save">Save this setup</h3>
          <label className="ld-rename-field">Profile name
            <input value={profileName} maxLength={100} placeholder="e.g. Case documents"
              disabled={disabled || profileBusy || confirmProfileDelete} onChange={event => setProfileName(event.target.value)}/>
          </label>
          <div className="ld-profile-destination">
            <div><strong>Destination folder</strong><bdi>{profileFolder || 'Optional'}</bdi></div>
            <button type="button" className="soft" title={desktopReady ? undefined : 'Available in the Windows app'}
              disabled={!desktopReady || disabled || profileBusy || confirmProfileDelete} onClick={() => void chooseProfileFolder()}>
              <FolderOpen aria-hidden="true"/>{profileFolder ? 'Change' : 'Choose'}
            </button>
            {profileFolder && <button type="button" className="soft" aria-label="Clear destination folder"
              disabled={disabled || profileBusy || confirmProfileDelete} onClick={() => setProfileFolder('')}><X aria-hidden="true"/></button>}
          </div>
          <div className="ld-profile-actions">
            {(!mapped || invalidSeparator) && <p className="ld-note">Complete the spreadsheet setup before saving.</p>}
            <button type="submit" className="primary" disabled={!profileName.trim() || !mapped || invalidSeparator || disabled || loadingProfiles || profileBusy || confirmProfileDelete}>Save profile</button>
          </div>
        </form>
        {profileNotice && <p className="ld-note" role="status">{profileNotice}</p>}
        {profileError && <p className="ld-error" role="alert">{profileError}</p>}
      </div>
    </dialog>}
    {source && sheet && <div className="ld-configuration">
      <section className="ld-filename-config" aria-labelledby="ld-filename-title">
        <h3 id="ld-filename-title">Filename</h3>
        <div className="ld-naming-modes" role="group" aria-label="Filename options">
          <button type="button" className="ld-naming-option" aria-pressed={!showBulkRename && !custom} disabled={disabled} onClick={() => {
            setBulkRenameDraft(undefined);
            if (custom) {setDraft(undefined); setEditedNameKey(undefined); setCustom(false);}
          }}><span className="ld-naming-mode-icon"><WandSparkles aria-hidden="true"/></span><span className="ld-naming-mode-copy"><strong>Automatic</strong><small>Use Case ID and Name</small></span><CheckCircle2 className="ld-naming-mode-check" aria-hidden="true"/></button>
          <button type="button" className="ld-naming-option" aria-pressed={!showBulkRename && custom} disabled={disabled} onClick={() => {
            setBulkRenameDraft(undefined);
            if (!custom) setCustom(true);
          }}><span className="ld-naming-mode-icon"><Pencil aria-hidden="true"/></span><span className="ld-naming-mode-copy"><strong>Manual</strong><small>Choose columns or type names</small></span><CheckCircle2 className="ld-naming-mode-check" aria-hidden="true"/></button>
          <button ref={bulkRenameButton} type="button" className="ld-naming-option" aria-pressed={showBulkRename}
            aria-controls={showBulkRename ? 'ld-bulk-rename' : undefined} disabled={disabled} onClick={() => setBulkRenameDraft(current => current ?? initialBulkRename)}>
            <span className="ld-naming-mode-icon"><Files aria-hidden="true"/></span>
            <span className="ld-naming-mode-copy"><strong>Bulk rename</strong><small>{selectedRows.length ? 'Rename selected files' : 'Select files in File preview'}</small></span>
            <CheckCircle2 className="ld-naming-mode-check" aria-hidden="true"/>
          </button>
        </div>
        {!custom && <section className="ld-mapping-card" aria-labelledby="ld-mapping-title">
          <h3 id="ld-mapping-title">Match spreadsheet columns</h3>
          <p className="ld-config-description">{supportsAttachmentColumns ? 'Match Case ID and Name to your spreadsheet.' : 'Match the URL, Case ID, and Name to your spreadsheet.'}</p>
          {mappingControls}
        </section>}
        {custom && !mapped && <div className="ld-manual-source"><h3>Set attachment source</h3>{mappingControls}</div>}
        {bulkRenamePanel}
        {!showBulkRename && renameNotice && <p className="ld-note" role="status">{renameNotice}</p>}
        {(!showBulkRename || invalidSeparator) && <LegalDownloadNaming key={JSON.stringify([source.id, sheetIndex, custom])}
          parts={namingParts} onPartsChange={custom ? setManualParts : setAutoParts}
          manual={custom} columnOptions={availableFilenameColumns} headers={sheet.headers} disabled={disabled}
          attachmentField={attachments?.columns.length ? {included: attachments.includeField, onChange: setIncludeFieldOverride} : undefined}
          separatorPreset={separatorPreset} onSeparatorPresetChange={setSeparatorPreset}
          customSeparator={customSeparator} onCustomSeparatorChange={setCustomSeparator} invalidSeparator={invalidSeparator}/>}
        <LegalDownloadFolders headers={folderHeaders} columns={groupColumns} disabled={disabled} onChange={setGroupColumns}/>
      </section>
      <div className="ld-filename-example" role="status" aria-label="Filename preview">
        <div className="ld-filename-example-title">
          <span className="ld-filename-preview-icon"><FileText aria-hidden="true"/></span>
          <strong>Filename preview</strong>
          {!attachmentFields.length && exampleRow && <small>Row {exampleRow.row.toLocaleString()}</small>}
        </div>
        <div className="ld-filename-example-body">
          {!previewUnavailable && !busy && attachmentFields.length > 0 ? <ul className="ld-filename-examples">
            {attachmentFields.map(({column, label}) => {
              const row = exampleRowsByField.get(column);
              return <li key={column}>
                <div className="ld-filename-example-heading"><span>{label}</span>{row && <small>Row {row.row.toLocaleString()}</small>}</div>
                {row ? <bdi dir="ltr">{examplePath(row)}</bdi> : <span>No filename available</span>}
              </li>;
            })}
          </ul> : !previewUnavailable && !busy && exampleRow ? <bdi dir="ltr">{examplePath(exampleRow)}</bdi>
            : <span>{!mapped ? 'Match the required columns to see a filename.' : busy ? 'Preparing filename preview…' : invalidSeparator ? 'Choose a valid separator to see the preview.' : custom && rows.length ? 'Type a name in the file table to see it here.' : 'A filename will appear when an attachment is ready.'}</span>}
        </div>
      </div>
    </div>}
    {!busy && !error && !invalidSeparator && source && sheet && mapped && !rows.length && <p className="ld-note">This sheet has no rows with an attachment URL.</p>}
    </>}
    {busy && (direct || !rows.length) && <p className="ld-note" role="status"><span className="button-spinner"/> {inputMode === 'links' ? 'Reviewing links…' : source && sheet ? 'Preparing file preview…' : 'Reading spreadsheet…'}</p>}
    {error && <p className="ld-error" role="alert">{error}</p>}
    </section>
    {!!rows.length && <section className="glass legal-table-card ld-preview-card" aria-labelledby="ld-preview-title">
      <header className="legal-card-heading ld-preview-toolbar">
        <div><h3 id="ld-preview-title">File preview</h3><p>{previewCollapsed ? <span>{rows.length.toLocaleString()} files in preview</span> : <>
          <strong><CheckCircle2 aria-hidden="true"/>{ready.length.toLocaleString()} ready</strong><span>{selectedRows.length.toLocaleString()} selected{!direct ? ' across the sheet' : ''}</span>
        </>}</p></div>
        {previewCollapsed ? <button type="button" className="soft ld-preview-collapse" aria-expanded="false" aria-controls="ld-preview-content" onClick={() => setPreviewCollapsed(false)}><ChevronDown aria-hidden="true"/>Expand preview</button> : <>
        <div className="ld-actions">
          {(bulkFiles.length > 0 || (!showingRepeats && selectedRows.length > 0)) && <button className={`${allBulkSelected ? 'soft' : 'primary'} ld-preview-select`} type="button" disabled={disabled} onClick={() => selectRows(bulkFiles, !allBulkSelected, !showingRepeats)}>
            <ListChecks aria-hidden="true"/>{allBulkSelected ? (showingRepeats ? 'Deselect repeat downloads' : 'Deselect ready') : bulkLabel}
          </button>}
          {activeFilters > 0 && <button className="soft" type="button" onClick={() => {setSkippedOnly(false); setDuplicatesOnly(false); changeFilters({});}}><AnimatedActionIcon type="reset"/>Reset filters</button>}
          {duplicateCount > 0 && <button type="button" className="soft ld-skipped-toggle" aria-pressed={duplicatesOnly}
            onClick={() => {setDuplicatesOnly(value => !value); setSkippedOnly(false); changeFilters({});}}><Copy aria-hidden="true"/>Duplicates <b>{duplicateCount.toLocaleString()}</b></button>}
          {(issues > 0 || skippedOnly) && <button className="soft ld-skipped-toggle" type="button" aria-pressed={skippedOnly} onClick={() => {setSkippedOnly(value => !value); setDuplicatesOnly(false); setPage(0);}}><CircleAlert aria-hidden="true"/>Skipped <b>{issues.toLocaleString()}</b></button>}
        </div>
        <div className="ld-preview-navigation">
          <button className="soft case-filter-button ld-preview-filter" type="button" ref={filterButton} aria-expanded={showFilters} aria-label={activeFilters ? `Filters (${activeFilters} active)` : 'Filters'} disabled={disabled} onClick={() => setShowFilters(true)}>
            <AnimatedActionIcon type="filters"/>Filters{activeFilters > 0 && <b aria-hidden="true">{activeFilters}</b>}
          </button>
          <div className="indicator-total-block detention-table-total ld-preview-total" aria-live="polite">
            <strong>{filtered.length.toLocaleString()}</strong><span>{groupedPreview ? (activeFilters ? 'Matching files' : 'Files') : activeFilters ? 'Matching' : 'Total'}</span>
          </div>
          {previewCount > pageSize && <Pager compact jump={pageCount(previewCount, pageSize) > 10} page={currentPage + 1} total={previewCount} pageSize={pageSize} onChange={next => setPage(next - 1)}/>}
          <button type="button" className="soft ld-preview-collapse" aria-expanded="true" aria-controls="ld-preview-content" aria-label="Minimize preview" title="Minimize preview" onClick={() => setPreviewCollapsed(true)}><ChevronUp aria-hidden="true"/></button>
        </div>
        </>}
      </header>
      <div id="ld-preview-content" hidden={previewCollapsed}>
      {!previewCollapsed && <>
      {visible.length ? <div className={'legal-table-wrap ld-preview-wrap' + (groupedPreview ? ' ld-grouped-preview-wrap' : '')} tabIndex={0} aria-label={inputMode === 'links' ? 'Link preview' : 'Spreadsheet preview'}>
        {groupedPreview ? <ValueTable className="ld-preview-table ld-grouped-preview" role="table" style={{'--ld-attachment-columns': attachmentFields.length} as CSSProperties}>
          <thead role="rowgroup"><tr role="row">
            <th role="columnheader" scope="col" className="ld-record-heading no-sort">{selectAllFiles}<span>Row</span></th>
            {attachmentFields.map(({column, label}) => <th role="columnheader" scope="col" className="ld-attachment-heading no-sort" key={column}><bdi>{label}</bdi></th>)}
          </tr></thead>
          <tbody role="rowgroup">{visibleRecords.map(({record, files}) => {
            const row = record.row;
            const selectable = [...files.values()].filter(canQueue);
            return <tr role="row" key={row}>
              <th role="rowheader" scope="row" className="ld-record-context no-sort">
                <div className="ld-record-selection">
                  <RowSelectionCheckbox label={'Select all files for row ' + row} total={selectable.length}
                    selectedCount={selectable.filter(file => selected.has(previewRowKey(file))).length}
                    disabled={!selectable.length || disabled || busy || previewUnavailable}
                    onChange={checked => {
                      if (checked && selectable[0]) setSampleChoice({key: previewRowKey(selectable[0]), acrossPages: false});
                      selectRows(selectable, checked);
                    }}/>
                  <div><span>Row {row.toLocaleString()}</span>{recordCaseLink(record)}{record.name && <bdi>{record.name}</bdi>}</div>
                </div>
              </th>
              {attachmentFields.map(({column, label}) => {
                const file = files.get(column);
                const hiddenByFilters = !file && unfilteredFields.has(row + ':' + column);
                return <td role="cell" key={column} className="ld-attachment-cell" data-empty={!file && !hiddenByFilters || undefined}>
                  <div className="ld-attachment-cell-content">
                    <bdi className="ld-stacked-field">{label}</bdi>
                    {file ? <>{selectable.length > 1 && fileCheckbox(file)}<div className="ld-attachment-file">{fileName(file)}</div></>
                      : <span className="ld-attachment-empty">{hiddenByFilters ? 'Hidden by filters' : 'No attachment'}</span>}
                  </div>
                </td>;
              })}
            </tr>;
          })}</tbody>
        </ValueTable> : <ValueTable className={'ld-preview-table' + (direct ? ' is-direct' : '')}><thead><tr>
          <th scope="col" title="Select all matching files across pages">{selectAllFiles}</th>
          {['Row', 'Case ID', 'Name', 'Filename', 'Review'].map(label => <th key={label} scope="col" className="no-sort">{label}</th>)}
        </tr></thead>
          <tbody>{visible.map(item => <tr key={previewRowKey(item)}>
            <td>{fileCheckbox(item)}</td><td>{item.row}</td><td>{recordCaseLink(item)}</td><td><bdi>{item.name}</bdi></td>
            <td>{fileName(item)}</td><td>{fileReview(item)}</td>
          </tr>)}</tbody>
        </ValueTable>}
      </div> : <div className="ld-preview-empty"><TableState>No attachments match these filters.</TableState><button className="soft" type="button" onClick={() => {setSkippedOnly(false); setDuplicatesOnly(false); changeFilters({});}}>Reset filters</button></div>}
      {matchingRepeats.length > 0 && <p className="ld-note">{showingRepeats ? 'Select the files you want to download again. Choosing the same folder keeps existing files and saves a new copy.' : 'The table checkbox includes previously downloaded files. Use Select all ready to select only new files.'}</p>}
      {visible.some(item => canQueue(item) && !item.extension && !measurements[measurementKey(item.url, compress, compressionMode, convertTo, allowLargeFiles)]?.outputExtension) && <p className="ld-note">Missing file extensions are detected during download.</p>}
      </>}
      </div>
    </section>}
    {copyNotification}
    {attachmentPreview && <LegalAttachmentViewer {...attachmentPreview} onClose={() => setAttachmentPreview(undefined)}/>}
    {showFilters && createPortal(<LegalDownloadFilterDrawer rows={rows} fields={filterFields} filters={effectiveFilters} columns={sourceColumns} onLoadColumn={loadSourceColumn} onChange={next => {
      if (skippedOnly && next[reviewStatusKey] === effectiveFilters[reviewStatusKey]) {
        const previousReview = filters[reviewStatusKey];
        if (previousReview) next[reviewStatusKey] = previousReview;
        else delete next[reviewStatusKey];
      } else setSkippedOnly(false);
      changeFilters(next);
    }} onClose={() => {
      setShowFilters(false);
      filterButton.current?.focus({preventScroll: true});
    }}/>, filterButton.current?.closest('.legal-shell') ?? document.body)}
    {(rows.length > 0 || settingsRestored) && <section className="glass ld-panel ld-save-panel" aria-labelledby="ld-save-title">
      <h2 id="ld-save-title">Save attachments</h2>
      <label className="ld-large-file-option"><input type="checkbox" checked={allowLargeFiles} disabled={disabled} onChange={event => setAllowLargeFiles(event.target.checked)}/>Allow attachments over 50 MB</label>
      <LegalDownloadCompression disabled={disabled} rows={sampleRows} sample={preferredSample} attachmentLabels={attachmentLabels}
        onSampleChange={row => setSampleChoice({key: previewRowKey(row), acrossPages: true})}
        enabled={compress} keepOriginal={keepOriginal} allowLargeFiles={allowLargeFiles} mode={compressionMode} target={convertTo} measurements={measurements}
        onEnabled={setCompress} onKeepOriginal={setKeepOriginal} onMode={setCompressionMode} onTarget={setConvertTo}
        onMeasure={onMeasure}/>
      <div className="ld-destination">
      <div className="ld-folder"><span className="ld-folder-icon"><FolderOpen aria-hidden="true"/></span><div>
        <strong>{folder ? 'Last save location' : 'Save location'}</strong>
        {folder ? <bdi title={folder}>{folder}</bdi> : <span>{desktopReady ? 'Choose a folder when you download.' : 'Open the Windows app to choose a download folder.'}</span>}
      </div></div>
      {downloadControl}
      </div>
      {saveError && <p className="ld-error" role="alert">{saveError}</p>}
      {message && <div className="ld-import-success">
        <span role="status"><CheckCircle2 aria-hidden="true"/>{message}</span>
        <div className="ld-actions">
          <button type="button" className="soft" onClick={() => onShowQueue()}>View queue</button>
        </div>
      </div>}
    </section>}
  </div>;
}

