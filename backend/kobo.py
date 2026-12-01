"""XLSForm ingestion and respondent-based analysis, shared by all Kobo outputs."""
from __future__ import annotations

import csv
import ast
import io
import json
import math
import os
import re
import sqlite3
import statistics
import unicodedata
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

import openpyxl
from pydantic import BaseModel, Field, field_validator, model_validator

from .kobo_measures import Calculation
from .kobo_geography import GeographyConfig
from .kobo_indicators import IndicatorDefinition
from .file_security import validate_xlsx_archive
from .kobo_percentages import apply_display_percentages


class KoboFilter(BaseModel):
    field: str
    kind: Literal['category', 'number', 'date'] = 'category'
    values: list[str] = Field(default_factory=list)
    minimum: float | str | None = None
    maximum: float | str | None = None
    months: list[str] = Field(default_factory=list)
    excludeSelected: bool = False

    @field_validator('months')
    @classmethod
    def validate_months(cls, values):
        for value in values:
            if not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', value):
                raise ValueError('Months must use YYYY-MM format.')
            date.fromisoformat(value + '-01')
        return sorted(set(values), reverse=True)

    @model_validator(mode='after')
    def validate_bounds(self):
        if self.months and self.kind != 'date': raise ValueError('Month selections require a date filter.')
        if self.excludeSelected and self.kind != 'category': raise ValueError('Excluding selections requires a category filter.')
        if self.kind == 'category': return self
        bounds = []
        for value in [self.minimum, self.maximum]:
            if value is None: bounds.append(None); continue
            try:
                parsed = float(value) if self.kind == 'number' else date.fromisoformat(str(value))
                if isinstance(parsed, float) and not math.isfinite(parsed): raise ValueError()
                bounds.append(parsed)
            except (ValueError, TypeError) as exc: raise ValueError(f'Invalid {self.kind} filter bound.') from exc
        if all(v is not None for v in bounds) and bounds[0] > bounds[1]: raise ValueError('Filter minimum must not exceed its maximum.')
        return self


ChartFont = Literal[
    'Helvetica Neue', 'Aptos', 'Arial', 'Arial Narrow', 'Calibri', 'Cambria', 'Century Gothic', 'Consolas', 'Courier New',
    'Garamond', 'Georgia', 'Palatino Linotype', 'Segoe UI', 'Tahoma', 'Times New Roman', 'Trebuchet MS', 'Verdana'
]


class ChartTableOptions(BaseModel):
    visible: bool = False
    valueLabel: str = Field('', max_length=80)
    hideValueLabel: bool = False
    values: Literal['count', 'percent', 'both'] = 'count'
    totals: bool = False
    density: Literal['compact', 'standard'] = 'standard'
    limit: Literal[0, 10, 20, 50] = 20


class ChartAppearance(BaseModel):
    title: str = Field('', max_length=200)
    titleBold: bool = False
    titleItalic: bool = False
    titleUnderline: bool = False
    titleAlign: Literal['left', 'center', 'right'] = 'center'
    titleFont: Literal['inherit', ChartFont] = 'inherit'
    titleSize: int = Field(32, ge=0, le=48)
    titleSpacing: Literal['compact', 'standard', 'roomy'] | Annotated[float, Field(strict=True, ge=0, le=36)] = 9.0
    titleColor: str = Field('', pattern=r'^$|^#[0-9a-fA-F]{6}$')
    valueAxis: Literal['show', 'hide'] = 'show'
    horizontalAxisLine: Literal['show', 'hide'] = 'show'
    verticalAxisLine: Literal['show', 'hide'] = 'show'
    categoryLabels: Literal['wrap', 'truncate', 'rotate'] = 'wrap'
    categoryLabelSize: Literal[0, 8, 9, 10, 11, 12, 13, 14, 15, 16, 18, 20, 22, 24, 26, 28] = 0
    categoryLabelLines: Literal[0, 1, 2, 3, 4, 5] = 0
    metric: Literal['auto', 'count', 'percent'] = 'auto'
    labels: Literal['auto', 'hidden', 'count', 'percent', 'both'] = 'auto'
    labelPosition: Literal['inside', 'outside', 'center', 'callout'] = 'outside'
    zeroPercentLabels: Literal['show', 'hide'] = 'show'
    legend: Literal['auto', 'hidden', 'top', 'bottom', 'left', 'right'] = 'auto'
    legendAlign: Literal['left', 'center', 'right'] = 'left'
    legendVerticalAlign: Literal['top', 'middle', 'bottom'] = 'top'
    barCornerRadius: int = Field(0, ge=0, le=24)
    switchAxes: bool = False
    chartTable: ChartTableOptions = Field(default_factory=ChartTableOptions)
    barWidth: Literal['narrow', 'medium', 'standard', 'custom'] = 'standard'
    customBarWidth: int = Field(80, ge=10, le=100)
    barSpacing: Literal['auto', 'custom'] = 'auto'
    customBarSpacing: int = Field(50, ge=0, le=100)
    barHeightMode: Literal['auto', 'custom'] | None = None
    barHeight: int = Field(100, ge=25, le=100)
    chartWidthMode: Literal['auto', 'compact', 'narrow', 'medium', 'wide', 'extra-wide', 'custom'] = 'auto'
    chartWidth: int = Field(640, ge=360, le=1600)
    answerSpacing: Literal['compact', 'standard', 'spacious'] = 'standard'
    fontFamily: ChartFont = 'Helvetica Neue'
    fontSize: int = Field(0, ge=0, le=36)
    height: Literal[0, 320, 420, 560, 720] = 0
    customHeight: int = Field(0, ge=0, le=1600)
    grid: Literal['auto', 'show', 'hide'] = 'auto'
    bars: Literal['group', 'stack'] = 'group'

    @model_validator(mode='before')
    @classmethod
    def migrate_axis_lines(cls, value):
        if not isinstance(value, dict):
            return value
        previous = value.get('valueAxisLine', value.get('valueAxis', 'show'))
        return {'horizontalAxisLine': previous, 'verticalAxisLine': previous, **value}

    @field_validator('fontSize')
    @classmethod
    def valid_answer_size(cls, value):
        if 0 < value < 8:
            raise ValueError('Answer size must be at least 8 pixels.')
        return value

    @field_validator('customHeight')
    @classmethod
    def valid_custom_height(cls, value):
        if 0 < value < 240:
            raise ValueError('Custom chart height must be at least 240 pixels.')
        return value

    @field_validator('labelPosition', mode='before')
    @classmethod
    def migrate_label_position(cls, value):
        return 'outside' if value == 'auto' else value


class PivotSort(BaseModel):
    id: str
    label: str
    metric: Literal['answer', 'count', 'percent']
    series: list[str] | None = None
    direction: Literal['asc', 'desc']


class PivotColumnSort(BaseModel):
    answer: str | None = None
    metric: Literal['name', 'count', 'percent']
    direction: Literal['asc', 'desc']


class QuestionSettings(BaseModel):
    connectionSource: Literal['automatic', 'manual'] = 'automatic'
    connectionRules: dict[str, Any] | None = None
    connectedPercentageMode: Literal['adjust', 'keep-original'] | None = None
    connectedAnswerScope: Literal['all', 'visible'] = 'all'
    additiveAnswerScope: Literal['all', 'visible'] | None = None

    @field_validator('connectionRules')
    @classmethod
    def valid_connection_rules(cls, value):
        from .kobo_connection_rules import validate_tree
        return validate_tree(value)

    percentageBase: Literal['question', 'parent'] = 'question'
    percentageParent: str = ''
    pivotSort: PivotSort | None = None
    pivotColumnSort: PivotColumnSort | None = None
    hiddenPivotColumns: list[str] = Field(default_factory=list)
    hiddenColumnPercentageScope: Literal['all', 'visible'] = 'all'
    filterMode: Literal['page', 'own', 'additional'] = 'page'
    ownFilters: list[KoboFilter] = Field(default_factory=list)
    answerFilters: list[KoboFilter] = Field(default_factory=list, max_length=100)
    hiddenAnswers: list[str] = Field(default_factory=list)
    hiddenAnswerPercentageMode: Literal['adjust', 'keep-original'] = 'adjust'
    chartTopN: int | None = Field(None, ge=1, le=1000000)
    chartOther: bool = False
    percentageMode: Literal['legacy-respondents', 'grand-total', 'column-total', 'row-total', 'breakdown-group', 'visible-selections'] = 'legacy-respondents'
    percentageGroupLevel: int = Field(1, ge=1, le=3)
    calculation: Calculation | None = None
    answerShareQuestion: str = ''
    answerShareAnswer: str = ''
    answerStackMode: Literal['count', 'percent'] | None = None
    appearance: ChartAppearance = Field(default_factory=ChartAppearance)
    palette: Literal['Balanced', 'Blue', 'Teal', 'Warm', 'Solid blue', 'Ocean', 'Botanical', 'Jewel', 'Contrast', 'Navy', 'Cobalt', 'Steel Blue', 'Glacier Blue', 'Coastal', 'Earth Tones', 'Orchard'] | None = None
    chart: Literal['bar', 'column', 'pie', 'donut', 'line', 'histogram', 'heatmap'] | None = None
    colors: dict[str, str] = Field(default_factory=dict)
    pointColors: dict[str, str] = Field(default_factory=dict)
    allBarsColor: str | None = Field(default=None, pattern=r'^#[0-9a-fA-F]{6}$')
    bins: int = Field(10, ge=1, le=100)
    numericMode: Literal['auto', 'bins', 'values'] = 'auto'
    dateUnit: Literal['day', 'month', 'year'] = 'month'
    trendDateField: str = ''
    trendUnit: Literal['day', 'month', 'year'] = 'month'
    breakdown: str = ''
    breakdowns: list[str] = Field(default_factory=list, max_length=3)
    breakdownDisplay: Literal['count', 'percent', 'both'] = 'both'
    answerSort: Literal['form', 'count-desc', 'count-asc', 'label-asc', 'label-desc'] = 'count-desc'

    @field_validator('pointColors')
    @classmethod
    def validate_point_colors(cls, value):
        for key, color in value.items():
            try: parts = json.loads(key)
            except (ValueError, TypeError): raise ValueError('Invalid chart mark identifier.')
            if not (isinstance(parts, list) and len(parts) == 3 and isinstance(parts[0], list)
                    and all(isinstance(field, str) for field in parts[0])
                    and (parts[1] is None or isinstance(parts[1], str)) and isinstance(parts[2], str)):
                raise ValueError('Invalid chart mark identifier.')
            if not re.fullmatch(r'#[0-9a-fA-F]{6}', color): raise ValueError('Chart colors must use #RRGGBB format.')
        return value

    @field_validator('colors')
    @classmethod
    def validate_colors(cls, value):
        if any(not re.fullmatch(r'#[0-9a-fA-F]{6}', color) for color in value.values()): raise ValueError('Chart colors must use #RRGGBB format.')
        return value


class AnalysisViewSettings(BaseModel):
    percentageDefault: Literal['legacy-respondents', 'grand-total', 'column-total', 'row-total', 'breakdown-group'] | None = None
    language: Literal['en', 'ar'] = 'en'
    filters: list[KoboFilter] = Field(default_factory=list)
    filterFields: list[str] = Field(default_factory=list)
    dateFilterModes: dict[str, Literal['range', 'month', 'both']] = Field(default_factory=dict)
    hidden: list[str] = Field(default_factory=list)
    metadata: bool = False
    hideBlanks: bool = True
    hideZero: bool = True
    hideEmpty: bool = True
    percentageDecimals: Literal[0, 1, 2] = 0
    questionSort: Literal['form', 'name-asc', 'name-desc', 'answered-desc', 'answered-asc'] = 'form'
    questions: dict[str, QuestionSettings] = Field(default_factory=dict)
    viewMode: Literal['charts', 'table'] = 'charts'


class SavedAnalysisView(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=160)
    description: str = Field('', max_length=2000)
    snapshot: AnalysisViewSettings
    updatedAt: str = Field('', max_length=60)
    reviewIssues: list[str] = Field(default_factory=list)
    questionKinds: dict[str, str] = Field(default_factory=dict)

    @field_validator('name')
    @classmethod
    def meaningful_name(cls, value):
        if not value.strip(): raise ValueError('Enter a saved view name.')
        return value.strip()


class AssistantAnalysisRecipe(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=180)
    field: str = Field(min_length=1, max_length=500)
    breakdowns: list[str] = Field(default_factory=list, max_length=5)
    hiddenAnswers: list[str] = Field(default_factory=list, max_length=200)
    filters: list[KoboFilter] = Field(default_factory=list, max_length=100)
    filterMode: Literal['page', 'own', 'additional'] = 'page'
    ownFilters: list[KoboFilter] = Field(default_factory=list, max_length=100)
    dateFilterModes: dict[str, Literal['range', 'month', 'both']] = Field(default_factory=dict)
    compare: bool = False


class ReportAnalysis(AssistantAnalysisRecipe):
    view: Literal['pivot', 'chart']


class WorkspaceReport(BaseModel):
    title: str = Field('', max_length=300)
    findings: str = Field('', max_length=30000)
    methodology: str = Field('', max_length=30000)
    recommendations: str = Field('', max_length=30000)
    questions: list[str] = Field(default_factory=list, max_length=500)
    assistantResults: list[ReportAnalysis] = Field(default_factory=list, max_length=30)


class KoboSettings(AnalysisViewSettings):
    version: int = 1
    excelGroups: list[str] | None = None
    indicators: list[IndicatorDefinition] = Field(default_factory=list, max_length=100)
    savedViews: list[SavedAnalysisView] = Field(default_factory=list, max_length=100)
    activeViewId: str = ''
    dashboardQuestions: list[str] = Field(default_factory=list, max_length=500)
    geographyField: str = ''
    geographyConfigs: dict[str, GeographyConfig] = Field(default_factory=dict)
    report: WorkspaceReport = Field(default_factory=WorkspaceReport)

    @model_validator(mode='after')
    def unique_saved_views(self):
        if len({v.id for v in self.savedViews}) != len(self.savedViews): raise ValueError('Saved view identifiers must be unique.')
        if len({v.name.casefold() for v in self.savedViews}) != len(self.savedViews): raise ValueError('Each saved view must have a different name.')
        if self.activeViewId and not any(v.id == self.activeViewId for v in self.savedViews): raise ValueError('Active saved view no longer exists.')
        return self

    @field_validator('indicators')
    @classmethod
    def unique_indicator_ids(cls, value):
        if len({item.id for item in value}) != len(value): raise ValueError('Indicator identifiers must be unique.')
        return value


def new_project_settings(form: dict, records=None) -> KoboSettings:
    """Initialize new projects only; stored and explicitly supplied settings keep their colors."""
    from .kobo_connections import form_question_index
    questions = form_question_index(form)
    distinct = {q['id']: set() for q in form['questions'] if q['kind'] == 'text'}
    large_text = set()
    for record in records or []:
        if not distinct: break
        for qid, value in record.get('values', {}).items():
            if qid not in distinct or missing(value): continue
            distinct[qid].add(str(value))
            if len(distinct[qid]) > 100:
                large_text.add(qid)
                del distinct[qid]  # Stop retaining/counting answers once the threshold is known.
    hidden = [q['id'] for q in form['questions'] if q['identifying'] or q['id'] in large_text]
    return KoboSettings(language='en', filterFields=[q['id'] for q in form['questions'] if q.get('addedFromData') and q['id'] not in hidden], hidden=hidden,
                        questions={q['id']: QuestionSettings(percentageMode=default_question_percentage_mode(q), palette='Blue', answerSort='form' if q['kind'] == 'date' else 'count-desc') for q in questions.values()})


def default_question_percentage_mode(question):
    return 'legacy-respondents' if question.get('relevant') or question.get('inheritedRelevant') else 'grand-total'


def norm(value: Any) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', str(value or '')).strip()).casefold()


def scalar(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def missing(value: Any) -> bool:
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


def labels(record: dict) -> dict[str, str]:
    result = {}
    for key, value in record.items():
        if not value or not key or not str(key).startswith('label'):
            continue
        if key == 'label': result['default'] = str(value)
        elif re.search(r'(\(ar\)|::ar$|arabic|العربية)', key, re.I): result['ar'] = str(value)
        elif re.search(r'(\(en\)|::en$|english)', key, re.I): result['en'] = str(value)
        else: result.setdefault('default', str(value))
    return result


def label(item: dict, language: str) -> str:
    ls = item.get('labels', {})
    return ls.get(language) or ls.get('default') or ls.get('en') or ls.get('ar') or item.get('name') or item.get('id', '')


def parse_form(raw: bytes) -> dict:
    from .project_snapshot import decode
    snapshot = decode(raw, 'form')
    if snapshot is not None: return snapshot
    validate_xlsx_archive(raw)
    book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        if 'survey' not in book.sheetnames: raise ValueError('XLSForm requires a survey sheet.')
        def records(sheet):
            if sheet not in book.sheetnames: return []
            rows = book[sheet].iter_rows(values_only=True)
            header = [str(v).strip() if v is not None else '' for v in next(rows, [])]
            return [dict(zip(header, row)) for row in rows if any(v is not None for v in row)]
        choices = defaultdict(list)
        for row in records('choices'):
            if missing(row.get('list_name')) or missing(row.get('name')): continue
            choices[str(row['list_name'])].append({'name': str(row['name']), 'labels': labels(row), 'attributes': {k: scalar(v) for k, v in row.items() if k and not k.startswith('label')}})
        settings = next(iter(records('settings')), {})
        questions, groups, stack, warnings, identifiers, notes = [], [], [], [], set(), []
        metadata_types = {'start', 'end', 'today', 'deviceid', 'subscriberid', 'simserial', 'phonenumber', 'username', 'email', 'audit'}
        supported = {'text', 'integer', 'decimal', 'date', 'datetime', 'time', 'select_one', 'select_multiple', 'calculate', *metadata_types}
        for row in records('survey'):
            kind = str(row.get('type') or '').strip().replace('begin group', 'begin_group').replace('end group', 'end_group').replace('begin repeat', 'begin_repeat').replace('end repeat', 'end_repeat')
            if not kind: continue
            base = kind.split()[0]
            if base in {'end_group', 'end_repeat'}:
                if not stack or stack[-1]['repeat'] != (base == 'end_repeat'): raise ValueError('Unbalanced XLSForm group/repeat rows.')
                stack.pop(); continue
            name = str(row.get('name') or '').strip()
            if base == 'note' and not name:
                # Display-only instructions do not need a response field.
                continue
            if not name: raise ValueError(f'Form row of type {kind} has no question/group name.')
            path = '/'.join([g['name'] for g in stack] + [name])
            if path in identifiers: raise ValueError(f'Duplicate form path: {path}')
            identifiers.add(path)
            if base in {'begin_group', 'begin_repeat'}:
                group = {'id': path, 'name': name, 'labels': labels(row), 'parent': stack[-1]['id'] if stack else '', 'repeat': base == 'begin_repeat', 'order': len(groups)}
                group['relevant'] = str(row.get('relevant') or '')
                groups.append(group); stack.append(group); continue
            if base == 'note':
                notes.append({'id': path, 'name': name, 'labels': labels(row), 'group': stack[-1]['id'] if stack else ''}); continue
            if base not in supported:
                warnings.append(f'{path}: unsupported type {kind}; retained in source only.'); continue
            repeat = next((g['id'] for g in reversed(stack) if g['repeat']), '')
            choice_list = kind.split()[1] if base in {'select_one', 'select_multiple'} and len(kind.split()) > 1 else ''
            if choice_list and not choices[choice_list]: raise ValueError(f'{path}: choice list {choice_list} is missing or empty in choices.')
            numeric = base in {'integer', 'decimal'}
            q = {'id': path, 'name': name, 'type': base, 'kind': 'number' if numeric else 'date' if base in {'date', 'datetime', 'today', 'start', 'end'} else 'multiple' if base == 'select_multiple' else 'category' if base == 'select_one' else 'text', 'labels': labels(row), 'group': stack[-1]['id'] if stack else '', 'repeat': repeat, 'metadata': base in metadata_types or base == 'calculate', 'choices': choices[choice_list] if choice_list else [], 'order': len(questions), 'required': str(row['required']) if row.get('required') is not None else '', 'relevant': str(row.get('relevant') or ''), 'choiceFilter': str(row.get('choice_filter') or ''), 'identifying': base == 'text' and bool(re.search(r'(respondent.*name|name.*respondent|enumerator.*name|name.*enumerator|full.?name|phone|telephone|email|اسم.*(المستجيب|المستجوب)|name_of)', ' '.join([name, *labels(row).values()]), re.I))}
            q['relevanceMetadataVersion'] = 1
            q['inheritedRelevant'] = [{'source': g['id'], 'expression': g['relevant']} for g in stack if g.get('relevant')]
            questions.append(q)
        if stack: raise ValueError('XLSForm has an unclosed group or repeat.')
        default = str(settings.get('default_language') or 'English (en)')
        if 'settings' not in book.sheetnames: warnings.append('No settings sheet; English labels are the default.')
        return {'questions': questions, 'groups': groups, 'notes': notes, 'settings': {k: scalar(v) for k, v in settings.items() if k}, 'language': 'ar' if re.search(r'arabic|العربية|\(ar\)|^ar$', default, re.I) else 'en', 'warnings': warnings}
    finally: book.close()


def data_worksheets(raw: bytes, filename: str) -> list[str]:
    from .project_snapshot import decode
    snapshot = decode(raw, 'kobo')
    if snapshot is not None: return [s['name'] for s in snapshot]
    if not filename.lower().endswith('.xlsx'): raise ValueError('Choose an .xlsx response workbook.')
    validate_xlsx_archive(raw)
    book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        return [sheet.title for sheet in book.worksheets]
    finally: book.close()


def parse_data(raw: bytes, filename: str, worksheet: str = '') -> list[dict]:
    from .project_snapshot import decode
    snapshot = decode(raw, 'kobo')
    if snapshot is not None:
        if worksheet and worksheet not in [s['name'] for s in snapshot]: raise ValueError('Choose an available worksheet.')
        return [s for s in snapshot if not worksheet or s['name']==worksheet]
    if filename.lower().endswith('.csv'):
        if worksheet: raise ValueError('Worksheet selection is only available for Excel workbooks.')
        try: text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            try: text = raw.decode('utf-16')
            except UnicodeDecodeError as exc: raise ValueError('CSV must use UTF-8 or UTF-16 encoding.') from exc
        try: dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t')
        except csv.Error: dialect = csv.excel
        all_rows = list(csv.reader(io.StringIO(text), dialect))
        if not all_rows: raise ValueError('Data CSV is empty.')
        if any(len(row) > len(all_rows[0]) for row in all_rows[1:]): raise ValueError('CSV has rows wider than its header. Check quoting and delimiter.')
        return [{'name': 'submissions', 'headers': all_rows[0], 'rows': [row + [None] * (len(all_rows[0]) - len(row)) for row in all_rows[1:] if any(not missing(v) for v in row)]}]
    if not filename.lower().endswith('.xlsx'): raise ValueError('Data must be an .xlsx or .csv file.')
    validate_xlsx_archive(raw)
    book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        sheets = []
        if worksheet and worksheet not in [sheet.title for sheet in book.worksheets]:
            raise ValueError(f'The worksheet "{worksheet}" is not available in this workbook.')
        for sheet in ([book[worksheet]] if worksheet else book.worksheets):
            rows = sheet.iter_rows(values_only=True)
            header = next(rows, ())
            if not header or (worksheet and not any(not missing(v) for v in header)): continue
            sheets.append({'name': sheet.title, 'headers': [str(v) if v is not None else '' for v in header], 'rows': [[scalar(v) for v in row] for row in rows if any(not missing(v) for v in row)]})
        if worksheet and (not sheets or not sheets[0]['rows']):
            raise ValueError(f'The worksheet "{worksheet}" is empty. Choose a sheet with headers and response rows.')
        if not sheets: raise ValueError('Data workbook contains no header rows.')
        return sheets
    finally: book.close()


def aliases(q: dict) -> set[str]:
    return {norm(v) for v in [q['id'], q['name'], *q['labels'].values()] if v}


def propose_mapping(form: dict, sheets: list[dict]) -> tuple[list[dict], list[str]]:
    mappings, warnings = [], []
    form_groups = {g['id']: g for g in form['groups']}
    def question_aliases(q):
        result = aliases(q)
        chain = []; gid = q['group']
        while gid:
            g = form_groups[gid]; chain.insert(0, g); gid = g['parent']
        if chain:
            for language in ['name', 'en', 'ar', 'default']:
                prefixes = [g['name'] if language == 'name' else label(g, language) for g in chain]
                for suffix in [q['name'], *q['labels'].values()]:
                    for separator in ['/', ' / ', '.']:
                        result.add(norm(separator.join([*prefixes, suffix])))
        return result
    note_headers = set()
    for note in form.get('notes', []):
        note_headers.update(question_aliases({**note, 'group': note.get('group', note['id'].rpartition('/')[0])}))
    for si, sheet in enumerate(sheets):
        index = defaultdict(list)
        for q in form['questions']:
            if q['repeat']:
                group = next(g for g in form['groups'] if g['id'] == q['repeat'])
                if not any(norm(sheet['name']) == a or norm(sheet['name']).endswith('/' + a) for a in aliases(group)): continue
            elif si != 0: continue
            prefixes = question_aliases(q)
            for prefix in prefixes: index[prefix].append({'question': q['id'], 'option': ''})
            if q['kind'] == 'multiple':
                for choice in q['choices']:
                    suffixes = aliases({'id': choice['name'], **choice})
                    for prefix in prefixes:
                        for separator in ['/', ' / ', '.']:
                            for suffix in suffixes: index[prefix + separator + suffix].append({'question': q['id'], 'option': choice['name']})
        for ci, header in enumerate(sheet['headers']):
            candidates = index.get(norm(header), [])
            candidates = list({(c['question'], c['option']): c for c in candidates}.values())
            metadata = header.startswith('_') or header.startswith('meta/') or norm(header) in note_headers
            mappings.append({'sheet': si, 'column': ci, 'header': header, 'question': candidates[0]['question'] if len(candidates) == 1 else '', 'option': candidates[0]['option'] if len(candidates) == 1 else '', 'candidates': candidates, 'status': 'matched' if len(candidates) == 1 else 'ignored' if metadata else 'ambiguous' if candidates else 'unmatched'})
    duplicates = Counter((m['sheet'], m['question'], m['option']) for m in mappings if m['question'])
    for m in mappings:
        if m['question'] and duplicates[(m['sheet'], m['question'], m['option'])] > 1: m['status'] = 'ambiguous'
    if any(g['repeat'] for g in form['groups']) and len(sheets) == 1: warnings.append('Repeat data may be absent. Kobo CSV exports do not include separate repeat sheets.')
    versions = set()
    for sheet in sheets:
        if '__version__' in sheet['headers']:
            ci = sheet['headers'].index('__version__'); versions.update(str(r[ci]) for r in sheet['rows'] if not missing(r[ci]))
    expected = str(form['settings'].get('version') or '')
    if versions and expected and versions != {expected}: warnings.append('Data includes form versions different from this XLSForm. Review unmatched columns and choices.')
    return mappings, warnings


def decode_choice(value: Any, q: dict, multiple=False) -> tuple[list[str], str | None]:
    if multiple and isinstance(value, list):
        codes = {c['name'] for c in q['choices']}
        return (list(dict.fromkeys(value)), None) if all(isinstance(v,str) and v in codes for v in value) else ([], 'unknown choice value')
    if missing(value): return [], None
    value = str(value).strip()
    lookup = defaultdict(set)
    for choice in q['choices']:
        for a in aliases({'id': choice['name'], **choice}): lookup[a].add(choice['name'])
    if norm(value) in lookup:
        codes = lookup[norm(value)]
        return (list(codes), None) if len(codes) == 1 else ([], 'ambiguous choice label')
    if not multiple: return [], 'unknown choice value'
    # Kobo codes are whitespace-separated. Labels may contain whitespace and commas.
    tokens = value.split()
    codes = {c['name'] for c in q['choices']}
    if all(t in codes for t in tokens): return sorted(set(tokens)), None
    for delimiter in [';', ',']:
        parts = [p.strip() for p in value.split(delimiter) if p.strip()]
        if len(parts) > 1 and all(norm(p) in lookup and len(lookup[norm(p)]) == 1 for p in parts):
            return sorted({next(iter(lookup[norm(p)])) for p in parts}), None
    # Segment using the complete choice dictionary; reject ambiguous segmentations.
    text = norm(value)
    memo = {}
    def segment(offset):
        if offset in memo: return memo[offset]
        while offset < len(text) and text[offset] in ' ,;': offset += 1
        if offset == len(text): return [()]
        out = []
        for alias, names in lookup.items():
            end = offset + len(alias)
            if alias and text.startswith(alias, offset) and (end == len(text) or text[end] in ' ,;'):
                for tail in segment(end):
                    for name in names: out.append((name, *tail))
                    if len(out) > 1: break
            if len(out) > 1: break
        memo[offset] = out[:2]; return memo[offset]
    solutions = segment(0)
    if len(solutions) == 1: return sorted(set(solutions[0])), None
    return [], 'ambiguous combined choices' if solutions else 'unknown combined choices'


def filtered_choices(q: dict, values: dict, questions: dict) -> dict:
    """Interpret only simple XLSForm choice filters, never execute form code."""
    expression = q.get('choiceFilter', '')
    if not expression: return q
    # Ignoring a question excludes its context as well. Keep the full original
    # choice list when that context is unavailable, rather than rejecting answers.
    names = {value for question in questions.values() for value in (question['name'], question['id'])}
    if set(re.findall(r'\$\{([^}]+)\}', expression)) - names: return q
    expression = re.sub(r'\$\{([^}]+)\}', lambda m: '__q_' + m[1], expression)
    expression = re.sub(r'(?<![<>!=])=(?!=)', '==', expression)
    context = {'__q_' + question['name']: values.get(question['id']) for question in questions.values()}
    try:
        tree = ast.parse(expression, mode='eval')
        def evaluate(node, attributes):
            if isinstance(node, ast.Expression): return evaluate(node.body, attributes)
            if isinstance(node, ast.Constant): return node.value
            if isinstance(node, ast.Name): return context.get(node.id) if node.id.startswith('__q_') else attributes.get(node.id)
            if isinstance(node, ast.BoolOp):
                results = [evaluate(v, attributes) for v in node.values]
                return all(results) if isinstance(node.op, ast.And) else any(results)
            if isinstance(node, ast.Compare) and len(node.ops) == 1:
                left, right = evaluate(node.left, attributes), evaluate(node.comparators[0], attributes)
                if isinstance(node.ops[0], ast.Eq): return str(left) == str(right)
                if isinstance(node.ops[0], ast.NotEq): return str(left) != str(right)
            raise ValueError('Unsupported choice filter expression')
        choices = [choice for choice in q['choices'] if evaluate(tree, choice.get('attributes', {}))]
        return {**q, 'choices': choices}
    except (SyntaxError, ValueError, TypeError): return q


def normalize(form: dict, sheets: list[dict], mappings: list[dict], policies: dict | None = None, *, review: dict | None = None) -> tuple[list[dict], list[dict]]:
    from .kobo_import_links import validate_links, reconcile_values
    validate_links(form, sheets, mappings)
    policies = policies or {}
    questions = {q['id']: q for q in form['questions']}
    by_sheet = defaultdict(lambda: defaultdict(list))
    for m in mappings:
        if not m.get('question'): continue
        if m['question'] not in questions: raise ValueError('Mapping references an unknown question.')
        if not 0 <= m['sheet'] < len(sheets) or not 0 <= m['column'] < len(sheets[m['sheet']]['headers']): raise ValueError('Mapping column is outside its worksheet.')
        if m.get('option') and m['option'] not in {c['name'] for c in questions[m['question']]['choices']}: raise ValueError('Mapping references an unknown answer option.')
        by_sheet[m['sheet']][m['question']].append(m)
    issues = Counter()
    records = []
    parent_maps = {}
    for si, sheet in enumerate(sheets):
        hi = {v: i for i, v in enumerate(sheet['headers'])}
        for ri, row in enumerate(sheet['rows']):
            def get(key): return row[hi[key]] if key in hi and hi[key] < len(row) else None
            rid = f'{si}:{ri}'
            parent_key = str(get('_parent_index')) if get('_parent_index') is not None else ''
            parent_sheet = str(get('_parent_table_name') or '')
            parent = parent_maps.get((parent_sheet, parent_key)) or parent_maps.get(('', parent_key), '') if si else ''
            values = {}
            scope = next((g['id'] for g in form['groups'] if g['repeat'] and any(norm(sheet['name']) == a or norm(sheet['name']).endswith('/' + a) for a in aliases(g))), '') if si else ''
            for qid, ms in by_sheet[si].items():
                q = questions[qid]; scope = q['repeat'] or scope
                effective_question = filtered_choices(q, values, questions)
                policy = policies.get(qid) or ('split' if q['kind'] == 'multiple' and any(m.get('option') for m in ms) else 'combined')
                value = None if q['kind'] == 'multiple' and policy == 'split' else reconcile_values(effective_question, ms, row, issues, review, sheet['name'], ri + 2)
                if q['kind'] == 'multiple':
                    combined = value or []
                    split = set(); split_seen = False
                    for m in ms:
                        if not m.get('option'): continue
                        v = row[m['column']] if m['column'] < len(row) else None
                        if missing(v): continue
                        split_seen = True
                        if norm(str(v)) in {'1', '1.0', 'true', 'yes', 'selected'}: split.add(m['option'])
                        elif norm(str(v)) not in {'0', '0.0', 'false', 'no'}: issues[(qid, 'invalid split-option flag')] += 1
                    selected = split if policy == 'split' or (missing(value) and split_seen) else set(combined)
                    values[qid] = sorted(selected) or None
                else: values[qid] = value
            records.append({'id': rid, 'parent': parent, 'scope': scope, 'sheet': si, 'row': ri + 2, 'values': values, 'sourceIdentity': str(get('_uuid') or get('_id') or '')})
            index = get('_index')
            if index is not None:
                parent_maps[(sheet['name'], str(index))] = rid
                if si == 0: parent_maps[('', str(index))] = rid
    for record in records:
        if record['scope'] and not record['parent']: issues[(record['scope'], 'repeat entry has no matching parent submission')] += 1
    return records, [{'question': qid, 'message': message, 'count': count} for (qid, message), count in issues.items()]


class ProjectStore:
    def __init__(self, path: Path | None = None):
        self.path = path or (Path(os.environ['INTERSOS_KOBO_DB']) if os.getenv('INTERSOS_KOBO_DB') else Path(os.getenv('LOCALAPPDATA', str(Path.home()))) / 'INTERSOS Legal Platform' / 'kobo-projects.sqlite3')

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=30)
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, updated TEXT NOT NULL, payload TEXT NOT NULL, settings TEXT NOT NULL, form BLOB NOT NULL, data BLOB NOT NULL)')
        return db

    def list(self):
        with self.connect() as db:
            return [{'id': r[0], 'name': r[1], 'updated': r[2]} for r in db.execute('SELECT id,name,updated FROM projects ORDER BY updated DESC')]

    def project_revision(self, pid):
        with self.connect() as db:
            row = db.execute('SELECT updated FROM projects WHERE id=?', (pid,)).fetchone()
        if not row:
            raise KeyError('Project not found.')
        return row[0]

    def create(self, name, payload, form_raw, data_raw, settings: KoboSettings | None = None):
        from .assistant_project import remember_fields
        from .kobo_edits import effective_project
        payload = {**payload, "assistant": dict(payload.get("assistant", {}))}
        remember_fields(payload, form=effective_project(payload)["form"])
        pid = uuid.uuid4().hex
        settings = (settings or new_project_settings(payload['form'], payload.get('records'))).model_dump()
        with self.connect() as db:
            db.execute('INSERT INTO projects VALUES (?,?,?,?,?,?,?)', (pid, name.strip() or 'Untitled Kobo project', datetime.now().isoformat(), json.dumps(payload, ensure_ascii=False), json.dumps(settings), form_raw, data_raw))
        return self.get(pid)

    def get(self, pid, *, raw=False):
        with self.connect() as db:
            row = db.execute('SELECT name,payload,settings,updated,form FROM projects WHERE id=?', (pid,)).fetchone()
        if not row: raise KeyError('Project not found.')
        project = {'id': pid, 'name': row[0], **json.loads(row[1]), 'settings': json.loads(row[2]), 'updated': row[3]}
        from .kobo_edits import effective_project
        from .kobo_required import recover_required
        if any(q.get('required') is None for q in project['form']['questions']):
            project = recover_required(project, bytes(row[4]))
        from .kobo_connection_setup import hydrate_connections
        project = hydrate_connections(project, bytes(row[4]))
        from .kobo_shared_dependencies import annotate
        project = annotate(project)
        from .kobo_question_conditions import annotate as annotate_question_conditions
        project = annotate_question_conditions(project)
        from .kobo_connections import condition_review
        from .kobo_shared_dependencies import context as connection_source_context
        _,source_questions=connection_source_context(project)
        source_settings=KoboSettings.model_validate(project['settings'])
        for q in project['form']['questions']:
            q['conditionReview']=condition_review(source_questions[q['id']],source_questions,source_settings)
        if raw: return project
        project = effective_project(project)
        from .kobo_import_notes import refresh_notes
        sheets = None
        if 'noteSourceContexts' not in project and not project.get('customConfig') and (project.get('warnings') or project.get('issues')):
            source_raw = self.sources(pid)[1]
            sheets = parse_data(source_raw, 'data.xlsx' if source_raw.startswith(b'PK') else 'data.csv', project.get('source', {}).get('worksheet', ''))
        refresh_notes(project, sheets)
        return project

    def review_import_notes(self, pid, keys):
        from .kobo_import_notes import refresh_notes, note_key
        from .kobo_edits import effective_project
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload,data FROM projects WHERE id=?', (pid,)).fetchone()
            if not row: raise KeyError('Project not found.')
            payload = json.loads(row[0])
            # Bootstrap source fingerprints for projects created before note review.
            if 'noteSourceContexts' not in payload and not payload.get('customConfig'):
                raw = bytes(row[1])
                sheets = parse_data(raw, 'data.xlsx' if raw.startswith(b'PK') else 'data.csv', payload.get('source', {}).get('worksheet', ''))
                refresh_notes(payload, sheets)
            effective = effective_project(payload)
            notes = refresh_notes(effective)
            valid = {note_key(note) for note in notes}
            if set(keys) - valid: raise ValueError('The import notes changed. Refresh the project and review them again.')
            payload['reviewedImportNotes'] = sorted((set(payload.get('reviewedImportNotes', [])) | set(keys)) & valid)
            db.execute('UPDATE projects SET payload=?,updated=? WHERE id=?', (json.dumps(payload, ensure_ascii=False), datetime.now().isoformat(), pid))
        return self.get(pid)

    def save(self, pid, settings: KoboSettings):
        with self.connect() as db:
            cursor = db.execute('UPDATE projects SET settings=?,updated=? WHERE id=?', (settings.model_dump_json(), datetime.now().isoformat(), pid))
            if not cursor.rowcount: raise KeyError('Project not found.')

    def rename(self, pid, name):
        name = name.strip()
        if not name or len(name) > 200:
            raise ValueError('Enter a project name between 1 and 200 characters.')
        updated = datetime.now().isoformat()
        with self.connect() as db:
            cursor = db.execute('UPDATE projects SET name=?,updated=? WHERE id=?', (name, updated, pid))
            if not cursor.rowcount: raise KeyError('Project not found.')
        return {'id': pid, 'name': name, 'updated': updated}

    def sources(self, pid):
        with self.connect() as db:
            row = db.execute('SELECT form,data FROM projects WHERE id=?', (pid,)).fetchone()
        if not row: raise KeyError('Project not found.')
        return bytes(row[0]), bytes(row[1])

    def repair(self, pid, payload, form_raw, data_raw, *, preserve_settings=False, expected_updated=None, update_entry=None):
        # Keep the project identity, latest display settings until the reviewed sources are applied.
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT settings,payload,updated,form FROM projects WHERE id=?', (pid,)).fetchone()
            if not row: raise KeyError('Project not found.')
            settings = json.loads(row[0])
            from .kobo_required import recover_required
            previous_payload=recover_required(json.loads(row[1]), bytes(row[3]))
            if 'questionConditionOverrides' in previous_payload and 'questionConditionOverrides' not in payload:
                payload['questionConditionOverrides'] = previous_payload['questionConditionOverrides']
            if 'sharedDependencyOverrides' in previous_payload and 'sharedDependencyOverrides' not in payload:
                payload['sharedDependencyOverrides'] = previous_payload['sharedDependencyOverrides']
            if 'connectionVerification' in previous_payload and 'connectionVerification' not in payload:
                payload['connectionVerification'] = previous_payload['connectionVerification']
            if 'dataEdits' in previous_payload and 'dataEdits' not in payload:
                if data_raw!=self.sources(pid)[1]: raise ValueError('Review local edits before replacing this source.')
                payload['dataEdits']={**previous_payload['dataEdits'],'revision':previous_payload['dataEdits'].get('revision',0)+1}
                from .kobo_edits import effective_project
                effective_project(payload)
            if expected_updated is not None and row[2] != expected_updated:
                raise ValueError('The project changed since this upload was read. Reopen the upload to use the latest settings.')
            if not preserve_settings:
                from .kobo_edits import effective_project
                effective_payload=effective_project(payload)
                known = {q['id'] for q in effective_payload['form']['questions']}
                settings['hidden'] = list(set(settings.get('hidden', [])) | {q['id'] for q in payload['form']['questions'] if q['identifying'] and q['id'] not in {old['id'] for old in json.loads(row[1])['form']['questions']}})
                settings['hidden'] = [qid for qid in settings['hidden'] if qid in known]
                previous_ids = {q['id'] for q in json.loads(row[1])['form']['questions']}
                from .kobo_connections import form_question_index
                settings.setdefault('questions',{}).update({q['id']:QuestionSettings(percentageMode=settings.get('percentageDefault') or default_question_percentage_mode(q)).model_dump() for q in form_question_index(payload['form']).values() if q['id'] not in previous_ids and q['id'] not in settings.get('questions',{})})
                new_filter_ids = [q['id'] for q in payload['form']['questions'] if q.get('addedFromData') and not q.get('identifying') and q['id'] not in previous_ids]
                settings['filterFields'] = list(dict.fromkeys([*[qid for qid in settings.get('filterFields', []) if qid in known], *new_filter_ids]))
                settings['filters'] = [f for f in settings.get('filters', []) if f['field'] in known]
                settings['questions'] = {qid: {**cfg, 'breakdown': cfg.get('breakdown', '') if cfg.get('breakdown', '') in known else '', 'breakdowns': [field for field in cfg.get('breakdowns', []) if field in known]} for qid, cfg in settings.get('questions', {}).items() if qid in known}
                from .kobo_measures import value_field
                repaired_settings = KoboSettings.model_validate(settings)
                questions = {q['id']:q for q in effective_payload['form']['questions']}
                for qid,cfg in repaired_settings.questions.items():
                    try: value_field(questions[qid],cfg,questions)
                    except ValueError: settings['questions'][qid]['calculation'] = None
                from .kobo_indicators import indicator_issues
                for definition in settings.get('indicators', []):
                    item = IndicatorDefinition.model_validate({**definition, 'reviewIssues': []})
                    definition['reviewIssues'] = indicator_issues(effective_payload, item)
                from .kobo_saved_views import saved_view_issues
                for view in settings.get('savedViews', []):
                    if view.get('questionKinds'):
                        added = known - view['questionKinds'].keys()
                        view['snapshot']['hidden'] = list(dict.fromkeys([*view['snapshot'].get('hidden', []), *sorted(added)]))
                        view['questionKinds'].update({q['id']: q['kind'] for q in payload['form']['questions'] if q['id'] in added})
                    view['reviewIssues'] = saved_view_issues(effective_payload, SavedAnalysisView.model_validate(view))
                if any(view['id'] == settings.get('activeViewId') and view['reviewIssues'] for view in settings.get('savedViews', [])): settings['activeViewId'] = ''
                if payload.get('customConfig'):
                    from .custom_analysis import reconcile_settings
                    settings = reconcile_settings(effective_project(json.loads(row[1])), effective_payload, settings)
            from .kobo_conditional import preserve_review
            previous_form, previous_data = self.sources(pid)
            same_source = data_raw == previous_data and form_raw == previous_form
            preserve_review(previous_payload, payload, KoboSettings.model_validate(settings), same_source=data_raw == previous_data)
            payload.setdefault('dataEdits',{'revision':previous_payload.get('dataEdits',{}).get('revision',0)+1,'history':[]})
            if update_entry is not None:
                payload['updateHistory'] = [update_entry, *json.loads(row[1]).get('updateHistory', [])][:20]
            else:
                payload['updateHistory'] = json.loads(row[1]).get('updateHistory', [])
            from .assistant_project import remember_fields, remember_upload
            from .kobo_edits import effective_project
            current = effective_project(payload)
            remember_fields(payload, previous_payload, current['form'])
            if not same_source:
                remember_upload(payload, previous_payload, current, effective_project(previous_payload), settings.get('hidden', []))
            db.execute('UPDATE projects SET payload=?,form=?,data=?,settings=?,updated=? WHERE id=?', (json.dumps(payload, ensure_ascii=False), form_raw, data_raw, json.dumps(settings), datetime.now().isoformat(), pid))
        return self.get(pid)

    def delete(self, pid):
        with self.connect() as db:
            db.execute('DELETE FROM projects WHERE id=?', (pid,))


def filter_rule_summary(rule: KoboFilter, choices=None):
    if rule.kind == 'category':
        labels = ', '.join('Blank / unanswered' if v == '__blank__' else (choices or {}).get(v, v) for v in rule.values)
        return 'Excludes ' + labels if rule.excludeSelected and labels else labels
    parts = []
    if rule.kind == 'date' and rule.months: parts.append('Months: ' + ', '.join(rule.months))
    if rule.minimum is not None or rule.maximum is not None or not parts:
        parts.append(f'{rule.minimum if rule.minimum is not None else "Any"} - {rule.maximum if rule.maximum is not None else "Any"}')
    return '; '.join(parts)


def matches(value, rule: KoboFilter):
    if rule.kind == 'category':
        if not rule.values: return True
        values = ['__blank__'] if missing(value) or value == [] else value if isinstance(value, list) else [str(value)]
        selected = any(v in rule.values for v in values)
        return not selected if rule.excludeSelected else selected
    if missing(value): return False
    if rule.kind == 'date':
        value = str(value)[:10]
        try: date.fromisoformat(value)
        except (ValueError, TypeError): return False
        if rule.months and value[:7] not in rule.months: return False
    try:
        low = float(rule.minimum) if rule.kind == 'number' and rule.minimum is not None else rule.minimum
        high = float(rule.maximum) if rule.kind == 'number' and rule.maximum is not None else rule.maximum
        return (low is None or value >= low) and (high is None or value <= high)
    except (ValueError, TypeError): return False


def filtered_records(project: dict, settings: KoboSettings):
    from .kobo_trends import validate_chart_settings
    validate_chart_settings({q['id']: q for q in project['form']['questions']}, settings)
    records = project['records']; lookup = {r['id']: r for r in records}
    questions = {q['id']: q for q in project['form']['questions']}
    for qid,cfg in settings.questions.items():
        if qid in questions:question_cohort(questions[qid],[],cfg,questions,{})
    for rule in settings.filters:
        if rule.field not in questions: raise ValueError('Filter references an unknown question.')
    def passes(record, rules):
        return all(matches(record['values'].get(f.field), f) for f in rules)
    main_rules = [f for f in settings.filters if not questions[f.field]['repeat']]
    parents = {r['id'] for r in records if not r['scope'] and passes(r, main_rules)}
    repeat_rules = [f for f in settings.filters if questions[f.field]['repeat']]
    for scope in {questions[f.field]['repeat'] for f in repeat_rules}:
        scope_rules = [f for f in repeat_rules if questions[f.field]['repeat'] == scope]
        matching_parents = set()
        for r in records:
            if r['scope'] != scope or not passes(r, scope_rules): continue
            parent, seen = r, set()
            while parent.get('parent') in lookup and parent['id'] not in seen:
                seen.add(parent['id']); parent = lookup[parent['parent']]
            matching_parents.add(parent['id'])
        parents &= matching_parents
    out = []
    for r in records:
        if not r['scope']:
            if r['id'] in parents: out.append(r)
            continue
        root, seen = r, set()
        while root.get('parent') in lookup and root['id'] not in seen:
            seen.add(root['id']); root = lookup[root['parent']]
        if root['id'] in parents and passes(r, [f for f in repeat_rules if questions[f.field]['repeat'] == r['scope']]): out.append(r)
    return out


def breakdown_fields(cfg, questions, target):
    ids = cfg.breakdowns or ([cfg.breakdown] if cfg.breakdown else [])
    if len(set(ids)) != len(ids): raise ValueError('Choose a different question for each breakdown.')
    fields = []
    for qid in ids:
        field = questions.get(qid)
        if not field: raise ValueError('Breakdown references an unknown question.')
        if field['kind'] not in {'category', 'text'} or (field['repeat'] and field['repeat'] != target['repeat']):
            raise ValueError('Breakdown must be a category/text question in this section or its parent submission.')
        fields.append(field)
    return fields


def breakdown_values(record, dimensions, lookup):
    values = []
    for dimension in dimensions:
        current = record
        while dimension['id'] not in current['values'] and current.get('parent') in lookup:
            current = lookup[current['parent']]
        value = current['values'].get(dimension['id'])
        values.append('__blank__' if missing(value) else str(value))
    return tuple(values)


CHART_PALETTES = {
    'Navy': ['#102E50', '#194979', '#2C659C', '#4B83B6', '#78A6CA', '#AACBE2'],
    'Cobalt': ['#203589', '#304CB0', '#4567CA', '#6285DF', '#8CA8EC', '#B5C7F5'],
    'Steel Blue': ['#263D58', '#3B5771', '#53728D', '#6D8EA7', '#91ADBF', '#B9CDD8'],
    'Glacier Blue': ['#07516D', '#0D6E8F', '#158BAB', '#35A6C1', '#66BED2', '#A2D7E3'],
    'Coastal': ['#176691', '#248675', '#C6674A', '#A77728', '#745589', '#536D80'],
    'Earth Tones': ['#AC573C', '#647640', '#A77B32', '#556E82', '#8B5163', '#38796F'],
    'Orchard': ['#694786', '#AE4565', '#398253', '#BD742E', '#3F70A5', '#866C38'],
    'Solid blue': ['#1683D8'],
    'Ocean': ['#1E3A5F', '#247BA0', '#329D9C', '#5E60CE', '#427AA1', '#6B8E9B'],
    'Botanical': ['#245C4A', '#4E7C59', '#849B55', '#B18A45', '#8F5D5D', '#5D7285'],
    'Jewel': ['#3155A6', '#7851A9', '#B54B73', '#C77B32', '#218577', '#506680'],
    'Contrast': ['#0072B2', '#D55E00', '#009E73', '#CC79A7', '#7A5A00', '#555555'],

    'Balanced': ['#1877c9','#2f9e68','#d97706','#7c5cc4','#d9485f','#168a91','#9a6b35','#536d88','#b85c9e','#6d8f38','#e06b3c','#3f73a8'],
    'Blue': ['#174A7E','#2166AC','#3787C0','#65A9CF','#9CCAE1','#C6E2EF'],
    'Teal': ['#145A58','#207D78','#339D94','#62B6A8','#95CFC0','#C4E5D8'],
    'Warm': ['#8C3B2A','#B45232','#D57641','#E6A15B','#EEC486','#F3DEB7'],
}


VALUE_RANKED_BLUE_PALETTES = frozenset({'Navy', 'Cobalt', 'Steel Blue', 'Glacier Blue'})


def palette_color(palette, option):
    colors = CHART_PALETTES[palette]
    value = 0
    for char in option: value = (value * 31 + ord(char)) & 0xffffffff
    return colors[0 if option == 'series' else value % len(colors)]


def selected_question_answers(q, cfg):
    """A multiple-choice self-filter limits both respondents and displayed selections."""
    if q['kind'] != 'multiple' or cfg.filterMode not in {'own', 'additional'}: return None
    selected = None
    for rule in active_question_filters(cfg):
        if rule.field == q['id'] and rule.kind == 'category' and rule.values and not rule.excludeSelected:
            values = set(rule.values)
            selected = values if selected is None else selected & values
    return selected


def question_categories(q: dict, answered: list[dict], cfg, *, fixed_bins=None):
    denominator = len(answered)
    values = [r['values'][q['id']] for r in answered]
    stats, bins = {}, []
    if q['kind'] == 'number' and values:
        stats = {'count': denominator, 'mean': statistics.mean(values), 'median': statistics.median(values), 'min': min(values), 'max': max(values), 'standardDeviation': statistics.pstdev(values)}
        unique = sorted(set(values))
        if (cfg.chart == 'histogram' or cfg.numericMode == 'bins' or (cfg.numericMode == 'auto' and len(unique) > 12)) and min(values) != max(values):
            low, high = min(values), max(values); step = (high - low) / cfg.bins
            bins = [{'id': f'bin:{i}', 'label': f'{low + i * step:g} - {low + (i + 1) * step:g}' + (' (inclusive)' if i == cfg.bins - 1 else ' (upper excluded)'), 'min': low + i * step, 'max': low + (i + 1) * step} for i in range(cfg.bins)]
    if fixed_bins is not None:
        bins = fixed_bins
    selected = selected_question_answers(q, cfg)
    def categories(value):
        if missing(value): return []
        if q['kind'] == 'multiple': return [code for code in value if selected is None or code in selected]
        if q['kind'] == 'number' and bins:
            i = min(int((value - bins[0]['min']) / (bins[-1]['max'] - bins[0]['min']) * len(bins)), len(bins) - 1)
            return [bins[i]['id']]
        if q['kind'] == 'date': return [str(value)[:{'day': 10, 'month': 7, 'year': 4}[cfg.dateUnit]]]
        return [str(value)]
    return stats, bins, categories


def resolved_question_settings(q, settings):
    cfg = settings.questions.get(q['id'], QuestionSettings(percentageMode=settings.percentageDefault) if settings.percentageDefault else QuestionSettings())
    if cfg.percentageMode == 'visible-selections' and cfg.calculation and cfg.calculation.operation != 'count':
        cfg = cfg.model_copy(update={'percentageMode': 'grand-total'})
    if q['kind'] == 'date' and 'answerSort' not in cfg.model_fields_set:
        return cfg.model_copy(update={'answerSort': 'form'})
    return cfg


def active_question_filters(cfg):
    if cfg.filterMode != 'additional': return cfg.ownFilters
    return [rule for rule in cfg.ownFilters if (bool(rule.values) if rule.kind == 'category' else rule.minimum is not None or rule.maximum is not None or bool(rule.months))]


def answer_filter_rules(cfg):
    return [rule for rule in cfg.answerFilters if rule.values] if not cfg.calculation or cfg.calculation.operation == 'count' else []


def answer_filter_cohorts(records, rules, questions, lookup):
    from .kobo_measures import record_value
    eligible, matched = [], []
    for record in records:
        values = [record_value(record, questions[rule.field], lookup) for rule in rules]
        if any((missing(value) or value == []) and '__blank__' not in rule.values for value, rule in zip(values, rules)):
            continue
        eligible.append(record)
        if all(matches(value, rule) for value, rule in zip(values, rules)):
            matched.append(record)
    return eligible, matched


def question_cohort(question, records, cfg, questions, lookup, *, apply_connections=True, apply_answer_filters=True):
    """Resolve a question cohort once, using ancestor values for repeat filters."""
    from .kobo_connections import connection_plan, hidden_answers_filter_cohort
    from .kobo_connection_rules import matches_tree
    from .kobo_measures import record_value
    plan = connection_plan(question,cfg,questions) if apply_connections else {'enabled':False}
    answer_rules = answer_filter_rules(cfg)
    answer_scope = cfg.additiveAnswerScope if answer_rules else None
    exclude_hidden = answer_scope == 'visible' if answer_scope else hidden_answers_filter_cohort(cfg, plan)
    hidden = set(cfg.hiddenAnswers) if exclude_hidden and question['kind'] in {'category','multiple','text'} else set()
    selected = selected_question_answers(question, cfg) if answer_scope == 'visible' and hidden else None
    tree = plan['tree'] if plan['enabled'] and not plan['reviewIssues'] else None
    kinds = {key: field['kind'] for key, field in questions.items()} if tree else {}
    def visible(record):
        if question['id'] in record.get('_conditionalExcluded', []): return False
        if hidden:
            value = record['values'].get(question['id'])
            codes = {'__blank__'} if missing(value) else set(value) if question['kind']=='multiple' else {str(value)}
            if selected is not None and codes != {'__blank__'}:
                codes &= selected
            if codes and (codes <= hidden if answer_scope == 'visible' else hidden.intersection(codes)):
                return False
        if not plan['enabled']: return True
        if tree and not matches_tree(tree,lambda key:record_value(record,questions[key],lookup),kinds): return False
        return plan['mode']!='keep-original' or not plan['parent'] or not missing(record_value(record,plan['parent'],lookup))
    local = active_question_filters(cfg) if cfg.filterMode in {'own', 'additional'} else []
    for rule in [*(cfg.ownFilters if cfg.filterMode in {'own', 'additional'} else []), *answer_rules]:
        field = questions.get(rule.field)
        if not field: raise ValueError('Question filter references an unavailable field.')
        expected = field['kind'] if field['kind'] in {'number','date'} else 'category'
        if rule.kind != expected: raise ValueError('Question filter type is incompatible with its field.')
        if rule.kind=='category' and field['kind'] in {'category','multiple'} and not set(rule.values)<={c['name'] for c in field['choices']}|{'__blank__'}:
            raise ValueError('Question filter includes unavailable answer codes.')
        scope = field['repeat']
        if scope and scope != question['repeat'] and not question['repeat'].startswith(scope + '/'):
            raise ValueError('Question filters must use this response table or an ancestor table.')
    for rule in answer_rules:
        if questions[rule.field]['kind'] not in {'category', 'multiple'} or rule.kind != 'category':
            raise ValueError('Answer percentage filters require a choice question.')
    candidates = lookup.values() if cfg.filterMode == 'own' and not answer_rules else records
    cohort = [r for r in candidates if r['scope'] == question['repeat'] and visible(r) and all(matches(record_value(r, questions[f.field], lookup), f) for f in local)]
    return answer_filter_cohorts(cohort, answer_rules, questions, lookup)[1] if answer_rules and apply_answer_filters else cohort


def question_filter_summary(question, cfg, settings, questions):
    local = active_question_filters(cfg)
    rules = local if cfg.filterMode == 'own' and not answer_filter_rules(cfg) else [*settings.filters, *local] if cfg.filterMode in {'own', 'additional'} else settings.filters
    return [f"{label(questions[f.field], settings.language)}: {filter_rule_summary(f, {c['name']: label(c, settings.language) for c in questions[f.field]['choices']})}" for f in rules if f.field in questions]


def answer_visibility_summary(q, records, cfg, questions, lookup, cohort, answered_count, display_only):
    """Keep response totals independent of the hidden-answer percentage base."""
    if not cfg.hiddenAnswers or q['kind'] not in {'category', 'multiple', 'text'}: return None
    if display_only:
        return {'shown': answered_count, 'answered': answered_count, 'missing': len(cohort) - answered_count,
                'total': len(cohort), 'hiddenCount': len(set(cfg.hiddenAnswers))}
    original = question_cohort(q, records, cfg.model_copy(update={'hiddenAnswers': []}), questions, lookup)
    shown = question_cohort(q, records, cfg.model_copy(update={'hiddenAnswerPercentageMode': 'adjust'}), questions, lookup)
    answered = sum(not missing(r['values'].get(q['id'])) for r in original)
    return {'shown': sum(not missing(r['values'].get(q['id'])) for r in shown),
            'answered': answered, 'missing': len(original) - answered, 'total': len(original),
            'hiddenCount': len(set(cfg.hiddenAnswers))}


def hidden_answer_selection_totals(q, records, cfg, questions, lookup, result):
    hidden_columns = set(cfg.hiddenPivotColumns)
    if not cfg.hiddenAnswers and not hidden_columns:
        return None
    # Compare the visible pivot to the same filtered cohort with hidden answers restored.
    cohort = question_cohort(q, records, cfg.model_copy(update={'hiddenAnswers': []}), questions, lookup)
    answers = (record['values'].get(q['id']) for record in cohort)
    if q['kind'] == 'multiple':
        selected = selected_question_answers(q, cfg)
        total = sum(sum(selected is None or code in selected for code in value) for value in answers if not missing(value))
    else:
        total = sum(not missing(value) for value in answers)
    rows = [row for row in result['rows'] if row['id'] != '__blank__']
    if result['breakdownFields']:
        visible = sum(cell['count'] for row in rows for cell in row.get('series', []) if cell['id'] not in hidden_columns)
    else:
        visible = sum(row['count'] for row in rows)
    return {'hidden': total - visible, 'total': total}


def question_result(q: dict, records: list[dict], settings: KoboSettings, questions: dict, lookup: dict):
    from .kobo_column_percentages import apply_hidden_column_percentages, percentage_summary
    result = _question_result(q, records, settings, questions, lookup)
    cfg = resolved_question_settings(q, settings)
    result = apply_hidden_column_percentages(result, q, records, settings, questions, lookup, cfg)
    summary = percentage_summary(result)
    row_scope = result.pop('_percentageRowScope', None)
    if summary is not None:
        hidden_columns = set(cfg.hiddenPivotColumns)
        if summary.get('visibleColumnsOnly'):
            column_scope = 'excluded'
        elif hidden_columns and any(column['id'] in hidden_columns for column in result['breakdowns']):
            column_scope = 'included'
        else:
            column_scope = 'outside-results' if hidden_columns else None
        summary = {**summary, 'rowScope': row_scope, 'columnScope': column_scope}
    result['percentageSummary'] = summary
    if summary is not None:
        result['hiddenAnswerSelections'] = hidden_answer_selection_totals(q, records, cfg, questions, lookup, result)
    return result


def _question_result(q, records, settings, questions, lookup, *, record_in_scope=None, template=None, chart_answers=None):
    cfg = resolved_question_settings(q, settings)
    answer_rules = answer_filter_rules(cfg)
    from .kobo_connections import connection_plan, uses_linked_respondents, respondent_hidden_codes, hidden_answers_filter_cohort
    from .kobo_pivot_percentages import apply_pivot_percentages, uses_additive_answer_scope
    plan = connection_plan(q,cfg,questions)
    if plan['enabled'] and (cfg.percentageBase == 'parent' or cfg.connectedPercentageMode == 'keep-original'): cfg = cfg.model_copy(update={'percentageMode':'legacy-respondents'})
    additive_scope = cfg.additiveAnswerScope if uses_additive_answer_scope(cfg) else None
    if not answer_rules and not plan['enabled'] and not additive_scope and cfg.percentageMode != 'visible-selections' and cfg.hiddenAnswerPercentageMode == 'keep-original' and cfg.hiddenAnswers and q['kind'] in {'category','multiple','text'}:
        def calculate(**updates):
            scoped = settings.model_copy(update={'questions': {
                **settings.questions, q['id']: cfg.model_copy(update={'chartTopN': None, **updates})}})
            return _question_result(q, records, scoped, questions, lookup, record_in_scope=record_in_scope, template=template, chart_answers=chart_answers)

        original = calculate(hiddenAnswers=[])
        result = calculate(hiddenAnswerPercentageMode='adjust')
        result['percentageRows'] = original['rows']
        if result.get('trend') and original.get('trend'):
            result['trend']['percentageSeries'] = original['trend']['series']
        if cfg.percentageMode == 'legacy-respondents':
            from .kobo_percentages import apply_original_respondent_percentages
            apply_original_respondent_percentages(result, original)
        else:
            apply_pivot_percentages(result, cfg, original)
        result['_percentageRowScope'] = 'included'
        result['percentageBasis'] += ' · Hidden answers remain included in percentage totals.'
        result['chartTopN'] = cfg.chartTopN
        from .kobo_chart_projection import project_chart
        from .kobo_pivot_sort import apply_pivot_sort
        result = apply_pivot_sort(result, cfg)
        if not (result.get('chartProjection') or {}).get('axisOrder'):
            result['chartProjection'] = project_chart(result, cfg, q, original=original, selected_answers=chart_answers)
        return result
    cohort = question_cohort(q, records, cfg, questions, lookup, apply_answer_filters=False)
    if record_in_scope is not None:
        cohort = [record for record in cohort if record_in_scope(record)]
    if answer_rules:
        eligible, cohort = answer_filter_cohorts(cohort, answer_rules, questions, lookup)
    answered = [r for r in cohort if not missing(r['values'].get(q['id']))]
    denominator = len(answered)
    stats, bins, categories = question_categories(q, answered, cfg, fixed_bins=template.get('bins') if template else None)
    counts = Counter(c for record in answered for c in categories(record['values'][q['id']]))
    answer_labels = {c['name']: label(c, settings.language) for c in q['choices']}
    answer_labels.update({b['id']: b['label'] for b in bins})
    universe = list(answer_labels) if q['choices'] or bins else sorted(counts, key=lambda v: float(v) if q['kind'] == 'number' else v)
    if q['kind']=='text' and q['choices']:universe=list(dict.fromkeys([*answer_labels,*counts]))
    if q['kind'] in {'category', 'multiple', 'text'}: universe = [c for c in universe if c not in cfg.hiddenAnswers]
    selected = selected_question_answers(q, cfg)
    if selected is not None: universe = [c for c in universe if c in selected]
    if template is not None:
        for row in template['rows']:
            if row['id'] != '__blank__' and row['id'] not in cfg.hiddenAnswers:
                answer_labels.setdefault(row['id'], row['label'])
        universe = list(dict.fromkeys([*universe, *(row['id'] for row in template['rows']
            if row['id'] != '__blank__' and row['id'] not in cfg.hiddenAnswers)]))
    rows = [{'id': c, 'label': answer_labels.get(c, c), 'count': counts[c], 'percent': counts[c] / denominator * 100 if denominator else None} for c in universe]
    breakdowns = []
    dimensions = breakdown_fields(cfg, questions, q)
    if dimensions:
        dimension_labels = [{c['name']: label(c, settings.language) for c in dim['choices']} for dim in dimensions]
        cohorts = defaultdict(list)
        for record in answered: cohorts[breakdown_values(record, dimensions, lookup)].append(record)
        for values, members in sorted(cohorts.items()):
            captions = [dimension_labels[i].get(value, value) if value != '__blank__' else 'Missing breakdown' for i, value in enumerate(values)]
            bid = values[0] if len(values) == 1 else json.dumps(values, ensure_ascii=False)
            breakdowns.append({'id': bid, 'label': ' / '.join(captions), 'denominator': len(members), 'values': list(values), 'labels': captions})
        for row in rows:
            row['series'] = []
            for b in breakdowns:
                members = cohorts[tuple(b['values'])]
                n = sum(row['id'] in categories(r['values'][q['id']]) for r in members)
                row['series'].append({'id': b['id'], 'count': n, 'percent': n / b['denominator'] * 100 if b['denominator'] else None})
    apply_display_percentages(rows, breakdowns, denominator, q['kind'], settings.percentageDecimals)
    if settings.hideZero and template is None and cfg.chart != 'histogram': rows = [r for r in rows if r['count']]
    if cfg.chart != 'histogram' and not bins:
        if cfg.answerSort.startswith('label'):
            from .kobo_pivot_sort import natural
            sort_label = (lambda row: float(row['id'])) if q['kind'] == 'number' else (lambda row: natural(row['label']))
            rows.sort(key=sort_label, reverse=cfg.answerSort == 'label-desc')
        elif cfg.answerSort.startswith('count') and not (cfg.calculation and cfg.calculation.operation != 'count'):
            rows.sort(key=lambda row: row['count'], reverse=cfg.answerSort == 'count-desc')
    if not settings.hideBlanks and '__blank__' not in cfg.hiddenAnswers and len(cohort) > denominator: rows.append({'id': '__blank__', 'label': 'Blank / unanswered' if settings.language == 'en' else 'فارغ / دون إجابة', 'count': len(cohort) - denominator, 'percent': None, 'displayPercent': None})
    colors = {key: palette_color(cfg.palette, key) for key in [*[row['id'] for row in rows], *[column['id'] for column in breakdowns], 'series']} if cfg.palette else {}
    colors.update(cfg.colors)
    from .kobo_trends import answer_trend
    trend = answer_trend(q, cfg, questions, answered, lookup, categories, rows)
    if cfg.palette and cfg.palette != 'Blue' and trend:
        for series in trend['series']:
            colors.setdefault(series['id'], palette_color(cfg.palette, series['id']))
    result = {'answerSort': cfg.answerSort, 'addedFromData': bool(q.get('addedFromData')), 'trend': trend, 'id': q['id'], 'name': q['name'], 'label': label(q, settings.language), 'group': q['group'], 'kind': q['kind'], 'repeat': q['repeat'], 'denominator': denominator, 'missing': len(cohort) - denominator, 'total': len(cohort), 'rows': rows, 'statistics': stats, 'bins': bins, 'breakdowns': breakdowns, 'breakdownDisplay': cfg.breakdownDisplay, 'breakdownFields': [{'id': dim['id'], 'label': label(dim, settings.language)} for dim in dimensions], 'percentageBasis': ('Records with a value within each breakdown category' if breakdowns else 'Records with a value in this column') if q.get('customColumn') else ('Answered respondents within each breakdown category' if breakdowns else 'Respondents who answered this question'), 'percentageDecimals': settings.percentageDecimals, 'chart': cfg.chart or ('line' if q['kind'] == 'date' else 'column'), 'colors': colors, 'pointColors': cfg.pointColors, 'allBarsColor': cfg.allBarsColor, 'appearance': cfg.appearance.model_dump()}

    from .kobo_measures import apply_measure
    if cfg.percentageMode!='legacy-respondents' and any(r['id']=='__blank__' for r in rows):
        blank=next(r for r in rows if r['id']=='__blank__')
        blank['series']=[{'id':b['id'],'count':sum(missing(r['values'].get(q['id'])) and list(breakdown_values(r,dimensions,lookup))==b['values'] for r in cohort),'percent':None} for b in breakdowns]
    result=apply_measure(result, q, cfg, questions, answered, lookup, categories, dimensions, cohort)
    original = None
    preserve_totals = additive_scope == 'all' or (
        not additive_scope and plan['enabled'] and cfg.percentageMode != 'visible-selections'
        and not respondent_hidden_codes(q, cfg, plan)
        and (not uses_linked_respondents(cfg, plan) or q['kind'] != 'multiple'))
    if not answer_rules and preserve_totals and cfg.hiddenAnswers and q['kind'] in {'category', 'multiple', 'text'}:
        original_cfg = cfg.model_copy(update={'hiddenAnswers': [], 'chartTopN': None})
        original_settings = settings.model_copy(update={'questions': {**settings.questions, q['id']: original_cfg}})
        original = _question_result(q, records, original_settings, questions, lookup, record_in_scope=record_in_scope, template=template)
    result = apply_pivot_percentages(result, cfg, original)
    from .kobo_connections import apply_connection_basis
    result = apply_connection_basis(result, q, records, cfg, questions, lookup, settings, cohort, record_in_scope=record_in_scope)
    if answer_rules:
        from .kobo_pivot_percentages import apply_answer_filter_percentages
        matched_columns = Counter(breakdown_values(record, dimensions, lookup) for record in cohort) if dimensions else {}
        selections = [{'question': label(questions[rule.field], settings.language),
                       'answers': [label(choice, settings.language) for choice in questions[rule.field]['choices'] if choice['name'] in rule.values]
                                  + (['Blank / unanswered' if settings.language == 'en' else 'فارغ / دون إجابة'] if '__blank__' in rule.values else []),
                       'exclude': rule.excludeSelected} for rule in answer_rules]
        apply_answer_filter_percentages(result, len(cohort), len(eligible), matched_columns, selections)
    if original is not None:
        result['percentageRows'] = original['rows']
        if result.get('trend') and original.get('trend'):
            result['trend']['percentageSeries'] = original['trend']['series']
        if cfg.percentageMode == 'legacy-respondents':
            original_rows = {row['id']: row for row in original['rows']}
            for row in result['rows']:
                old = original_rows[row['id']]
                row['displayPercent'] = old['displayPercent']
                old_cells = {cell['id']: cell for cell in old.get('series', [])}
                for cell in row.get('series', []):
                    cell['displayPercent'] = old_cells[cell['id']]['displayPercent']
    result.update(filterMode=cfg.filterMode, filterScope=q['repeat'], cohortCount=len(cohort), filterSummary=question_filter_summary(q,cfg,settings,questions), chartTopN=cfg.chartTopN, chartOther=cfg.chartOther, percentageGroupLevel=cfg.percentageGroupLevel)
    from .kobo_chart_projection import project_chart
    from .kobo_pivot_sort import apply_pivot_sort
    result = apply_pivot_sort(result, cfg)
    if not (result.get('chartProjection') or {}).get('axisOrder'):
        result['chartProjection'] = project_chart(result, cfg, q, original=original, selected_answers=chart_answers)
    if not answer_rules and (cfg.answerShareQuestion or cfg.answerStackMode):
        from .kobo_answer_shares import answer_views
        result.update(answer_views(q, cfg, questions, cohort, dimensions, lookup, settings.language))
    answer_scope = cfg.additiveAnswerScope if answer_rules else None
    visibility = answer_visibility_summary(q, records, cfg, questions, lookup, cohort, denominator,
                                           answer_scope != 'visible' and (plan['enabled'] or bool(additive_scope) or cfg.percentageMode == 'visible-selections'))
    if visibility is not None: result['answerVisibility'] = visibility
    if cfg.hiddenAnswers and q['kind'] in {'category','multiple','text'}:
        if answer_scope:
            row_scope = 'answer-filter-excluded' if answer_scope == 'visible' else 'display-only'
        elif hidden_answers_filter_cohort(cfg, plan):
            row_scope = 'cohort-excluded'
        elif answer_rules:
            row_scope = 'display-only'
        elif result['percentageMode'] != 'legacy-respondents':
            row_scope = 'included' if original is not None else 'excluded'
        elif uses_linked_respondents(cfg, plan):
            row_scope = 'linked-excluded' if respondent_hidden_codes(q, cfg, plan) else 'included'
        else:
            row_scope = 'included'
        result['_percentageRowScope'] = row_scope
    return result


def analyze(project: dict, settings: KoboSettings, question: str = ''):
    from .kobo_conditional import analysis_project, review as conditional_review
    review_summary = conditional_review(project.get('_conditionalSource', project), settings, page_size=1) if not project.get('customConfig') else {}
    warnings = review_summary.get('questions', {})
    project = analysis_project(project, settings)
    settings = settings.model_copy(update={'questions': {q['id']: resolved_question_settings(q, settings) for q in project['form']['questions']}})
    records = filtered_records(project, settings)
    from .kobo_connections import form_question_index
    questions = form_question_index(project['form'])
    lookup = {r['id']: r for r in project['records']}
    results = []
    for q in questions.values():
        if question and q['id'] != question: continue
        if q['id'] in settings.hidden or (q['metadata'] and not settings.metadata): continue
        result = question_result(q, records, settings, questions, lookup)
        result['missingAnswers'] = {key: value for key, value in review_summary.get('missingQuestions', {}).get(q['id'], {}).items() if key != 'label'}
        result['connectionSetup'] = q.get('connectionSetup')
        result['conditionChecks'] = {key: value for key, value in review_summary.get('conditionQuestions', {}).get(q['id'], {}).items() if key != 'label'}
        result['conditionalWarnings'] = {key: value for key, value in warnings.get(q['id'], {}).items() if key != 'label'}
        has_answer_view = result.get('answerFilterSummary') or result.get('answerShare') or (result.get('answerStack') or {}).get('groups')
        if has_answer_view or result.get('connectionSetup') or result['missingAnswers'].get('open') or result['conditionChecks'].get('open') or result['conditionalWarnings'].get('open') or not settings.hideEmpty or result['denominator'] or (result.get('respondentBasis') or {}).get('kind') == 'parent' or bool(result.get('respondentBasis') and (settings.questions[q['id']].connectionSource == 'manual' or settings.questions[q['id']].connectedPercentageMode is not None or result['respondentBasis'].get('issue'))) or result.get('filterMode') in {'own', 'additional'} or settings.questions[q['id']].hiddenAnswers or settings.questions[q['id']].hiddenPivotColumns or settings.questions[q['id']].ownFilters: results.append(result)
    if settings.questionSort != 'form':
        by_count = settings.questionSort.startswith('answered')
        # Sorting only within groups preserves the original group hierarchy.
        sort_counts = {}
        if by_count:
            for item in results:
                cfg = settings.questions[item['id']]
                if cfg.filterMode == 'additional':
                    page_cfg = cfg.model_copy(update={'filterMode': 'page'})
                    cohort = question_cohort(questions[item['id']], records, page_cfg, questions, lookup)
                    sort_counts[item['id']] = sum(not missing(record['values'].get(item['id'])) for record in cohort)
        groups = defaultdict(list)
        for result in results: groups[result['group']].append(result)
        for group in groups.values(): group.sort(key=lambda r: (sort_counts.get(r['id'], r['denominator']), r['name']) if by_count else r['name'].casefold(), reverse=settings.questionSort.endswith('desc'))
        iterators = {g: iter(rs) for g, rs in groups.items()}
        results = [next(iterators[r['group']]) for r in results]
    if not question:
        visible_ids = {result['id'] for result in results}
        for result in results:
            for parent in (result.get('connections') or {}).get('parents', []):
                parent['hidden'] = parent['id'] not in visible_ids
    filter_summary = []
    for rule in settings.filters:
        q = questions[rule.field]
        choices = {c['name']: label(c, settings.language) for c in q['choices']}
        value = filter_rule_summary(rule, choices)
        filter_summary.append(f'{label(q, settings.language)}: {value}')
    return {'total': sum(not r['scope'] for r in project['records']), 'filtered': sum(not r['scope'] for r in records), 'questions': results, 'filterSummary': filter_summary, 'groups': [{**g, 'label': label(g, settings.language)} for g in project['form']['groups']], 'settings': settings.model_dump()}
