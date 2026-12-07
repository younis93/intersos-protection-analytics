from __future__ import annotations
from .linked_filters import available_values, without_field, search_mask

from .filter_selection import selection_mask, selection_value, split_selection, selection_caption, matches_selection

import io
import re
import unicodedata
from colorsys import hsv_to_rgb
from collections import defaultdict, OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache, wraps
from pathlib import Path
from threading import Lock, RLock
from time import perf_counter
from typing import Any, Callable, Iterable
from uuid import uuid4

import pandas as pd
from openpyxl import Workbook
from .excel_export import Alignment, Border, Font, PatternFill, Side, append_frame
from openpyxl.utils import get_column_letter

from .file_security import safe_spreadsheet_value, validate_xlsx_archive
from .import_progress import ImportOperation, import_plan
from . import legal_processing_cache

_active_import = ContextVar("legal_active_import", default=None)

def import_checkpoint():
    operation = _active_import.get()
    if operation: operation.check_cancelled()

def cancellable_import(function):
    @wraps(function)
    def run(*args, **kwargs):
        token = _active_import.set(kwargs.get("operation"))
        try:
            import_checkpoint()
            return function(*args, **kwargs)
        finally:
            _active_import.reset(token)
    return run

def _filter_review_selections(rows, dataset, filters, omit="", month_value=None):
    selections={key:items for key,items in (filters or {}).items() if key in {"severity","lawyer","project","location","date"} and key!=omit and items}
    if not selections: return rows
    date_field={"beneficiaries":"identificationDate","assessments":"assessmentDate","legalservices":"serviceDate","awareness":"awarenessDate"}.get(dataset,"")
    @lru_cache(maxsize=256)
    def month(value):
        parsed=pd.to_datetime(value,errors="coerce",dayfirst=True,format="mixed")
        return "" if pd.isna(parsed) else parsed.strftime("%Y-%m")
    month_value=month_value or month
    return [row for row in rows if all(matches_selection(month_value(row.get(date_field,"")) if key=="date" else str(row.get(key,"") or ""),items) for key,items in selections.items())]


def _normalized_project(value):
    return re.sub(r"\s+", " ", "" if pd.isna(value) else str(value)).strip().casefold()


def _ordered_name_similarity(pair):
    return SequenceMatcher(None, pair[0], pair[1]).ratio()


MANDATORY = ("beneficiaries", "assessments", "legalservices")
OPTIONAL = ("followupslogbooks", "legalfees", "awareness", "deportationrecords", "legalhotlines")
INDEPENDENT = ("awareness", "deportationrecords", "legalhotlines")
FILES = MANDATORY + OPTIONAL
INDICATOR_AGE_GROUPS = ("00-04", "05-11", "12-17", "18-39", "40-59", "60+")
INDICATOR_REPORT_ROWS = (
    ("UNHCR 2026 - AMAL CAMP", "AMAL Camp"),
    ("UNHCR 2026 - Erbil", "Urban"), ("UNHCR 2026 - Erbil", "Kawrgawsk Camp"),
    ("UNHCR 2026 - Erbil", "Basirma Camp"), ("UNHCR 2026 - Erbil", "Darashakran Camp"),
    ("UNHCR 2026 - Erbil", "Qushtapa Camp"),
    ("UNHCR 2026 - SULI", "Sulaymaniyah Urban"),
    ("UNHCR 2026 - SULI", "Pshdar Urban (Refugees) + Rania"),
    ("UNHCR 2026 - SULI", "Arbat Camp (Refugees)"),
    ("UNHCR 2026 - Mosul & Kirkuk", "Ninewa نينوى"),
    ("UNHCR 2026 - Mosul & Kirkuk", "Kirkuk كركوك"),
    ("UNHCR 2026 - Baghdad", "Baghdad بغداد"),
    ("UNHCR 2026 - Gov", "Anbar أنبار"), ("UNHCR 2026 - Gov", "Al-Muthanna المثنى"),
    ("UNHCR 2026 - Gov", "Al-Qadisiyyah القادسية"), ("UNHCR 2026 - Gov", "Babil بابل"),
    ("UNHCR 2026 - Gov", "Basra بصرة"), ("UNHCR 2026 - Gov", "Dhi Qar ذي قار"),
    ("UNHCR 2026 - Gov", "Diyala ديالى"), ("UNHCR 2026 - Gov", "Karbala كربلاء"),
    ("UNHCR 2026 - Gov", "Maysan ميسان"), ("UNHCR 2026 - Gov", "Najaf نجف"),
    ("UNHCR 2026 - Gov", "Salah Al-Din صلاح الدين"), ("UNHCR 2026 - Gov", "Wassit واسط"),
)
INDICATOR_CIVIL_DOCUMENTS = (
    "unified national card", "iraqi nationality certificate", "pds card", "birth certificate",
    "proof of birth", "proof of custody", "proof of kinship", "proof of guardianship",
    "marriage certificate", "proof of marriage", "marriage attestation", "divorce certificate",
    "death certificate", "proof of death", "proof of curatorship", "housing card", "passport", "civil id",
)
REPRESENTATION_DOCUMENT_EXCEPTIONS = (
    "custody certificate", "divorce certificate", "marriage attestation",
    "marriage certificate", "proof of kinship", "proof of guardianship",
    "proof of marriage",
)
DISPLAY_NAMES = {
    "beneficiaries": "Beneficiaries", "assessments": "Assessments", "legalservices": "Legal Services",
    "followupslogbooks": "Follow-ups & Logbooks", "legalfees": "Legal Fees", "awareness": "Awareness",
    "deportationrecords": "Deportation Records", "legalhotlines": "Hotline",
}
REQUIRED_COLUMNS = {
    "beneficiaries": ("Case ID", "Name (Filter Color Red)"),
    "assessments": ("Assessment ID", "Beneficiary ID"),
    "legalservices": ("Service ID", "Assessment ID", "Beneficiary ID"),
}
SPLIT_NAME = re.compile(r"^Name\s*/.*:\s*(Title|First|Middle|Last)\s*$", re.I)
SECURED_FILE = "Secured documents Files"
DATE_HINT = re.compile(r"\b(date|dob|created[ _-]?on|added[ _-]?on|edited[ _-]?on|paid[ _-]?date)\b", re.I)
YEAR_MONTH = re.compile(r"^\d{4}-\d{2}$")


class SourceRecord(dict):
    @property
    def index(self):
        return self.keys()


def source_records(frame):
    columns = list(frame.columns)
    for count, (index, values) in enumerate(zip(frame.index, frame.itertuples(index=False, name=None))):
        if count % 256 == 0: import_checkpoint()
        yield index, SourceRecord(zip(columns, values))


def distinct_transform(series, function):
    cache = {}
    def transform(value):
        key = (type(value), str(value))
        if key not in cache: cache[key] = function(value)
        return cache[key]
    return series.map(transform)


def scalar_dates(series):
    return pd.to_datetime(distinct_transform(series, lambda value: pd.to_datetime(value, errors="coerce", dayfirst=True)))


def filter_values(series: pd.Series, column: str) -> list[str]:
    if DATE_HINT.search(str(column)):
        months = pd.to_datetime(series, errors="coerce", dayfirst=True).dt.to_period("M").astype(str)
        return sorted(value for value in months.unique() if value != "NaT")
    return sorted({str(value).strip() for value in series.dropna() if str(value).strip()}, key=str.casefold)


def filter_rows(frame: pd.DataFrame, column: str, selections: list[str]) -> pd.DataFrame:
    if DATE_HINT.search(str(column)) and selections and all(YEAR_MONTH.fullmatch(selection_value(str(value))) for value in selections):
        months = pd.to_datetime(frame[column], errors="coerce", dayfirst=True).dt.to_period("M").astype(str)
        return frame[selection_mask(months, selections)]
    return frame[selection_mask(frame[column].fillna("").astype(str).str.strip(), selections)]
VERSION_SUFFIX = re.compile(r"\s*\((\d+)\)\s*$")
BIRTH_DATE_MATCH_RULE = "Date of birth matches identification or creation date"
ACTIONS = {
    "Possible duplicate name": "Verify the potential duplicate with the responsible lawyer. Where duplication is confirmed, notify the IM Officer to arrange deletion of the redundant case. The lawyer must update the physical file and PR record to retain the correct Case ID.",
    "Possible duplicate contact and name": "Verify the matching contact number and identity details with the responsible lawyer. Where duplication is confirmed, notify the IM Officer to arrange deletion of the redundant case.",
    "Invalid contact number": "Verify the phone number against the case file and correct it in the platform.",
    "Case without assessment": "The responsible lawyer must complete and link the required assessment in the platform.",
    "Invalid age": "Verify age and date of birth, then correct the inaccurate or missing value.",
    BIRTH_DATE_MATCH_RULE: "Verify the date of birth against the case file and correct any inaccurate date in the platform.",
    "Marital status below 18": "Review the age and marital-status entries and document any confirmed child-marriage concern.",
    "Spouse below 18": "Verify the spouse date of birth and review the case for child-protection concerns.",
    "Check Community Type vs Nationality": "Verify the Community Type, Nationality, and Project against the case file, then correct the beneficiary classification in the platform.",
    "Beneficiary has multiple assessments": "Review the assessment timeline and confirm that each assessment is intentional and correctly linked.",
    "Current and previous month duplicate": "Compare the selected-month legal service with the beneficiary's earlier services and confirm the repeat activity is intentional.",
    "Selected month with previous assessment": "Compare the selected-month assessment with the beneficiary's earlier assessments and confirm the repeat activity is intentional.",
    "Assessment without services": "Confirm the action plan and create or link the required legal service.",
    "Pending assessment": "Review the pending reason, owner, and next action; update the assessment when resolved.",
    "Open counselling-only assessment": "Confirm whether counselling completes the need or whether assistance/representation must be added.",
    "Open assessment with all services closed": "Verify the linked services, then close the assessment in the source platform.",
    "Detention/immigration inconsistency": "Verify detention and immigration-charge answers and correct the inconsistent response.",
    "Blank legal service need": "Complete the legal-service need before progressing the assessment.",
    "Detained beneficiary has counselling only": "Escalate for legal assistance or representation review and document the decision.",
    "Adult representation without counselling": "Confirm that legal counselling was provided and link or record it.",
    "Representation while not detained": "Review eligibility and the recorded detention/community information.",
    "Detained beneficiary below 10 years": "Review the detention details and immediately follow the child-protection referral process for this beneficiary.",
    "Detention Governorate mismatch": "Verify the detention governorate against the assessment project and project location, then correct the inconsistent entry.",
    "Assessment date after today": "Verify the future date against the source record and correct it if it was entered in error.",
    "Legal service date after today": "Verify the future date against the source record and correct it if it was entered in error.",
    "Type of document in Assessments vs Services": "Compare the document types requested in the assessment with the document types recorded on linked legal services, then correct the missing side.",
    "Type of Legal Service in Assessment vs Services": "Compare the legal service types requested in the assessment with linked legal services and create or correct the missing service type.",
    "Duplicate service": "Compare the service records and correct or remove the duplicate in the source platform.",
    "Duplicate service without Assessment ID": "Compare the service records across assessments and correct or remove the duplicate in the source platform.",
    "Missing Type of Document": "Check the service record and complete Type of Document before reporting.",
    "Beneficiary below 15 with legal counselling": "Verify the beneficiary date of birth and counselling record, then document the review outcome.",
    "Orphaned assessment relationship": "Correct the Assessment ID or link the service to an existing assessment.",
    "Possible duplicate participant name": "Check whether the matching name belongs to the same person before making any correction.",
    "Duplicate participant in session": "Verify the participant and session topic, then remove or correct the confirmed duplicate record.",
}
REVIEW_FINDING_ARABIC = {
    BIRTH_DATE_MATCH_RULE: "تطابق تاريخ الميلاد مع تاريخ تحديد الحالة أو تاريخ إنشاء السجل",
    "Possible duplicate name": "اشتباه في تكرار الاسم",
    "Possible duplicate contact and name": "اشتباه في تكرار رقم الاتصال والاسم",
    "Invalid contact number": "رقم اتصال غير صالح",
    "Case without assessment": "حالة دون تقييم",
    "Invalid age": "عمر غير صالح",
    "Marital status below 18": "حالة اجتماعية تستدعي المراجعة لشخص دون سن 18 عاماً",
    "Spouse below 18": "عمر الزوج أو الزوجة أقل من 18 عاماً",
    "Check Community Type vs Nationality": "مراجعة توافق نوع المجتمع مع الجنسية",
    "Beneficiary has multiple assessments": "لدى المستفيد تقييمات متعددة",
    "Selected month with previous assessment": "تقييم في الشهر المحدد مع وجود تقييم سابق",
    "Assessment without services": "تقييم دون خدمات",
    "Pending assessment": "تقييم قيد الانتظار",
    "Open counselling-only assessment": "تقييم مفتوح يقتصر على الاستشارة القانونية",
    "Open assessment with all services closed": "تقييم مفتوح وجميع الخدمات المرتبطة به مغلقة",
    "Blank legal service need": "الحاجة إلى الخدمة القانونية غير محددة",
    "Detained beneficiary has counselling only": "مستفيد محتجز تلقى استشارة قانونية فقط",
    "Adult representation without counselling": "تمثيل قانوني لشخص بالغ دون استشارة قانونية",
    "Type of Legal Service in Assessment vs Services": "مراجعة توافق نوع الخدمة القانونية بين التقييم والخدمات",
    "Detention/immigration inconsistency": "عدم اتساق بيانات الاحتجاز والتهم المتعلقة بالإقامة",
    "Representation while not detained": "تمثيل قانوني لمستفيد غير محتجز",
    "Type of document in Assessments vs Services": "مراجعة توافق نوع الوثيقة بين التقييمات والخدمات",
    "Detained beneficiary below 10 years": "مستفيد محتجز دون سن 10 سنوات",
    "Detention Governorate mismatch": "عدم تطابق محافظة الاحتجاز",
    "Assessment date after today": "تاريخ التقييم لاحق لتاريخ اليوم",
    "Duplicate service": "خدمة مكررة",
    "Duplicate service without Assessment ID": "خدمة مكررة دون مطابقة معرّف التقييم",
    "Current and previous month duplicate": "تكرار الخدمة بين الشهر الحالي وشهر سابق",
    "Orphaned assessment relationship": "خدمة مرتبطة بتقييم غير موجود",
    "Missing Type of Document": "نوع الوثيقة غير محدد",
    "Beneficiary below 15 with legal counselling": "مستفيد دون سن 15 عاماً تلقى استشارة قانونية",
    "Legal service date after today": "تاريخ الخدمة القانونية لاحق لتاريخ اليوم",
    "Duplicate participant in session": "مشارك مكرر في الجلسة",
    "Possible duplicate participant name": "اشتباه في تكرار اسم المشارك",
}
REGISTERED_RULES = {
    "beneficiaries": ("Possible duplicate name","Possible duplicate contact and name","Invalid contact number","Case without assessment","Invalid age",BIRTH_DATE_MATCH_RULE,"Marital status below 18","Spouse below 18","Check Community Type vs Nationality"),
    "assessments": ("Beneficiary has multiple assessments","Selected month with previous assessment","Assessment without services","Pending assessment","Open counselling-only assessment","Open assessment with all services closed","Blank legal service need","Detained beneficiary has counselling only","Adult representation without counselling","Type of Legal Service in Assessment vs Services","Detention/immigration inconsistency","Representation while not detained","Type of document in Assessments vs Services","Detained beneficiary below 10 years","Detention Governorate mismatch","Assessment date after today"),
    "legalservices": ("Duplicate service","Duplicate service without Assessment ID","Current and previous month duplicate","Orphaned assessment relationship","Missing Type of Document","Legal service date after today","Beneficiary below 15 with legal counselling"),
    "awareness": ("Duplicate participant in session","Invalid contact number","Possible duplicate participant name"),
}
from .hotline_review import RULES as HOTLINE_REVIEW_RULES, COMBINED_NAME_RULE as HOTLINE_COMBINED_NAME_RULE
REGISTERED_RULES["legalhotlines"] = (HOTLINE_COMBINED_NAME_RULE, *HOTLINE_REVIEW_RULES[:-1])
REVIEW_FINDING_ARABIC[HOTLINE_COMBINED_NAME_RULE] = "تكرار اسم الشخص المعتقل مع تطابق اسم المتصل"
REVIEW_FINDING_ARABIC.update(dict(zip(HOTLINE_REVIEW_RULES[:6], (
    "تكرار اسم الشخص المعتقل", "تشابه اسم الشخص المعتقل", "اسم الشخص المعتقل يطابق اسم المتصل",
    "مستفيد موقوف دون إحالة إلى محام", "مستفيد غير موقوف وغير محال إلى خط المساعدة", "أولوية عالية دون إحالة إلى محام",
))))
DUPLICATE_RECHECK_RULES = {
    HOTLINE_COMBINED_NAME_RULE,
    "Duplicate detained-person name", "Similar detained-person name",
    "Possible duplicate name",
    "Possible duplicate contact and name",
    "Beneficiary has multiple assessments",
    "Selected month with previous assessment",
    "Duplicate service",
    "Duplicate service without Assessment ID",
    "Current and previous month duplicate",
    "Duplicate participant in session",
    "Possible duplicate participant name",
}
REVIEW_EXPORT_PROJECT_SHEETS = {
    "unhcr 2026 - erbil": "North Iraq",
    "unhcr 2026 - suli": "North Iraq",
    "unhcr 2026 - mosul & kirkuk": "North Iraq",
    "unhcr 2026 - amal camp": "AMAL Camp",
    "unhcr 2026 - baghdad": "South Iraq",
    "unhcr 2026 - gov": "South Iraq",
}
ASSESSMENT_PROJECT_GOVERNORATES = {
    "unhcr 2026 - suli": "sulaymaniyah",
    "unhcr 2026 - erbil": "erbil",
}
DETENTION_ASSESSMENT_RULES = frozenset((
    "Detained beneficiary has counselling only", "Detention/immigration inconsistency",
    "Detained beneficiary below 10 years", "Detention Governorate mismatch",
))
AMAL_HIDDEN_ASSESSMENT_RULES = DETENTION_ASSESSMENT_RULES | frozenset((
    "Representation while not detained",
))


def _find(columns: list[str], *needles: str) -> str | None:
    return _find_cached(tuple(columns), *needles)


@lru_cache(maxsize=2048)
def _find_cached(columns: tuple[str, ...], *needles: str) -> str | None:
    def normalized_header(value:str)->str:
        normalized=unicodedata.normalize("NFKC",value)
        normalized="".join(character for character in normalized if unicodedata.category(character)!="Cf")
        return re.sub(r"\s+"," ",normalized).strip().casefold()
    lowered = [(column, normalized_header(column)) for column in columns]
    for needle in needles:
        wanted = normalized_header(needle)
        for original, lower in lowered:
            if lower == wanted:
                return original
    for needle in needles:
        wanted = normalized_header(needle)
        for original, lower in lowered:
            suffix = lower[len(wanted):].lstrip(" /:-_") if lower.startswith(wanted) else ""
            if lower.startswith(wanted) and (not suffix or not (suffix[0].isascii() and suffix[0].isalnum())):
                return original
    for needle in needles:
        wanted = normalized_header(needle)
        for original, lower in lowered:
            if wanted in lower:
                return original
    return None


def clean_id(value: Any) -> str:
    if pd.isna(value): return ""
    text = str(value).strip()
    return text[:-2] if re.fullmatch(r"\d+\.0", text) else text


def age_from_date(value: Any) -> int | None:
    parsed=pd.to_datetime(value,errors="coerce",dayfirst=True)
    if pd.isna(parsed): return None
    born=parsed.date();today=date.today()
    if born > today: return None
    return today.year-born.year-((today.month,today.day)<(born.month,born.day))


def normalize_name(value: Any) -> str:
    if pd.isna(value): return ""
    text = unicodedata.normalize("NFKC", str(value)).lower()
    text = re.sub(r"[\u064b-\u065f\u0670\u06d6-\u06ed\u0640]", "", text)
    text = text.translate(str.maketrans("أإآٱةىؤئكی۱۲۳۴۵۶۷۸۹۰١٢٣٤٥٦٧٨٩٠", "ااااهيويكي12345678901234567890"))
    return re.sub(r"[^\w\u0600-\u06ff]+", "", text, flags=re.UNICODE)


def split_multi_value(value: Any) -> list[str]:
    """Split the comma/semicolon-separated multi-select values used in Legal CSVs."""
    return [item.strip() for item in re.split(r"[,;]", clean_id(value)) if item.strip()]


def normalize_document_label(value: Any) -> str:
    """Match document labels despite punctuation and bilingual display suffixes."""
    text=unicodedata.normalize("NFKC",clean_id(value)).casefold()
    english=re.sub(r"[^a-z0-9]+"," ",text).strip()
    if english:return english
    text=re.sub(r"[\u064b-\u065f\u0670\u06d6-\u06ed\u0640]","",text)
    return re.sub(r"[^\u0600-\u06ff0-9]+"," ",text).strip()


def normalize_legal_service_type(value: Any) -> str:
    text=unicodedata.normalize("NFKC",clean_id(value)).casefold()
    if re.search(r"counselling|counseling|استشار",text):return "legal counselling"
    if re.search(r"assistance|مساعد",text):return "legal assistance"
    if re.search(r"representation|تمثيل",text):return "legal representation"
    return re.sub(r"[^a-z0-9\u0600-\u06ff]+"," ",text).strip()


def replace_legal_assistance(value: Any) -> Any:
    """Use the agreed Legal Representation label throughout the imported platform data."""
    if not isinstance(value,str):return value
    value=re.sub(r"legal assistance\s*-\s*مساعدة", "Legal Representation - تمثيل", value, flags=re.I)
    return re.sub(r"legal assistance", "Legal Representation", value, flags=re.I)


def normalize_governorate(value: Any) -> str:
    """Return one canonical Iraqi governorate for bilingual and spelling variants."""
    if pd.isna(value): return ""
    text=unicodedata.normalize("NFKC",str(value)).casefold()
    text=re.sub(r"[\u064b-\u065f\u0670\u06d6-\u06ed\u0640]","",text)
    text=re.sub(r"[^a-z\u0600-\u06ff]+"," ",text).strip()
    aliases={
        "baghdad":("baghdad","بغداد"),"diyala":("diyala","ديالى","ديالا"),
        "erbil":("erbil","arbil","hawler","اربيل","أربيل","هولير"),
        "sulaymaniyah":("sulaymaniyah","sulaymaniah","sulaimani","suli","السليمانية","سليمانية"),
        "duhok":("duhok","dohuk","دهوك"),"ninewa":("ninewa","ninawa","nineveh","نينوى"),
        "kirkuk":("kirkuk","كركوك"),"anbar":("anbar","الانبار","الأنبار"),
        "salah al din":("salah al din","salahaddin","salah ad din","صلاح الدين"),
        "basra":("basra","البصرة","بصرة"),"maysan":("maysan","ميسان"),
        "dhi qar":("dhi qar","thi qar","ذي قار"),"muthanna":("muthanna","المثنى"),
        "qadisiyah":("qadisiyah","qadissiya","diwaniyah","القادسية","الديوانية"),
        "babil":("babil","babylon","بابل"),"karbala":("karbala","كربلاء"),
        "najaf":("najaf","النجف"),"wasit":("wasit","واسط"),
    }
    for canonical,variants in aliases.items():
        if any(re.search(rf"(?<![a-z\u0600-\u06ff]){re.escape(variant)}(?![a-z\u0600-\u06ff])",text) for variant in variants):
            return canonical
    return re.sub(r"\s+"," ",text)


def normalize_comparison_date(value: Any) -> str:
    """Normalize dates, including raw Excel serial numbers, for reconciliation."""
    if pd.isna(value) or str(value).strip()=="": return ""
    if isinstance(value,(int,float)) and not isinstance(value,bool) and 1 <= float(value) <= 80000:
        parsed=pd.Timestamp("1899-12-30")+pd.to_timedelta(float(value),unit="D")
    else:
        parsed=pd.to_datetime(value,errors="coerce",dayfirst=True)
    return parsed.strftime("%Y-%m-%d") if not pd.isna(parsed) else str(value).strip().casefold()


def phone_digits(value: Any) -> str:
    if pd.isna(value): return ""
    return re.sub(r"\D", "", str(value).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")))


def normalize_phone_value(value: Any) -> Any:
    """Keep source values intact except for adding the missing local zero to 10-digit numbers."""
    if pd.isna(value): return value
    digits = phone_digits(value)
    return f"0{digits}" if len(digits) == 10 else value


def display_value(value: Any) -> Any:
    if pd.isna(value): return ""
    # Legal Platform CSV dates are entered and reviewed as day/month/year.
    if isinstance(value, (pd.Timestamp, date)): return value.strftime("%d/%m/%Y")
    if isinstance(value, float) and value.is_integer(): return int(value)
    return value


EXCEL_DATE_FORMAT = '[$-en-US]yyyy-mmmm-dd'
EXPLORER_DATE_FORMAT = EXCEL_DATE_FORMAT
_EXCEL_DATE_PATTERN = re.compile(r"^(?:\d{4}-\d{1,2}-\d{1,2}(?:[T\s].*)?|\d{1,2}[/-]\d{1,2}[/-]\d{4}(?:\s.*)?)$")
_EXCEL_ISO_DATE_PATTERN = re.compile(r"^\d{4}-")


def _beneficiary_review_date_columns(columns):
    birth = _find(columns, "Date of Birth", "DoB")
    if birth == _find(columns, "Spouse DoB", "Spouse Date of Birth"):
        birth = None
    return birth, _find(columns, "Date of Identification"), _find(columns, "Created On")


def _beneficiary_review_date(value):
    if isinstance(value, str):
        value = value.strip()
        if not _EXCEL_DATE_PATTERN.fullmatch(value):
            return pd.NaT
        iso = bool(_EXCEL_ISO_DATE_PATTERN.match(value))
        value = pd.to_datetime(value, errors="coerce", dayfirst=not iso, format="ISO8601" if iso else None)
    if pd.isna(value) or not isinstance(value, date):
        return pd.NaT
    # Preserve the calendar day written in the source, even for offset timestamps.
    return pd.Timestamp(value).tz_localize(None)


def format_excel_dates(workbook: Any, number_format: str = EXCEL_DATE_FORMAT) -> None:
    """Make every recognised date an Excel date with one consistent display format."""
    parsed_dates = {}
    for sheet in workbook.worksheets:
        date_columns = set()
        for row in sheet.iter_rows():
            for cell in row:
                value=cell.value
                if value is None: continue
                if isinstance(value,(pd.Timestamp,date)):
                    cell.value=value.date() if hasattr(value,"date") else value
                    cell.number_format=number_format
                elif isinstance(value,str) and _EXCEL_DATE_PATTERN.match(value.strip()):
                    text=value.strip()
                    if text not in parsed_dates:
                        parsed=pd.to_datetime(text,errors="coerce",dayfirst=not bool(_EXCEL_ISO_DATE_PATTERN.match(text)))
                        parsed_dates[text]=None if pd.isna(parsed) else parsed.date()
                    if parsed_dates[text] is not None:
                        cell.value=parsed_dates[text]
                        cell.number_format=number_format
                if cell.is_date and number_format == EXPLORER_DATE_FORMAT:
                    date_columns.add(cell.column_letter)
        for column in date_columns:
            dimension = sheet.column_dimensions[column]
            dimension.width = max(dimension.width or 0, 22)


def versioned_dataset_name(filename: str) -> tuple[str, int] | None:
    """Return the canonical dataset and numeric copy version for a CSV name."""
    stem = Path(filename).stem.strip().lower()
    match = VERSION_SUFFIX.search(stem)
    version = int(match.group(1)) if match else 0
    if match: stem = stem[:match.start()]
    canonical = re.sub(r"[\s_-]+", "", stem)
    return (canonical, version) if canonical in FILES else None


def _safe_export(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    result.columns = [safe_spreadsheet_value(column) for column in result.columns]
    for column in result.columns:
        if result[column].dtype == object:
            result[column] = result[column].map(safe_spreadsheet_value)
    return result


@lru_cache(maxsize=128)
def _flag_schema(columns):
    primary = _find(columns, "Case ID", "Assessment ID", "Service ID", "Awareness ID", "Beneficiary ID")
    name=_find(columns,"Name (Filter Color Red)","Participant Name","Name / الأسم")
    case_id=_find(columns,"Case ID","Beneficiary ID")
    assessment_id=_find(columns,"Assessment ID")
    service_id=_find(columns,"Service ID")
    lawyer=_find(columns,"Lawyers","Lawyer","Created By","Created by")
    project=_find(columns,"Projects -","Project")
    location=_find(columns,"Project Location","Project location")
    phone=_find(columns,"Contact Number","Phone Number")
    dob=_find(columns,"Date of Birth","DoB")
    awareness_id=_find(columns,"Awareness ID")
    session_topic=_find(columns,"Session Topic","Topic")
    spouse_name=_find(columns,"Spouse name")
    spouse_dob=_find(columns,"Spouse DoB")
    marital_status=_find(columns,"Marital Statues","Marital Status")
    assessment_date=_find(columns,"Date of Assessment")
    identification_date=_find(columns,"Date of Identification")
    awareness_date=_find(columns,"Date of Session","Added On")
    created_on=_find(columns,"Created On")
    assessment_status=_find(columns,"Assessment Status")
    closure_request=_find(columns,"Request for Closed Status")
    legal_service_needed=_find(columns,"Type of Legal Service Needed")
    detained=_find(columns,"Is the beneficiary detained")
    immigration_charge=_find(columns,"Is it an immigration related charge")
    service_type=_find(columns,"Type of Service Provided")
    document_type=_find(columns,"Type of Document")
    court_verdict_detail=_find(columns,"Please specify the Court Verdict")
    other_document_detail=_find(columns,'Type of Document if "Other" please specify')
    legal_concern_specified=_find(columns,"Legal Concern Specified")
    legal_concern=_find(columns,"Legal Concern")
    detention_governorate=_find(columns,"Detention Governorate")
    service_date=_find(columns,"Date of Service Provision")
    return (primary, name, case_id, assessment_id, service_id, lawyer, project, location, phone, dob, awareness_id, session_topic, spouse_name, spouse_dob, marital_status, assessment_date, identification_date, awareness_date, created_on, assessment_status, closure_request, legal_service_needed, detained, immigration_charge, service_type, document_type, court_verdict_detail, other_document_detail, legal_concern_specified, legal_concern, detention_governorate, service_date)


def read_legal_csv_files(
    paths: Iterable[Path], operation: ImportOperation | None = None,
    progress: Callable[[int], None] | None = None,
) -> dict[str, bytes]:
    selected: dict[str, tuple[int, Path]] = {}
    for path in paths:
        if path.suffix.lower() != ".csv":
            continue
        parsed = versioned_dataset_name(path.name)
        if not parsed:
            continue
        name, version = parsed
        current = selected.get(name)
        if current is None or version > current[0] or (version == current[0] and path.stat().st_mtime > current[1].stat().st_mtime):
            selected[name] = (version, path)

    if operation:
        operation.plan(import_plan(selected))
    payload = {}
    for name, (_, path) in selected.items():
        if operation:
            operation.start(f"Reading:{name}")
        payload[name] = path.read_bytes()
        if operation:
            operation.finish(f"Reading:{name}")
            if progress:
                progress(operation.snapshot()["percent"])
    return payload


@dataclass
class LegalStore:
    frames: dict[str, pd.DataFrame]
    source: str
    warnings: list[str]
    dates: dict[str, list[str]] = field(default_factory=dict)
    flags: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    review_exclusions: list[dict[str, Any]] = field(default_factory=list)
    revision: str = field(default_factory=lambda: uuid4().hex, init=False)
    data_revision: str = field(default_factory=lambda: uuid4().hex, init=False)
    import_timings: dict[str, float] = field(default_factory=dict, init=False, repr=False)
    source_files: dict[str, bytes] = field(default_factory=dict, init=False, repr=False)
    session_upload: bool = field(default=False, init=False, repr=False)
    _persistent_cache_identity: str | None = field(default=None, init=False, repr=False)
    _overview_prepared: OrderedDict = field(default_factory=OrderedDict, init=False, repr=False)
    _metadata_cache: dict[str, Any] | None = field(default=None, init=False, repr=False)
    _deportation_dashboard_cache: dict[str, Any] | None = field(default=None, init=False, repr=False)
    _explorer_filter_cache: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _case_filter_cache: dict[str, Any] | None = field(default=None, init=False, repr=False)
    _review_cache: dict[tuple[str, str, int, bool], dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _lawyer_cache: dict[tuple[tuple[str, tuple[str, ...]], ...], dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _intelligence_cache: dict[tuple[Any, ...], dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _indicator_cache: dict[tuple[Any, ...], dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _indicator_prepared: Any = field(default=None, init=False, repr=False)
    _relation_cache: dict[tuple[str, str], dict[str, list[int]]] = field(default_factory=dict, init=False, repr=False)
    _search_cache: dict[str, pd.Series] = field(default_factory=dict, init=False, repr=False)
    _explorer_prepared: dict[str, Any] = field(default_factory=dict, init=False, repr=False)
    _analytics_prepared: dict = field(default_factory=dict, init=False, repr=False)
    _analytics_results: OrderedDict = field(default_factory=OrderedDict, init=False, repr=False)
    _processing_lock: Any = field(default_factory=RLock, init=False, repr=False)
    _processing_values: dict = field(default_factory=dict, init=False, repr=False)
    _processing_transforms: OrderedDict = field(default_factory=OrderedDict, init=False, repr=False)
    _processing_matches: dict = field(default_factory=dict, init=False, repr=False)
    _import_operation: Any = field(default=None, init=False, repr=False)
    _cache_lock: Lock = field(default_factory=Lock, init=False, repr=False)

    def __getstate__(self) -> dict[str, Any]:
        state = self.__dict__.copy()
        state.pop("_cache_lock", None)
        state.pop("_processing_lock", None)
        state["_import_operation"] = None
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.__dict__.update(state)
        self.data_revision = state.get("data_revision", state.get("revision", uuid4().hex))
        self._cache_lock = Lock()
        self._overview_prepared = OrderedDict()
        self._analytics_prepared = {}
        self._analytics_results = OrderedDict()
        self._processing_lock = RLock()

    @classmethod
    def from_folder(cls, path: Path, progress: Callable[[int], None] | None = None, *, exclusions: Any = (), operation: ImportOperation | None = None, reconcile_exclusions: Callable | None = None, use_cache: bool = True) -> "LegalStore":
        standalone = operation is None
        operation = operation or ImportOperation(source=path.name)
        payload = read_legal_csv_files((file for file in path.iterdir() if file.is_file()), operation, progress)
        result = cls.from_files(payload, str(path.resolve()), progress, exclusions=exclusions, operation=operation, reconcile_exclusions=reconcile_exclusions, use_cache=use_cache)
        if standalone:
            callbacks, operation.completion_callbacks = operation.completion_callbacks, []
            for callback in callbacks: callback()
        return result

    @classmethod
    @cancellable_import
    def from_files(cls, payload: dict[str, bytes], source: str, progress: Callable[[int], None] | None = None, *, exclusions: Any = (), operation: ImportOperation | None = None, reconcile_exclusions: Callable | None = None, use_cache: bool = True) -> "LegalStore":
        started = perf_counter()
        timings = {"csv_read": 0.0, "cleaning": 0.0, "cache_hit": 0, "cache_miss": 1, "cache_restore": 0.0}
        standalone = operation is None
        exclusions = list(exclusions)
        missing = [name for name in MANDATORY if name not in payload]
        if missing and not any(name in payload for name in INDEPENDENT):
            raise ValueError("Missing mandatory files: " + ", ".join(f"{x}.csv" for x in missing))
        frames: dict[str, pd.DataFrame] = {}
        dates: dict[str, list[str]] = {}
        warnings = [f"Optional file not loaded: {name}.csv" for name in OPTIONAL if name not in payload]
        supported = [(name, raw) for name, raw in payload.items() if name in FILES]
        operation = operation or ImportOperation(source=source)
        operation.plan(import_plan(name for name, _ in supported))
        for name, _ in supported: operation.finish(f"Reading:{name}")
        operation.start("Checking saved processing")
        cache_started = perf_counter()
        cache_identity = legal_processing_cache.cache_key(dict(supported), exclusions)
        restore_started = None
        def begin_cached_restore():
            nonlocal restore_started
            operation.finish("Checking saved processing")
            operation.replan(import_plan((name for name, _ in supported), cached=True))
            operation.start("Restoring saved processing")
            restore_started = perf_counter()
        cached = legal_processing_cache.load(cache_identity, before_restore=begin_cached_restore) if use_cache else None
        timings["cache_check"] = (restore_started or perf_counter()) - cache_started
        if cached is None and restore_started is not None:
            # Authenticated state from an incompatible runtime is still a miss.
            operation.replan(import_plan(name for name, _ in supported))
        operation.finish("Checking saved processing")
        operation.check_cancelled()
        if cached is not None:
            frames = {name: cached["frames"][name] for name, _ in supported}
            result = cls(frames, source, cached["warnings"], cached["dates"], cached["flags"], cached["review_exclusions"])
            result.source_files = dict(supported)
            result._persistent_cache_identity = cache_identity
            result._review_cache = cached["_review_cache"]
            if cached["_metadata_cache"] is not None:
                result._metadata_cache = {**cached["_metadata_cache"], "source": source, "revision": result.revision,
                    "sheets": sorted(cached["_metadata_cache"]["sheets"], key=lambda sheet: list(frames).index(sheet["id"]))}
            timings.update(cache_hit=1, cache_miss=0, cache_restore=perf_counter() - restore_started)
            operation.finish("Restoring saved processing")
            result._import_operation = operation
            operation.start("Applying exclusions")
            result.set_review_exclusions(exclusions)
            operation.finish("Applying exclusions")
            if reconcile_exclusions is not None:
                operation.start("Reconciling exclusions")
                reconcile_exclusions(result)
                operation.finish("Reconciling exclusions")
            for dataset in frames:
                task = f"Preparing review:{dataset}"
                if task not in operation.tasks: continue
                operation.start(task)
                if (dataset, "", 15, False) not in result._review_cache:
                    result.review(dataset, _prepare_only=True)
                operation.finish(task)
            operation.start("Preparing metadata")
            result.metadata()
            operation.finish("Preparing metadata")
            result._import_operation = None
            timings["total"] = perf_counter() - started
            result.import_timings = timings
            if progress: progress(operation.snapshot()["percent"])
            operation.check_cancelled()
            # This exact input already owns the latest snapshot. Avoid rewriting
            # it on every reopen; reconciliation is always rerun above.
            return result
        for index, (name, raw) in enumerate(supported, start=1):
            operation.start(f"Parsing:{name}")
            stage = perf_counter()
            try:
                df = pd.read_csv(io.BytesIO(raw), dtype=object, encoding="utf-8-sig", keep_default_na=name != "legalhotlines", low_memory=False)
            except UnicodeDecodeError:
                df = pd.read_csv(io.BytesIO(raw), dtype=object, encoding="cp1252", keep_default_na=name != "legalhotlines", low_memory=False)
            timings["csv_read"] += perf_counter() - stage
            operation.finish(f"Parsing:{name}")
            operation.start(f"Cleaning:{name}")
            stage = perf_counter()
            df.columns = [str(c).strip() or f"Column {i + 1}" for i, c in enumerate(df.columns)]
            absent = [c for c in REQUIRED_COLUMNS.get(name, ()) if c not in df.columns]
            if absent: raise ValueError(f"{name}.csv is missing required columns: {', '.join(absent)}")
            if name=="beneficiaries":
                consolidated=_find(list(df.columns),"Name (Filter Color Red)")
                parts=[]
                for part in ("First","Middle","Last"):
                    column=next((column for column in df.columns if SPLIT_NAME.match(column) and column.rstrip().lower().endswith(part.lower())),None)
                    if column:parts.append(column)
                if consolidated and parts:
                    composed=df[parts].fillna("").astype(str).apply(lambda row:" ".join(value.strip() for value in row if value.strip()),axis=1)
                    blank=df[consolidated].isna()|df[consolidated].astype(str).str.strip().eq("")
                    df.loc[blank,consolidated]=composed[blank]
            phone_column = _find(list(df.columns), "Contact Number" if name == "beneficiaries" else "Phone Number") if name in {"beneficiaries", "awareness"} else None
            if phone_column:
                df[phone_column] = df[phone_column].map(normalize_phone_value)
            drop = [c for c in df.columns if SPLIT_NAME.match(c) or (name == "legalservices" and SECURED_FILE in c and not c.rstrip().endswith(": URL"))]
            df = df.drop(columns=drop)
            # Keep the source CSV untouched while using the agreed terminology in
            # every platform view and every export generated from these frames.
            # CSV object columns contain strings and missing values. Transform each
            # distinct value once, preserving missing values and leading-zero IDs.
            df = df if name == "legalhotlines" else df.apply(lambda column: column.map(
                {value: replace_legal_assistance(value) for value in column.dropna().unique()},
                na_action="ignore",
            ) if column.dtype == object else column)
            date_cols = [c for c in df.columns if DATE_HINT.search(c)]
            request_date=_find(list(df.columns),"Date of the Request") if name=="assessments" else None
            beneficiary_review_dates = _beneficiary_review_date_columns(list(df.columns)) if name == "beneficiaries" else ()
            clean_dates=[] if name == "legalhotlines" else date_cols
            operation.advance(f"Cleaning:{name}",1,len(clean_dates)+1)
            for clean_index, column in enumerate(clean_dates,start=1):
                # Assessment Date of the Request is the sole source field entered as month/day/year.
                if column in beneficiary_review_dates:
                    parsed = distinct_transform(df[column], _beneficiary_review_date)
                else:
                    parsed = pd.to_datetime(df[column], errors="coerce", dayfirst=column != request_date, format="mixed")
                supplied=df[column].notna() & df[column].astype(str).str.strip().ne("")
                # Keep malformed spouse dates available to the review rule instead of
                # converting them to missing values during general date normalization.
                if parsed.notna().any() and not (name=="beneficiaries" and "spouse dob" in column.casefold() and parsed[supplied].isna().any()): df[column] = parsed
                operation.advance(f"Cleaning:{name}",clean_index+1,len(clean_dates)+1)
            frames[name] = df
            dates[name] = date_cols
            timings["cleaning"] += perf_counter() - stage
            operation.finish(f"Cleaning:{name}")
            if progress: progress(operation.snapshot()["percent"])
        from .linked_csv_enrichment import enrich_linked_csvs
        operation.start("Restoring linked fields")
        stage = perf_counter()
        enrich_linked_csvs(frames, dates, warnings, clean_id=clean_id, checkpoint=operation.check_cancelled)
        timings["linked_enrichment"] = perf_counter() - stage
        operation.finish("Restoring linked fields")
        result = cls(frames, source, warnings, dates)
        result.source_files = {name: raw for name, raw in supported}
        result._persistent_cache_identity = cache_identity
        result._import_operation = operation
        stage = perf_counter()
        result.flags = result._build_flags()
        timings["validation"] = perf_counter() - stage
        # Keep the base validation findings identical to the source import.
        # Exclusions customize review contexts, which are prepared next.
        operation.start("Applying exclusions")
        result.set_review_exclusions(exclusions)
        operation.finish("Applying exclusions")
        if reconcile_exclusions is not None:
            operation.start("Reconciling exclusions")
            reconcile_exclusions(result)
            operation.finish("Reconciling exclusions")
        # Build the expensive shared review contexts during import so opening a review page is immediate.
        core_available = all(name in result.frames for name in MANDATORY)
        review_datasets=[dataset for dataset in (*MANDATORY, "awareness") if dataset in result.frames and (core_available or dataset == "awareness")]
        stage = perf_counter()
        for index, dataset in enumerate(review_datasets, start=1):
            operation.start(f"Preparing review:{dataset}")
            result.review(dataset, _prepare_only=True)
            operation.finish(f"Preparing review:{dataset}")
            if progress: progress(operation.snapshot()["percent"])
        timings["review_preparation"] = perf_counter() - stage
        operation.start("Preparing metadata")
        stage = perf_counter()
        result.metadata()
        operation.finish("Preparing metadata")
        timings["metadata"] = perf_counter() - stage
        timings["total"] = perf_counter() - started
        result.import_timings = timings
        result._import_operation = None
        if progress: progress(operation.snapshot()["percent"])
        operation.check_cancelled()
        def save_successful_processing():
            legal_processing_cache.save(cache_identity, result)
            if not use_cache:
                from .legal_page_cache import clear
                clear()
        if standalone: save_successful_processing()
        else: operation.completion_callbacks.append(save_successful_processing)
        return result

    def metadata(self) -> dict[str, Any]:
        if self._metadata_cache is not None: return self._metadata_cache
        revision = self.revision
        core_available = all(name in self.frames for name in MANDATORY)
        if not core_available:
            result = {
                "ready": True, "source": self.source, "warnings": self.warnings, "revision": revision,
                "availability": {name: name in self.frames for name in FILES},
                "features": {"awareness": "awareness" in self.frames, "detention": False, "deportation": "deportationrecords" in self.frames},
                "sheets": [{"id": name, "name": DISPLAY_NAMES[name], "rows": len(df), "columns": [str(c) for c in df.columns]} for name, df in self.frames.items()],
                "months": self._months(), "reviewCounts": {name: sum(not row.get("overviewExcluded", False) for row in rows) for name, rows in self.flags.items()}, "overview": None,
            }
            self._metadata_cache = result
            return result
        overview = self._overview_metrics(self.frames)
        # Detention eligibility is driven by the Assessments dataset. Auxiliary
        # files can legitimately retain records from other projects.
        amal_only=self._amal_only_assessment_projects()
        review_counts={name: sum(not row.get("overviewExcluded",False) for row in rows) for name, rows in self.flags.items()}
        # The Beneficiaries Review badge follows the exact-name selector rule,
        # rather than counting prefix-based possible matches.
        review_counts["beneficiaries"]=sum(self.review("beneficiaries")["ruleCounts"].values())
        result = {
            "ready": True, "source": self.source, "warnings": self.warnings, "revision": revision,
            "availability": {name: name in self.frames for name in FILES},
            "features":{"awareness":"awareness" in self.frames,"detention":not amal_only,"deportation":"deportationrecords" in self.frames},
            "sheets": [{"id": name, "name": DISPLAY_NAMES[name], "rows": len(df), "columns": [str(c) for c in df.columns]} for name, df in self.frames.items()],
            "months": self._months(),
            "reviewCounts": review_counts,
            "overview": overview,
        }
        with self._cache_lock:
            if self.revision == revision:
                self._metadata_cache = result
                return result
        # An exclusion changed while this overview was being calculated.
        return self.metadata()

    _overview_dates = {
        "beneficiaries": ("Date of Identification",),
        "assessments": ("Date of Assessment",),
        "legalservices": ("Date of Service Provision", "Date of Service"),
        "followupslogbooks": ("Date of follow-up",),
        "legalfees": ("Paid date",),
        "awareness": ("Date of Session", "Added On"),
        "deportationrecords": ("Date of deporting", "Date of deportation"),
    }

    def _overview_values(self, dataset, frame, column, kind):
        # Cache exact row scopes to preserve pandas date inference for each selection.
        series = frame[column]
        key = (self.revision, dataset, column, kind, tuple(frame.index))
        with self._cache_lock:
            entry = self._overview_prepared.get(key)
            if entry is not None and entry[0].equals(series):
                self._overview_prepared.move_to_end(key)
                return entry[1]
        if kind == "dates":
            values = pd.to_datetime(series, errors="coerce", dayfirst=True)
        elif kind == "ids":
            values = series.map(clean_id)
        else:
            values = series.fillna("").astype(str).str.strip()
        with self._cache_lock:
            self._overview_prepared[key] = (series.copy(), values)
            self._overview_prepared.move_to_end(key)
            while len(self._overview_prepared) > 64:
                self._overview_prepared.popitem(last=False)
        return values

    def _overview_date_rows(self, dataset, frame, column, selections):
        if DATE_HINT.search(str(column)) and selections and all(YEAR_MONTH.fullmatch(selection_value(str(value))) for value in selections):
            values = self._overview_values(dataset, frame, column, "dates").dt.to_period("M").astype(str)
        else:
            values = self._overview_values(dataset, frame, column, "text")
        return frame[selection_mask(values, selections)]

    def _overview_case_rows(self, dataset, frame, candidates):
        """Resolve children against the full source, before activity dates are scoped."""
        if dataset not in ("beneficiaries", "assessments", "legalservices", "followupslogbooks", "legalfees"):
            return frame.iloc[0:0]
        direct = _find(list(frame.columns), "Case ID" if dataset == "beneficiaries" else "Beneficiary ID")
        if direct:
            return frame[self._overview_values(dataset, frame, direct, "ids").isin(candidates)]
        parent_dataset = "legalservices" if dataset in ("followupslogbooks", "legalfees") else "assessments"
        parent = self._overview_case_rows(parent_dataset, self.frames[parent_dataset], candidates)
        identifier = _find(list(parent.columns), "Service ID" if parent_dataset == "legalservices" else "Assessment ID")
        foreign = _find(list(frame.columns), *( ("Legal Service ID", "Service ID") if dataset == "legalfees" else ("Service ID",) if dataset == "followupslogbooks" else ("Assessment ID",)))
        return frame[self._overview_values(dataset, frame, foreign, "ids").isin(self._overview_values(parent_dataset, parent, identifier, "ids"))] if foreign and identifier else frame.iloc[0:0]

    def _overview_scope(self, projects, locations, months, filters, candidates=None):
        frames = {}
        release_assessments = None
        for dataset, source in self.frames.items():
            frame = self._overview_case_rows(dataset, source, candidates) if candidates is not None else source
            for hints, selections in (( ("Projects -", "Project"), projects), (("Project Location",), locations)):
                if not selections:
                    continue
                column = _find(list(frame.columns), *hints)
                if column:
                    frame = frame[selection_mask(self._overview_values(dataset, frame, column, "text"), selections)]
                elif dataset == "legalfees":
                    # Fees inherit dimensions from their associated service.
                    services = self.frames["legalservices"]
                    service_id = _find(list(services.columns), "Service ID")
                    foreign = _find(list(frame.columns), "Legal Service ID", "Service ID")
                    dimension = _find(list(services.columns), *hints)
                    frame = frame[frame[foreign].map(clean_id).isin(services.loc[selection_mask(services[dimension].fillna("").astype(str).str.strip(), selections), service_id].map(clean_id))] if foreign and service_id and dimension else frame.iloc[0:0]
                else:
                    frame = frame.iloc[0:0]
            if dataset == "assessments" and months:
                detained = _find(list(frame.columns), "Is the beneficiary detained")
                assessed = _find(list(frame.columns), "Date of Assessment")
                released = _find(list(frame.columns), "Date of the released or deported", "Date of Released", "Date of Release")
                release_assessments = frame.iloc[0:0]
                if detained and assessed and released:
                    dates = self._overview_values(dataset, frame, assessed, "dates")
                    eligible = frame[frame[detained].fillna("").astype(str).str.contains(r"\byes\b|نعم", case=False, regex=True) & dates.ge(pd.Timestamp("2026-01-01")) & dates.lt(pd.Timestamp("2027-01-01"))]
                    release_assessments = self._overview_date_rows(dataset, eligible, released, months)
            if months:
                date_column = _find(list(frame.columns), *self._overview_dates.get(dataset, ("__missing_date__",)))
                frame = self._overview_date_rows(dataset, frame, date_column, months) if date_column else frame.iloc[0:0]
            frames[dataset] = frame
        return frames, release_assessments

    def overview(self, projects=None, locations=None, months=None, filters=None):
        projects, locations, months = projects or [], locations or [], months or []
        filters = {key: values for key, values in (filters or {}).items() if values}
        if not self.metadata().get("overview"):
            raise ValueError("Overview requires beneficiaries, assessments, and legal services.")
        scope = self._overview_scopes()
        frames, releases = scope(projects, locations, months, filters)
        active = bool(projects or locations or months or filters)
        flags = None
        if active:
            flags = []
            for dataset, rows in self.flags.items():
                frame = frames.get(dataset)
                if frame is None:
                    continue
                # Findings retain their original source row number.
                indexes = set(frame.index)
                flags.extend(row for row in rows if row.get("row", 0) - 2 in indexes)
        metrics = self._overview_metrics(frames, flags, releases) if active else self.metadata()["overview"]
        unavailable = [name for name in ("awareness", "deportationrecords") if filters and name in self.frames]
        if unavailable:
            metrics = {**metrics}
            for dataset in unavailable:
                metrics["deportations" if dataset == "deportationrecords" else dataset] = None
        return {"overview": metrics, "filterOptions": self._overview_filter_options(projects, locations, months, filters, scope), "unavailable": unavailable}

    def overview_filters(self, projects=None, locations=None, months=None, filters=None):
        projects, locations, months = projects or [], locations or [], months or []
        filters = {key: values for key, values in (filters or {}).items() if values}
        if not self.metadata().get("overview"):
            raise ValueError("Overview requires beneficiaries, assessments, and legal services.")
        return {"filterOptions": self._overview_filter_options(projects, locations, months, filters, self._overview_scopes())}

    def _overview_scopes(self):
        # Share equivalent scopes within one request, including linked case IDs.
        scopes = {}
        candidates = {}
        def scope(projects, locations, months, filters):
            filter_key = tuple((key, tuple(values)) for key, values in sorted(filters.items()))
            key = (tuple(projects), tuple(locations), tuple(months), filter_key)
            if key not in scopes:
                if filter_key not in candidates:
                    candidates[filter_key] = self._case_candidate_ids("", filters) if filters else None
                scopes[key] = self._overview_scope(projects, locations, months, filters, candidates[filter_key])
            return scopes[key]
        return scope

    def _overview_filter_options(self, projects, locations, months, filters, scope):
        quick_options = {}
        for key in ("projects", "locations", "months"):
            scoped, scoped_releases = scope([] if key == "projects" else projects, [] if key == "locations" else locations, [] if key == "months" else months, filters)
            values = set()
            for dataset, frame in scoped.items():
                if dataset == "assessments" and scoped_releases is not None and key != "months":
                    frame = self.frames[dataset].loc[frame.index.union(scoped_releases.index)]
                hints = ("Projects -", "Project") if key == "projects" else ("Project Location",) if key == "locations" else self._overview_dates.get(dataset, ("__missing_date__",))
                column = _find(list(frame.columns), *hints)
                if column:
                    if key == "months":
                        values.update(self._overview_values(dataset, frame, column, "dates").dropna().dt.strftime("%Y-%m"))
                    else:
                        values.update(value for value in self._overview_values(dataset, frame, column, "text") if value)
                if dataset == "assessments" and key == "months":
                    release_column = _find(list(frame.columns), "Date of the released or deported", "Date of Released", "Date of Release")
                    detained_column = _find(list(frame.columns), "Is the beneficiary detained")
                    assessment_column = _find(list(frame.columns), "Date of Assessment")
                    status_column = _find(list(frame.columns), "Detainee current status")
                    if release_column and detained_column and assessment_column and status_column:
                        assessment_dates = self._overview_values(dataset, frame, assessment_column, "dates")
                        release_dates = self._overview_values(dataset, frame, release_column, "dates")
                        eligible = frame[detained_column].fillna("").astype(str).str.contains(r"\byes\b|نعم", case=False, regex=True) & frame[status_column].fillna("").astype(str).str.contains("released", case=False) & assessment_dates.ge(pd.Timestamp("2026-01-01")) & assessment_dates.lt(pd.Timestamp("2027-01-01")) & release_dates.ge(pd.Timestamp("2026-01-01")) & release_dates.lt(pd.Timestamp("2027-01-01"))
                        values.update(release_dates[eligible].dt.strftime("%Y-%m"))
            quick_options[key] = sorted(values, key=str.casefold)
        groups = self.case_filters(filters)["groups"]
        if projects or locations or months:
            quick_frames, quick_releases = scope(projects, locations, months, {})
            quick_ids = set()
            for dataset in ("beneficiaries", "assessments", "legalservices", "followupslogbooks", "legalfees"):
                if dataset in quick_frames:
                    quick_ids.update(self._case_ids_for_rows(dataset, quick_frames[dataset]))
            if quick_releases is not None:
                quick_ids.update(self._case_ids_for_rows("assessments", quick_releases))
            linked_groups = []
            for group in groups:
                linked_frame = self._overview_case_rows(group["dataset"], self.frames[group["dataset"]], quick_ids)
                columns = []
                for option in group["columns"]:
                    available = {str(item).casefold() for item in filter_values(linked_frame[option["name"]], option["name"])}
                    columns.append({**option, "values": [value for value in option["values"] if value.casefold() in available]})
                linked_groups.append({**group, "columns": columns})
            groups = linked_groups
        return {**quick_options, "groups": groups}

    def _overview_metrics(self, frames, flags=None, release_assessments=None):
        if flags is None:
            flags = [row for rows in self.flags.values() for row in rows]
        all_flags=[row for row in flags if not row.get("overviewExcluded")]
        severity=pd.Series([row["severity"] for row in all_flags],dtype=object).value_counts().to_dict()
        rules=pd.Series([row["rule"] for row in all_flags],dtype=object).value_counts().head(12).to_dict()
        lawyer_names:set[str]=set()
        for df in frames.values():
            lawyer=_find(list(df.columns),"Lawyers","Lawyer")
            if lawyer: lawyer_names.update(x for x in df[lawyer].fillna("").astype(str).str.strip() if x)
        assessments=frames["assessments"]
        services=frames["legalservices"]
        assessment_id=_find(list(assessments.columns),"Assessment ID")
        assessment_location=_find(list(assessments.columns),"Project Location","Project location")
        assessment_lawyer=_find(list(assessments.columns),"Lawyers","Lawyer")
        assessment_status=_find(list(assessments.columns),"Assessment Status")
        def grouped_counts(frame:pd.DataFrame,column:str|None,identifier:str|None)->list[dict[str,Any]]:
            if not column:return []
            values=frame[column].fillna("Unspecified").astype(str).str.strip().replace("","Unspecified")
            work=frame.assign(_overview_group=values)
            grouped=work.groupby("_overview_group")[identifier].agg(lambda items:items.map(clean_id).replace("",pd.NA).nunique()) if identifier else work.groupby("_overview_group").size()
            return [{"label":str(label),"count":int(count)} for label,count in grouped.sort_values(ascending=False).items()]
        overview_charts={
            "assessmentsByLocation":grouped_counts(assessments,assessment_location,assessment_id),
            "assessmentsByLawyer":grouped_counts(assessments,assessment_lawyer,assessment_id),
            "assessmentStatus":grouped_counts(assessments,assessment_status,assessment_id),
        }
        service_type=_find(list(services.columns),"Type of Service Provided","Type of Service")
        service_status=_find(list(services.columns),"Service Status","Status")
        service_id=_find(list(services.columns),"Service ID")
        representation=services[services[service_type].fillna("").astype(str).str.contains("representation",case=False,na=False)] if service_type else services.iloc[0:0]
        overview_charts["representationServiceStatus"]=grouped_counts(representation,service_status,service_id)
        detained_column=_find(list(assessments.columns),"Is the beneficiary detained")
        assessment_date=_find(list(assessments.columns),"Date of Assessment")
        detained_2026=assessments.iloc[0:0].copy()
        if detained_column and assessment_date:
            dates=pd.to_datetime(assessments[assessment_date],errors="coerce",dayfirst=True)
            detained=assessments[detained_column].fillna("").astype(str).str.contains(r"\byes\b|نعم",case=False,regex=True)
            detained_2026=assessments[detained&dates.ge(pd.Timestamp("2026-01-01"))&dates.lt(pd.Timestamp("2027-01-01"))].copy()
        release_source = release_assessments if release_assessments is not None else detained_2026
        current_status=_find(list(release_source.columns),"Detainee current status")
        release_date=_find(list(release_source.columns),"Date of the released or deported","Date of Released","Date of Release")
        release_rows=release_source[release_source[current_status].fillna("").astype(str).str.contains("released",case=False,na=False)] if current_status else release_source.iloc[0:0]
        if release_date:
            release_dates=pd.to_datetime(release_rows[release_date],errors="coerce",dayfirst=True)
            release_rows=release_rows[release_dates.ge(pd.Timestamp("2026-01-01"))&release_dates.lt(pd.Timestamp("2027-01-01"))]
        assessed_months=pd.to_datetime(detained_2026[assessment_date],errors="coerce",dayfirst=True).dt.to_period("M").value_counts() if assessment_date else pd.Series(dtype="int64")
        released_months=pd.to_datetime(release_rows[release_date],errors="coerce",dayfirst=True).dt.to_period("M").value_counts() if release_date else pd.Series(dtype="int64")
        periods=sorted(set(assessed_months.index).union(released_months.index))
        detention_trend=[{"month":period.strftime("%Y-%m"),"detainedAssessments":int(assessed_months.get(period,0)),"released":int(released_months.get(period,0))} for period in periods]
        governorate=_find(list(detained_2026.columns),"Detention Governorate")
        governorate_names={"anbar":"Al-Anbar","basra":"Al-Basrah","babil":"Babil","baghdad":"Baghdad","dhi qar":"Dhi Qar","diyala":"Diyala","duhok":"Dohuk","erbil":"Erbil","karbala":"Karbala","kirkuk":"Kirkuk","maysan":"Maysan","muthanna":"Al-Muthanna","najaf":"An-Najaf","ninewa":"Ninawa","qadisiyah":"Al-Qadisiyah","salah al din":"Salah al-Din","sulaymaniyah":"Al-Sulaimaniyah","wasit":"Wasit"}
        detention_map=[]
        if governorate:
            grouped:dict[str,dict[str,Any]]={}
            for raw,count in detained_2026[governorate].fillna("").astype(str).str.strip().value_counts().items():
                canonical=normalize_governorate(raw)
                label=governorate_names.get(canonical)
                if label:grouped[label]={"label":label,"count":int(count),"detained":int(count),"released":0,"values":[raw]}
            for raw,count in release_rows[governorate].fillna("").astype(str).str.strip().value_counts().items():
                canonical=normalize_governorate(raw)
                label=governorate_names.get(canonical)
                if not label:continue
                item=grouped.setdefault(label,{"label":label,"count":0,"detained":0,"released":0,"values":[]})
                item["released"]+=int(count)
                if raw not in item["values"]:item["values"].append(raw)
            detention_map=list(grouped.values())
        deportations=frames.get("deportationrecords",pd.DataFrame())
        deportation_governorate=_find(list(deportations.columns),"Governorate","Project Location","Project location")
        deportation_id=_find(list(deportations.columns),"PN ID","Deportation ID")
        deportation_rows=[]
        if deportation_governorate:
            grouped=deportations.assign(_governorate=deportations[deportation_governorate].map(normalize_governorate))
            grouped=grouped[grouped["_governorate"].ne("")]
            counts=grouped.groupby("_governorate")[deportation_id].agg(lambda values:values.map(clean_id).replace("",pd.NA).nunique()) if deportation_id else grouped.groupby("_governorate").size()
            deportation_rows=[{"label":governorate_names.get(str(name),str(name).title()),"count":int(count)} for name,count in counts.sort_values(ascending=False).items()]
        completed_representation=int(representation[service_status].fillna("").astype(str).str.contains("complete|closed|provided|done|اكتملت",case=False,regex=True).sum()) if service_status else 0
        representation_completion=completed_representation/max(len(representation),1)
        service_date=_find(list(services.columns),"Date of Service Provision","Date of Service")
        assessment_monthly=pd.to_datetime(assessments[assessment_date],errors="coerce",dayfirst=True).dt.to_period("M").value_counts() if assessment_date else pd.Series(dtype="int64")
        service_monthly=pd.to_datetime(services[service_date],errors="coerce",dayfirst=True).dt.to_period("M").value_counts() if service_date else pd.Series(dtype="int64")
        activity_periods=sorted(period for period in set(assessment_monthly.index).union(service_monthly.index) if pd.Period("2026-01",freq="M")<=period<pd.Period("2027-01",freq="M"))
        assessment_status_values=assessments[assessment_status].fillna("").astype(str).str.lower() if assessment_status else pd.Series("",index=assessments.index)
        assessment_dates=pd.to_datetime(assessments[assessment_date],errors="coerce",dayfirst=True) if assessment_date else pd.Series(pd.NaT,index=assessments.index)
        assessment_open_monthly=assessment_dates[assessment_status_values.str.contains("open|pend",regex=True)].dt.to_period("M").value_counts()
        assessment_closed_monthly=assessment_dates[assessment_status_values.str.contains("closed",regex=False)].dt.to_period("M").value_counts()
        activity_trend=[{"month":period.strftime("%Y-%m"),"assessments":int(assessment_monthly.get(period,0)),"open":int(assessment_open_monthly.get(period,0)),"closed":int(assessment_closed_monthly.get(period,0)),"services":int(service_monthly.get(period,0))} for period in activity_periods]
        # Legal Assistance is reported as representation activity in the Overview.
        representation_activity=services[services[service_type].fillna("").astype(str).str.contains("representation|assistance",case=False,regex=True,na=False)] if service_type else services.iloc[0:0]
        representation_trend=[]
        if service_date:
            service_dates=pd.to_datetime(representation_activity[service_date],errors="coerce",dayfirst=True)
            monthly_activity=representation_activity.assign(_month=service_dates.dt.to_period("M"))
            monthly_activity=monthly_activity[monthly_activity["_month"].notna()]
            def representation_monthly_counts(frame:pd.DataFrame)->pd.Series:
                if service_id:return frame.groupby("_month")[service_id].agg(lambda values:values.map(clean_id).replace("",pd.NA).nunique())
                return frame.groupby("_month").size()
            monthly_counts=representation_monthly_counts(monthly_activity)
            if service_status:
                closed_mask=monthly_activity[service_status].fillna("").astype(str).str.contains("complete|closed|provided|done|اكتملت",case=False,regex=True)
                closed_counts=representation_monthly_counts(monthly_activity[closed_mask])
                open_counts=representation_monthly_counts(monthly_activity[~closed_mask])
            else:
                closed_counts=pd.Series(dtype="int64")
                open_counts=monthly_counts
            representation_trend=[{"month":period.strftime("%Y-%m"),"representation":int(count),"open":int(open_counts.get(period,0)),"closed":int(closed_counts.get(period,0))} for period,count in monthly_counts.sort_index().items() if pd.Period("2026-01",freq="M")<=period<pd.Period("2027-01",freq="M")]
        service_location=_find(list(services.columns),"Project Location","Project location")
        location_rows:dict[str,dict[str,Any]]={}
        def add_location_rows(frame:pd.DataFrame,column:str|None,metric:str)->None:
            if not column:return
            for location,count in frame[column].fillna("Unspecified").astype(str).str.strip().replace("","Unspecified").value_counts().items():
                row=location_rows.setdefault(str(location),{"location":str(location),"assessments":0,"representationServices":0,"closedRepresentationServices":0,"openRepresentationServices":0,"detained":0,"released":0,"completionRate":0.0})
                row[metric]+=int(count)
        add_location_rows(assessments,assessment_location,"assessments")
        add_location_rows(representation,service_location,"representationServices")
        add_location_rows(detained_2026,assessment_location,"detained")
        add_location_rows(release_rows,assessment_location,"released")
        for location,row in location_rows.items():
            if service_location and service_status and row["representationServices"]:
                scoped=representation[representation[service_location].fillna("Unspecified").astype(str).str.strip().replace("","Unspecified").eq(location)]
                closed_mask=scoped[service_status].fillna("").astype(str).str.contains("complete|closed|provided|done|اكتملت",case=False,regex=True)
                row["closedRepresentationServices"]=int(closed_mask.sum())
                row["openRepresentationServices"]=int((~closed_mask).sum())
                row["completionRate"]=float(row["closedRepresentationServices"]/len(scoped))
        location_performance=sorted(location_rows.values(),key=lambda row:(row["assessments"],row["representationServices"],row["detained"]),reverse=True)
        latest_activity=activity_trend[-1] if activity_trend else None
        previous_activity=activity_trend[-2] if len(activity_trend)>1 else None
        change=(latest_activity["assessments"]-previous_activity["assessments"]) if latest_activity and previous_activity else None
        highest_detained=max(location_performance,key=lambda row:row["detained"],default=None)
        insight=(f"Assessments {'increased' if change>=0 else 'decreased'} by {abs(change):,} compared with {previous_activity['month']}." if change is not None else "Monthly assessment movement will appear once two reporting months are available.")
        if highest_detained and highest_detained["detained"]:insight+=f" {highest_detained['location']} has the highest 2026 detention caseload ({highest_detained['detained']:,})."
        gender=_find(list(assessments.columns),"Gender")
        age_group=_find(list(assessments.columns),"UNHCR Age Group","Age group")
        def missing_count(column:str|None)->int:return int(assessments[column].isna().sum()+assessments[column].fillna("").astype(str).str.strip().eq("").sum()) if column else 0
        quality=[{"label":"Missing lawyer","count":missing_count(assessment_lawyer)},{"label":"Missing project location","count":missing_count(assessment_location)},{"label":"Missing assessment status","count":missing_count(assessment_status)},{"label":"Missing gender or age group","count":int(((assessments[gender].isna()|assessments[gender].fillna("").astype(str).str.strip().eq(""))|(assessments[age_group].isna()|assessments[age_group].fillna("").astype(str).str.strip().eq(""))).sum()) if gender and age_group else 0}]
        return {"beneficiaries":len(frames["beneficiaries"]),"assessments":len(frames["assessments"]),"services":len(frames["legalservices"]),
                         "followups":len(frames["followupslogbooks"]) if "followupslogbooks" in frames else None,
                         "fees":len(frames["legalfees"]) if "legalfees" in frames else None,
                         "awareness":len(frames["awareness"]) if "awareness" in frames else None,
                         "deportations":len(frames["deportationrecords"]) if "deportationrecords" in frames else None,
                         "lawyers":len(lawyer_names),"totalFlags":len(all_flags),"severity":severity,"rules":rules,
                         "charts":overview_charts,"representationCompletionRate":representation_completion,"activityTrend":activity_trend,"representationTrend":representation_trend,"locationPerformance":location_performance,"insight":insight,"dataQuality":quality,"deportationsByGovernorate":deportation_rows,"detention2026":{"trend":detention_trend,"map":detention_map}}

    def deportation_dashboard(self, filters:dict[str,list[str]]|None=None,search:str="") -> dict[str, Any]:
        if not filters and not search and self._deportation_dashboard_cache is not None:return self._deportation_dashboard_cache
        source=self.frames.get("deportationrecords")
        if source is None: raise ValueError("deportationrecords.csv is not loaded.")
        source_ident=_find(list(source.columns),"PN ID","Deportation ID")
        source_date=_find(list(source.columns),"Date Of Deportation Knowledge","Date of Deportation Knowledge","Date of deporting","Deportation Date")
        filter_columns=[column for column in source.columns if source[column].nunique(dropna=True)<=200]
        filter_options={"__reviewStyle":["true"]}
        for column in filter_columns:
            if DATE_HINT.search(str(column)):
                months=pd.to_datetime(source[column],errors="coerce",dayfirst=True).dt.to_period("M").astype(str)
                filter_options[str(column)]=sorted(month for month in months.unique() if month!="NaT")
            else:
                filter_options[str(column)]=sorted({str(value).strip() for value in source[column].dropna() if str(value).strip()})
        if source_date:filter_options["Month"]=filter_values(source[source_date],"Date")
        facet_series={str(column):(pd.to_datetime(source[column],errors="coerce",dayfirst=True).dt.to_period("M").astype(str) if DATE_HINT.search(str(column)) else source[column].fillna("").astype(str).str.strip()) for column in source.columns}
        if source_date:facet_series["Month"]=pd.to_datetime(source[source_date],errors="coerce",dayfirst=True).dt.to_period("M").astype(str)
        linked=available_values(facet_series,filters,pd.Series(source.index.isin(self.explorer_preparation("deportationrecords").select(search,{})),index=source.index))
        filter_options={key:linked.get(key,values) for key,values in filter_options.items()}
        df=source
        for column,values in (filters or {}).items():
            if not values:continue
            if column=="Month" and source_date:
                months=pd.to_datetime(df[source_date],errors="coerce",dayfirst=True).dt.to_period("M").astype(str)
                df=df[selection_mask(months, values)]
                continue
            if column not in df.columns:continue
            if DATE_HINT.search(str(column)):
                months=pd.to_datetime(df[column],errors="coerce",dayfirst=True).dt.to_period("M").astype(str)
                df=df[selection_mask(months, values)]
            else:df=df[selection_mask(df[column].fillna("").astype(str).str.strip(), values)]
        ident=_find(list(df.columns),"PN ID","Deportation ID")
        date_col=source_date
        fields=[("Governorate","Governorate","Project Location","Project location"),("Destination","Destination","Country of destination","Deported to"),("Nationality","Nationality"),("Authority","Authority","Detaining Authority"),("Project","Project","Projects -")]
        metric=df[ident].map(clean_id).replace("",pd.NA) if ident else pd.Series(df.index.astype(str),index=df.index)
        total=int(metric.nunique())
        charts=[]
        for title,*hints in fields:
            column=_find(list(df.columns),*hints)
            if not column: continue
            values=df[column].fillna("").astype(str).str.strip()
            working=pd.DataFrame({"label":values,"metric":metric});working=working[working.label.ne("")]
            counts=working.groupby("label").metric.nunique().sort_values(ascending=False).head(12)
            charts.append({"id":column,"title":f"Deportations by {title.lower()}","kind":"bar","multiChoice":False,"rows":[{"label":str(label),"count":int(count),"percent":int(count)/total if total else 0} for label,count in counts.items()]})
        trend=[]
        if date_col:
            months=pd.to_datetime(df[date_col],errors="coerce",dayfirst=True).dt.to_period("M")
            working=df.assign(_month=months); working=working[working._month.notna()]
            working=working.assign(_metric=metric.loc[working.index]);counts=working.groupby("_month")._metric.nunique()
            trend=[{"label":str(month),"count":int(count),"percent":int(count)/total if total else 0} for month,count in counts.items()]
        kpis=[("Deportation records",total),("Destinations",next((len(chart["rows"]) for chart in charts if "destination" in chart["title"]),0)),("Nationalities",next((len(chart["rows"]) for chart in charts if "nationality" in chart["title"]),0)),("Authorities",next((len(chart["rows"]) for chart in charts if "authority" in chart["title"]),0))]
        result={"page":"deportation","measure":"records","total":total,"filteredRows":len(df),"kpis":[{"label":label,"value":value,"format":"number"} for label,value in kpis],"trend":trend,"charts":charts,"flow":[],"filterOptions":filter_options}
        if not filters and not search:self._deportation_dashboard_cache=result
        return result

    def _months(self) -> list[str]:
        values: set[str] = set()
        for name in ("assessments", "legalservices"):
            if name not in self.frames: continue
            column = _find(list(self.frames[name].columns), "Date of Assessment", "Date of Service Provision")
            if column:
                series = pd.to_datetime(self.frames[name][column], errors="coerce")
                values.update(series.dropna().dt.strftime("%Y-%m"))
        return sorted(values)

    @staticmethod
    def _flag(rows: list[dict[str, Any]], dataset: str, rule: str, severity: str, index: Any, row: pd.Series, detail: str) -> None:
        (primary, name, case_id, assessment_id, service_id, lawyer, project, location, phone, dob, awareness_id, session_topic, spouse_name, spouse_dob, marital_status, assessment_date, identification_date, awareness_date, created_on, assessment_status, closure_request, legal_service_needed, detained, immigration_charge, service_type, document_type, court_verdict_detail, other_document_detail, legal_concern_specified, legal_concern, detention_governorate, service_date) = _flag_schema(tuple(row.index))
        spouse_age=age_from_date(row.get(spouse_dob,"")) if spouse_dob else None
        rows.append({"dataset": dataset, "rule": rule, "severity": severity, "row": int(index) + 2,
                     "recordId": clean_id(row.get(primary, "")) if primary else "", "name":clean_id(row.get(name,"")) if name else "",
                     "caseId":clean_id(row.get(case_id,"")) if case_id else "", "assessmentId":clean_id(row.get(assessment_id,"")) if assessment_id else "",
                     "serviceId":clean_id(row.get(service_id,"")) if service_id else "", "detail": detail,
                     "lawyer":clean_id(row.get(lawyer,"")) if lawyer else "", "project":clean_id(row.get(project,"")) if project else "",
                     "location":clean_id(row.get(location,"")) if location else "", "phone":clean_id(row.get(phone,"")) if phone else "",
                     "dateOfBirth":display_value(row.get(dob,"")) if dob else "", "beneficiaryAge":age_from_date(row.get(dob,"")) if dob else None, "awarenessId":clean_id(row.get(awareness_id,"")) if awareness_id else "",
                     "sessionTopic":clean_id(row.get(session_topic,"")) if session_topic else "",
                     "spouseName":clean_id(row.get(spouse_name,"")) if spouse_name else "", "spouseDateOfBirth":display_value(row.get(spouse_dob,"")) if spouse_dob else "", "spouseAge":spouse_age,
                     "maritalStatus":clean_id(row.get(marital_status,"")) if marital_status else "",
                     "assessmentDate":display_value(row.get(assessment_date,"")) if assessment_date else "", "identificationDate":display_value(row.get(identification_date,"")) if identification_date else "", "awarenessDate":display_value(row.get(awareness_date,"")) if awareness_date else "", "createdOn":display_value(row.get(created_on,"")) if created_on else "", "assessmentStatus":clean_id(row.get(assessment_status,"")) if assessment_status else "", "legalServiceNeeded":clean_id(row.get(legal_service_needed,"")) if legal_service_needed else "", "beneficiaryDetained":clean_id(row.get(detained,"")) if detained else "", "immigrationRelatedCharge":clean_id(row.get(immigration_charge,"")) if immigration_charge else "", "serviceTypeProvided":clean_id(row.get(service_type,"")) if service_type else "", "typeOfDocument":clean_id(row.get(document_type,"")) if document_type else "", "courtVerdictDetail":clean_id(row.get(court_verdict_detail,"")) if court_verdict_detail else "", "otherDocumentDetail":clean_id(row.get(other_document_detail,"")) if other_document_detail else "", "legalConcernSpecified":clean_id(row.get(legal_concern_specified,"")) if legal_concern_specified else "", "legalConcern":clean_id(row.get(legal_concern,"")) if legal_concern else "", "detentionGovernorate":clean_id(row.get(detention_governorate,"")) if detention_governorate else "",
                     "serviceDate":display_value(row.get(service_date,"")) if service_date else "",
                     "linkedServiceCount":0, "linkedServiceStatuses":"",
                     "requestForClosedStatus":clean_id(row.get(closure_request,"")) if closure_request else "",
                     "action":ACTIONS.get(rule,"Review the source record, verify the information, and document the correction.")})

    @staticmethod
    def _duplicate_context(key: str, members: list[str] | set[str], settings: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "version": 1,
            "key": str(key).strip(),
            "members": sorted({clean_id(member) for member in members if clean_id(member)}),
            "settings": dict(sorted((settings or {}).items())),
        }

    @staticmethod
    def _finding_identifier(row: dict[str, Any], identifier_type: str) -> str:
        fields = {
            "caseId": "caseId",
            "assessmentId": "assessmentId",
            "serviceId": "serviceId",
            "awarenessId": "awarenessId",
            "awarenessName": "name",
        }
        value = clean_id(row.get(fields.get(identifier_type, identifier_type), ""))
        return " ".join(value.casefold().split()) if identifier_type == "awarenessName" else value

    def _hotline_flags(self, compare_chars: int = 15, allow_variations: bool = True, group_names: bool = True):
        from .hotline_review import findings
        return findings(self, compare_chars, allow_variations, group_names)

    def _build_flags(self) -> dict[str, list[dict[str, Any]]]:
        core = all(name in self.frames for name in MANDATORY)
        actions = [("legalhotlines", lambda: self._hotline_flags()[0])] if "legalhotlines" in self.frames else []
        if core:
            actions += [("beneficiaries", self._beneficiary_flags), ("assessments", self._assessment_flags), ("legalservices", self._service_flags)]
        if "awareness" in self.frames: actions.append(("awareness", self._awareness_flags))
        result = {}
        for dataset, action in actions:
            if self._import_operation: self._import_operation.start(f"Validating:{dataset}")
            result[dataset] = action()
            if self._import_operation: self._import_operation.finish(f"Validating:{dataset}")
        return result

    def _processing_records(self, frame, task, offset=0, total=None):
        total = len(frame) if total is None else total
        for count, item in enumerate(source_records(frame), start=1):
            yield item
            if self._import_operation and (count % 256 == 0 or count == len(frame)):
                self._import_operation.advance(task, offset + count, total)

    def _prepared_column(self, dataset, column, transform):
        key = (dataset, column, transform)
        if key not in self._processing_values:
            self._processing_values[key] = distinct_transform(self.frames[dataset][column], transform)
        return self._processing_values[key]

    def _prepared_transform(self, value, transform):
        key = (transform, type(value), str(value))
        with self._processing_lock:
            cache = self._processing_transforms
            if key not in cache:
                cache[key] = transform(value)
                if len(cache) > 8192: cache.popitem(last=False)
            else: cache.move_to_end(key)
            return cache[key]

    def _name_similarity(self, first, second):
        return self._prepared_transform((first, second), _ordered_name_similarity)

    def indicator_preparation(self):
        # Local import avoids the reporting module's dependency on store helpers.
        from .indicator_reporting import PreparedIndicatorData
        with self._cache_lock:
            if self._indicator_prepared is None:
                self._indicator_prepared = PreparedIndicatorData(self.frames)
            return self.revision, self._indicator_prepared

    def set_review_exclusions(self, exclusions: Any) -> None:
        normalized=[]
        for entry in exclusions:
            if isinstance(entry, tuple):
                rule, value=entry; item={"dataset":"beneficiaries","rule":str(rule).strip(),"identifierType":"caseId","identifierValue":clean_id(value)}
            else:
                item={"dataset":str(entry.get("dataset", "beneficiaries")).strip(),"rule":str(entry.get("rule", "")).strip(),"identifierType":str(entry.get("identifierType", "caseId")).strip(),"identifierValue":str(entry.get("identifierValue", entry.get("caseId", ""))).strip()}
                if item["identifierType"] == "awarenessName": item["identifierValue"]=" ".join(item["identifierValue"].casefold().split())
                else: item["identifierValue"]=clean_id(item["identifierValue"])
                if isinstance(entry.get("duplicateContext"),dict): item["duplicateContext"]=entry["duplicateContext"]
                if entry.get("pendingRecheck"): item["pendingRecheck"]=True
                if entry.get("pendingSince"): item["pendingSince"]=str(entry["pendingSince"])
            if all(item.values()): normalized.append(item)
        with self._cache_lock:
            if normalized == self.review_exclusions:
                return
            self.review_exclusions = normalized
            self.revision = uuid4().hex
            self._overview_prepared.clear()
            self._indicator_cache.clear()
            self._indicator_prepared = None
            self._explorer_prepared.clear()
            self._analytics_prepared.clear()
            self._analytics_results.clear()
            self._explorer_filter_cache.clear()
            self._linked_case_cache={}
            # Synchronize invalidation with review preparation so an old
            # calculation cannot repopulate the cache after a saved exclusion.
            self._review_cache.clear()
            self._metadata_cache = None

    def _excluded_case_ids(self, rule: str) -> set[str]:
        return {row["identifierValue"] for row in self.review_exclusions if row["dataset"] == "beneficiaries" and row["rule"] == rule and row["identifierType"] == "caseId" and not row.get("pendingRecheck")}

    def _is_excluded(self, row: dict[str, Any]) -> bool:
        if not self.review_exclusions: return False
        fields={"hotlineId":clean_id(row.get("hotlineId", "")),"caseId":clean_id(row.get("caseId", "")),"assessmentId":clean_id(row.get("assessmentId", "")),"serviceId":clean_id(row.get("serviceId", "")),"awarenessId":clean_id(row.get("awarenessId", "")),"awarenessName":" ".join(str(row.get("name", "")).casefold().split())}
        rules={row.get("rule")}
        matching=[entry for entry in self.review_exclusions if entry["dataset"] == row.get("dataset") and entry["rule"] in rules and fields.get(entry["identifierType"], "") == entry["identifierValue"]]
        if any(entry.get("pendingRecheck") for entry in matching):
            row["duplicateRecheck"] = True
        return any(not entry.get("pendingRecheck") for entry in matching)

    def duplicate_contexts_for_exclusions(self, exclusions: list[dict[str, Any]]) -> dict[tuple[str, str, str, str], dict[str, Any]]:
        """Resolve current duplicate groups without applying saved exclusions."""
        resolved:dict[tuple[str,str,str,str],dict[str,Any]]={}
        cache:dict[tuple[Any,...],list[dict[str,Any]]]={}
        for entry in exclusions:
            dataset=str(entry.get("dataset","beneficiaries"));rule=str(entry.get("rule",""))
            if dataset not in self.frames or (dataset in MANDATORY and not all(name in self.frames for name in MANDATORY)):
                continue
            if rule not in DUPLICATE_RECHECK_RULES:
                continue
            identifier_type=str(entry.get("identifierType","caseId"));identifier_value=str(entry.get("identifierValue",entry.get("caseId",""))).strip()
            saved_context=entry.get("duplicateContext") if isinstance(entry.get("duplicateContext"),dict) else {}
            settings=saved_context.get("settings",{}) if isinstance(saved_context.get("settings",{}),dict) else {}
            cache_key=(dataset,rule,tuple(sorted(settings.items())))
            rows=cache.get(cache_key)
            if rows is None:
                if dataset=="legalhotlines":
                    rows=self._hotline_flags(int(settings.get("nameCompareChars",15)),bool(settings.get("allowNameVariations",True)),group_names=rule==HOTLINE_COMBINED_NAME_RULE)[0]
                elif dataset=="beneficiaries" and rule=="Possible duplicate name":
                    rows=self._name_match_flags(int(settings.get("nameCompareChars",15)),bool(settings.get("allowNameVariations",False)),bool(settings.get("exactMatchesOnly",False)))
                elif dataset=="beneficiaries" and rule=="Possible duplicate contact and name":
                    rows=self._contact_name_match_flags()
                elif dataset=="assessments" and rule=="Selected month with previous assessment":
                    rows=self._assessment_month_flags(str(settings.get("comparisonMonth","")))[0]
                elif dataset=="legalservices" and rule=="Current and previous month duplicate":
                    rows=self._service_month_flags(str(settings.get("comparisonMonth","")))[0]
                else:
                    rows=[row for row in self.flags.get(dataset,[]) if row.get("rule")==rule]
                cache[cache_key]=rows
            current=next((row.get("duplicateContext") for row in rows if (dataset!="legalhotlines" or row.get("rule")==rule) and self._finding_identifier(row,identifier_type)==identifier_value and isinstance(row.get("duplicateContext"),dict)),None)
            if current:
                resolved[(dataset,rule,identifier_type,identifier_value)]=current
        return resolved

    def _beneficiary_birth_date_match_flags(self, frame: pd.DataFrame) -> list[dict[str, Any]]:
        birth, identification, created = _beneficiary_review_date_columns(list(frame.columns))
        if not birth or not (identification or created):
            return []
        if frame.empty:
            return []
        birth_days = distinct_transform(frame[birth], _beneficiary_review_date).dt.normalize()
        comparisons = [
            (label, birth_days.eq(distinct_transform(frame[column], _beneficiary_review_date).dt.normalize()))
            for label, column in (("Date of Identification", identification), ("Created On", created))
            if column
        ]
        matches = pd.DataFrame(dict(comparisons), index=frame.index)
        out: list[dict[str, Any]] = []
        for index, matched in matches.loc[matches.any(axis=1)].iterrows():
            fields = " and ".join(matched.index[matched])
            self._flag(out, "beneficiaries", BIRTH_DATE_MATCH_RULE, "Medium", index, frame.loc[index],
                       f"Date of birth matches {fields}.")
        return out

    def _beneficiary_flags(self) -> list[dict[str, Any]]:
        df = self.frames["beneficiaries"]; out: list[dict[str, Any]] = self._name_match_flags(excluded_case_ids=self._excluded_case_ids("Possible duplicate name"))
        out += self._contact_name_match_flags(excluded_case_ids=self._excluded_case_ids("Possible duplicate contact and name"))
        out += self._beneficiary_birth_date_match_flags(df)
        phone = _find(list(df.columns), "Contact Number")
        if phone:
            ignored_prefixes = ("54","55","15","93","94","95","96","98","99","62","46","89","6939","4915","2376","9054","2951","4916")
            for i, value in df[phone].items():
                digits = phone_digits(value)
                if not digits or len(digits) == 1 or len(digits) == 11 or digits.startswith(ignored_prefixes): continue
                self._flag(out, "beneficiaries", "Invalid contact number", "Medium", i, df.loc[i], f"{len(digits)} digits")
        total = _find(list(df.columns), "# total assessments")
        if total:
            for i in df.index[pd.to_numeric(df[total], errors="coerce").fillna(0).eq(0)]: self._flag(out,"beneficiaries","Case without assessment","High",i,df.loc[i],"# total assessments is 0")
        age = _find(list(df.columns), "Age")
        if age:
            numeric = pd.to_numeric(df[age], errors="coerce")
            bad = df[age].isna() | numeric.isna() | numeric.lt(0) | numeric.gt(110)
            for i in df.index[bad]: self._flag(out,"beneficiaries","Invalid age","High",i,df.loc[i],"Age is blank, non-numeric, below 0, or above 110")
            marital = _find(list(df.columns), "Marital Statues", "Marital Status")
            if marital:
                partnered = df[marital].fillna("").astype(str).str.lower().str.contains("married|divorc|separat|widow|متزوج|منفصل|ارمل", regex=True)
                dob_column=_find(list(df.columns),"Date of Birth","DoB")
                current_ages=df[dob_column].pipe(distinct_transform, age_from_date) if dob_column else pd.Series(None,index=df.index,dtype=object)
                effective_ages=pd.Series([int(current_ages[i]) if pd.notna(current_ages[i]) else (int(numeric[i]) if pd.notna(numeric[i]) else None) for i in df.index],index=df.index)
                under_18=effective_ages.map(lambda value:value is not None and value < 18)
                for i in df.index[partnered & under_18]: self._flag(out,"beneficiaries","Marital status below 18","Warning",i,df.loc[i],f"Current age is {effective_ages[i]} based on date of birth" if pd.notna(current_ages[i]) else f"Recorded age is {effective_ages[i]}; date of birth is unavailable")
                spouse_dob = _find(list(df.columns), "Spouse DoB")
                if spouse_dob:
                    spouse_age=df[spouse_dob].pipe(distinct_transform, age_from_date)
                    spouse_under_18=spouse_age.map(lambda value:value is not None and value < 18)
                    for i in df.index[partnered & spouse_under_18]: self._flag(out,"beneficiaries","Spouse below 18","Warning",i,df.loc[i],f"Spouse is {spouse_age[i]} years old based on date of birth")
        spouse_dob=_find(list(df.columns),"Spouse DoB")
        if spouse_dob:
            spouse_values=df[spouse_dob]
            spouse_supplied=spouse_values.notna() & spouse_values.astype(str).str.strip().ne("")
            parsed_spouse_dob=pd.to_datetime(spouse_values,errors="coerce",dayfirst=True)
            for i in df.index[spouse_supplied & parsed_spouse_dob.isna()]:
                self._flag(out,"beneficiaries","Invalid age","High",i,df.loc[i],"Spouse DoB is not a valid date")
            for i in df.index[spouse_supplied & parsed_spouse_dob.notna() & parsed_spouse_dob.gt(pd.Timestamp.today().normalize())]:
                self._flag(out,"beneficiaries","Invalid age","High",i,df.loc[i],"Spouse DoB is later than the current date")
        community = _find(list(df.columns), "Community Type")
        nationality = _find(list(df.columns), "Nationality")
        project = _find(list(df.columns), "Project")
        for i, row in source_records(df):
            community_value = clean_id(row.get(community, "")) if community else ""
            nationality_value = clean_id(row.get(nationality, "")) if nationality else ""
            project_value = clean_id(row.get(project, "")) if project else ""
            normalized_community = normalize_name(community_value)
            normalized_nationality = normalize_name(nationality_value)
            normalized_project = re.sub(r"\s+", " ", project_value).strip().casefold()
            problems: list[str] = []
            if not community_value: problems.append("Community Type is blank")
            if not nationality_value: problems.append("Nationality is blank")
            if not project_value: problems.append("Project is blank")
            is_idp = "idp" in normalized_community or "نازح" in normalized_community
            is_non_syrian_refugee = "nonsyrianrefugee" in normalized_community or ("غيرسوري" in normalized_community and "لاج" in normalized_community)
            is_syrian_refugee = not is_non_syrian_refugee and ("syrianrefugee" in normalized_community or ("سوري" in normalized_community and "لاج" in normalized_community))
            is_iraqi = "iraq" in normalized_nationality or "عراق" in normalized_nationality
            is_syrian = "syria" in normalized_nationality or "سوري" in normalized_nationality
            if community_value and not (is_idp or is_syrian_refugee or is_non_syrian_refugee):
                problems.append(f"Unexpected Community Type: {community_value}")
            if is_idp:
                if not is_iraqi: problems.append("IDP Community Type requires Iraqi nationality")
                if normalized_project != "unhcr 2026 - amal camp": problems.append("IDP Community Type is permitted only for AMAL Camp")
            elif is_syrian_refugee and not is_syrian:
                problems.append("Syrian Refugee Community Type requires Syrian nationality")
            elif is_non_syrian_refugee and (is_iraqi or is_syrian):
                problems.append("Non-Syrian Refugee Community Type cannot have Iraqi or Syrian nationality")
            if problems:
                self._flag(out, "beneficiaries", "Check Community Type vs Nationality", "High", i, row, "; ".join(problems))
        return out

    def _name_match_flags(self, compare_chars: int = 15, allow_variations: bool = False, exact_only: bool = False, excluded_case_ids: set[str] | None = None) -> list[dict[str, Any]]:
        df=self.frames["beneficiaries"]; name=_find(list(df.columns),"Name (Filter Color Red)");project=_find(list(df.columns),"Projects -","Project");case_id=_find(list(df.columns),"Case ID")
        if not name or not project: return []
        match_key=("name",compare_chars,allow_variations,exact_only,tuple(sorted(excluded_case_ids or set())))
        if match_key in self._processing_matches: return [dict(row) for row in self._processing_matches[match_key]]
        bounded_chars=max(10,min(30,compare_chars))
        normalized=self._prepared_column("beneficiaries",name,normalize_name)
        excluded = {clean_id(case) for case in (excluded_case_ids or set()) if clean_id(case)}
        project_groups={
            "unhcr 2026 - erbil":"North Iraq",
            "unhcr 2026 - mosul & kirkuk":"North Iraq",
            "unhcr 2026 - suli":"North Iraq",
            "unhcr 2026 - baghdad":"South (Baghdad + Gov)",
            "unhcr 2026 - gov":"South (Baghdad + Gov)",
            "unhcr 2026 - amal camp":"AMAL",
        }
        normalized_projects=self._prepared_column("beneficiaries",project,_normalized_project)
        south_projects={"unhcr 2026 - baghdad","unhcr 2026 - gov"}
        eligible={
            int(i):("South Iraq" if normalized_projects[i] in south_projects else (project_groups.get(normalized_projects[i]) or normalized_projects[i] or f"Unspecified project {i}"),text)
            for i,text in normalized.items() if text and (not excluded or not case_id or clean_id(df.loc[i, case_id]) not in excluded)
        } if exact_only else {int(i):(project_groups.get(normalized_projects[i],""),text[:bounded_chars]) for i,text in normalized.items() if len(text)>=bounded_chars and normalized_projects[i] in project_groups and (not excluded or not case_id or clean_id(df.loc[i, case_id]) not in excluded)}
        matches:dict[int,set[int]]=defaultdict(set)
        if exact_only or not allow_variations:
            groups:dict[tuple[str,str],list[int]]=defaultdict(list)
            for i,(project_group,prefix) in eligible.items(): groups[(project_group,prefix)].append(i)
            for indexes in groups.values():
                import_checkpoint()
                if len(indexes)<2: continue
                for i in indexes: matches[i].update(j for j in indexes if j!=i)
        else:
            buckets:dict[tuple[str,str],list[tuple[int,str]]]=defaultdict(list)
            for i,(project_group,prefix) in eligible.items():
                import_checkpoint()
                bucket=(project_group,prefix[:2])
                for j,other in buckets[bucket]:
                    if self._name_similarity(prefix,other)>=0.90:
                        matches[i].add(j);matches[j].add(i)
                buckets[bucket].append((i,prefix))
        out=[]
        mode="with small spelling differences allowed" if allow_variations else "exactly"
        components:dict[int,str]={};component_members:dict[int,set[int]]={};visited:set[int]=set()
        for start in matches:
            if start in visited: continue
            stack=[start];members:set[int]=set()
            while stack:
                current=stack.pop()
                if current in members: continue
                members.add(current);stack.extend(matches[current])
            visited.update(members);group_key=f"{eligible[start][0]}:{min(members)}"
            for member in members:
                components[member]=group_key
                component_members[member]=members
        for i, peers in matches.items():
            project_group=eligible[i][0]
            detail=f"{project_group}: full normalized name exactly matches {len(peers)} other record(s)" if exact_only else f"{project_group}: first {bounded_chars} normalized characters match {mode} with {len(peers)} other record(s)"
            self._flag(out,"beneficiaries","Possible duplicate name","High",i,df.loc[i],detail)
            lawyer_column=_find(list(df.columns),"Lawyers","Lawyer")
            out[-1]["duplicateMatches"]=[{"caseId":clean_id(df.loc[peer,case_id]) if case_id else "", "row":int(peer)+2, "lawyer":clean_id(df.loc[peer,lawyer_column]) if lawyer_column else "Unassigned", "matchType":"exact" if normalized[peer]==normalized[i] else "similar"} for peer in sorted(peers)]
            out[-1]["duplicateGroup"]=components[i]
            out[-1]["nameMatchMode"]="exact" if any(normalized[peer] == normalized[i] for peer in peers) else "variation"
            out[-1]["duplicateSimilarity"]=round(max(self._name_similarity(normalized[i],normalized[peer]) for peer in peers)*100)
            member_ids=[clean_id(df.loc[member,case_id]) if case_id else f"row:{member + 2}" for member in component_members[i]]
            out[-1]["duplicateContext"]=self._duplicate_context(
                f"{project_group}:{eligible[i][1]}",
                member_ids,
                {"nameCompareChars":bounded_chars,"allowNameVariations":bool(allow_variations),"exactMatchesOnly":bool(exact_only)},
            )
        self._add_beneficiary_duplicate_context(out)
        if len(self._processing_matches) < 8: self._processing_matches[match_key] = [dict(row) for row in out]
        return out

    def _contact_name_match_flags(self, excluded_case_ids: set[str] | None = None) -> list[dict[str, Any]]:
        """Flag likely duplicate beneficiaries with the same contact and a near-identical name."""
        df=self.frames["beneficiaries"]
        name=_find(list(df.columns),"Name (Filter Color Red)")
        project=_find(list(df.columns),"Projects -","Project")
        contact=_find(list(df.columns),"Contact Number")
        case_id=_find(list(df.columns),"Case ID")
        marker_columns=[column for column in (
            _find(list(df.columns),"# UNHCR"),
            _find(list(df.columns),"ID Number"),
            _find(list(df.columns),"Individual Number ASSISIT"),
            _find(list(df.columns),"Spouse name"),
        ) if column]
        if not name or not project or not contact or not marker_columns:
            return []
        excluded={clean_id(case) for case in (excluded_case_ids or set()) if clean_id(case)}
        project_groups={
            "unhcr 2026 - erbil":"North Iraq",
            "unhcr 2026 - mosul & kirkuk":"North Iraq",
            "unhcr 2026 - suli":"North Iraq",
            "unhcr 2026 - baghdad":"South (Baghdad + Gov)",
            "unhcr 2026 - gov":"South (Baghdad + Gov)",
            "unhcr 2026 - amal camp":"AMAL",
        }
        normalized_names=self._prepared_column("beneficiaries",name,normalize_name)
        normalized_projects=self._prepared_column("beneficiaries",project,_normalized_project)
        contacts=self._prepared_column("beneficiaries",contact,phone_digits)
        eligible:dict[int,tuple[str,str,str]]={}
        for i in df.index:
            normalized_name=normalized_names[i]
            project_group=project_groups.get(normalized_projects[i],"")
            contact_number=contacts[i]
            has_marker=any(clean_id(df.loc[i,column]) for column in marker_columns)
            is_excluded=bool(excluded) and case_id and clean_id(df.loc[i,case_id]) in excluded
            if normalized_name and contact_number and project_group and has_marker and not is_excluded:
                eligible[int(i)]=(project_group,contact_number,normalized_name)
        groups:dict[tuple[str,str],list[int]]=defaultdict(list)
        for i,(project_group,contact_number,_) in eligible.items():
            groups[(project_group,contact_number)].append(i)
        matches:dict[int,set[int]]=defaultdict(set)
        for indexes in groups.values():
            import_checkpoint()
            if len(indexes)<2:
                continue
            for position,i in enumerate(indexes):
                for j in indexes[position+1:]:
                    if self._name_similarity(eligible[i][2],eligible[j][2]) >= .90:
                        matches[i].add(j)
                        matches[j].add(i)
        components:dict[int,str]={};component_members:dict[int,set[int]]={};visited:set[int]=set()
        for start in matches:
            if start in visited:
                continue
            stack=[start];members:set[int]=set()
            while stack:
                current=stack.pop()
                if current in members:
                    continue
                members.add(current)
                stack.extend(matches[current])
            visited.update(members)
            group_key=f"contact-name:{eligible[start][0]}:{eligible[start][1]}:{min(members)}"
            for member in members:
                components[member]=group_key
                component_members[member]=members
        out=[]
        for i,peers in matches.items():
            project_group,contact_number,normalized_name=eligible[i]
            strongest=max(round(self._name_similarity(normalized_name,eligible[peer][2])*100) for peer in peers)
            self._flag(out,"beneficiaries","Possible duplicate contact and name","High",i,df.loc[i],f"{project_group}: contact number {contact_number} matches {len(peers)} other record(s); strongest normalized-name similarity is {strongest}%")
            lawyer_column=_find(list(df.columns),"Lawyers","Lawyer")
            out[-1]["duplicateMatches"]=[{"caseId":clean_id(df.loc[peer,case_id]) if case_id else "", "row":int(peer)+2, "lawyer":clean_id(df.loc[peer,lawyer_column]) if lawyer_column else "Unassigned", "matchType":"contact-and-name"} for peer in sorted(peers)]
            out[-1]["duplicateGroup"]=components[i]
            out[-1]["nameMatchMode"]="contact-and-name"
            out[-1]["duplicateSimilarity"]=strongest
            member_ids=[clean_id(df.loc[member,case_id]) if case_id else f"row:{member + 2}" for member in component_members[i]]
            out[-1]["duplicateContext"]=self._duplicate_context(f"{project_group}:{contact_number}",member_ids)
        self._add_beneficiary_duplicate_context(out)
        return out

    def _add_beneficiary_duplicate_context(self, rows: list[dict[str, Any]]) -> None:
        """Attach assessment needs and linked legal-fee details to duplicate beneficiary rows."""
        if not rows:
            return

        def append_unique(mapping: dict[str, list[str]], key: str, value: Any) -> None:
            cleaned=clean_id(value)
            if key and cleaned and cleaned not in mapping[key]:
                mapping[key].append(cleaned)

        assessment_ids:dict[str,list[str]]=defaultdict(list)
        legal_needs:dict[str,list[str]]=defaultdict(list)
        assessments=self.frames.get("assessments")
        if assessments is not None:
            beneficiary_column=_find(list(assessments.columns),"Beneficiary ID","Case ID")
            assessment_column=_find(list(assessments.columns),"Assessment ID")
            need_column=_find(list(assessments.columns),"Type of Legal Service Needed")
            if beneficiary_column:
                for _,assessment in source_records(assessments):
                    case_id=clean_id(assessment.get(beneficiary_column,""))
                    if not case_id:
                        continue
                    if assessment_column:
                        append_unique(assessment_ids,case_id,assessment.get(assessment_column,""))
                    if need_column:
                        append_unique(legal_needs,case_id,assessment.get(need_column,""))

        service_ids:dict[str,list[str]]=defaultdict(list)
        services=self.frames.get("legalservices")
        if services is not None:
            service_column=_find(list(services.columns),"Service ID")
            beneficiary_column=_find(list(services.columns),"Beneficiary ID","Case ID")
            assessment_column=_find(list(services.columns),"Assessment ID")
            assessment_to_cases={assessment_id:case_id for case_id,values in assessment_ids.items() for assessment_id in values}
            for _,service in source_records(services):
                case_id=clean_id(service.get(beneficiary_column,"")) if beneficiary_column else ""
                if not case_id and assessment_column:
                    case_id=assessment_to_cases.get(clean_id(service.get(assessment_column,"")),"")
                if case_id and service_column:
                    append_unique(service_ids,case_id,service.get(service_column,""))

        fee_ids:dict[str,list[str]]=defaultdict(list)
        amounts:dict[str,list[str]]=defaultdict(list)
        fees=self.frames.get("legalfees")
        if fees is not None:
            fee_column=_find(list(fees.columns),"Fee ID","Legal Fee ID")
            amount_column=_find(list(fees.columns),"Amount Spent (IQD)","Amount Spent","Total Cost")
            beneficiary_column=_find(list(fees.columns),"Beneficiary ID","Case ID")
            assessment_column=_find(list(fees.columns),"Assessment ID")
            service_column=_find(list(fees.columns),"Legal Service ID","Service ID")
            assessment_to_cases={assessment_id:case_id for case_id,values in assessment_ids.items() for assessment_id in values}
            service_to_cases={service_id:case_id for case_id,values in service_ids.items() for service_id in values}
            for _,fee in source_records(fees):
                case_id=clean_id(fee.get(beneficiary_column,"")) if beneficiary_column else ""
                if not case_id and assessment_column:
                    case_id=assessment_to_cases.get(clean_id(fee.get(assessment_column,"")),"")
                if not case_id and service_column:
                    case_id=service_to_cases.get(clean_id(fee.get(service_column,"")),"")
                if not case_id:
                    continue
                if fee_column:
                    append_unique(fee_ids,case_id,fee.get(fee_column,""))
                if amount_column:
                    append_unique(amounts,case_id,display_value(fee.get(amount_column,"")))

        for row in rows:
            case_id=clean_id(row.get("caseId",""))
            row["feeId"] = ", ".join(fee_ids.get(case_id,[]))
            row["amountSpentIqd"] = ", ".join(amounts.get(case_id,[]))
            row["legalServiceNeeded"] = ", ".join(legal_needs.get(case_id,[]))

    def _assessment_reconciliation_flags(self, df: pd.DataFrame, services: pd.DataFrame) -> list[dict[str, Any]]:
        assessment_id=_find(list(df.columns),"Assessment ID");service_assessment=_find(list(services.columns),"Assessment ID")
        if not assessment_id or not service_assessment:return []
        assessment_date=_find(list(df.columns),"Date of Assessment")
        assessment_dates=pd.to_datetime(df[assessment_date],errors="coerce",dayfirst=True) if assessment_date else pd.Series(pd.NaT,index=df.index)
        assessment_dates_by_row=dict(zip(df.index,assessment_dates.tolist()))
        assessment_documents=_find(list(df.columns),"Type of Documents to be issued");service_documents=_find(list(services.columns),"Type of Document")
        service_needed=_find(list(df.columns),"Type of Legal Service Needed");service_provided=_find(list(services.columns),"Type of Service Provided")
        linked_documents:dict[str,list[str]]=defaultdict(list);linked_services:dict[str,list[str]]=defaultdict(list)
        for _,service in self._processing_records(services,"Checking relationships:assessments",total=len(services)+len(df)):
            linked_id=clean_id(service.get(service_assessment,""))
            if not linked_id:continue
            if service_documents:linked_documents[linked_id].extend(self._prepared_transform(service.get(service_documents,""),split_multi_value))
            if service_provided:linked_services[linked_id].extend(self._prepared_transform(service.get(service_provided,""),split_multi_value))
        out=[]
        for i,row in self._processing_records(df,"Checking relationships:assessments",offset=len(services),total=len(services)+len(df)):
            current_id=clean_id(row.get(assessment_id,""))
            if not current_id or pd.isna(assessment_dates_by_row[i]) or assessment_dates_by_row[i] < pd.Timestamp("2026-01-01"):continue
            requested_documents=self._prepared_transform(row.get(assessment_documents,""),split_multi_value) if assessment_documents else []
            delivered_documents=linked_documents.get(current_id,[])
            requested_document_map={self._prepared_transform(item,normalize_document_label):item for item in requested_documents if self._prepared_transform(item,normalize_document_label)}
            delivered_document_map={self._prepared_transform(item,normalize_document_label):item for item in delivered_documents if self._prepared_transform(item,normalize_document_label)}
            requested_display=", ".join(dict.fromkeys(requested_documents));delivered_display=", ".join(dict.fromkeys(delivered_documents))
            missing_in_services=[raw for key,raw in requested_document_map.items() if key not in delivered_document_map]
            missing_in_assessment=[raw for key,raw in delivered_document_map.items() if key not in requested_document_map]
            # Show one actionable finding per assessment.  If both directions
            # differ, correcting the requested document first takes priority.
            finding,missing=("Missing Type of Document in Services",missing_in_services) if missing_in_services else ("Missing Type of Document in Assessment",missing_in_assessment)
            if missing:
                self._flag(out,"assessments","Type of document in Assessments vs Services","Medium",i,row,f"{finding}: {', '.join(missing)}")
                out[-1].update({"comparisonFinding":finding,"assessmentDocuments":requested_display,"serviceDocuments":delivered_display,"missingValues":", ".join(missing)})
            requested_types=self._prepared_transform(row.get(service_needed,""),split_multi_value) if service_needed else []
            provided_types=linked_services.get(current_id,[])
            requested_type_map={self._prepared_transform(item,normalize_legal_service_type):item for item in requested_types if self._prepared_transform(item,normalize_legal_service_type)}
            provided_type_keys={self._prepared_transform(item,normalize_legal_service_type) for item in provided_types if self._prepared_transform(item,normalize_legal_service_type)}
            missing_types=[raw for key,raw in requested_type_map.items() if key not in provided_type_keys]
            if missing_types:
                self._flag(out,"assessments","Type of Legal Service in Assessment vs Services","Medium",i,row,f"Missing linked legal service type(s): {', '.join(missing_types)}")
                out[-1].update({"requestedServiceTypes":", ".join(dict.fromkeys(requested_types)),"providedServiceTypes":", ".join(dict.fromkeys(provided_types)),"missingValues":", ".join(missing_types)})
        return out

    def _future_date_flags(self, dataset: str, rule: str, fields: tuple[str, ...]) -> list[dict[str, Any]]:
        df=self.frames[dataset]; today=pd.Timestamp(date.today()); out=[]
        columns=[(label,_find(list(df.columns),label)) for label in fields]
        parsed=[(label,scalar_dates(df[column])) for label,column in columns if column]
        future_indexes=set()
        for _,values in parsed: future_indexes.update(values.index[values.notna() & values.dt.normalize().gt(today)])
        for i in df.index:
            if i not in future_indexes: continue
            future=[f"{label}: {values[i].strftime('%d/%m/%Y')}" for label,values in parsed if pd.notna(values[i]) and values[i].normalize()>today]
            self._flag(out,dataset,rule,"Medium",i,df.loc[i],"; ".join(future))
        return out

    def _assessment_flags(self) -> list[dict[str, Any]]:
        df = self.frames["assessments"]; services = self.frames["legalservices"]
        if self._import_operation: self._import_operation.start("Checking relationships:assessments")
        out: list[dict[str, Any]] = self._assessment_reconciliation_flags(df,services)
        if self._import_operation:
            self._import_operation.finish("Checking relationships:assessments")
            self._import_operation.start("Validating:assessments")
        out += self._future_date_flags("assessments","Assessment date after today",("Date of Assessment","Date of the released or deported","Date of Detention","Date of Assessment Closure","Date of the Request"))
        beneficiary = _find(list(df.columns), "Beneficiary ID"); assessment = _find(list(df.columns), "Assessment ID")
        assessment_date=_find(list(df.columns),"Date of Assessment"); status=_find(list(df.columns), "Assessment Status")
        if beneficiary:
            ids=df[beneficiary].map(clean_id)
            assessment_months=pd.to_datetime(df[assessment_date],errors="coerce",dayfirst=True).dt.to_period("M") if assessment_date else pd.Series(pd.NaT,index=df.index)
            same_month_counts=pd.Series(list(zip(ids,assessment_months)),index=df.index)
            same_month_counts=same_month_counts[(ids.ne("")) & assessment_months.notna()].value_counts()
            open_status=status and df[status].fillna("").astype(str).str.contains("open",case=False,regex=False)
            open_counts=ids[open_status & ids.ne("")].value_counts() if isinstance(open_status,pd.Series) else pd.Series(dtype="int64")
            ids=ids.to_dict();assessment_months=assessment_months.to_dict()
            same_month_counts=same_month_counts.to_dict();open_counts=open_counts.to_dict()
            for i in df.index:
                reasons=[]
                month_count=int(same_month_counts.get((ids[i],assessment_months[i]),0)) if ids[i] and pd.notna(assessment_months[i]) else 0
                if month_count>=2: reasons.append(f"{month_count} assessments in {assessment_months[i]}")
                open_count=int(open_counts.get(ids[i],0)) if ids[i] else 0
                if isinstance(open_status,pd.Series) and bool(open_status[i]) and open_count>=2: reasons.append(f"{open_count} Open assessments")
                if reasons:
                    self._flag(out,"assessments","Beneficiary has multiple assessments","Medium",i,df.loc[i],"; ".join(reasons))
                    out[-1]["duplicateGroup"]=f"assessment-beneficiary:{ids[i]}"
                    related={j for j in df.index if ids[j] == ids[i] and ((pd.notna(assessment_months[i]) and assessment_months[j] == assessment_months[i]) or (isinstance(open_status,pd.Series) and bool(open_status[i]) and bool(open_status[j])))}
                    member_ids=[clean_id(df.loc[j,assessment]) if assessment else f"row:{j + 2}" for j in related]
                    out[-1]["duplicateContext"]=self._duplicate_context(f"assessment-beneficiary:{ids[i]}",member_ids)
                    out[-1]["duplicateMatchRows"]=[int(j)+2 for j in sorted(related) if j != i]
        total = _find(list(df.columns), "# Total Services")
        if total:
            for i in df.index[pd.to_numeric(df[total],errors="coerce").fillna(0).eq(0)]: self._flag(out,"assessments","Assessment without services","High",i,df.loc[i],"# Total Services is 0")
        elif assessment:
            service_assessment = _find(list(services.columns), "Assessment ID")
            linked = set(services[service_assessment].map(clean_id)) if service_assessment else set()
            for i in df.index[~df[assessment].map(clean_id).isin(linked)]: self._flag(out,"assessments","Assessment without services","High",i,df.loc[i],"No linked legal service")
        need = _find(list(df.columns), "Type of Legal Service Needed")
        if status:
            st = df[status].fillna("").astype(str).str.lower()
            for i in df.index[st.str.contains("pend")]: self._flag(out,"assessments","Pending assessment","Medium",i,df.loc[i],"Assessment status is Pending")
            if need:
                only_c = df[need].fillna("").astype(str).str.lower().str.contains("counselling") & ~df[need].fillna("").astype(str).str.lower().str.contains("assistance|representation")
                for i in df.index[st.str.contains("open") & only_c]: self._flag(out,"assessments","Open counselling-only assessment","Medium",i,df.loc[i],"Open assessment needs counselling only")
            service_assessment=_find(list(services.columns),"Assessment ID")
            service_status=_find(list(services.columns),"Service Status","Status")
            service_id=_find(list(services.columns),"Service ID")
            if assessment and service_assessment and service_status:
                linked=services.assign(_assessment_id=services[service_assessment].map(clean_id))
                linked_groups={key:group for key,group in linked.groupby("_assessment_id",sort=False)}
                for i in df.index[st.str.contains("open")]:
                    assessment_id=clean_id(df.at[i,assessment])
                    if not assessment_id: continue
                    assessment_services=linked_groups.get(assessment_id,linked.iloc[0:0])
                    if assessment_services.empty: continue
                    statuses=[clean_id(value) for value in assessment_services[service_status] if clean_id(value)]
                    terminal=lambda value: bool(re.search(r"\b(closed|completed?|provided|done)\b|اكتملت|مغلقة",value,re.I)) and not bool(re.search(r"\b(not completed|uncompleted|in[- ]?process|open|pending)\b|قيد",value,re.I))
                    if len(statuses)==len(assessment_services) and all(terminal(value) for value in statuses):
                        service_ids=[clean_id(value) for value in assessment_services[service_id]] if service_id else []
                        self._flag(out,"assessments","Open assessment with all services closed","Low",i,df.loc[i],f"Open assessment has {len(assessment_services)} linked service(s), all with a closed or completed status")
                        out[-1].update({"linkedServiceCount":len(assessment_services),"linkedServiceStatuses":", ".join(dict.fromkeys(statuses)),"serviceId":", ".join(value for value in service_ids if value)})
        detained = _find(list(df.columns), "Is the beneficiary detained")
        immigration = _find(list(df.columns), "Is it an immigration related charge")
        if detained and immigration:
            yes = df[detained].fillna("").astype(str).str.lower().str.contains("yes|نعم")
            no = df[detained].fillna("").astype(str).str.lower().str.contains("^no|لا")
            charge = df[immigration].fillna("").astype(str).str.strip(); charge_yes = charge.str.lower().str.contains("yes|نعم")
            community=_find(list(df.columns),"Community Type"); date_col=_find(list(df.columns),"Date of Assessment")
            refugee=df[community].fillna("").astype(str).str.contains("refugee",case=False,regex=False) if community else pd.Series(False,index=df.index)
            dates=pd.to_datetime(df[date_col],errors="coerce") if date_col else pd.Series(pd.NaT,index=df.index)
            eligible=refugee & dates.notna() & dates.dt.year.ge(2026)
            for i in df.index[eligible & yes & ~charge_yes]: self._flag(out,"assessments","Detention/immigration inconsistency","High",i,df.loc[i],f"Refugee assessment dated {dates[i].strftime('%d/%m/%Y')}: Detained is Yes but immigration charge is blank or No")
            for i in df.index[eligible & no & charge.ne("")]: self._flag(out,"assessments","Detention/immigration inconsistency","High",i,df.loc[i],f"Refugee assessment dated {dates[i].strftime('%d/%m/%Y')}: Detained is No but immigration charge is populated")
        date_of_birth=_find(list(df.columns),"Date of Birth","DoB")
        if detained and date_of_birth:
            detained_yes=df[detained].fillna("").astype(str).str.contains(r"\byes\b|نعم",case=False,regex=True)
            ages=df[date_of_birth].pipe(distinct_transform, age_from_date)
            for i in df.index[detained_yes & ages.map(lambda age: age is not None and age < 10)]:
                self._flag(out,"assessments","Detained beneficiary below 10 years","High",i,df.loc[i],f"Detained beneficiary is {ages[i]} years old")
        detention_governorate=_find(list(df.columns),"Detention Governorate");project=_find(list(df.columns),"Projects -","Project");location=_find(list(df.columns),"Project Location")
        if detention_governorate and (project or location):
            for i,row in source_records(df):
                if not detained or not re.search(r"\byes\b|نعم",clean_id(row.get(detained,"")),re.I): continue
                if project and re.search(r"\bamal\b",clean_id(row.get(project,"")),re.I): continue
                detained_place=normalize_governorate(row.get(detention_governorate,""))
                project_key=re.sub(r"\s+"," ",clean_id(row.get(project,""))).casefold() if project else ""
                expected={ASSESSMENT_PROJECT_GOVERNORATES[project_key]} if project_key in ASSESSMENT_PROJECT_GOVERNORATES else {normalize_governorate(row.get(column,"")) for column in (project,location) if column and normalize_governorate(row.get(column,""))}
                if expected and not detained_place:
                    self._flag(out,"assessments","Detention Governorate mismatch","Medium",i,row,f"Detention Governorate is missing; expected one of: {', '.join(sorted(expected))}")
                elif detained_place and expected and detained_place not in expected:
                    self._flag(out,"assessments","Detention Governorate mismatch","Medium",i,row,f"Detention Governorate {clean_id(row.get(detention_governorate,''))} does not match Project/Project Location ({', '.join(sorted(expected))})")
        if need:
            blank = df[need].isna() | df[need].astype(str).str.strip().eq("")
            for i in df.index[blank]: self._flag(out,"assessments","Blank legal service need","High",i,df.loc[i],"Type of Legal Service Needed is blank")
            if assessment:
                service_assessment=_find(list(services.columns),"Assessment ID"); provided=_find(list(services.columns),"Type of Service Provided")
                delivered:dict[str,str]={}
                if service_assessment and provided:
                    delivered=services.assign(_aid=services[service_assessment].map(clean_id)).groupby("_aid")[provided].apply(lambda x:" ".join(x.dropna().astype(str)).lower()).to_dict()
                documents_to_issue=_find(list(df.columns),"Type of Documents to be issued")
                age_col=_find(list(df.columns),"Age")
                created_column=_find(list(df.columns),"Created On")
                created_dates=scalar_dates(df[created_column]) if created_column else pd.Series(pd.NaT,index=df.index)
                adult_ages=pd.to_numeric(df[age_col],errors="coerce") if age_col else pd.Series(float("nan"),index=df.index)
                for i,row in source_records(df):
                    wanted=str(row.get(need,"") or "").lower(); actual=delivered.get(clean_id(row.get(assessment,"")),"")
                    if detained and immigration and re.search("yes|نعم",str(row.get(detained,"")),re.I) and re.search("yes|نعم",str(row.get(immigration,"")),re.I) and "counselling" in actual and not re.search("assistance|representation",actual): self._flag(out,"assessments","Detained beneficiary has counselling only","High",i,row,"Detained immigration case has counselling only")
                    created_on=created_dates[i]
                    age_is_adult=age_col and adult_ages[i]>18
                    requests_representation="representation" in wanted
                    requests_counselling="counselling" in wanted
                    if age_is_adult and requests_representation and requests_counselling and not pd.isna(created_on) and created_on >= pd.Timestamp("2026-01-01") and "counselling" not in actual: self._flag(out,"assessments","Adult representation without counselling","Medium",i,row,"Adult assessment requests representation and counselling, but linked legal services have no counselling")
                    community=_find(list(df.columns),"Community Type")
                    non_idp=community and not re.search("idp|نازح",str(row.get(community,"")),re.I)
                    not_detained=detained and re.search("^no|لا",str(row.get(detained,"")),re.I)
                    requested_documents={document.strip() for document in re.split(r"[,;]",clean_id(row.get(documents_to_issue,""))) if document.strip()} if documents_to_issue else set()
                    only_exempt_documents=bool(requested_documents) and all(any(exception in document.casefold() for exception in REPRESENTATION_DOCUMENT_EXCEPTIONS) for document in requested_documents)
                    if non_idp and not_detained and not only_exempt_documents and not pd.isna(created_on) and created_on >= pd.Timestamp("2026-01-01") and re.search("assistance|representation",actual):
                        self._flag(out,"assessments","Representation while not detained","Medium",i,row,"Non-IDP has Assistance/Representation, was created in 2026 or later, and is not detained")
                        out[-1]["typeOfDocument"]=clean_id(row.get(documents_to_issue,"")) if documents_to_issue else ""
        without_services_case_ids={item.get("caseId","") for item in out if item.get("rule")=="Assessment without services" and item.get("caseId")}
        suppressed_when_without_services={"Adult representation without counselling","Type of Legal Service in Assessment vs Services","Type of document in Assessments vs Services"}
        if without_services_case_ids:
            out=[item for item in out if not (item.get("rule") in suppressed_when_without_services and item.get("caseId") in without_services_case_ids)]
        return out

    def _assessment_month_flags(self, comparison_month: str | None = None) -> tuple[list[dict[str,Any]],str,list[str]]:
        df=self.frames["assessments"]; beneficiary=_find(list(df.columns),"Beneficiary ID"); date_col=_find(list(df.columns),"Date of Assessment"); created_col=_find(list(df.columns),"Created On")
        if not beneficiary or not date_col:return [],"",[]
        dates=pd.to_datetime(df[date_col],errors="coerce");months=dates.dt.to_period("M");available=sorted(months.dropna().astype(str).unique().tolist())
        active=comparison_month if comparison_month in available else (available[-1] if available else "")
        if not active:return [],active,available
        selected=pd.Period(active,freq="M");ids=df[beneficiary].map(clean_id);created=pd.to_datetime(df[created_col],errors="coerce",dayfirst=True) if created_col else pd.Series(pd.NaT,index=df.index);earlier:dict[str,list[tuple[pd.Timestamp,pd.Period]]]=defaultdict(list)
        earlier_indexes:dict[str,list[int]]=defaultdict(list)
        for i in df.index[(months<selected)&ids.ne("")]:
            earlier[ids[i]].append((dates[i],months[i]))
            earlier_indexes[ids[i]].append(int(i))
        out=[]
        for i in df.index[(months==selected)&ids.isin(earlier.keys())]:
            created_on=created[i]
            if pd.isna(created_on) or created_on < pd.Timestamp("2026-08-01"):
                continue
            if created_on.to_period("M")==selected:
                continue
            history=sorted(earlier[ids[i]],key=lambda item:item[0]);history_months={month for _,month in history}
            immediate_previous=selected-1
            has_older_history=any(month<immediate_previous for month in history_months)
            grace=history_months=={immediate_previous} and created_on.to_period("M")==selected+1 and created_on.day<=4
            if grace and not has_older_history:
                continue
            history_dates=[item[0] for item in history]
            self._flag(out,"assessments","Selected month with previous assessment","High",i,df.loc[i],f"Selected month {active}; {len(history_dates)} earlier assessment(s), from {history_dates[0].strftime('%d/%m/%Y')} to {history_dates[-1].strftime('%d/%m/%Y')}; created on {created_on.strftime('%d/%m/%Y')}")
            assessment_id=_find(list(df.columns),"Assessment ID")
            member_indexes=[int(i),*earlier_indexes[ids[i]]]
            member_ids=[clean_id(df.loc[j,assessment_id]) if assessment_id else f"row:{j + 2}" for j in member_indexes]
            out[-1]["duplicateContext"]=self._duplicate_context(f"assessment-history:{ids[i]}",member_ids,{"comparisonMonth":active})
            out[-1]["duplicateMatchRows"]=[int(j)+2 for j in earlier_indexes[ids[i]] if j != i]
        return out,active,available

    def _amal_only_assessment_projects(self) -> bool:
        df=self.frames["assessments"]; project=_find(list(df.columns),"Projects -","Project")
        if not project:return False
        projects={clean_id(value).casefold() for value in df[project] if clean_id(value)}
        return bool(projects) and all("amal" in value for value in projects)

    @staticmethod
    def _is_detention_column(column: str) -> bool:
        normalized=column.casefold()
        return "detain" in normalized or "immigration related charge" in normalized

    def _service_month_flags(self, comparison_month: str | None = None) -> tuple[list[dict[str, Any]],str,list[str]]:
        df=self.frames["legalservices"]; beneficiary=_find(list(df.columns),"Beneficiary ID"); date_col=_find(list(df.columns),"Date of Service Provision"); created_col=_find(list(df.columns),"Created On")
        if not beneficiary or not date_col:return [],"",[]
        dates=pd.to_datetime(df[date_col],errors="coerce",dayfirst=True);months=dates.dt.to_period("M");available=sorted(months.dropna().astype(str).unique().tolist())
        active=comparison_month if comparison_month in available else (available[-1] if available else "")
        if not active:return [],active,available
        selected=pd.Period(active,freq="M");ids=df[beneficiary].map(clean_id);created=pd.to_datetime(df[created_col],errors="coerce",dayfirst=True) if created_col else pd.Series(pd.NaT,index=df.index);earlier:dict[str,list[tuple[pd.Timestamp,pd.Period]]]=defaultdict(list)
        earlier_indexes:dict[str,list[int]]=defaultdict(list)
        for i in df.index[(months<selected)&ids.ne("")]:
            earlier[ids[i]].append((dates[i],months[i]))
            earlier_indexes[ids[i]].append(int(i))
        out=[]
        for i in df.index[(months==selected)&ids.isin(earlier.keys())]:
            created_on=created[i]
            if pd.isna(created_on) or created_on < pd.Timestamp("2026-08-01"):
                continue
            if created_on.to_period("M")==selected:
                continue
            history=sorted(earlier[ids[i]],key=lambda item:item[0]);history_months={month for _,month in history}
            immediate_previous=selected-1
            has_older_history=any(month<immediate_previous for month in history_months)
            grace=history_months=={immediate_previous} and created_on.to_period("M")==selected+1 and created_on.day<=4
            if grace and not has_older_history:
                continue
            history_dates=[item[0] for item in history]
            self._flag(out,"legalservices","Current and previous month duplicate","High",i,df.loc[i],f"Selected month {active}; {len(history_dates)} earlier service(s), from {history_dates[0].strftime('%d/%m/%Y')} to {history_dates[-1].strftime('%d/%m/%Y')}; created on {created_on.strftime('%d/%m/%Y')}")
            service_id=_find(list(df.columns),"Service ID")
            member_indexes=[int(i),*earlier_indexes[ids[i]]]
            member_ids=[clean_id(df.loc[j,service_id]) if service_id else f"row:{j + 2}" for j in member_indexes]
            out[-1]["duplicateContext"]=self._duplicate_context(f"service-history:{ids[i]}",member_ids,{"comparisonMonth":active})
            out[-1]["duplicateMatchRows"]=[int(j)+2 for j in earlier_indexes[ids[i]] if j != i]
        return out,active,available

    def _service_flags(self) -> list[dict[str, Any]]:
        df=self.frames["legalservices"]; out=[]; sid=_find(list(df.columns),"Service ID")
        out += self._future_date_flags("legalservices","Legal service date after today",("Date of Service Provision","Date Service Completed","Date of Issuance"))
        beneficiary=_find(list(df.columns),"Beneficiary ID"); aid=_find(list(df.columns),"Assessment ID"); provided=_find(list(df.columns),"Type of Service Provided"); document_type=_find(list(df.columns),"Type of Document")
        dob=_find(list(df.columns),"Date of Birth","DoB")
        if dob and provided:
            assessments=self.frames.get("assessments",pd.DataFrame())
            assessment_id=_find(list(assessments.columns),"Assessment ID")
            assessment_need=_find(list(assessments.columns),"Type of Legal Service Needed")
            needs_by_assessment={clean_id(row.get(assessment_id,"")):clean_id(row.get(assessment_need,"")) for _,row in source_records(assessments)} if assessment_id and assessment_need else {}
            for i,row in source_records(df):
                age=age_from_date(row.get(dob,""))
                counselling=any(normalize_legal_service_type(value)=="legal counselling" for value in split_multi_value(row.get(provided,"")))
                if age is not None and 0 <= age < 15 and counselling:
                    self._flag(out,"legalservices","Beneficiary below 15 with legal counselling","Warning",i,row,f"Current age is {age} based on date of birth; Type of Service Provided includes legal counselling")
                    out[-1]["requestedServiceTypes"]=needs_by_assessment.get(clean_id(row.get(aid,"")),"") if aid else ""
        if beneficiary and provided and document_type:
            keys={}; keys_without_assessment={}
            for i,row in source_records(df):
                common_key=(clean_id(row.get(beneficiary,"")),normalize_legal_service_type(row.get(provided,"")),normalize_document_label(row.get(document_type,"")))
                if all(common_key):
                    keys_without_assessment.setdefault(common_key,[]).append(i)
                    if aid:
                        key=(common_key[0],clean_id(row.get(aid,"")),common_key[1],common_key[2])
                        if all(key): keys.setdefault(key,[]).append(i)
            for key,indexes in keys.items():
                if len(indexes)<2:continue
                duplicate_group=f"service:{'|'.join(key)}"
                member_ids=[clean_id(df.loc[j,sid]) if sid else f"row:{j + 2}" for j in indexes]
                for i in indexes:
                    self._flag(out,"legalservices","Duplicate service","High",i,df.loc[i],f"Same Beneficiary ID, Assessment ID, Type of Service Provided, and Type of Document occurs {len(indexes)} times")
                    out[-1]["duplicateGroup"]=duplicate_group
                    out[-1]["duplicateContext"]=self._duplicate_context(duplicate_group,member_ids)
                    out[-1]["duplicateMatchRows"]=[int(j)+2 for j in indexes if j != i]
            duplicate_service_indexes={i for indexes in keys.values() if len(indexes)>=2 for i in indexes}
            for key,indexes in keys_without_assessment.items():
                if len(indexes)<2:continue
                if any(i in duplicate_service_indexes for i in indexes): continue
                duplicate_group=f"service-without-assessment:{'|'.join(key)}"
                member_ids=[clean_id(df.loc[j,sid]) if sid else f"row:{j + 2}" for j in indexes]
                for i in indexes:
                    self._flag(out,"legalservices","Duplicate service without Assessment ID","High",i,df.loc[i],f"Same Beneficiary ID, Type of Service Provided, and Type of Document occurs {len(indexes)} times across all Assessment IDs")
                    out[-1]["duplicateGroup"]=duplicate_group
                    out[-1]["duplicateContext"]=self._duplicate_context(duplicate_group,member_ids)
                    out[-1]["duplicateMatchRows"]=[int(j)+2 for j in indexes if j != i]
        assessment_id=_find(list(self.frames["assessments"].columns),"Assessment ID")
        if aid and assessment_id:
            valid=set(self.frames["assessments"][assessment_id].map(clean_id))
            for i in df.index[~df[aid].map(clean_id).isin(valid)]: self._flag(out,"legalservices","Orphaned assessment relationship","High",i,df.loc[i],"Assessment ID does not exist in assessments.csv")
        if document_type:
            blank=df[document_type].isna()|df[document_type].astype(str).str.strip().eq("")
            for i in df.index[blank]: self._flag(out,"legalservices","Missing Type of Document","Medium",i,df.loc[i],"Type of Document is blank")
        return out

    def _awareness_flags(self) -> list[dict[str, Any]]:
        df=self.frames["awareness"]; out=[]; name=_find(list(df.columns),"Participant Name")
        if name:
            vals=df[name].map(normalize_name); name_counts=vals[vals.ne("")].value_counts(); topic=_find(list(df.columns),"Session Topic","Topic")
            topics=df[topic].fillna("").astype(str).str.strip().str.lower() if topic else pd.Series("",index=df.index)
            pairs=pd.Series(list(zip(vals,topics)),index=df.index);pair_counts=pairs[vals.ne("") & topics.ne("")].value_counts()
            awareness_id=_find(list(df.columns),"Awareness ID")
            for i in df.index[vals.map(name_counts).fillna(0).ge(2)]:
                same_session=int(pair_counts.get((vals[i],topics[i]),0)) if topics[i] else 0
                if same_session >= 2:
                    self._flag(out,"awareness","Duplicate participant in session","High",i,df.loc[i],f"Name and session topic occur {same_session} times")
                    out[-1]["duplicateGroup"]=f"awareness:{vals[i]}|{topics[i]}"
                    indexes=[int(j) for j in df.index[(vals == vals[i]) & (topics == topics[i])]]
                    members=[clean_id(df.loc[j,awareness_id]) for j in indexes] if awareness_id else [f"name:{vals[i]}|topic:{topics[i]}|count:{len(indexes)}"]
                    out[-1]["duplicateContext"]=self._duplicate_context(out[-1]["duplicateGroup"],members)
                    out[-1]["duplicateMatchRows"]=[j+2 for j in indexes if j != i]
                else:
                    self._flag(out,"awareness","Possible duplicate participant name","Minor",i,df.loc[i],f"Name occurs {int(name_counts[vals[i]])} times across different sessions")
                    out[-1]["overviewExcluded"]=True
                    indexes=[int(j) for j in df.index[vals == vals[i]]]
                    members=[clean_id(df.loc[j,awareness_id]) for j in indexes] if awareness_id else [f"name:{vals[i]}|topic:{topic_value}|count:{sum(1 for j in indexes if topics[j] == topic_value)}" for topic_value in sorted({topics[j] for j in indexes})]
                    out[-1]["duplicateGroup"]=f"awareness-name:{vals[i]}"
                    out[-1]["duplicateContext"]=self._duplicate_context(out[-1]["duplicateGroup"],members)
                    out[-1]["duplicateMatchRows"]=[j+2 for j in indexes if j != i]
        phone=_find(list(df.columns),"Phone Number")
        if phone:
            for i,v in df[phone].items():
                digits=phone_digits(v)
                if not digits or len(digits) == 1 or len(digits) == 11: continue
                self._flag(out,"awareness","Invalid contact number","Medium",i,df.loc[i],f"{len(digits)} digits")
        return out

    def review(self, dataset: str, search: str="", rule: str="", page: int=1, page_size: int=100,
               severity: str="", lawyer: str="", project: str="", location: str="", date: str="", comparison_month:str="",
               name_compare_chars:int=15,allow_name_variations:bool=False,exact_matches_only:bool=False, *, _prepare_only:bool=False, filters:dict[str,list[str]]|None=None) -> dict[str, Any]:
        @lru_cache(maxsize=256)
        def row_month(value: str) -> str:
            parsed = pd.to_datetime(value, errors="coerce", dayfirst=dataset!="legalhotlines", format="mixed")
            return "" if pd.isna(parsed) else parsed.strftime("%Y-%m")

        bounded_chars=max(10,min(30,name_compare_chars));cache_key=(dataset,comparison_month or "",bounded_chars,bool(allow_name_variations))
        with self._cache_lock:
            context=self._review_cache.get(cache_key)
            if context is None:
                rows=[dict(item) for item in self.flags.get(dataset,[])]
                unavailable_rules={}
                if dataset=="legalhotlines":
                    rows,unavailable_rules=self._hotline_flags(bounded_chars,allow_name_variations)
                if dataset=="beneficiaries":
                    rows=[r for r in rows if r["rule"] not in {"Possible duplicate name","Possible duplicate contact and name"}]
                    name_matches=self._name_match_flags(bounded_chars,allow_name_variations,excluded_case_ids=self._excluded_case_ids("Possible duplicate name"))
                    name_match_rows={item["row"] for item in name_matches}
                    contact_matches=[item for item in self._contact_name_match_flags(excluded_case_ids=self._excluded_case_ids("Possible duplicate contact and name")) if item["row"] not in name_match_rows]
                    rows += name_matches + contact_matches
                    rows=[row for row in rows if not self._is_excluded(row)]
                active_month="";available_months=[]
                if dataset=="assessments":
                    month_rows,active_month,available_months=self._assessment_month_flags(comparison_month);rows += [dict(item) for item in month_rows]
                    if self._amal_only_assessment_projects():
                        rows=[item for item in rows if item["rule"] not in AMAL_HIDDEN_ASSESSMENT_RULES]
                elif dataset=="legalservices":
                    month_rows,active_month,available_months=self._service_month_flags(comparison_month);rows += [dict(item) for item in month_rows]
                if dataset in {"assessments","legalservices"}:
                    beneficiaries=self.frames["beneficiaries"];case_col=_find(list(beneficiaries.columns),"Case ID");name_col=_find(list(beneficiaries.columns),"Name (Filter Color Red)")
                    phone_col=_find(list(beneficiaries.columns),"Contact Number");project_col=_find(list(beneficiaries.columns),"Project");location_col=_find(list(beneficiaries.columns),"Project Location")
                    if case_col:
                        wanted=[column for column in (case_col,name_col,phone_col,project_col,location_col) if column]
                        map_key=("beneficiary_lookup",tuple(wanted))
                        if map_key not in self._processing_values:
                            self._processing_values[map_key]={clean_id(row.get(case_col,"")):row for row in beneficiaries[wanted].to_dict("records")}
                        bmap=self._processing_values[map_key]
                        for item in rows:
                            source=bmap.get(item.get("caseId",""))
                            if not source: continue
                            if not item.get("name") and name_col:item["name"]=clean_id(source.get(name_col,""))
                            for key,column in (("phone",phone_col),("project",project_col),("location",location_col)):
                                if not item.get(key) and column:item[key]=clean_id(source.get(column,""))
                registered_rules=REGISTERED_RULES.get(dataset,())
                if dataset=="assessments" and self._amal_only_assessment_projects(): registered_rules=tuple(name for name in registered_rules if name not in AMAL_HIDDEN_ASSESSMENT_RULES)
                date_field={"beneficiaries":"identificationDate","assessments":"assessmentDate","legalservices":"serviceDate","awareness":"awarenessDate","legalhotlines":"contactDate"}.get(dataset,"")
                options={key:sorted({r.get(key,"") for r in rows if r.get(key,"")}) for key in ("severity","lawyer","project","location")}
                options["date"]=sorted({month for r in rows if date_field and (month := row_month(r.get(date_field,"")))})
                name_records=0;eligible_name_records=0
                if dataset=="beneficiaries":
                    name_column=_find(list(self.frames[dataset].columns),"Name (Filter Color Red)")
                    project_column=_find(list(self.frames[dataset].columns),"Projects -","Project")
                    if name_column:
                        normalized_names=self._prepared_column(dataset,name_column,normalize_name)
                        name_records=int(normalized_names.ne("").sum())
                        if project_column:
                            recognized_projects={"unhcr 2026 - erbil","unhcr 2026 - mosul & kirkuk","unhcr 2026 - suli","unhcr 2026 - baghdad","unhcr 2026 - gov","unhcr 2026 - amal camp"}
                            projects=self._prepared_column(dataset,project_column,_normalized_project)
                            eligible_name_records=int((normalized_names.str.len().ge(bounded_chars) & projects.isin(recognized_projects)).sum())
                if dataset=="legalhotlines":
                    from .hotline_review import prepare
                    hotline_columns,_,_=prepare(self.frames[dataset])
                    if hotline_columns["name"]:
                        normalized_names=self.frames[dataset][hotline_columns["name"]].map(normalize_name)
                        name_records=int(normalized_names.ne("").sum())
                        eligible_name_records=int(normalized_names.str.len().ge(bounded_chars).sum())
                exact_name_rows = self._name_match_flags(exact_only=True, excluded_case_ids=self._excluded_case_ids("Possible duplicate name")) if dataset == "beneficiaries" else []
                context={"unavailableRules":unavailable_rules,"rows":rows,"exactNameRows":exact_name_rows,"registeredRules":registered_rules,"filterOptions":options,"availableMonths":available_months,"activeComparisonMonth":active_month,"nameRecordCount":name_records,"eligibleNameRecordCount":eligible_name_records}
                self._review_cache[cache_key]=context
        if _prepare_only: return {}
        field_options={};hotline_scope=None
        if dataset=="legalhotlines":
            from .hotline_review import review_field_filters
            selected_rows,field_options=review_field_filters(self.frames[dataset],filters)
            eligible_rows,_=review_field_filters(self.frames[dataset],filters,omit_contact_date=True)
            hotline_scope=(selected_rows,eligible_rows)
        def apply_runtime_filters(items:list[dict[str,Any]],omit="")->list[dict[str,Any]]:
            filtered=[item for item in items if not self._is_excluded(item)]
            for key,selection in (("severity",severity),("lawyer",lawyer),("project",project),("location",location)):
                if selection and key!=omit: filtered=[item for item in filtered if item.get(key)==selection]
            if date and omit!="date":
                date_field={"beneficiaries":"identificationDate","assessments":"assessmentDate","legalservices":"serviceDate","awareness":"awarenessDate","legalhotlines":"contactDate"}.get(dataset,"")
                filtered=[item for item in filtered if date_field and row_month(item.get(date_field,""))==date]
            if search:
                needle=search.lower();filtered=[item for item in filtered if needle in " ".join(map(str,item.values())).lower()]
            if dataset=="legalhotlines":
                from .hotline_review import filter_review_findings
                filtered=filter_review_findings(self.frames[dataset],filtered,filters,hotline_scope)
            else:
                filtered=_filter_review_selections(filtered,dataset,filters,omit,row_month)
            return filtered
        date_field={"beneficiaries":"identificationDate","assessments":"assessmentDate","legalservices":"serviceDate","awareness":"awarenessDate","legalhotlines":"contactDate"}.get(dataset,"")
        linked_options={key:sorted({(row_month(item.get(date_field,"")) if key=="date" else str(item.get(key,""))) for item in apply_runtime_filters(context["rows"],key) if (row_month(item.get(date_field,"")) if key=="date" else item.get(key))}) for key in ("severity","lawyer","project","location","date")}
        filtered_rows=apply_runtime_filters(context["rows"])
        observed=pd.Series([item["rule"] for item in filtered_rows],dtype=object).value_counts().to_dict()
        exact_name_rows:list[dict[str,Any]]=[]
        if dataset=="beneficiaries":
            exact_name_rows=apply_runtime_filters(context["exactNameRows"])
            observed["Possible duplicate name"]=len(exact_name_rows)
        rule_counts={name:int(observed.get(name,0)) for name in context["registeredRules"]}
        closure_counts={}
        if dataset=="assessments":
            for requested,label in ((True,"Closure requested by lawyer"),(False,"Closure not requested by lawyer")):
                closure_counts[f"Open assessment with all services closed ({label})"]=sum(item["rule"]=="Open assessment with all services closed" and (str(item.get("requestForClosedStatus","")).strip().casefold()=="yes")==requested for item in filtered_rows)
        rows=exact_name_rows if exact_matches_only and rule=="Possible duplicate name" else filtered_rows
        if rule: rows=[item for item in rows if item["rule"]==rule]
        if rule in {"Marital status below 18", "Spouse below 18"}:
            date_key = "spouseDateOfBirth" if rule == "Spouse below 18" else "dateOfBirth"
            rows.sort(key=lambda item: str(item.get(date_key, "")), reverse=True)
        elif rule=="Duplicate participant in session":
            rows.sort(key=lambda item:(normalize_name(item.get("name","")),str(item.get("name","")).casefold(),str(item.get("awarenessId","")).casefold()))
        start=(page-1)*page_size
        rules=sorted({r["rule"] for r in self.flags.get(dataset,[])})
        return {"unavailableRules":context["unavailableRules"],"dataset":dataset,"total":len(rows),"page":page,"pageSize":page_size,"rules":list(REGISTERED_RULES.get(dataset,rules)),"ruleCounts":rule_counts,"closureRuleCounts":closure_counts,"filterOptions":linked_options,"fieldFilterOptions":field_options,"availableMonths":context["availableMonths"],"activeComparisonMonth":context["activeComparisonMonth"],"nameRecordCount":context["nameRecordCount"],"eligibleNameRecordCount":context["eligibleNameRecordCount"],"nameCompareCharsApplied":bounded_chars,"allowNameVariationsApplied":bool(allow_name_variations),"rows":rows[start:start+page_size]}

    def review_export(self,dataset:str,comparison_month:str="",name_compare_chars:int=15,allow_name_variations:bool=False,exact_matches_only:bool=False,selected_rules:list[str]|None=None,severity:str="",lawyer:str="",project:str="",location:str="",date:str="",search:str="",ignore_court_verdict:bool=False,ignore_court_verdict_rules:set[str]|None=None,filters:dict[str,list[str]]|None=None)->bytes:
        from openpyxl import Workbook
        from .excel_export import Font,PatternFill,Alignment,Border,Side
        from openpyxl.utils import get_column_letter
        flags=list(self.flags.get(dataset,[]))
        if dataset=="legalhotlines": flags=self._hotline_flags(name_compare_chars,allow_name_variations)[0]
        if dataset=="beneficiaries":
            flags=[r for r in flags if r["rule"] not in {"Possible duplicate name","Possible duplicate contact and name"}]
            flags += self._name_match_flags(name_compare_chars,allow_name_variations,exact_only=exact_matches_only,excluded_case_ids=self._excluded_case_ids("Possible duplicate name"))
            flags += self._contact_name_match_flags(excluded_case_ids=self._excluded_case_ids("Possible duplicate contact and name"))
            flags=[row for row in flags if not self._is_excluded(row)]
        if dataset=="assessments":
            flags+=self._assessment_month_flags(comparison_month)[0]
            if self._amal_only_assessment_projects(): flags=[row for row in flags if row["rule"] not in AMAL_HIDDEN_ASSESSMENT_RULES]
        elif dataset=="legalservices":flags+=self._service_month_flags(comparison_month)[0]
        flags=[row for row in flags if not self._is_excluded(row)]
        if selected_rules is not None:
            def selected_finding(row):
                if row.get("rule") in selected_rules: return True
                if row.get("rule")=="Open assessment with all services closed":
                    label="Closure requested by lawyer" if str(row.get("requestForClosedStatus","")).strip().casefold()=="yes" else "Closure not requested by lawyer"
                    return f"Open assessment with all services closed ({label})" in selected_rules
                return False
            flags=[row for row in flags if selected_finding(row)]
        for key,selection in (("severity",severity),("lawyer",lawyer),("project",project),("location",location)):
            if selection: flags=[row for row in flags if row.get(key)==selection]
        if date:
            date_field={"beneficiaries":"identificationDate","assessments":"assessmentDate","legalservices":"serviceDate","awareness":"awarenessDate","legalhotlines":"contactDate"}.get(dataset,"")
            flags=[row for row in flags if date_field and not pd.isna(pd.to_datetime(row.get(date_field,""),errors="coerce",dayfirst=dataset!="legalhotlines",format="mixed")) and pd.to_datetime(row.get(date_field,""),errors="coerce",dayfirst=dataset!="legalhotlines",format="mixed").strftime("%Y-%m")==date]
        if search:
            needle=search.lower();flags=[row for row in flags if needle in " ".join(map(str,row.values())).lower()]
        if dataset=="legalhotlines":
            from .hotline_review import filter_review_findings
            flags=filter_review_findings(self.frames[dataset],flags,filters)
        else:
            flags=_filter_review_selections(flags,dataset,filters)
        ignored_duplicate_rules={"Duplicate service","Duplicate service without Assessment ID"} if ignore_court_verdict else (ignore_court_verdict_rules or set())
        if ignored_duplicate_rules and dataset=="legalservices":
            flags=[row for row in flags if not (row.get("rule") in ignored_duplicate_rules and re.search(r"court verdict|\bother\b|اخرى",str(row.get("typeOfDocument", "")),flags=re.I))]
        from openpyxl.worksheet.table import Table, TableStyleInfo
        frame=self.frames[dataset]
        def columns_for_rule(rule:str)->tuple[list[tuple[str,str,tuple[str,...]]],list[str]]:
            page_columns:list[tuple[str,str,tuple[str,...]]]=[
                ("Review Finding","rule",()),("نتيجة المراجعة","ruleArabic",()),("Finding detail","detail",()),("Recommended action","action",()),
                ("Lawyer","lawyer",("Lawyers","Lawyer","Created By","Created by")),
                ("Project","project",("Projects -","Project")),("Project location","location",("Project Location","Project location")),
            ]
            if dataset == "beneficiaries" and rule == "Case without assessment":
                project_index = next(index for index, column in enumerate(page_columns) if column[0] == "Project")
                page_columns[project_index + 1:project_index + 1] = [
                    ("Created On", "createdOn", ("Created On",)),
                    ("Date of Identification", "identificationDate", ("Date of Identification",)),
                ]
            if dataset=="legalhotlines":
                page_columns.extend([
                    ("Record identifier","hotlineId",()),("Contact date","contactDate",("Contact Date",)),
                    ("Detained-person name","name",("Name of the detained person",)),("Caller name","callerName",("Name of the caller",)),
                    ("Contact number","phone",("Contact Number","Phone Number")),("Detained","beneficiaryDetained",("Is the beneficiary detained",)),
                    ("Helpline referral","helplineReferral",("Has the beneficiary referred to the helpline?",)),("Priority","priority",("Priority",)),
                    ("Lawyer referral","lawyerReferral",("Refer to Lawyer",)),
                ])
            if dataset=="legalhotlines":
                from .hotline_review import prepare
                columns,_,_=prepare(frame)
                represented={column for column in columns.values() if column}
                return page_columns,[column for column in frame.columns if column not in represented]
            if rule=="Detention Governorate mismatch": page_columns.append(("Detention Governorate mismatch","detentionGovernorate",("Detention Governorate",)))
            if dataset in {"beneficiaries","assessments","legalservices"}: page_columns.append(("Case ID","caseId",("Case ID","Beneficiary ID")))
            if dataset == "beneficiaries" and rule in {"Possible duplicate name", "Possible duplicate contact and name"}:
                page_columns.extend([
                    ("Date of Identification", "identificationDate", ("Date of Identification",)),
                    ("Created On", "createdOn", ("Created On",)),
                    ("Fee ID", "feeId", ()),
                    ("Amount Spent (IQD)", "amountSpentIqd", ()),
                    ("Type of Legal Service Needed", "legalServiceNeeded", ()),
                ])
            if dataset in {"assessments","legalservices"}: page_columns.append(("Assessment","assessmentId",("Assessment ID",)))
            if dataset=="legalservices": page_columns.append(("Service","serviceId",("Service ID",)))
            if dataset=="awareness": page_columns.append(("Awareness ID","awarenessId",("Awareness ID",)))
            page_columns.append(("Name","name",("Name (Filter Color Red)","Participant Name","Name / الأسم")))
            if rule in {"Marital status below 18","Spouse below 18"}: page_columns.append(("Marital status","maritalStatus",("Marital Statues","Marital Status")))
            if rule=="Spouse below 18": page_columns.extend([("Spouse name","spouseName",("Spouse name",)),("Spouse date of birth","spouseDateOfBirth",("Spouse DoB",)),("Spouse current age","spouseAge",())])
            page_columns.append(("Phone number","phone",("Contact Number","Phone Number")))
            if dataset=="beneficiaries":
                page_columns.append(("Date of birth","dateOfBirth",("Date of Birth","DoB")))
                if rule == BIRTH_DATE_MATCH_RULE:
                    page_columns.extend([
                        ("Date of Identification", "identificationDate", ("Date of Identification",)),
                        ("Created On", "createdOn", ("Created On",)),
                    ])
                page_columns.append(("Assessment","assessmentId",("Assessment ID",)))
            elif dataset=="awareness": page_columns.append(("Session topic","sessionTopic",("Session Topic","Topic")))
            else:
                if dataset=="assessments": page_columns.append(("Date of assessment","assessmentDate",("Date of Assessment",)))
                if rule=="Open assessment with all services closed": page_columns.extend([("Assessment status","assessmentStatus",("Assessment Status",)),("Request for Closed Status","requestForClosedStatus",("Request for Closed Status",)),("Linked services","linkedServiceCount",()),("Service statuses","linkedServiceStatuses",())])
                if rule=="Open counselling-only assessment": page_columns.extend([("Assessment status","assessmentStatus",("Assessment Status",)),("Type of Legal Service Needed","legalServiceNeeded",("Type of Legal Service Needed",))])
                if rule=="Detention/immigration inconsistency": page_columns.extend([("Is the beneficiary detained","beneficiaryDetained",("Is the beneficiary detained",)),("Is it an immigration related charge?","immigrationRelatedCharge",("Is it an immigration related charge",))])
                if rule=="Detained beneficiary below 10 years": page_columns.extend([("Is the beneficiary detained","beneficiaryDetained",("Is the beneficiary detained",)),("Date of birth","dateOfBirth",("Date of Birth","DoB")),("Current age","beneficiaryAge",())])
                if rule=="Selected month with previous assessment": page_columns.append(("Created On","createdOn",("Created On",)))
                if rule=="Beneficiary below 15 with legal counselling": page_columns.extend([("Date of birth","dateOfBirth",("Date of Birth","DoB")),("Current age","beneficiaryAge",()),("Date of service","serviceDate",("Date of Service Provision",)),("Type of Service Provided","serviceTypeProvided",("Type of Service Provided",)),("Assessment service needed","requestedServiceTypes",())])
                if rule=="Representation while not detained": page_columns.append(("Type of documents to be issued","typeOfDocument",("Type of documents to be issued","Type of Document")))
                if rule=="Type of document in Assessments vs Services": page_columns.extend([("Finding","comparisonFinding",()),("Assessment documents","assessmentDocuments",()),("Service documents","serviceDocuments",())])
                if rule=="Type of Legal Service in Assessment vs Services": page_columns.extend([("Assessment service needed","requestedServiceTypes",()),("Service type provided","providedServiceTypes",())])
                if rule in {"Duplicate service","Duplicate service without Assessment ID"}: page_columns.extend([("Beneficiary ID","caseId",("Beneficiary ID",)),("Type of Service Provided","serviceTypeProvided",("Type of Service Provided",)),("Type of Document","typeOfDocument",("Type of Document",)),("Please specify the Court Verdict","courtVerdictDetail",("Please specify the Court Verdict",)),("Type of Document if Other","otherDocumentDetail",('Type of Document if "Other" please specify',)),("Legal Concern Specified","legalConcernSpecified",("Legal Concern Specified",)),("Legal Concern","legalConcern",("Legal Concern",))])
            unique=[];seen=set()
            for column in page_columns:
                if column[0] not in seen: unique.append(column);seen.add(column[0])
            represented={_find(list(frame.columns),*hints) for _,_,hints in unique if hints}
            return unique,[column for column in frame.columns if column not in represented]
        workbook=Workbook()
        palette=("FCE8E6","FFF4D6","E7F0FF","E5F5EA","F0E8FA","FFECDD","E3F4F4","F7E8F1")
        rule_colors={rule:palette[i%len(palette)] for i,rule in enumerate(sorted({x["rule"] for x in flags}))}
        duplicate_colors={key:palette[i%len(palette)] for i,key in enumerate(sorted({x.get("duplicateGroup","") for x in flags if x.get("duplicateGroup")}))}
        projects=sorted({str(flag.get("project","")).strip() for flag in flags if str(flag.get("project","")).strip()},key=str.casefold)
        project_colors={project:"%02X%02X%02X" % tuple(round(component*255) for component in hsv_to_rgb(index/max(len(projects),1),0.24,1)) for index,project in enumerate(projects)}
        thin=Side(style="thin",color="D9E2EC");name_source=_find(list(frame.columns),"Name (Filter Color Red)")
        source_positions={column:index for index,column in enumerate(frame.columns)}
        source_records=list(frame.itertuples(index=False,name=None))
        table_number=0
        def write_table(sheet:Any,rule:str,items:list[dict[str,Any]],start_row:int)->int:
            nonlocal table_number
            unique_page_columns,source_columns=columns_for_rule(rule)
            columns=[header for header,_,_ in unique_page_columns]+list(source_columns)
            project_column=next((index for index,column in enumerate(columns,1) if column=="Project"),None)
            name_column=next((index for index,column in enumerate(columns,1) if column in {"Name","Detained-person name"}),None)
            source_name_column=len(unique_page_columns)+source_columns.index(name_source)+1 if name_source in source_columns else None
            source_indexes=[source_positions[column] for column in source_columns]
            header_row=start_row
            for index,column in enumerate(columns,1): sheet.cell(header_row,index).value=safe_spreadsheet_value(column)
            for cell in sheet[header_row]:
                cell.font=Font(bold=True,color="FFFFFF");cell.fill=PatternFill("solid",fgColor="2454C6");cell.alignment=Alignment(vertical="center",wrap_text=True)
            sheet.cell(header_row,2).alignment=Alignment(horizontal="right",vertical="center",wrap_text=True,readingOrder=2)
            sheet.row_dimensions[header_row].height=34
            style_column_count=sheet.max_column
            for row_number,flag in enumerate(items,header_row+1):
                source=source_records[flag["row"]-2] if 0 <= flag["row"]-2 < len(source_records) else None
                values=[REVIEW_FINDING_ARABIC.get(rule,rule) if key=="ruleArabic" else display_value(flag.get(key,"")) for _,key,_ in unique_page_columns]+[display_value(source[index]) if source is not None else "" for index in source_indexes]
                sheet.append([safe_spreadsheet_value(value) for value in values]);sheet.row_dimensions[row_number].height=24
                sheet.cell(row_number,1).fill=PatternFill("solid",fgColor=rule_colors[flag["rule"]])
                project=str(flag.get("project","")).strip()
                if project_column and project in project_colors:
                    sheet.cell(row_number,project_column).fill=PatternFill("solid",fgColor=project_colors[project])
                if flag.get("duplicateGroup"):
                    exact=flag.get("nameMatchMode")=="exact";color="FDE8E8" if exact else duplicate_colors[flag["duplicateGroup"]]
                    if name_column:
                        sheet.cell(row_number,name_column).fill=PatternFill("solid",fgColor=color)
                        if exact:sheet.cell(row_number,name_column).font=Font(bold=True,color="991B1B")
                    if source_name_column:
                        source_cell=sheet.cell(row_number,source_name_column);source_cell.fill=PatternFill("solid",fgColor=color)
                        if exact:source_cell.font=Font(bold=True,color="991B1B")
                for cell in next(sheet.iter_rows(min_row=row_number,max_row=row_number,max_col=style_column_count)):
                    cell.alignment=Alignment(vertical="center",wrap_text=True);cell.border=Border(bottom=thin)
                sheet.cell(row_number,2).alignment=Alignment(horizontal="right",vertical="center",wrap_text=True,readingOrder=2)
            table_number+=1
            table=Table(displayName=f"ReviewTable{table_number}",ref=f"A{header_row}:{get_column_letter(len(columns))}{sheet.max_row}")
            table.tableStyleInfo=TableStyleInfo(name="TableStyleMedium2",showFirstColumn=False,showLastColumn=False,showRowStripes=False,showColumnStripes=False)
            sheet.add_table(table)
            for index,name in enumerate(columns,1):sheet.column_dimensions[get_column_letter(index)].width=min(32,max(13,len(str(name))+2))
            return sheet.max_row+2
        def write_sheet(sheet:Any,items:list[dict[str,Any]])->None:
            next_row=1
            for rule in dict.fromkeys(flag["rule"] for flag in items):
                rule_items=[flag for flag in items if flag["rule"]==rule]
                if rule=="Open assessment with all services closed":
                    for requested,title in ((True,"Open assessment with all services closed (Closure requested by lawyer)"),(False,"Open assessment with all services closed (Closure not requested by lawyer)")):
                        group=[flag for flag in rule_items if (str(flag.get("requestForClosedStatus","")).strip().casefold()=="yes")==requested]
                        if group:
                            sheet.cell(next_row,1,title).font=Font(bold=True,color="2454C6")
                            next_row=write_table(sheet,rule,group,next_row+1)
                elif rule_items: next_row=write_table(sheet,rule,rule_items,next_row)
        if dataset in {"beneficiaries","assessments","legalservices"}:
            grouped={name:[] for name in ("North Iraq","AMAL Camp","South Iraq")};unclassified=[]
            for flag in flags:
                project_key=re.sub(r"\s+"," ",str(flag.get("project","")).strip()).casefold()
                sheet_name=REVIEW_EXPORT_PROJECT_SHEETS.get(project_key)
                (grouped[sheet_name] if sheet_name else unclassified).append(flag)
            workbook.remove(workbook.active)
            for name,items in grouped.items():
                if items: write_sheet(workbook.create_sheet(name),items)
            if unclassified: write_sheet(workbook.create_sheet("Unclassified"),unclassified)
            if not workbook.worksheets:
                workbook.create_sheet("Review findings").append(["No matching review findings"])
        else:
            sheet=workbook.active;sheet.title="Review findings";write_sheet(sheet,flags)
        format_excel_dates(workbook)
        output=io.BytesIO();workbook.save(output);return output.getvalue()

    def explorer_filters(self,dataset:str,filters=None,search="", *, column_filters=None)->dict[str,Any]:
        if dataset not in self.frames: raise ValueError("Dataset not loaded")
        if column_filters:
            from .column_filters import apply_column_filters
            prepared=self.explorer_preparation(dataset);columns=[]
            for column in self.frames[dataset].columns:
                indexes=prepared.select(search,without_field(filters,column))
                frame=apply_column_filters(prepared.frame.loc[indexes],column_filters,exclude_column=column)
                values=filter_values(frame[column],str(column))
                limited=values[:500]
                for token in (filters or {}).get(column,[]):
                    selected=selection_value(token)
                    if selected in values and selected not in limited:limited.append(selected)
                columns.append({'name':str(column),'values':limited,'valueCount':len(values),'truncated':len(values)>len(limited)})
            return {'columns':columns}
        if filters or search:
            cache_key=("facets",dataset,search,tuple(sorted((key,tuple(values)) for key,values in (filters or {}).items() if values)))
            if cache_key in self._explorer_filter_cache:return self._explorer_filter_cache[cache_key]
            base=self.explorer_filters(dataset)
            prepared=self.explorer_preparation(dataset)
            columns=[]
            for option in base["columns"]:
                indexes=prepared.select(search,without_field(filters,option["name"]))
                values=filter_values(prepared.frame.loc[indexes,option["name"]],option["name"])
                if dataset=="legalhotlines":
                    from .hotline import FIELDS, values as hotline_values, source_values
                    series=hotline_values(prepared.frame.loc[indexes],option["name"]) if option["name"] in FIELDS else source_values(prepared.frame.loc[indexes],option["name"])
                    values=sorted(series.unique().tolist())
                limited=values[:500]
                for token in (filters or {}).get(option["name"],[]):
                    value=selection_value(token)
                    if value in values and value not in limited:limited.append(value)
                columns.append({**option,"values":limited,"valueCount":len(values),"truncated":len(values)>len(limited)})
            result={"columns":columns}
            if len(self._explorer_filter_cache)>128:self._explorer_filter_cache.clear()
            self._explorer_filter_cache[cache_key]=result
            return result
        if dataset in self._explorer_filter_cache:return self._explorer_filter_cache[dataset]
        frame=self.frames[dataset];columns=[]
        for column in frame.columns:
            values=filter_values(frame[column],str(column))
            columns.append({"name":str(column),"values":values[:500],"valueCount":len(values),"truncated":len(values)>500})
        result={"columns":columns};self._explorer_filter_cache[dataset]=result;return result

    def studio(self,dataset:str,row_dimension:str,column_dimension:str="",filters:dict[str,list[str]]|None=None,measure:str="records",second_column_dimension:str="")->dict[str,Any]:
        if dataset not in self.frames: raise ValueError("Selected source file is not loaded.")
        frame=self.frames[dataset].copy()
        if dataset=="assessments" and self._amal_only_assessment_projects():
            hidden_columns=[column for column in frame.columns if self._is_detention_column(column)]
            frame=frame.drop(columns=hidden_columns)
        if row_dimension not in frame.columns or (column_dimension and column_dimension not in frame.columns) or (second_column_dimension and second_column_dimension not in frame.columns): raise ValueError("Choose valid source columns.")
        for column,values in (filters or {}).items():
            if column in frame.columns and values: frame=filter_rows(frame,column,values)
        rows=frame[row_dimension].fillna("Not provided").astype(str).str.strip().replace("","Not provided")
        columns=frame[column_dimension].fillna("Not provided").astype(str).str.strip().replace("","Not provided") if column_dimension else pd.Series("Total",index=frame.index)
        second_columns=frame[second_column_dimension].fillna("Not provided").astype(str).str.strip().replace("","Not provided") if second_column_dimension else pd.Series("",index=frame.index)
        identifier=_find(list(frame.columns),"Beneficiary ID","Case ID") if measure=="beneficiaries" else None
        values=frame[identifier].map(clean_id) if identifier else pd.Series(frame.index.astype(str),index=frame.index)
        grouped=pd.DataFrame({"row":rows,"column":columns,"column2":second_columns,"value":values}).groupby(["row","column","column2"])["value"].nunique(); total=int(values.nunique())
        return {"page":dataset,"rowDimension":row_dimension,"columnDimension":column_dimension or None,"secondColumnDimension":second_column_dimension or None,"measure":measure,"total":total,"cells":[{"row":str(row),"column":str(column),**({"column2":str(column2)} if second_column_dimension else {}),"count":int(count),"percent":int(count)/total if total else 0} for (row,column,column2),count in grouped.items()]}

    def analytics_dashboard(self,dataset:str,filters:dict[str,list[str]]|None=None,search:str="",page:int=1,page_size:int=100,sort_column:str="",sort_direction:str="asc")->dict[str,Any]:
        if dataset not in {"assessments","legalservices","beneficiaries","awareness"} or dataset not in self.frames: raise ValueError("Selected Analytics Studio section is not loaded.")
        with self._cache_lock:
            analytics_revision=self.revision
            prepared=self._analytics_prepared.get(dataset)
        if prepared is None:
            frame=self.frames[dataset].copy(); original_columns=list(frame.columns)
            amal_only_assessments=dataset=="assessments" and self._amal_only_assessment_projects()
            if amal_only_assessments:
                hidden_columns=[column for column in frame.columns if self._is_detention_column(column)]
                frame=frame.drop(columns=hidden_columns)
                original_columns=[column for column in original_columns if column not in hidden_columns]
            specs={
              "assessments":{"id":("Assessment ID",),"beneficiary":("Beneficiary ID",),"date":("Date of Assessment",),"charts":[("Project",("Projects -","Project")),("Project location",("Project Location",)),("Gender / age group",("Age Gender Group","UNHCR Age Group")),("Nationality",("Nationality",)),("Community type",("Community Type",)),("Assessment status",("Assessment Status",)),("Legal service needed",("Type of Legal Service Needed",)),("Document needed",("Type of Documents to be issued",)),("Beneficiary detained",("Is the beneficiary detained",)),("Detainee current status",("Detainee current status",))]},
              "legalservices":{"id":("Service ID",),"beneficiary":("Beneficiary ID",),"date":("Date of Service Provision",),"charts":[("Project",("Projects -","Project")),("Project location",("Project Location",)),("Gender / age group",("Age Gender Group","UNHCR Age Group")),("Type of service provided",("Type of Service Provided",)),("Service status",("Service Status",)),("Type of document",("Type of Document",)),("Nationality",("Nationality",)),("Community type",("Community Type",)),("Assessment legal-service need",("_assessment_need",))]},
              "beneficiaries":{"id":("Case ID","Beneficiary ID"),"beneficiary":("Case ID","Beneficiary ID"),"date":("Date of Identification",),"charts":[("Project",("Project",)),("Project location",("Project Location",)),("Gender / age group",("Age Gender Group","UNHCR Age Group")),("Nationality",("Nationality",)),("Community type",("Community Type",)),("Marital status",("Marital Statues","Marital Status")),("Vulnerability",("Type of vulnerabilities",)),("Protection category",("Protection Category",))]},
              "awareness":{"id":("Awareness ID",),"beneficiary":("Participant Name",),"date":("Date of Session","Added On"),"charts":[("Session topic - sessions",("Session Topic",)),("Session topic - participants",("Session Topic",)),("Gender / age group",("Gender Age Group","UNHCR Age Group")),("Nationality",("Nationality",)),("Community type",("Community Type",)),("Governorate",("Governorate",)),("Lawyer",("Lawyer",))]},
            }[dataset]
            if dataset=="legalservices" and "assessments" in self.frames:
                aid=_find(list(frame.columns),"Assessment ID"); assessment=self.frames["assessments"]; other_id=_find(list(assessment.columns),"Assessment ID"); need=_find(list(assessment.columns),"Type of Legal Service Needed")
                if aid and other_id and need: frame["_assessment_need"]=frame[aid].map(clean_id).map(dict(zip(assessment[other_id].map(clean_id),assessment[need].fillna("").astype(str))))
            date_col=_find(list(frame.columns),*specs["date"]); id_col=_find(list(frame.columns),*specs["id"]); beneficiary_col=_find(list(frame.columns),*specs["beneficiary"])
            if date_col:
                dates=pd.to_datetime(frame[date_col],errors="coerce",dayfirst=True); frame["Year"]=dates.dt.year.astype("Int64").astype(str).replace("<NA>","");frame["Quarter"]=dates.dt.to_period("Q").astype(str);frame["Month"]=dates.dt.to_period("M").astype(str)
            chart_columns=[]; warnings=[]
            for title,hints in specs["charts"]:
                column=_find(list(frame.columns),*hints)
                if column: chart_columns.append((title,column))
                else: warnings.append(f"{title}: source column not available")
            # The Analytics Studio drawer is intentionally broader than the visible
            # dashboard charts.  Keep every source field available there while the
            # section toolbar exposes just the four most useful quick filters.
            filter_columns=list(dict.fromkeys(original_columns+(["Year","Quarter","Month"] if date_col else [])))
            facet_series={column:(pd.to_datetime(frame[column],errors="coerce",dayfirst=True).dt.to_period("M").astype(str) if DATE_HINT.search(str(column)) and column not in ("Year","Quarter","Month") else frame[column].fillna("").astype(str).str.strip()) for column in filter_columns}
            prepared=(frame,original_columns,amal_only_assessments,date_col,id_col,beneficiary_col,chart_columns,warnings,facet_series)
            with self._cache_lock:
                if self.revision==analytics_revision:self._analytics_prepared[dataset]=prepared
        frame,original_columns,amal_only_assessments,date_col,id_col,beneficiary_col,chart_columns,warnings,facet_series=prepared
        cache_key=(dataset,search,tuple(sorted((column,tuple(values)) for column,values in (filters or {}).items() if values)))
        with self._cache_lock:
            cached=self._analytics_results.get(cache_key)
            if cached is not None:self._analytics_results.move_to_end(cache_key)
        if cached is None:
            facet_masks={key:pd.Series(frame.index.isin(filter_rows(frame,key,selections).index),index=frame.index) for key,selections in (filters or {}).items() if key in frame.columns and selections}
            filter_options={key:values[:500] for key,values in available_values(facet_series,filters,search_mask(frame,search),facet_masks).items()}
            filtered=frame
            for column,values in (filters or {}).items():
                if column in filtered.columns and values: filtered=filter_rows(filtered,column,values)
            if search:
                mask=filtered.astype(str).apply(lambda column:column.str.contains(search,case=False,na=False,regex=False)).any(axis=1);filtered=filtered[mask]
            metric=filtered[id_col].map(clean_id) if id_col else pd.Series(filtered.index.astype(str),index=filtered.index); total=int(metric.replace("",pd.NA).nunique())
            charts=[]
            for title,column in chart_columns:
                chart_metric=(filtered[beneficiary_col].fillna("").astype(str).str.strip() if dataset=="awareness" and title=="Session topic - participants" and beneficiary_col else metric)
                working=pd.DataFrame({"label":filtered[column].fillna("").astype(str).str.strip(),"metric":chart_metric});working=working[working.label.ne("") & working.metric.ne("")]
                counts=working.groupby("label").metric.nunique().sort_values(ascending=False).head(12);charts.append({"id":column,"title":title,"kind":"bar","multiChoice":False,"rows":[{"label":label,"count":int(count),"percent":int(count)/total if total else 0} for label,count in counts.items()]})
            trend=[]
            if date_col:
                working=pd.DataFrame({"month":frame.loc[filtered.index,"Month"],"metric":metric});counts=working[working.month.ne("")].groupby("month").metric.nunique().sort_index();trend=[{"label":month,"count":int(count),"percent":int(count)/total if total else 0} for month,count in counts.items()]
            status_col=_find(list(filtered.columns),"Assessment Status" if dataset=="assessments" else "Service Status")
            status_trends=[]
            if date_col and status_col:
                status_work=pd.DataFrame({"month":frame.loc[filtered.index,"Month"],"status":filtered[status_col].fillna("").astype(str).str.strip(),"metric":metric})
                status_work=status_work[status_work.month.ne("") & status_work.status.ne("") & status_work.metric.ne("")]
                if len(status_work):
                    status_counts=status_work.groupby(["status","month"]).metric.nunique()
                    status_trends=[{"label":str(label),"rows":[{"label":row["label"],"count":int(status_counts.get((label,row["label"]),0))} for row in trend]} for label in sorted(status_work.status.unique(),key=str.casefold)]
            distinct=lambda mask:int(metric[mask].replace("",pd.NA).nunique())
            if dataset=="assessments":
                status=filtered[status_col].fillna("").astype(str).str.lower() if status_col else pd.Series("",index=filtered.index);open_count=distinct(status.str.contains("open|pend"));closed=distinct(status.str.contains("closed"));kpis=[("Assessments",total),("Unique beneficiaries",filtered[beneficiary_col].map(clean_id).nunique() if beneficiary_col else 0),("Open caseload",open_count),("Closed",closed)]
                if not amal_only_assessments:
                    detained_col=_find(list(filtered.columns),"Is the beneficiary detained");immigration_col=_find(list(filtered.columns),"Is it an immigration related charge","Immigration related charge");detained=filtered[detained_col].fillna("").astype(str).str.contains(r"\byes\b|نعم",case=False,regex=True) if detained_col else pd.Series(False,index=filtered.index);immigration=filtered[immigration_col].fillna("").astype(str).str.contains(r"\byes\b|نعم",case=False,regex=True) if immigration_col else pd.Series(False,index=filtered.index);kpis.append(("Detention cases with immigration charges",distinct(detained&immigration)))
                kpis.append(("Closure rate",closed/total if total else 0))
            elif dataset=="legalservices":
                status=filtered[status_col].fillna("").astype(str).str.lower() if status_col else pd.Series("",index=filtered.index);completed=distinct(status.str.contains("completed")&~status.str.contains("uncompleted"));uncompleted=distinct(status.str.contains("uncompleted|not completed|incomplete"));kpis=[("Services",total),("Unique beneficiaries",filtered[beneficiary_col].map(clean_id).nunique() if beneficiary_col else 0),("Completed",completed),("Uncompleted services",uncompleted),("In process",distinct(status.str.contains("process"))),("Completion rate",completed/total if total else 0)]
            elif dataset=="beneficiaries":
                assessed=_find(list(filtered.columns),"# total assessments");served=_find(list(filtered.columns),"# of Services");kpis=[("Beneficiaries",total),("Assessed cases",int(pd.to_numeric(filtered[assessed],errors="coerce").fillna(0).gt(0).sum()) if assessed else 0),("Served cases",int(pd.to_numeric(filtered[served],errors="coerce").fillna(0).gt(0).sum()) if served else 0)]
            else:kpis=[("Awareness records",total),("Participant names",filtered[beneficiary_col].fillna("").astype(str).str.strip().replace("",pd.NA).nunique() if beneficiary_col else 0),("Session topics",filtered[_find(list(filtered.columns),"Session Topic")].nunique() if _find(list(filtered.columns),"Session Topic") else 0)]
            cached=(filtered.index,filter_options,total,charts,trend,status_trends,kpis)
            with self._cache_lock:
                if self.revision==analytics_revision:
                    self._analytics_results[cache_key]=cached
                    while len(self._analytics_results)>24:self._analytics_results.popitem(last=False)
        indexes,filter_options,total,charts,trend,status_trends,kpis=cached
        filtered=frame.loc[indexes]
        if sort_column in filtered.columns: filtered=filtered.sort_values(sort_column,ascending=sort_direction!="desc",kind="stable")
        start=(max(page,1)-1)*page_size;table=filtered.iloc[start:start+page_size][original_columns].copy()
        records=[{"__rowKey":str(index),**{column:display_value(value) for column,value in zip(original_columns,row)}} for index,row in zip(table.index,table.itertuples(index=False,name=None))]
        return {"dataset":dataset,"total":total,"matchedRows":len(filtered),"page":page,"pageSize":page_size,"kpis":[{"label":label,"value":float(value),"format":"percent" if "rate" in label.lower() else "number"} for label,value in kpis],"trend":trend,"statusTrends":status_trends,"charts":charts,"filterOptions":filter_options,"columns":original_columns,"rows":records,"warnings":warnings}

    def explorer_preparation(self, dataset):
        if dataset not in self.frames: raise ValueError("Dataset not loaded")
        from .explorer_preparation import PreparedExplorer
        with self._cache_lock:
            if dataset not in self._explorer_prepared:
                self._explorer_prepared[dataset] = PreparedExplorer(self.frames[dataset], dataset)
            return self._explorer_prepared[dataset]

    def explorer(self, dataset: str, search: str="", page: int=1, page_size: int=100, filter_column: str="", filter_value: str="", filters:dict[str,list[str]]|None=None, sort_column:str="", sort_direction:str="asc", *, column_filters=None) -> dict[str, Any]:
        prepared = self.explorer_preparation(dataset)
        indexes = prepared.select(search, filters, filter_column, filter_value, sort_column, sort_direction)
        if column_filters:
            from .column_filters import apply_column_filters
            indexes = apply_column_filters(prepared.frame.loc[indexes], column_filters).index
        start = (page-1)*page_size
        frame = prepared.frame.loc[indexes[start:start+page_size]]
        columns = [str(column) for column in frame.columns]
        rows = [{"__rowKey": str(index), **{column: display_value(value) for column, value in zip(columns, record)}}
                for index, record in zip(frame.index, frame.itertuples(index=False, name=None))]
        return {"dataset": dataset, "total": len(indexes), "page": page, "pageSize": page_size, "columns": columns, "rows": rows}

    def explorer_export(self, dataset: str, search: str="", filters:dict[str,list[str]]|None=None, export_format: str="xlsx", *, column_filters=None) -> bytes:
        if dataset not in self.frames: raise ValueError("Dataset not loaded")
        frame=self.frames[dataset].copy();source_columns=list(frame.columns)
        if dataset=="legalhotlines":
            from .hotline import filter_frame
            frame=filter_frame(frame,filters);filters={}
        date_hints={"assessments":("Date of Assessment",),"legalservices":("Date of Service Provision",),"beneficiaries":("Date of Identification",),"awareness":("Date of Session","Added On")}
        date_col=_find(list(frame.columns),*date_hints.get(dataset,()))
        if date_col:
            dates=pd.to_datetime(frame[date_col],errors="coerce",dayfirst=True);frame["Year"]=dates.dt.year.astype("Int64").astype(str).replace("<NA>","");frame["Quarter"]=dates.dt.to_period("Q").astype(str);frame["Month"]=dates.dt.to_period("M").astype(str)
        if dataset=="legalservices" and "assessments" in self.frames:
            aid=_find(list(frame.columns),"Assessment ID");assessment=self.frames["assessments"];other_id=_find(list(assessment.columns),"Assessment ID");need=_find(list(assessment.columns),"Type of Legal Service Needed")
            if aid and other_id and need:frame["_assessment_need"]=frame[aid].map(clean_id).map(dict(zip(assessment[other_id].map(clean_id),assessment[need].fillna("").astype(str))))
        if search:
            needle=search.lower();mask=pd.Series(False,index=frame.index)
            for column in frame.columns:mask|=frame[column].fillna("").astype(str).str.lower().str.contains(needle,regex=False)
            frame=frame[mask]
        for column,selections in (filters or {}).items():
            if column in frame.columns and selections:frame=filter_rows(frame,column,selections)
        frame=frame[source_columns]
        if column_filters:
            from .column_filters import apply_column_filters
            frame=apply_column_filters(frame,column_filters)
        hotline_date_columns=[column for column in frame.columns if DATE_HINT.search(str(column))] if dataset=="legalhotlines" else []
        hotline_values={}
        for column in hotline_date_columns:
            for value in frame[column].unique():
                hotline_values.setdefault((type(value),str(value)),value)
        hotline_parsed=pd.to_datetime(list(hotline_values.values()),errors="coerce",dayfirst=False,format="mixed") if hotline_values else []
        hotline_dates={key:None if pd.isna(timestamp) else timestamp.date() for key,timestamp in zip(hotline_values,hotline_parsed)}
        for column in hotline_date_columns:
            frame[column]=[hotline_dates.get((type(value),str(value))) or value for value in frame[column]]
        frame=_safe_export(frame)
        output=io.BytesIO()
        if export_format=="csv":
            return frame.to_csv(index=False).encode("utf-8-sig")
        if export_format!="xlsx":raise ValueError("Unsupported export format")
        workbook=Workbook();sheet=workbook.active;sheet.title="Filtered data"
        append_frame(sheet,frame)
        sheet.freeze_panes="A2";sheet.auto_filter.ref=sheet.dimensions
        for cell in sheet[1]:
            cell.font=Font(bold=True,color="FFFFFF");cell.fill=PatternFill("solid",fgColor="1D4ED8")
        for index,column in enumerate(frame.columns,1):
            width=max([len(str(column))]+[len(str(value)) for value in frame[column].head(250)])+2
            sheet.column_dimensions[get_column_letter(index)].width=min(45,max(12,width))
        if dataset == "legalhotlines":
            for column in hotline_date_columns:
                column_index=list(frame.columns).index(column)+1
                has_dates=False
                for row_index in range(2,sheet.max_row+1):
                    cell=sheet.cell(row=row_index,column=column_index)
                    if isinstance(cell.value,(pd.Timestamp,date)):
                        cell.number_format=EXPLORER_DATE_FORMAT
                        has_dates=True
                if has_dates:
                    dimension=sheet.column_dimensions[get_column_letter(column_index)]
                    dimension.width=max(dimension.width or 0,22)
        else: format_excel_dates(workbook, EXPLORER_DATE_FORMAT)
        workbook.save(output)
        return output.getvalue()

    def case_filters(self,filters=None,search="") -> dict[str, Any]:
        if filters or search:
            cache=getattr(self,"_linked_case_cache",{})
            cache_key=(search,tuple(sorted((key,tuple(values)) for key,values in (filters or {}).items() if values)))
            if cache_key in cache:return cache[cache_key]
            membership=getattr(self,"_case_membership",None)
            if membership is None:
                membership={};lookup={}
                for dataset in ("beneficiaries","assessments","legalservices","followupslogbooks","legalfees"):
                    if dataset not in self.frames:continue
                    frame=self.frames[dataset]
                    direct=_find(list(frame.columns),"Case ID" if dataset=="beneficiaries" else "Beneficiary ID") if dataset in ("beneficiaries","assessments","legalservices") else None
                    foreign=_find(list(frame.columns),*( ("Legal Service ID","Service ID") if dataset=="legalfees" else ("Service ID",) if dataset=="followupslogbooks" else ("Assessment ID",)))
                    parent=lookup.get("legalservices" if dataset in ("followupslogbooks","legalfees") else "assessments",{})
                    membership[dataset]=[{clean_id(value)} if clean_id(value) else set() for value in frame[direct]] if direct else [parent.get(clean_id(value),set()) for value in frame[foreign]] if foreign else [set() for _ in frame.index]
                    identifier=_find(list(frame.columns),"Assessment ID" if dataset=="assessments" else "Service ID")
                    if identifier and dataset in ("assessments","legalservices"):
                        mapping={}
                        for value,ids in zip(frame[identifier],membership[dataset]):mapping.setdefault(clean_id(value),set()).update(ids)
                        lookup[dataset]=mapping
                self._case_membership=membership
            candidates={};masks={}
            groups=[]
            for group in self.case_filters()["groups"]:
                columns=[]
                for option in group["columns"]:
                    others=without_field(filters,option["key"]);signature=tuple(sorted((key,tuple(values)) for key,values in others.items()))
                    if signature not in candidates:candidates[signature]=self._case_candidate_ids(search,others)
                    ids=candidates[signature];frame=self.frames[group["dataset"]]
                    mask_key=(group["dataset"],signature)
                    if mask_key not in masks:masks[mask_key]=pd.Series([bool(row_ids & ids) for row_ids in membership[group["dataset"]]],index=frame.index)
                    mask=masks[mask_key]
                    values=filter_values(frame.loc[mask,option["name"]],option["name"])
                    normalized={}
                    for value in values:normalized.setdefault(value.casefold(),value)
                    columns.append({**option,"values":sorted(normalized.values(),key=str.casefold)})
                groups.append({**group,"columns":columns})
            result={"groups":groups}
            if len(cache)>=128:cache.clear()
            cache[cache_key]=result;self._linked_case_cache=cache
            return result
        if self._case_filter_cache is not None:return self._case_filter_cache
        labels={"beneficiaries":"Beneficiary","assessments":"Assessment","legalservices":"Legal service","followupslogbooks":"Follow-up","legalfees":"Legal fee"};groups=[]
        for dataset in labels:
            if dataset not in self.frames: continue
            columns=[]
            for column in self.frames[dataset].columns:
                series=self.frames[dataset][column].dropna()
                if series.empty:continue
                raw=filter_values(series,str(column))
                if len(raw)>200:continue
                normalized:dict[str,str]={}
                for value in raw: normalized.setdefault(value.casefold(),value)
                values=sorted(normalized.values(),key=str.casefold)
                if 0 < len(values) <= 200: columns.append({"key":f"{dataset}::{column}","name":str(column),"values":values})
            groups.append({"dataset":dataset,"label":labels[dataset],"columns":columns})
        self._case_filter_cache={"groups":groups};return self._case_filter_cache

    def _case_ids_for_rows(self,dataset:str,rows:pd.DataFrame)->set[str]:
        if rows.empty:return set()
        if dataset=="beneficiaries":
            column=_find(list(rows.columns),"Case ID");return set(rows[column].map(clean_id)) if column else set()
        if dataset=="assessments":
            column=_find(list(rows.columns),"Beneficiary ID");return set(rows[column].map(clean_id)) if column else set()
        if dataset=="legalservices":
            beneficiary=_find(list(rows.columns),"Beneficiary ID")
            if beneficiary:return set(rows[beneficiary].map(clean_id))
            assessment=_find(list(rows.columns),"Assessment ID");assessment_ids=set(rows[assessment].map(clean_id)) if assessment else set()
        elif dataset=="followupslogbooks":
            service=_find(list(rows.columns),"Service ID");service_ids=set(rows[service].map(clean_id)) if service else set();services=self._related_set("legalservices","Service ID",service_ids)
            return self._case_ids_for_rows("legalservices",services)
        elif dataset=="legalfees":
            service=_find(list(rows.columns),"Legal Service ID","Service ID");service_ids=set(rows[service].map(clean_id)) if service else set();services=self._related_set("legalservices","Service ID",service_ids)
            return self._case_ids_for_rows("legalservices",services)
        else:return set()
        assessments=self._related_set("assessments","Assessment ID",assessment_ids)
        return self._case_ids_for_rows("assessments",assessments)

    def _case_candidate_ids(self,query:str,filters:dict[str,list[str]]|None=None)->set[str]:
        b=self.frames["beneficiaries"];bid=_find(list(b.columns),"Case ID");candidate_ids=set(b[bid].map(clean_id))
        for key,selections in (filters or {}).items():
            if not selections:continue
            dataset,column=(key.split("::",1) if "::" in key else ("beneficiaries",key));frame=self.frames.get(dataset)
            if frame is None or column not in frame.columns:continue
            if DATE_HINT.search(str(column)) and all(YEAR_MONTH.fullmatch(selection_value(str(value))) for value in selections):
                matched=filter_rows(frame,column,selections)
            else:
                series=frame[column].fillna("").astype(str);mask=pd.Series(False,index=frame.index)
                included, excluded = split_selection(selections)
                if not included: mask[:] = True
                for selection in included:mask|=series.str.contains(str(selection),case=False,regex=False)
                for selection in excluded:mask&=~series.str.contains(str(selection),case=False,regex=False)
                matched=frame[mask]
            candidate_ids&=self._case_ids_for_rows(dataset,matched)
        needle=query.strip()
        if needle:
            mask=b[bid].map(clean_id).str.contains(needle,case=False,regex=False)
            for hint in ("Name (Filter Color Red)","Contact Number","ID Number","# UNHCR","Individual Number ASSISIT"):
                column=_find(list(b.columns),hint)
                if column:mask|=b[column].fillna("").astype(str).str.contains(needle,case=False,regex=False)
            search_ids=set(b.loc[mask,bid].map(clean_id))
            for dataset,id_hint in (("assessments","Assessment ID"),("legalservices","Service ID")):
                frame=self.frames[dataset];column=_find(list(frame.columns),id_hint)
                if column:
                    rows=frame[frame[column].map(clean_id).str.contains(needle,case=False,regex=False)]
                    search_ids|=self._case_ids_for_rows(dataset,rows)
            candidate_ids&=search_ids
        return candidate_ids

    @staticmethod
    def _prefixed_frame(frame:pd.DataFrame,dataset:str)->pd.DataFrame:
        result=frame.copy();result.columns=[f"{dataset}::{column}" for column in result.columns];return result

    def _connected_case_frame(self,candidate_ids:set[str])->pd.DataFrame:
        b=self.frames["beneficiaries"];b_id=_find(list(b.columns),"Case ID")
        scoped=b[b[b_id].map(clean_id).isin(candidate_ids)].copy()
        result=self._prefixed_frame(scoped,"beneficiaries")
        a=self.frames["assessments"];a_beneficiary=_find(list(a.columns),"Beneficiary ID")
        if a_beneficiary:
            left=f"beneficiaries::{b_id}";right=f"assessments::{a_beneficiary}"
            result["__case_key"]=result[left].map(clean_id)
            assessment=self._prefixed_frame(a,"assessments");assessment["__case_key"]=assessment[right].map(clean_id)
            result=result.merge(assessment,on="__case_key",how="left",sort=False,suffixes=("", "__duplicate"))
        services=self.frames["legalservices"];service_assessment=_find(list(services.columns),"Assessment ID");assessment_id=_find(list(a.columns),"Assessment ID")
        if service_assessment and assessment_id:
            service=self._prefixed_frame(services,"legalservices");service["__assessment_key"]=service[f"legalservices::{service_assessment}"].map(clean_id)
            result["__assessment_key"]=result[f"assessments::{assessment_id}"].map(clean_id)
            result=result.merge(service,on="__assessment_key",how="left",sort=False,suffixes=("", "__duplicate"))
        service_id=_find(list(services.columns),"Service ID")
        if service_id:
            result["__service_key"]=result[f"legalservices::{service_id}"].map(clean_id)
            child:pd.DataFrame|None=None
            for dataset,hints in (("followupslogbooks",("Service ID",)),("legalfees",("Legal Service ID","Service ID"))):
                if dataset not in self.frames:continue
                frame=self.frames[dataset];foreign=_find(list(frame.columns),*hints)
                if not foreign:continue
                part=self._prefixed_frame(frame,dataset);part["__service_key"]=part[f"{dataset}::{foreign}"].map(clean_id);part["__child_ordinal"]=part.groupby("__service_key",sort=False).cumcount()
                child=part if child is None else child.merge(part,on=["__service_key","__child_ordinal"],how="outer",sort=False)
            if child is not None:result=result.merge(child,on="__service_key",how="left",sort=False)
        lawyer_series=pd.Series("",index=result.index,dtype="object")
        for dataset in ("legalservices","assessments","beneficiaries"):
            source=self.frames.get(dataset);lawyer=_find(list(source.columns),"Lawyers","Lawyer") if source is not None else None
            if lawyer:
                values=result.get(f"{dataset}::{lawyer}",pd.Series("",index=result.index)).fillna("").astype(str).str.strip()
                lawyer_series=lawyer_series.mask(lawyer_series.eq(""),values)
        result.insert(0,"Lawyer",lawyer_series.mask(lawyer_series.eq(""),"Unassigned"))
        return result.drop(columns=[column for column in result.columns if column.startswith("__") or column.endswith("__duplicate")],errors="ignore")

    def _case_columns(self,frame:pd.DataFrame)->list[dict[str,str]]:
        labels={"beneficiaries":"Beneficiary","assessments":"Assessment","legalservices":"Service","followupslogbooks":"Follow-up","legalfees":"Legal fee"}
        return [{"key":column,"label":column.split("::",1)[-1],"dataset":"Summary" if column=="Lawyer" else labels.get(column.split("::",1)[0],"Other")} for column in frame.columns]

    def _default_case_columns(self,available:list[dict[str,str]])->list[str]:
        keys=[item["key"] for item in available];chosen=["Lawyer"]
        hints={"beneficiaries":("Case ID","Name (Filter Color Red)","Project","Project Location"),"assessments":("Assessment ID","Date of Assessment","Assessment Status"),"legalservices":("Service ID","Type of Service","Date of Service","Service Status"),"followupslogbooks":("Follow-up ID","Status"),"legalfees":("Legal Fee ID","Status","Amount")}
        for dataset,wanted in hints.items():
            dataset_keys=[key for key in keys if key.startswith(dataset+"::")]
            for hint in wanted:
                match=next((key for key in dataset_keys if hint.casefold() in key.split("::",1)[1].casefold()),None)
                if match and match not in chosen:chosen.append(match)
        return chosen

    def case_record_frame(self, query="", filters=None):
        """Full case-summary cohort used by header facets and case-table filters."""
        beneficiaries=self.frames['beneficiaries'];bid=_find(list(beneficiaries.columns),'Case ID')
        fields={label:_find(list(beneficiaries.columns),*hints) for label,hints in [('Name',('Name (Filter Color Red)','Name')),('Project',('Project',)),('Location',('Project Location',)),('Date of birth',('DoB','Date of Birth'))]}
        frame=beneficiaries[beneficiaries[bid].map(clean_id).isin(self._case_candidate_ids(query,filters))]
        rows=[]
        for _,record in frame.iterrows():
            case_id=clean_id(record[bid]);lawyers=[]
            def collect(source):
                column=_find(list(source.columns),'Lawyers','Lawyer')
                if column: lawyers.extend(source[column].map(clean_id).tolist())
            assessments=self._related('assessments','Beneficiary ID',case_id)
            for _,assessment in assessments.iterrows():
                aid=_find(list(assessments.columns),'Assessment ID')
                if aid: collect(self._related('legalservices','Assessment ID',clean_id(assessment[aid])))
                collect(pd.DataFrame([assessment]))
            collect(pd.DataFrame([record]))
            rows.append({'Case ID':case_id,'Lawyer':', '.join(dict.fromkeys(value for value in lawyers if value)) or 'Unassigned',**{label:record.get(column,'') if column else '' for label,column in fields.items()}})
        result=pd.DataFrame(rows,columns=['Lawyer','Case ID','Name','Project','Location','Date of birth'])
        aliases={'Case ID':'Case ID','Name (Filter Color Red)':'Name','Project':'Project','Project Location':'Location','DoB':'Date of birth'}
        for raw,label in aliases.items():result['beneficiaries::'+raw]=result[label]
        return result

    def case(self,query:str,filters:dict[str,list[str]]|None=None,limit:int=20,view_mode:str="cards",page:int=1,page_size:int=100,sort_column:str="",sort_direction:str="asc",selected_columns:list[str]|None=None, *, column_filters=None, case_ids:list[str]|None=None) -> dict[str, Any]:
        b=self.frames["beneficiaries"];bid=_find(list(b.columns),"Case ID")
        exact_ids = {clean_id(case_id) for case_id in case_ids or []} - {""}
        candidate_ids = exact_ids if case_ids and not query and not filters else self._case_candidate_ids(query,filters)
        if case_ids:
            candidate_ids &= exact_ids
        found=b[b[bid].map(clean_id).isin(candidate_ids)]
        if column_filters:
            from .column_filters import apply_column_filters
            matching=apply_column_filters(self.case_record_frame(query,filters),column_filters)['Case ID']
            found=found[found[bid].map(clean_id).isin(matching)]
        if view_mode=="table":
            case_sort=sort_column.split("::",1)[-1] if sort_column else bid
            if sort_column=="Lawyer":case_sort=_find(list(found.columns),"Lawyers","Lawyer") or bid
            elif case_sort not in found.columns:case_sort=_find(list(found.columns),case_sort) or bid
            if case_sort in found.columns:
                values=found[case_sort];numeric=pd.to_numeric(values,errors="coerce")
                key=numeric if numeric.notna().sum()>=max(1,len(values)//2) else (pd.to_datetime(values,errors="coerce") if DATE_HINT.search(case_sort) else values.fillna("").astype(str).str.casefold())
                found=found.assign(__sort=key).sort_values("__sort",ascending=sort_direction!="desc",na_position="last",kind="stable").drop(columns="__sort")
            total_cases=len(found);page=max(1,page);page_size=max(1,min(100,page_size));start=(page-1)*page_size;found=found.iloc[start:start+page_size]
        else:
            total_cases=len(found);found=found.head(limit if query.strip() or filters or case_ids or limit>20 else min(limit,12))
        cases=[]
        for _, row in found.iterrows():
            case_id=clean_id(row[bid]); assessments=self._related("assessments","Beneficiary ID",case_id)
            assessment_nodes=[]; total_services=total_followups=total_fees=0
            for _,assessment_row in assessments.iterrows():
                assessment_id=clean_id(assessment_row.get(_find(list(assessments.columns),"Assessment ID"),"")); service_rows=self._related("legalservices","Assessment ID",assessment_id); service_nodes=[]
                for _,service_row in service_rows.iterrows():
                    service_id=clean_id(service_row.get(_find(list(service_rows.columns),"Service ID"),"")); followups=[];fees=[]
                    if "followupslogbooks" in self.frames: followups=[self._row(x) for _,x in self._related("followupslogbooks","Service ID",service_id).iterrows()]
                    if "legalfees" in self.frames: fees=[self._row(x) for _,x in self._related("legalfees","Legal Service ID",service_id).iterrows()]
                    total_followups+=len(followups);total_fees+=len(fees);service_nodes.append({"service":self._row(service_row),"followups":followups,"fees":fees})
                total_services+=len(service_nodes);assessment_nodes.append({"assessment":self._row(assessment_row),"services":service_nodes})
            lawyers=[]
            for node in assessment_nodes:
                for service_node in node["services"]:
                    lawyer=_find(list(service_node["service"]),"Lawyers","Lawyer")
                    if lawyer and clean_id(service_node["service"].get(lawyer,"")):lawyers.append(clean_id(service_node["service"].get(lawyer,"")))
                lawyer=_find(list(node["assessment"]),"Lawyers","Lawyer")
                if lawyer and clean_id(node["assessment"].get(lawyer,"")):lawyers.append(clean_id(node["assessment"].get(lawyer,"")))
            beneficiary=self._row(row);lawyer=_find(list(beneficiary),"Lawyers","Lawyer")
            if lawyer and clean_id(beneficiary.get(lawyer,"")):lawyers.append(clean_id(beneficiary.get(lawyer,"")))
            item={"beneficiary":beneficiary,"lawyers":list(dict.fromkeys(lawyers)),"assessments":assessment_nodes,"counts":{"assessments":len(assessment_nodes),"services":total_services,"followups":total_followups,"fees":total_fees}}
            cases.append(item)
        return {"query":query,"cases":cases,"rows":[],"columns":[],"availableColumns":[],"totalRows":total_cases if view_mode=="table" else 0,"totalCases":total_cases,"page":page if view_mode=="table" else 1,"pageSize":page_size}

    def case_export(self, query: str, filters: dict[str, list[str]] | None = None, case_ids: list[str] | None = None) -> bytes:
        bulk_export=not query.strip() and not case_ids
        candidate_ids=self._case_candidate_ids(query,filters)
        if case_ids:
            candidate_ids &= {clean_id(case_id) for case_id in case_ids if clean_id(case_id)}
        def unique_records(frame:pd.DataFrame,*id_hints:str)->pd.DataFrame:
            identifier=_find(list(frame.columns),*id_hints)
            return frame.drop_duplicates(subset=[identifier]) if identifier else frame.drop_duplicates()
        beneficiaries=self.frames["beneficiaries"]
        beneficiary_id=_find(list(beneficiaries.columns),"Case ID")
        assessments=unique_records(self._related_set("assessments","Beneficiary ID",candidate_ids),"Assessment ID")
        assessment_id=_find(list(assessments.columns),"Assessment ID")
        assessment_ids=set(assessments[assessment_id].map(clean_id)) if assessment_id else set()
        services_frame=self.frames["legalservices"]
        service_beneficiary=_find(list(services_frame.columns),"Beneficiary ID")
        service_assessment=_find(list(services_frame.columns),"Assessment ID")
        service_mask=pd.Series(False,index=services_frame.index)
        if service_beneficiary:service_mask|=services_frame[service_beneficiary].map(clean_id).isin(candidate_ids)
        if service_assessment:service_mask|=services_frame[service_assessment].map(clean_id).isin(assessment_ids)
        services=unique_records(services_frame[service_mask],"Service ID")
        service_id=_find(list(services.columns),"Service ID")
        service_ids=set(services[service_id].map(clean_id)) if service_id else set()
        def service_children(dataset:str,*hints:str)->pd.DataFrame:
            frame=self.frames.get(dataset)
            if frame is None:return pd.DataFrame()
            foreign_key=_find(list(frame.columns),*hints)
            identifier=("Follow-ups & Logbook ID","Follow-up ID") if dataset=="followupslogbooks" else ("Fee ID","Legal Fee ID")
            return unique_records(frame[frame[foreign_key].map(clean_id).isin(service_ids)],*identifier) if foreign_key else frame.iloc[0:0]
        sheets=[
            ("Beneficiaries",unique_records(beneficiaries[beneficiaries[beneficiary_id].map(clean_id).isin(candidate_ids)],"Case ID") if beneficiary_id else beneficiaries.iloc[0:0]),
            ("Assessments",assessments),
            ("Services",services),
            ("Follow-ups",service_children("followupslogbooks","Service ID")),
            ("Fees",service_children("legalfees","Legal Service ID","Service ID")),
        ]
        output=io.BytesIO()
        workbook=Workbook();workbook.remove(workbook.active)
        thin=Side(style="thin",color="D9E2EC");border=Border(bottom=thin)
        for sheet_name,frame in sheets:
            if sheet_name in {"Follow-ups","Fees"} and frame.empty:
                continue
            safe=_safe_export(frame)
            sheet=workbook.create_sheet(sheet_name)
            append_frame(sheet,safe)
            if not len(safe.columns):continue
            sheet.freeze_panes="A2";sheet.auto_filter.ref=f"A1:{get_column_letter(len(safe.columns))}{max(sheet.max_row,1)}"
            date_columns=[index for index,column in enumerate(safe.columns,1) if pd.api.types.is_datetime64_any_dtype(safe[column])]
            for column in date_columns:
                for row in range(2,sheet.max_row+1):
                    sheet.cell(row,column).number_format=EXCEL_DATE_FORMAT
            for cell in sheet[1]:cell.font=Font(bold=True,color="FFFFFF");cell.fill=PatternFill("solid",fgColor="174EA6");cell.alignment=Alignment(wrap_text=True,vertical="center");cell.border=border
            sheet.row_dimensions[1].height=34
            for index,column in enumerate(safe.columns,1):
                values=[len(str(value)) for value in safe.iloc[:300,index-1].fillna("")] if len(safe) else [0]
                sheet.column_dimensions[get_column_letter(index)].width=min(38,max(12,len(str(column))+2,max(values,default=0)+2))
            if bulk_export:
                # Avoid per-cell style/height work for large all-case exports.
                # The workbook is still filtered, frozen, and has styled headers.
                continue
            # Excel does not auto-fit wrapped text. Estimate its line count
            # from the final column width so case data is visible on open.
            wrapping_widths=[max(1,int(sheet.column_dimensions[get_column_letter(column)].width or 12)-1) for column in range(1,len(safe.columns)+1)]
            for row,cells in enumerate(sheet.iter_rows(min_row=2,max_col=len(safe.columns)),2):
                lines=1
                for cell,width in zip(cells,wrapping_widths):
                    if row%2==0:cell.fill=PatternFill("solid",fgColor="F4F8FC")
                    cell.alignment=Alignment(vertical="top",wrap_text=True);cell.border=border
                    text=str(cell.value or "")
                    lines=max(lines,sum(max(1,(len(part)+width-1)//width) for part in text.splitlines() or [""]))
                sheet.row_dimensions[row].height=min(180,max(21,15*lines+6))
        format_excel_dates(workbook)
        workbook.save(output)
        return output.getvalue()

    def _related(self,dataset:str,column_hint:str,value:str)->pd.DataFrame: return self._related_set(dataset,column_hint,{value})
    def _related_set(self,dataset:str,column_hint:str,values:set[str])->pd.DataFrame:
        df=self.frames[dataset];cache_key=(dataset,column_hint.lower());index=self._relation_cache.get(cache_key)
        if index is None:
            column=_find(list(df.columns),column_hint)
            if not column:return df.iloc[0:0]
            index=defaultdict(list)
            for row_index,value in zip(df.index,df[column].map(clean_id)):index[value].append(row_index)
            self._relation_cache[cache_key]=dict(index);index=self._relation_cache[cache_key]
        selected=[row_index for value in values for row_index in index.get(value,[])]
        return df.loc[selected] if selected else df.iloc[0:0]
    @staticmethod
    def _row(row:pd.Series)->dict[str,Any]: return {str(k):display_value(v) for k,v in row.items()}

    def _linked_lawyer_options(self,hints,filters):
        options={key:set() for key in hints}
        for frame in self.frames.values():
            series={}
            for key,wanted in hints.items():
                column=_find(list(frame.columns),*wanted)
                if column:
                    series[key]=pd.to_datetime(frame[column],errors="coerce",dayfirst=True).dt.strftime("%Y-%m") if key=="assessmentMonth" else frame[column].fillna("").astype(str).str.strip()
            for key,values in available_values(series,filters).items():options[key].update(values)
        return {key:sorted(values) for key,values in options.items()}

    def lawyer_summary(self, filters:dict[str,list[str]]|None=None) -> dict[str, Any]:
        filters=filters or {};cache_key=tuple(sorted((key,tuple(sorted(values))) for key,values in filters.items() if values))
        if cache_key in self._lawyer_cache:return self._lawyer_cache[cache_key]
        filter_hints={"lawyer":("Lawyers","Lawyer"),"createdBy":("Original Created By","Created By","Created by"),"project":("Project",),"location":("Project Location","Location"),"assessmentMonth":("Date of Assessment",)}
        def filtered(dataset:str)->pd.DataFrame:
            frame=self.frames[dataset]
            for key,selections in filters.items():
                column=_find(list(frame.columns),*filter_hints.get(key,(key,)))
                if column and selections:
                    if key=="assessmentMonth":
                        months=pd.to_datetime(frame[column],errors="coerce",dayfirst=True).dt.strftime("%Y-%m")
                        frame=frame[selection_mask(months, selections)]
                    else:frame=frame[selection_mask(frame[column].fillna("").astype(str).str.strip(), selections)]
            return frame
        options=self._linked_lawyer_options(filter_hints,filters)
        result=[]
        for dataset in ("beneficiaries","assessments","legalservices","followupslogbooks","awareness"):
            if dataset not in self.frames: continue
            df=filtered(dataset); lawyer=_find(list(df.columns),"Lawyers","Lawyer")
            if not lawyer: continue
            id_hint={"beneficiaries":"Case ID","assessments":"Assessment ID","legalservices":"Service ID","followupslogbooks":"Follow-ups & Logbook ID","awareness":"Awareness ID"}[dataset]
            ident=_find(list(df.columns),id_hint)
            grouped=df.assign(_lawyer=df[lawyer].fillna("Unassigned").astype(str).str.strip()).groupby("_lawyer")
            for person, group in grouped: result.append({"lawyer":person or "Unassigned","metric":DISPLAY_NAMES[dataset],"count":int(group[ident].map(clean_id).nunique()) if ident else len(group)})
        assessments=filtered("assessments")
        assessment_date=_find(list(assessments.columns),"Date of Assessment")
        lawyer=_find(list(assessments.columns),"Lawyers","Lawyer"); breakdowns=[]
        if lawyer:
            for hint,label in (("Gender","Gender"),("Community Type","Community type"),("Nationality","Nationality"),("Assessment Status","Assessment status"),("Is the beneficiary detained","Detention"),("Is it an immigration related charge","Immigration charge")):
                column=_find(list(assessments.columns),hint)
                if column:
                    grouped=assessments.assign(_lawyer=assessments[lawyer].fillna("Unassigned"),_value=assessments[column].fillna("Blank")).groupby(["_lawyer","_value"]).size()
                    breakdowns.extend({"lawyer":str(person),"dimension":label,"value":str(answer),"count":int(count)} for (person,answer),count in grouped.items())
        services=filtered("legalservices");charts=[]
        def add_chart(frame:pd.DataFrame,title:str,dimension:str,hints:tuple[str,...],kind:str="bar"):
            column=_find(list(frame.columns),*hints)
            if not column:return
            counts=frame[column].fillna("Blank").astype(str).str.strip().replace("","Blank").value_counts().head(12)
            charts.append({"title":title,"dimension":dimension,"kind":kind,"items":[{"label":str(label),"count":int(count)} for label,count in counts.items()]})
        add_chart(assessments,"Assessment status","Assessment status",("Assessment Status",),"donut")
        service_type=_find(list(services.columns),"Type of Service Provided","Type of Legal Service Needed")
        representation=services[services[service_type].fillna("").astype(str).str.contains("representation",case=False,regex=False)] if service_type else services.iloc[0:0]
        add_chart(representation,"Representation service status","Service status",("Service Status","Status"),"donut")
        if service_type:
            service_labels=services[service_type].fillna("").astype(str)
            service_type_items=[]
            for label,pattern in (("Legal Representation",r"assistance|representation"),("Legal Counselling",r"counselling|counseling")):
                count=int(service_labels.str.contains(pattern,case=False,regex=True).sum())
                if count:service_type_items.append({"label":label,"count":count})
            charts.append({
                "title":"Service type",
                "dimension":"Legal assistance and representation",
                "kind":"donut",
                "items":service_type_items,
            })
        beneficiary_id=_find(list(assessments.columns),"Beneficiary ID");assessment_id=_find(list(assessments.columns),"Assessment ID");service_id=_find(list(services.columns),"Service ID")
        total_beneficiaries=int(assessments[beneficiary_id].map(clean_id).nunique()) if beneficiary_id else 0
        total_assessments=int(assessments[assessment_id].map(clean_id).nunique()) if assessment_id else len(assessments)
        total_services=int(services[service_id].map(clean_id).nunique()) if service_id else len(services)
        monthly_assessments=[]
        if lawyer and assessment_date:
            dated=assessments.copy()
            dated["_assessment_date"]=pd.to_datetime(dated[assessment_date],errors="coerce",dayfirst=True)
            dated=dated[dated["_assessment_date"].notna() & (dated["_assessment_date"] >= pd.Timestamp("2026-01-01"))]
            dated["_lawyer"]=dated[lawyer].fillna("Unassigned").astype(str).str.strip().replace("","Unassigned")
            dated["_month"]=dated["_assessment_date"].dt.to_period("M").astype(str)
            if len(dated):
                month_count=int(dated["_month"].nunique())
                if assessment_id:
                    grouped=dated.assign(_assessment_id=dated[assessment_id].map(clean_id)).groupby(["_lawyer","_month"])["_assessment_id"].nunique()
                    lawyer_totals=dated.assign(_assessment_id=dated[assessment_id].map(clean_id)).groupby("_lawyer")["_assessment_id"].nunique()
                else:
                    grouped=dated.groupby(["_lawyer","_month"]).size()
                    lawyer_totals=dated.groupby("_lawyer").size()
                averages=(lawyer_totals/month_count).to_dict()
                monthly_assessments=[{"lawyer":str(person),"month":str(month),"count":int(count),"average":float(averages.get(person,0))} for (person,month),count in grouped.items()]
        rep_status=_find(list(representation.columns),"Service Status","Status") if len(representation) else None
        completed=int(representation[rep_status].fillna("").astype(str).str.contains("complete|closed|provided|done",case=False,regex=True).sum()) if rep_status else 0
        kpis=[
            {"label":"Distinct beneficiaries","value":total_beneficiaries,"detail":"Across filtered assessments"},
            {"label":"Assessments","value":total_assessments,"detail":f"{total_assessments/max(total_beneficiaries,1):.1f} per beneficiary"},
            {"label":"Legal services","value":total_services,"detail":f"{total_services/max(total_assessments,1):.1f} per assessment"},
            {"label":"Representation services","value":len(representation),"detail":f"{len(representation)/max(total_services,1)*100:.1f}% of services"},
            {"label":"Representation completed","value":completed,"detail":f"{completed/max(len(representation),1)*100:.1f}% completion rate"},
        ]
        payload={"rows":result,"monthlyAssessments":monthly_assessments,"breakdowns":breakdowns,"charts":charts,"kpis":kpis,"filterOptions":{key:sorted(values) for key,values in options.items()},"activeFilters":filters,"availability":{name:name in self.frames for name in FILES}};self._lawyer_cache[cache_key]=payload;return payload

    def representation_case_load(self, filters:dict[str,list[str]]|None=None, status:str="open") -> dict[str,Any]:
        """Aggregate representation services by lawyer, document type, and the applicable service month."""
        filters=filters or {}
        services=self.frames.get("legalservices",pd.DataFrame()).copy()
        if services.empty:return {"status":status,"months":[],"rows":[]}
        filter_hints={"lawyer":("Lawyers","Lawyer"),"createdBy":("Original Created By","Created By","Created by"),"project":("Projects - المشروع","Project"),"location":("Project Location","Project location","Governorate")}
        service_type=_find(list(services.columns),"Type of Service Provided","Type of Legal Service Needed")
        service_status=_find(list(services.columns),"Service Status","Status")
        date_column=_find(list(services.columns),"Date of Service Provision") if status=="open" else _find(list(services.columns),"Date Service Completed","Date of Service Close")
        if not service_type or not service_status or not date_column:return {"status":status,"months":[],"rows":[]}
        for key,selections in filters.items():
            if not selections:continue
            if key=="assessmentMonth":
                months=pd.to_datetime(services[date_column],errors="coerce",dayfirst=True).dt.strftime("%Y-%m")
                services=services[selection_mask(months, selections)]
                continue
            column=_find(list(services.columns),*filter_hints.get(key,(key,)))
            if column:services=services[selection_mask(services[column].fillna("").astype(str).str.strip(), selections)]
        representation=services[service_type].fillna("").astype(str).str.contains("representation",case=False,regex=False)
        state=services[service_status].fillna("").astype(str)
        state_match=state.str.contains(r"in[ -]?(?:progress|process)",case=False,regex=True) if status=="open" else state.str.contains("closed|completed",case=False,regex=True)
        working=services[representation&state_match].copy()
        working["_month"]=pd.to_datetime(working[date_column],errors="coerce",dayfirst=True).dt.strftime("%Y-%m")
        working=working[working["_month"].notna()]
        lawyer=_find(list(working.columns),"Lawyers","Lawyer")
        document=_find(list(working.columns),"Type of Document")
        service_id=_find(list(working.columns),"Service ID")
        if not lawyer:return {"status":status,"months":[],"rows":[]}
        working["_lawyer"]=working[lawyer].fillna("").astype(str).str.strip().replace("","Unassigned")
        working["_document"]=working[document].fillna("").astype(str).str.strip().replace("","Blank") if document else "Blank"
        working["_service"]=working[service_id].map(clean_id) if service_id else working.index.astype(str)
        beneficiary=_find(list(working.columns),"Beneficiary ID","Case ID")
        assessment=_find(list(working.columns),"Assessment ID")
        provision_date=_find(list(working.columns),"Date of Service Provision")
        close_date=_find(list(working.columns),"Date Service Completed","Date of Service Close")
        details:dict[tuple[str,str,str],list[dict[str,str]]]=defaultdict(list)
        for _,record in working.iterrows():
            key=(str(record["_lawyer"]),str(record["_document"]),str(record["_month"]))
            details[key].append({"serviceId":str(record["_service"]),"beneficiaryId":str(record[beneficiary]) if beneficiary else "","assessmentId":str(record[assessment]) if assessment else "","lawyer":key[0],"document":key[1],"status":str(record[service_status]),"provisionDate":str(record[provision_date]) if provision_date else "","closeDate":str(record[close_date]) if close_date else "","month":key[2]})
        grouped=working.groupby(["_lawyer","_document","_month"])["_service"].nunique()
        rows=[]
        for (person,doc,month),count in grouped.items():
            key=(str(person),str(doc),str(month));rows.append({"lawyer":key[0],"document":key[1],"month":key[2],"count":int(count),"services":details[key]})
        return {"status":status,"months":sorted(working["_month"].unique()),"rows":rows}

    def intelligence(self, page:str, filters:dict[str,list[str]]|None=None) -> dict[str,Any]:
        """Cross-dataset summaries with distinct source denominators and no join multiplication."""
        filters=filters or {};cache_key=(page,tuple(sorted((key,tuple(sorted(values))) for key,values in filters.items() if values)))
        if cache_key in self._intelligence_cache:return self._intelligence_cache[cache_key]
        filter_hints={"lawyer":("Lawyers","Lawyer"),"createdBy":("Original Created By","Created By","Created by"),"project":("Projects - المشروع","Project"),"location":("Project Location","Project location","Governorate"),"assessmentMonth":("Date of Assessment",)}
        def scoped(name:str)->pd.DataFrame:
            frame=self.frames.get(name,pd.DataFrame()).copy()
            for key,selections in filters.items():
                column=_find(list(frame.columns),*filter_hints.get(key,(key,)))
                if column and selections:
                    if key=="assessmentMonth":
                        months=pd.to_datetime(frame[column],errors="coerce",dayfirst=True).dt.strftime("%Y-%m")
                        frame=frame[selection_mask(months, selections)]
                    else:frame=frame[selection_mask(frame[column].fillna("").astype(str).str.strip(), selections)]
            return frame
        frames={name:scoped(name) for name in FILES}
        assessment_date_column=_find(list(frames["assessments"].columns),"Date of Assessment")
        if assessment_date_column:
            dates=pd.to_datetime(frames["assessments"][assessment_date_column],errors="coerce",dayfirst=True)
            frames["assessments"]=frames["assessments"][dates.notna() & (dates >= pd.Timestamp("2026-01-01"))]
        assessments=frames["assessments"]
        assessment_date=_find(list(assessments.columns),"Date of Assessment")
        def distinct(name:str,*hints:str)->int:
            frame=frames.get(name,pd.DataFrame());column=_find(list(frame.columns),*hints)
            return int(frame[column].map(clean_id).replace("",pd.NA).nunique()) if column else len(frame)
        counts={
            "beneficiaries":distinct("beneficiaries","Case ID"),"assessments":distinct("assessments","Assessment ID"),
            "services":distinct("legalservices","Service ID"),"followups":distinct("followupslogbooks","Follow-ups & Logbook ID","Follow-up ID"),
            "fees":distinct("legalfees","Fee ID"),"deportations":distinct("deportationrecords","PN ID"),"awareness":distinct("awareness","Awareness ID"),
        }
        services=frames["legalservices"];service_status=_find(list(services.columns),"Service Status","Status")
        completed_mask=services[service_status].fillna("").astype(str).str.contains("complete|closed|provided|done|اكتملت",case=False,regex=True) if service_status else pd.Series(False,index=services.index)
        completed_services=int(services.loc[completed_mask,_find(list(services.columns),"Service ID")].map(clean_id).nunique()) if len(services) and _find(list(services.columns),"Service ID") else int(completed_mask.sum())
        service_type=_find(list(services.columns),"Type of Service Provided","Type of Legal Service Needed")
        representation=services[services[service_type].fillna("").astype(str).str.contains("representation",case=False,regex=False)] if service_type else services.iloc[0:0]
        representation_completed=int(completed_mask.reindex(representation.index,fill_value=False).sum())
        representation_in_process=int(representation[service_status].fillna("").astype(str).str.contains(r"in[ -]?(?:progress|process)",case=False,regex=True).sum()) if service_status else 0
        fees=frames["legalfees"];amount_col=_find(list(fees.columns),"Amount Spent","Total Cost")
        amounts=pd.to_numeric(fees[amount_col].astype(str).str.replace(r"[^0-9.\-]","",regex=True),errors="coerce").fillna(0) if amount_col else pd.Series(0,index=fees.index,dtype=float)
        total_fees=float(amounts.sum())
        followups=frames["followupslogbooks"]
        next_follow=_find(list(followups.columns),"Date of next follow up");follow_complete=_find(list(followups.columns),"Service completed")
        overdue=0
        if next_follow:
            next_dates=pd.to_datetime(followups[next_follow],errors="coerce",dayfirst=True)
            open_mask=~followups[follow_complete].fillna("").astype(str).str.contains(r"\byes\b|complete|نعم",case=False,regex=True) if follow_complete else pd.Series(True,index=followups.index)
            overdue=int((next_dates.lt(pd.Timestamp.today().normalize())&open_mask).sum())
        assessment_id=_find(list(assessments.columns),"Assessment ID");beneficiary_id=_find(list(assessments.columns),"Beneficiary ID")
        detained_column=_find(list(assessments.columns),"Is the beneficiary detained")
        detained_mask=assessments[detained_column].fillna("").astype(str).str.contains(r"\byes\b|نعم",case=False,regex=True) if detained_column else pd.Series(False,index=assessments.index)
        detention_count=int(assessments.loc[detained_mask,assessment_id].map(clean_id).replace("",pd.NA).nunique()) if assessment_id else int(detained_mask.sum())
        amal_project_exists=any(
            bool(project_column and frame[project_column].fillna("").astype(str).str.contains(r"\bamal\b",case=False,regex=True).any())
            for frame in frames.values()
            for project_column in [_find(list(frame.columns),"Projects - المشروع","Project")]
        )
        selected_projects=[str(value).strip() for value in split_selection(filters.get("project",[]))[0] if str(value).strip()]
        scoped_projects={
            str(value).strip()
            for frame in frames.values()
            for project_column in [_find(list(frame.columns),"Projects - المشروع","Project")]
            if project_column
            for value in frame[project_column].dropna()
            if str(value).strip()
        }
        amal_only=(bool(selected_projects) and all(re.search(r"\bamal\b",value,re.I) for value in selected_projects)) or (not selected_projects and bool(scoped_projects) and all(re.search(r"\bamal\b",value,re.I) for value in scoped_projects))
        service_assessment=_find(list(services.columns),"Assessment ID")
        assessment_ids=set(assessments[assessment_id].map(clean_id)) if assessment_id else set()
        linked_assessments=set(services[service_assessment].map(clean_id)) if service_assessment else set()
        missing_services=len(assessment_ids-linked_assessments)
        funnel=[
            {"label":"Beneficiaries","value":counts["beneficiaries"]},{"label":"Assessments","value":distinct("assessments","Assessment ID")},
            {"label":"Assessments with services","value":len(assessment_ids&linked_assessments)},{"label":"Services delivered","value":counts["services"]},
            {"label":"Completed services","value":completed_services},{"label":"Follow-ups recorded","value":counts["followups"]},
        ]
        event_specs={
            "assessments":("Assessments",("Date of Assessment",),("Assessment ID",)),"legalservices":("Services",("Date of Service Provision",),("Service ID",)),
            "followupslogbooks":("Follow-ups",("Date of follow-up",),("Follow-ups & Logbook ID","Follow-up ID")),"deportationrecords":("Deportations",("Date of deporting",),("PN ID",)),
            "awareness":("Awareness",("Date of Session","Added On"),("Awareness ID",)),
        }
        monthly:dict[str,dict[str,Any]]={}
        for name,(label,date_hints,id_hints) in event_specs.items():
            frame=frames.get(name,pd.DataFrame());date_col=_find(list(frame.columns),*date_hints);id_col=_find(list(frame.columns),*id_hints)
            if not date_col:continue
            work=frame.assign(_month=pd.to_datetime(frame[date_col],errors="coerce",dayfirst=True).dt.strftime("%Y-%m"))
            work=work[work["_month"].notna()]
            series=work.groupby("_month")[id_col].nunique() if id_col else work.groupby("_month").size()
            for month,value in series.items():monthly.setdefault(str(month),{"month":str(month)})[label]=int(value)
        monthly_rows=[{"month":month,**{label:int(row.get(label,0)) for label,_,_ in event_specs.values()}} for month,row in sorted(monthly.items())]
        geography:dict[str,dict[str,Any]]={}
        for name,label in (("beneficiaries","Beneficiaries"),("assessments","Assessments"),("legalservices","Services"),("deportationrecords","Deportations"),("awareness","Awareness")):
            frame=frames.get(name,pd.DataFrame());column=_find(list(frame.columns),"Governorate","Project Location","Project location")
            if not column:continue
            for raw,count in frame[column].fillna("").astype(str).value_counts().items():
                place=normalize_governorate(raw)
                if place:geography.setdefault(place,{"label":place.title(),"Beneficiaries":0,"Assessments":0,"Services":0,"Deportations":0,"Awareness":0})[label]+=int(count)
        breakdowns=[]
        for title,name,hints in (("Service mix","legalservices",("Type of Service Provided",)),("Nationality","assessments",("Nationality",))):
            frame=frames.get(name,pd.DataFrame());column=_find(list(frame.columns),*hints)
            if column:
                raw_values=frame[column].fillna("Blank").astype(str).str.strip().replace("","Blank")
                if title=="Service mix":
                    raw_values=raw_values.map(lambda value:"Legal Representation" if re.search(r"assistance|representation",value,re.I) else "Legal Counselling" if re.search(r"counselling|counseling",value,re.I) else value)
                values=raw_values.value_counts().head(8)
                breakdowns.append({"title":title,"total":int(len(raw_values)),"items":[{"label":str(label),"value":int(value)} for label,value in values.items()]})
        document_type=_find(list(representation.columns),"Type of Documents to be issued","Type of Document")
        if document_type:
            document_values=representation[document_type].fillna("Blank").astype(str).str.strip().replace("","Blank")
            document_counts=document_values.value_counts().head(8)
            breakdowns.append({"title":"Representation document type","total":int(len(document_values)),"items":[{"label":str(label),"value":int(value)} for label,value in document_counts.items()]})
        for title,name,hints in (("Population","assessments",("Community Type",)),("Project","assessments",("Projects - المشروع","Project"))):
            frame=frames.get(name,pd.DataFrame());column=_find(list(frame.columns),*hints)
            if column:
                raw_values=frame[column].fillna("Blank").astype(str).str.strip().replace("","Blank")
                values=raw_values.value_counts().head(8)
                breakdowns.append({"title":title,"total":int(len(raw_values)),"items":[{"label":str(label),"value":int(value)} for label,value in values.items()]})
        lawyer_names=set()
        for frame in frames.values():
            column=_find(list(frame.columns),"Lawyers","Lawyer","Created by")
            if column:lawyer_names.update(x for x in frame[column].fillna("").astype(str).str.strip() if x)
        lawyer_rows=[]
        assessment_month_count=0
        if assessment_date and len(assessments):assessment_month_count=int(pd.to_datetime(assessments[assessment_date],errors="coerce",dayfirst=True).dt.to_period("M").nunique())
        assessment_project=_find(list(assessments.columns),"Projects - المشروع","Project")
        projects=sorted({str(value).strip() for value in assessments[assessment_project].dropna() if str(value).strip()}) if assessment_project else ["Unassigned project"]
        # Prepare row positions once, rather than normalizing and scanning each
        # entire dataset again for every project/lawyer pair. Group positions
        # preserve source order and keep the existing distinct-ID denominators.
        workload_groups = {}
        def workload_rows(frame:pd.DataFrame, person:str, project:str, created_by:bool=True)->pd.DataFrame:
            key=(id(frame),created_by)
            if key not in workload_groups:
                person_col=_find(list(frame.columns),*(('Lawyers','Lawyer','Created by') if created_by else ('Lawyers','Lawyer')))
                project_col=_find(list(frame.columns),'Projects - المشروع','Project')
                if person_col:
                    people=frame[person_col].fillna('').astype(str).str.strip()
                    groups=frame.groupby([people,frame[project_col].fillna('').astype(str).str.strip()],sort=False).indices if project_col else frame.groupby(people,sort=False).indices
                else:groups={}
                workload_groups[key]=(bool(project_col),groups)
            has_project,groups=workload_groups[key]
            positions=groups.get((person,project) if has_project else person)
            return frame.iloc[positions] if positions is not None else frame.iloc[0:0]
        for project in projects:
          for person in sorted(lawyer_names):
            row={"project":project,"lawyer":person}
            for name,label,id_hints in (("assessments","assessments",("Assessment ID",)),("legalservices","services",("Service ID",)),("followupslogbooks","followups",("Follow-ups & Logbook ID","Follow-up ID")),("legalfees","fees",("Fee ID",)),("deportationrecords","deportations",("PN ID",)),("awareness","awareness",("Awareness ID",))):
                frame=frames.get(name,pd.DataFrame());column=_find(list(frame.columns),"Lawyers","Lawyer","Created by");id_col=_find(list(frame.columns),*id_hints)
                selected=workload_rows(frame,person,project)
                row[label]=int(selected[id_col].map(clean_id).nunique()) if id_col else len(selected)
            lawyer_assessments=workload_rows(assessments,person,project,created_by=False)
            lawyer_services=workload_rows(services,person,project,created_by=False)
            lawyer_status=_find(list(lawyer_services.columns),"Service Status","Status")
            lawyer_completed=int(lawyer_services[lawyer_status].fillna("").astype(str).str.contains("complete|closed|provided|done|اكتملت",case=False,regex=True).sum()) if lawyer_status else 0
            lawyer_fee_rows=workload_rows(fees,person,project)
            lawyer_amounts=pd.to_numeric(lawyer_fee_rows[amount_col].astype(str).str.replace(r"[^0-9.\-]","",regex=True),errors="coerce").fillna(0) if amount_col else pd.Series(dtype=float)
            row.update({"monthlyAverage":len(lawyer_assessments)/max(assessment_month_count,1),"completedServices":lawyer_completed,"completionRate":lawyer_completed/max(row["services"],1),"averageCost":float(lawyer_amounts.sum())/max(lawyer_completed,1)})
            if row["assessments"] or row["services"] or row["followups"] or row["fees"] or row["awareness"]:lawyer_rows.append(row)
        lawyer_rows.sort(key=lambda row:(str(row["project"]),-int(row["assessments"]),str(row["lawyer"])))
        risks=[
            {"label":"Assessments without services","value":missing_services,"severity":"high" if missing_services else "low"},
            {"label":"Overdue follow-ups","value":overdue,"severity":"high" if overdue else "low"},
            {"label":"Data-quality findings","value":sum(len(items) for items in self.flags.values()),"severity":"medium"},
            {"label":"Deportation records","value":counts["deportations"],"severity":"medium" if counts["deportations"] else "low"},
        ]
        insights=[]
        if monthly_rows:
            latest=monthly_rows[-1];previous=monthly_rows[-2] if len(monthly_rows)>1 else None
            if previous:
                change=latest["Assessments"]-previous["Assessments"]
                insights.append({"title":"Assessment momentum","detail":f"{abs(change)} {'more' if change>=0 else 'fewer'} assessments than {previous['month']}.","tone":"positive" if change>=0 else "attention"})
        insights.extend([
            {"title":"Service conversion","detail":f"{completed_services/max(counts['services'],1)*100:.1f}% of services are completed.","tone":"positive" if completed_services/max(counts['services'],1)>=.7 else "attention"},
            {"title":"Follow-up attention","detail":f"{overdue} follow-ups have a past next-action date and are not marked completed.","tone":"attention" if overdue else "positive"},
            {"title":"Detention added","detail":f"{counts['deportations']} deportation records are included separately from detention-related assessments.","tone":"neutral"},
        ])
        lawyer_summary=self.lawyer_summary(filters)
        kpis=[
            {"label":"Beneficiaries","value":counts["beneficiaries"],"format":"number"},{"label":"Assessments","value":counts["assessments"],"format":"number"},
            {"label":"Legal services","value":counts["services"],"format":"number"},{"label":"Completed services","value":completed_services,"format":"number"},
            {"label":"Representation services","value":len(representation),"format":"number"},{"label":"Representation completed","value":representation_completed,"format":"number"},
            {"label":"In-Process Legal Representation","value":representation_in_process,"format":"number"},
            {"label":"Follow-ups","value":counts["followups"],"format":"number"},{"label":"Legal fees","value":total_fees,"format":"currency"},
            {"label":"Deportations","value":counts["deportations"],"format":"number"},{"label":"Awareness participants","value":counts["awareness"],"format":"number"},
        ]
        if page=="lawyer-intelligence":
            kpis=[item for item in kpis if item["label"] not in {"Deportations","Awareness participants"}]
            if not amal_only:kpis.append({"label":"Detentions","value":detention_count,"format":"number"})
            if amal_project_exists:kpis.append({"label":"Awareness participants","value":counts["awareness"],"format":"number"})
        payload={"page":page,"period":"2026 onward","kpis":kpis,"funnel":funnel,"monthly":monthly_rows,"geography":list(geography.values()),"breakdowns":breakdowns,"lawyers":lawyer_rows,"lawyerSummary":{"rows":lawyer_summary["rows"],"monthlyAssessments":lawyer_summary["monthlyAssessments"],"charts":lawyer_summary["charts"]},"risks":risks,"insights":insights,
        "finance":{"total":total_fees,"averagePerCompletedService":total_fees/max(completed_services,1),"records":counts["fees"]},
        "filterOptions":self._linked_lawyer_options(filter_hints,filters),
        "activeFilters":filters,"availability":{name:name in self.frames for name in FILES}}
        self._intelligence_cache[cache_key]=payload;return payload

    def detention_cases(self, search:str="", page:int=1, page_size:int=100, filters:dict[str,list[str]]|None=None, sort_column:str="", sort_direction:str="asc") -> dict[str,Any]:
        frame=self.frames["assessments"];detained=_find(list(frame.columns),"Is the beneficiary detained")
        if not detained:return {"total":0,"page":page,"pageSize":page_size,"columns":[],"rows":[],"kpis":[],"filterOptions":{}}
        yes=frame[detained].fillna("").astype(str).str.lower().str.contains(r"\byes\b|نعم",regex=True)
        scoped=frame[yes].copy()
        column_specs=(
            ("Project",("Projects","Project")),("Project location",("Project Location",)),("Beneficiary ID",("Beneficiary ID",)),
            ("Assessment ID",("Assessment ID",)),("Assessment date",("Date of Assessment",)),("Name",("Name /", "Name")),
            ("Gender",("Gender",)),("Age",("Age",)),("Gender / age group",("Age Gender Group","Gender Age Group")),
            ("Community type",("Community Type",)),("Nationality",("Nationality",)),("Detained",("Is the beneficiary detained",)),
            ("Transferred from NES",("transferred from NES",)),("Detention date",("Date of Detention",)),
            ("Detention governorate",("Detention Governorate",)),("Detaining authority",("Detaining Authority",)),
            ("Place of detention",("Place of detention",)),("Reasons for detention",("Reasons for Detention",)),
            ("Possible charges",("Possible Charges",)),("Immigration charge",("immigration related charge",)),
            ("Current status",("Detainee current status",)),("Release type",("Type of Released",)),
            ("Release/deportation date",("Date of the released or deported","Date of Released","Date of Release")),("Comments",("Comments on detention",)),
            ("Lawyer",("Lawyers", "Lawyer")),
        )
        selected:list[tuple[str,str]]=[]
        for label,hints in column_specs:
            column=_find(list(frame.columns),*hints)
            if column and column not in {item[1] for item in selected}:selected.append((label,column))
        detail_specs=(
            ("Lawyers",("Lawyers","Lawyer")),
            ("Projects - المشروع",("Projects","Project")),
            ("Project Location",("Project Location",)),
            ("Date of Assessment تاريخ التقييم",("Date of Assessment",)),
            ("Beneficiary ID",("Beneficiary ID",)),
            ("Name / الأسم",("Name /", "Name")),
            ("DoB / تأريخ الولاده",("DoB /","Date of Birth","DoB")),
            ("Age",("Age",)),
            ("Gender النوع الاجتماعي",("Gender",)),
            ("Date of Detention تاريخ الاحتجاز",("Date of Detention",)),
            ("Detention Governorate / محافظة الاحتجاز",("Detention Governorate",)),
            ("Detaining Authority جهة الاحتجاز",("Detaining Authority",)),
            ("Place of detention - مكان الاحتجاز",("Place of detention",)),
            ("Reasons for Detention أسباب الاحتجاز",("Reasons for Detention",)),
            ("Possible Charges التهم المحتملة",("Possible Charges",)),
            ("Nationality الجنسية",("Nationality",)),
            ("Name of the reporting person اسم الشخص المبلغ",("Name of the reporting person",)),
            ("Relationship to the detainee العلاقة بالمحتجز",("Relationship to the detainee",)),
            ("Phone number of the reporter رقم هاتف المبلغ",("Phone number of the reporter",)),
            ("Type of Legal Service Needed",("Type of Legal Service Needed",)),
            ("Detainee current status حالة المعتقل الحالية",("Detainee current status",)),
            ("Type of Released نوع الافراج",("Type of Released",)),
            ("Date of the released or deported تاريخ الافراج او الترحيل",("Date of the released or deported",)),
            ("Reasons for Detention if Other - أسباب الاحتجاز اذا كانت اخرى",("Reasons for Detention if Other",)),
            ("Is it an immigration related charge? هل هو معتقل على اساس قانون الاقامة ؟",("immigration related charge",)),
            ("Comments on detention التعليقات على الاحتجاز",("Comments on detention",)),
            ('Detaining Authority "If Other" - " جهة الاحتجاز "إذا كانت أخرى',("Detaining Authority \"If Other\"","Detaining Authority If Other")),
        )
        detail_selected=[(label,_find(list(frame.columns),*hints)) for label,hints in detail_specs]
        columns_by_label=dict(selected)
        filter_labels=("Gender / age group","Community type","Nationality","Project","Project location","Detention governorate","Detaining authority","Possible charges","Immigration charge","Current status","Lawyer")
        filter_columns={label:column for label,column in selected if label in filter_labels}
        # The filter drawer is also the field browser for detention assessments,
        # so expose every source column instead of limiting it to chart fields.
        for column in frame.columns:
            filter_columns.setdefault(str(column), column)
        options={label:sorted({str(value).strip() for value in scoped[column].dropna().unique() if str(value).strip()}) for label,column in filter_columns.items()}
        assessment_date=columns_by_label.get("Assessment date")
        detention_date=columns_by_label.get("Detention date")
        release_date=columns_by_label.get("Release/deportation date")
        month_options=lambda column: sorted({str(value) for value in pd.to_datetime(scoped[column],errors="coerce",dayfirst=True).dt.to_period("M").dropna()},reverse=True) if column else []
        options["Date of Assessment"]=month_options(assessment_date)
        options["Date of Detention"]=month_options(detention_date)
        options["Date of the released"]=month_options(release_date)
        options["Type of Released"]=sorted({str(value).strip() for value in scoped[columns_by_label["Release type"]].dropna().unique() if str(value).strip()}) if columns_by_label.get("Release type") else []
        facet_series={label:scoped[column].fillna("").astype(str).str.strip() for label,column in filter_columns.items()}
        for label,column in (("Date of Assessment",assessment_date),("Date of Detention",detention_date),("Date of the released",release_date),("month",assessment_date)):
            if column:facet_series[label]=pd.to_datetime(scoped[column],errors="coerce",dayfirst=True).dt.to_period("M").astype(str)
        if columns_by_label.get("Release type"):facet_series["Type of Released"]=scoped[columns_by_label["Release type"]].fillna("").astype(str).str.strip()
        linked=available_values(facet_series,filters,search_mask(scoped,search,[column for _,column in detail_selected if column]))
        options={key:linked.get(key,[]) for key in options}
        for label,values in (filters or {}).items():
            if label=="month":continue
            if label=="Date of Assessment" and assessment_date and values:
                scoped=scoped[selection_mask(pd.to_datetime(scoped[assessment_date],errors="coerce",dayfirst=True).dt.to_period("M").astype(str), values)]
                continue
            if label=="Date of Detention" and detention_date and values:
                scoped=scoped[selection_mask(pd.to_datetime(scoped[detention_date],errors="coerce",dayfirst=True).dt.to_period("M").astype(str), values)]
                continue
            if label=="Date of the released" and release_date and values:
                scoped=scoped[selection_mask(pd.to_datetime(scoped[release_date],errors="coerce",dayfirst=True).dt.to_period("M").astype(str), values)]
                continue
            column=columns_by_label.get("Release type" if label=="Type of Released" else label) or filter_columns.get(label)
            if column and values:scoped=scoped[selection_mask(scoped[column].fillna("").astype(str).str.strip(), [str(value).strip() for value in values])]
        trend_scope=scoped.copy()
        month_values=(filters or {}).get("month",[])
        if assessment_date and month_values:
            months=pd.to_datetime(scoped[assessment_date],errors="coerce").dt.to_period("M").astype(str)
            scoped=scoped[selection_mask(months, month_values)]
        if search:
            needle=search.lower();mask=pd.Series(False,index=scoped.index)
            for column in dict.fromkeys(column for _,column in detail_selected if column):mask|=scoped[column].fillna("").astype(str).str.lower().str.contains(needle,regex=False)
            scoped=scoped[mask]
        status_col=columns_by_label.get("Current status");immigration_col=columns_by_label.get("Immigration charge");beneficiary_col=columns_by_label.get("Beneficiary ID")
        active=int(scoped[status_col].fillna("").astype(str).str.contains("detain|detention|custody|held|لازال",case=False,regex=True).sum()) if status_col else len(scoped)
        immigration_count=int(scoped[immigration_col].fillna("").astype(str).str.contains(r"\byes\b|نعم",case=False,regex=True).sum()) if immigration_col else 0
        distinct=int(scoped[beneficiary_col].map(clean_id).nunique()) if beneficiary_col else len(scoped)
        trend=[]
        released_scope=trend_scope.copy()
        if status_col:
            released_scope=released_scope[released_scope[status_col].fillna("").astype(str).str.contains("released",case=False,regex=False)]
        else: released_scope=released_scope.iloc[0:0]
        if release_date:
            released_dates=pd.to_datetime(released_scope[release_date],errors="coerce")
            released_scope=released_scope[released_dates.notna()]
            if month_values: released_scope=released_scope[selection_mask(released_dates.dt.to_period("M").astype(str), month_values)]
        else: released_scope=released_scope.iloc[0:0]
        if search and not released_scope.empty:
            release_search=pd.Series(False,index=released_scope.index)
            for column in dict.fromkeys(column for _,column in detail_selected if column):release_search|=released_scope[column].fillna("").astype(str).str.lower().str.contains(search.lower(),regex=False)
            released_scope=released_scope[release_search]
        monthly=[]
        if assessment_date:
            parsed=pd.to_datetime(trend_scope[assessment_date],errors="coerce");monthly.append(parsed.dropna().dt.to_period("M"))
        if release_date:
            trend_released=trend_scope[trend_scope[status_col].fillna("").astype(str).str.contains("released",case=False,regex=False)] if status_col else trend_scope.iloc[0:0]
            parsed_release=pd.to_datetime(trend_released[release_date],errors="coerce");monthly.append(parsed_release.dropna().dt.to_period("M"))
        periods=pd.concat(monthly,ignore_index=True) if monthly else pd.Series(dtype="period[M]")
        if not periods.empty:
            calendar=([pd.Period(value,freq="M") for value in sorted(set(month_values))] if month_values else pd.period_range(periods.min(),periods.max(),freq="M"))
            assessed_counts=pd.to_datetime(trend_scope[assessment_date],errors="coerce").dt.to_period("M").value_counts() if assessment_date else pd.Series(dtype="int64")
            released_counts=pd.to_datetime(trend_released[release_date],errors="coerce").dt.to_period("M").value_counts() if release_date else pd.Series(dtype="int64")
            trend=[
                {"month":period.strftime("%Y-%m"),"detainedAssessments":int(assessed_counts.get(period,0)),"released":int(released_counts.get(period,0))}
                for period in calendar
                if int(assessed_counts.get(period,0))>0 or int(released_counts.get(period,0))>0
            ]
        charts=[]
        for label in ("Gender / age group","Community type","Nationality","Project","Project location"):
            column=columns_by_label.get(label)
            if not column:continue
            values=scoped[column].fillna("").astype(str).str.strip()
            counts=values[values.ne("")].value_counts().head(20)
            charts.append({"id":label,"title":label,"items":[{"label":str(item),"count":int(count)} for item,count in counts.items()]})
        detention_chart_specs=(
            ("Detention governorate","Detention Governorate"),
            ("Detaining authority","Detaining Authority"),
            ("Possible charges","Possible Charges"),
            ("Immigration charge","Is it an immigration related charge?"),
            ("Current status","Detainee current status"),
            ("Release type","Type of Released"),
        )
        for filter_label,title in detention_chart_specs:
            column=columns_by_label.get(filter_label)
            if not column:continue
            values=scoped[column].fillna("").astype(str).str.strip()
            counts=values[values.ne("")].value_counts().head(20)
            charts.append({"id":"Type of Released" if filter_label=="Release type" else filter_label,"title":title,"items":[{"label":str(item),"count":int(count)} for item,count in counts.items()]})
        governorate_column=columns_by_label.get("Detention governorate")
        governorate_aliases=(
            (("sulayman",),"Al-Sulaimaniyah"),(("ninewa","ninawa","mosul"),"Ninawa"),
            (("qadis","diwani"),"Al-Qadisiyah"),(("muthanna",),"Al-Muthanna"),
            (("thi qar","dhi qar","nasir"),"Dhi Qar"),(("salah",),"Salah al-Din"),
            (("anbar",),"Al-Anbar"),(("basra",),"Al-Basrah"),(("karbala","kerbala"),"Karbala"),
            (("najaf",),"An-Najaf"),(("wasit","wassit"),"Wasit"),(("baghdad",),"Baghdad"),
            (("babil","babylon"),"Babil"),(("maysan","missan"),"Maysan"),(("diyala",),"Diyala"),
            (("kirkuk",),"Kirkuk"),(("erbil","arbil"),"Erbil"),(("dohuk","duhok"),"Dohuk"),
        )
        map_groups:dict[str,dict[str,Any]]={}
        def add_map_counts(source:pd.DataFrame,metric:str)->None:
            if not governorate_column:return
            for raw,count in source[governorate_column].fillna("").astype(str).str.strip().value_counts().items():
                if not raw:continue
                lowered=raw.lower();canonical=next((name for aliases,name in governorate_aliases if any(alias in lowered for alias in aliases)),"")
                if not canonical:continue
                group=map_groups.setdefault(canonical,{"label":canonical,"count":0,"detained":0,"released":0,"values":[]})
                group[metric]+=int(count)
                if metric=="detained":group["count"]+=int(count)
                if raw not in group["values"]:group["values"].append(raw)
        add_map_counts(scoped,"detained");add_map_counts(released_scope,"released")
        sort_source=dict(detail_selected).get(sort_column)
        if sort_source:
            values=scoped[sort_source]
            if DATE_HINT.search(sort_source): values=pd.to_datetime(values,errors="coerce",dayfirst=True)
            elif pd.api.types.is_numeric_dtype(values): values=pd.to_numeric(values,errors="coerce")
            else: values=values.fillna("").astype(str).str.casefold()
            scoped=scoped.assign(_detention_sort=values).sort_values("_detention_sort",ascending=sort_direction!="desc",kind="stable",na_position="last").drop(columns="_detention_sort")
        start=(page-1)*page_size;page_frame=scoped.iloc[start:start+page_size]
        rows=[]
        beneficiary_names:dict[str,str]={}
        if beneficiary_col:
            beneficiaries=self.frames["beneficiaries"];case_column=_find(list(beneficiaries.columns),"Case ID");name_column=_find(list(beneficiaries.columns),"Name (Filter Color Red)")
            if case_column and name_column:beneficiary_names=dict(zip(beneficiaries[case_column].map(clean_id),beneficiaries[name_column].fillna("").astype(str)))
        for row_index,record in page_frame.iterrows():
            row={"__rowKey":str(row_index),**{label:display_value(record.get(column,"")) if column else "" for label,column in detail_selected}};row["caseId"]=clean_id(record.get(beneficiary_col,"")) if beneficiary_col else ""
            if not row.get("Name / الأسم") and row["caseId"] in beneficiary_names:row["Name / الأسم"]=beneficiary_names[row["caseId"]]
            rows.append(row)
        return {"total":len(scoped),"page":page,"pageSize":page_size,"columns":[label for label,_ in detail_selected],"rows":rows,"filterOptions":options,"trend":trend,"charts":charts,"map":{"items":list(map_groups.values())},"kpis":[{"label":"Detention assessments","value":len(scoped)},{"label":"Distinct beneficiaries","value":distinct},{"label":"Currently detained","value":active},{"label":"Immigration-related","value":immigration_count}]}

    @staticmethod
    def detention_workbook_sheets(raw:bytes) -> list[str]:
        try:
            validate_xlsx_archive(raw)
            return list(pd.ExcelFile(io.BytesIO(raw)).sheet_names)
        except Exception as exc:raise ValueError("The comparison file could not be read. Upload a valid .xlsx workbook.") from exc

    def detention_reconciliation(self, raw:bytes, filename:str, month:str, project:str|list[str]="", sheet_name:str="") -> dict[str,Any]:
        months=list(dict.fromkeys(item.strip() for item in month.split(",") if item.strip()))
        projects=list(dict.fromkeys(item.strip() for item in ([project] if isinstance(project,str) else project) if item.strip()))
        if not months or any(not re.fullmatch(r"\d{4}-\d{2}",selection_value(item)) for item in months): raise ValueError("Select at least one valid assessment month before comparing.")
        try:
            validate_xlsx_archive(raw)
            workbook=pd.ExcelFile(io.BytesIO(raw));available_sheets=list(workbook.sheet_names)
            selected_sheet=sheet_name or (available_sheets[0] if available_sheets else "")
            if selected_sheet not in available_sheets:raise ValueError(f"Worksheet not found: {selected_sheet}")
            external=pd.read_excel(workbook,sheet_name=selected_sheet,dtype=object)
        except Exception as exc: raise ValueError("The comparison file could not be read. Upload a valid .xlsx workbook.") from exc
        external.columns=[str(column).strip() for column in external.columns]
        frame=self.frames["assessments"]
        platform_fields={
            "Beneficiary ID":("Beneficiary ID",),"Name":("Name /", "Name"),"Date of birth":("DoB /","Date of Birth","DoB"),
            "Gender":("Gender",),"Date of detention":("Date of Detention",),
            "Detention governorate":("Detention Governorate",),"Detaining authority":("Detaining Authority",),
            "Reasons for detention":("Reasons for Detention",),"Possible charges":("Possible Charges",),
            "Nationality":("Nationality",),
            "Legal service needed":("Type of Legal Service Needed",),"Current status":("Detainee current status",),
            "Release type":("Type of Released",),"Release/deportation date":("Date of the released or deported",),
        }
        external_fields={
            "Beneficiary ID":("Beneficiary ID (Platform Case ID)",),"Name":("Arabic Name",),"Date of birth":("Date of Birth",),
            "Gender":("Sex",),"Date of detention":("Date of Arrest",),
            "Detention governorate":("Detention Governorate",),"Detaining authority":("Detaining Authority",),
            "Reasons for detention":("Reason of Arrest",),"Possible charges":("Charges",),"Nationality":("Nationality",),
            "Legal service needed":("Type of Service by INTERSOS",),
            "Current status":("Detainee Current Status",),"Release type":("Type of Release",),
            "Release/deportation date":("Date of Release/Deportation",),
        }
        platform_columns={label:_find(list(frame.columns),*hints) for label,hints in platform_fields.items()}
        external_columns={label:_find(list(external.columns),*hints) for label,hints in external_fields.items()}
        missing=[external_fields[label][0] for label,column in external_columns.items() if not column]
        platform_project=_find(list(frame.columns),"Projects","Project")
        external_project=_find(list(external.columns),"Projects - المشروع","Projects","Project")
        identification_date=_find(list(external.columns),"Identification Date")
        assessment_date=_find(list(frame.columns),"Date of Assessment")
        if not external_columns["Beneficiary ID"]: raise ValueError("The workbook is missing Beneficiary ID (Platform Case ID).")
        if not identification_date: raise ValueError("The workbook is missing Identification Date | تاريخ تحديد الحالة.")
        if not assessment_date: raise ValueError("The platform Assessments data has no Date of Assessment column.")
        platform_month=pd.to_datetime(frame[assessment_date],errors="coerce",dayfirst=True).dt.to_period("M").astype(str)
        detained=_find(list(frame.columns),"Is the beneficiary detained")
        project_scope=frame
        if projects:
            if not platform_project: raise ValueError("The platform Assessments data has no Project column.")
            project_scope=frame[selection_mask(frame[platform_project].fillna("").astype(str).str.strip(), projects)]
        platform=project_scope[selection_mask(platform_month.loc[project_scope.index], months)].copy()
        selected_assessments=platform.copy()
        not_detained_values={}
        other_detained_months={}
        selected_assessment_case_ids=set(platform[platform_columns["Beneficiary ID"]].map(clean_id)) if platform_columns["Beneficiary ID"] else set()
        if detained:
            detention_status=platform[detained].fillna("").astype(str).str.strip()
            detained_mask=detention_status.str.contains(r"\byes\b|نعم",case=False,regex=True)
            not_detained_mask=detention_status.str.contains(r"\bno\b|(?<!\w)لا(?!\w)",case=False,regex=True)
            if platform_columns["Beneficiary ID"]:
                scoped_case_ids=platform[platform_columns["Beneficiary ID"]].map(clean_id)
                detained_case_ids=set(scoped_case_ids[detained_mask])
                for case_id,status in zip(scoped_case_ids[not_detained_mask],detention_status[not_detained_mask]):
                    if case_id and case_id not in detained_case_ids:
                        values=not_detained_values.setdefault(case_id,[])
                        if status not in values:values.append(status)
                scope_months=platform_month.loc[project_scope.index]
                scope_detained=project_scope[detained].fillna("").astype(str).str.contains(r"\byes\b|نعم",case=False,regex=True)
                outside=project_scope[scope_detained & ~selection_mask(scope_months,months) & scope_months.ne("NaT")]
                for case_id,assessment_month in zip(outside[platform_columns["Beneficiary ID"]].map(clean_id),platform_month.loc[outside.index]):
                    if case_id:other_detained_months.setdefault(case_id,set()).add(assessment_month)
            platform=platform[detained_mask].copy()
        external_month=pd.to_datetime(external[identification_date],errors="coerce",dayfirst=True).dt.to_period("M").astype(str)
        external=external[selection_mask(external_month, months)].copy()
        if projects and external_project: external=external[selection_mask(external[external_project].fillna("").astype(str).str.strip(), projects)]
        id_platform=platform_columns["Beneficiary ID"]
        id_external=external_columns["Beneficiary ID"]
        platform["__id"]=platform[id_platform].map(clean_id) if id_platform else ""
        external["__id"]=external[id_external].map(clean_id)
        platform_missing_id=platform[platform["__id"].eq("")].copy()
        external_missing_id=external[external["__id"].eq("")].copy()
        platform=platform[platform["__id"].ne("")];external=external[external["__id"].ne("")]
        def comparable(value:Any,label:str)->str:
            if pd.isna(value) or str(value).strip()=="": return ""
            if label=="Detention governorate": return normalize_governorate(value)
            if "date" in label.lower(): return normalize_comparison_date(value)
            if label=="Name": return normalize_name(value)
            if label=="Gender":
                # Assessment values commonly contain an English value followed by its Arabic translation.
                # The reconciliation compares the English portion only.
                value=re.sub(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+"," ",str(value))
                return re.sub(r"[^a-z]+"," ",value.casefold()).strip()
            if label=="Legal service needed":
                normalized=re.sub(r"\s+"," ",unicodedata.normalize("NFKC",str(value)).strip().casefold())
                return "legal representation" if "legal representation" in normalized else normalized
            return re.sub(r"\s+"," ",unicodedata.normalize("NFKC",str(value)).strip().casefold())
        external_by_id={key:group for key,group in external.groupby("__id",sort=False)}
        platform_by_id={key:group for key,group in platform.groupby("__id",sort=False)}
        results=[];matched=0
        name_platform=platform_columns.get("Name");name_external=external_columns.get("Name")
        lawyer_platform=_find(list(frame.columns),"Lawyer")
        lawyer_external=_find(list(external.columns),"Lawyer")
        def preferred_lawyer(source:Any=None,target:Any=None)->str:
            assessment_lawyer=display_value(source.get(lawyer_platform,"")) if source is not None and lawyer_platform else ""
            excel_lawyer=display_value(target.get(lawyer_external,"")) if target is not None and lawyer_external else ""
            return str(assessment_lawyer or excel_lawyer or "")
        beneficiaries=self.frames["beneficiaries"];beneficiary_case=_find(list(beneficiaries.columns),"Case ID");beneficiary_name=_find(list(beneficiaries.columns),"Name (Filter Color Red)")
        beneficiary_names=dict(zip(beneficiaries[beneficiary_case].map(clean_id),beneficiaries[beneficiary_name].fillna("").astype(str))) if beneficiary_case and beneficiary_name else {}
        name_candidates={}
        if id_platform:
            for _,assessment in selected_assessments.iterrows():
                candidate_id=clean_id(assessment.get(id_platform,""))
                candidate_name=display_value(assessment.get(name_platform,"")) if name_platform else ""
                if not candidate_name:candidate_name=beneficiary_names.get(candidate_id,"")
                normalized_name=normalize_name(candidate_name)
                if not candidate_id or not normalized_name:continue
                name_candidates.setdefault(normalized_name,set()).add(candidate_id)
        assessment_case_ids=set(frame[id_platform].map(clean_id)) if id_platform else set()
        beneficiary_case_ids=set(beneficiaries[beneficiary_case].map(clean_id)) if beneficiary_case else set()
        def case_available(case_id:str)->bool:
            # The case review needs both the assessment history and beneficiary profile.
            return bool(case_id) and case_id in assessment_case_ids and case_id in beneficiary_case_ids
        for case_id,source_group in platform_by_id.items():
            target_group=external_by_id.get(case_id)
            source=source_group.iloc[-1]
            name=display_value(source.get(name_platform,"")) if name_platform else ""
            if not name:name=beneficiary_names.get(case_id,"")
            if target_group is None:
                results.append({"beneficiaryId":case_id,"caseAvailable":case_available(case_id),"name":name,"lawyer":preferred_lawyer(source),"note":"Case ID available in platform but missing from Excel","differences":[{"field":"Case ID","assessment":"Present","excel":"Missing"}]});continue
            best_difference=None;best_target=None
            for _,target in target_group.iterrows():
                differences=[]
                service_left_column=platform_columns.get("Legal service needed");service_right_column=external_columns.get("Legal service needed")
                counselling_identified=bool(
                    service_left_column and service_right_column
                    and "legal counselling" in comparable(source.get(service_left_column,""),"Legal service needed")
                    and "identified" in comparable(target.get(service_right_column,""),"Legal service needed")
                )
                for label in platform_fields:
                    if label=="Beneficiary ID":continue
                    left_column=platform_columns.get(label);right_column=external_columns.get(label)
                    if not left_column or not right_column:continue
                    left=comparable(source.get(left_column,""),label);right=comparable(target.get(right_column,""),label)
                    if counselling_identified and label in {"Legal service needed","Current status","Release/deportation date"}:continue
                    if left!=right:differences.append(label)
                if best_difference is None or len(differences)<len(best_difference):
                    best_difference=differences;best_target=target
            if not best_difference: matched+=1;continue
            note="Different: "+", ".join(best_difference)
            difference_values=[]
            for label in best_difference:
                left_column=platform_columns.get(label);right_column=external_columns.get(label)
                difference_values.append({"field":label,"assessment":display_value(source.get(left_column,"")) if left_column else "","excel":display_value(best_target.get(right_column,"")) if best_target is not None and right_column else ""})
            results.append({"beneficiaryId":case_id,"caseAvailable":case_available(case_id),"name":name or display_value(target_group.iloc[0].get(name_external,"")),"lawyer":preferred_lawyer(source,best_target),"note":note,"differences":difference_values})
        for case_id,target_group in external_by_id.items():
            if case_id in platform_by_id:continue
            target=target_group.iloc[-1]
            note="Case ID available in Excel but missing from Platform"
            differences=[{"field":"Case ID","assessment":"Missing","excel":"Present"}]
            if case_id in not_detained_values:
                note="Case ID found in Assessments but beneficiary is not marked as detained"
                differences=[{"field":"Is the beneficiary detained","assessment":"; ".join(not_detained_values[case_id]),"excel":"Listed in detention workbook"}]
            elif case_id in other_detained_months and case_id not in selected_assessment_case_ids:
                note="Detained assessment found in another month"
                differences=[{"field":"Assessment month (outside selected months)","assessment":", ".join(sorted(other_detained_months[case_id])),"excel":"Selected comparison months: "+", ".join(months)}]
            elif case_id not in selected_assessment_case_ids:
                excel_name=display_value(target.get(name_external,"")) if name_external else ""
                candidates=sorted(name_candidates.get(normalize_name(excel_name),set())-{case_id})
                if candidates:
                    note="Same name found with a different Case ID - verify identity"
                    differences=[{"field":"Case ID","assessment":candidate_id,"excel":case_id} for candidate_id in candidates]
            results.append({"beneficiaryId":case_id,"caseAvailable":case_available(case_id),"name":display_value(target.get(name_external,"")) if name_external else "","lawyer":preferred_lawyer(None,target),"note":note,"differences":differences})
        for _,source in platform_missing_id.iterrows():
            results.append({"beneficiaryId":"","caseAvailable":False,"name":display_value(source.get(name_platform,"")) if name_platform else "","lawyer":preferred_lawyer(source),"note":"Case ID missing in Assessments","differences":[{"field":"Case ID","assessment":"Missing","excel":"Not comparable"}]})
        for _,target in external_missing_id.iterrows():
            excel_name=display_value(target.get(name_external,"")) if name_external else ""
            candidates=sorted(name_candidates.get(normalize_name(excel_name),set()))
            note="Name found in Assessments but Case ID missing in Excel - verify identity" if candidates else "Case ID missing in Excel"
            differences=[{"field":"Case ID","assessment":candidate_id,"excel":"Missing"} for candidate_id in candidates] if candidates else [{"field":"Case ID","assessment":"Not comparable","excel":"Missing"}]
            results.append({"beneficiaryId":"","caseAvailable":False,"name":excel_name,"lawyer":preferred_lawyer(None,target),"note":note,"differences":differences})
        covered_platform_ids=set()
        for issue in results:
            unique_differences=[];seen_differences=set()
            for difference in issue["differences"]:
                key=(difference["field"],display_value(difference["assessment"]),display_value(difference["excel"]))
                if key not in seen_differences:
                    seen_differences.add(key);unique_differences.append(difference)
            issue["differences"]=unique_differences
            if issue["note"] in {"Same name found with a different Case ID - verify identity","Name found in Assessments but Case ID missing in Excel - verify identity"}:
                candidate_ids=sorted({clean_id(difference["assessment"]) for difference in unique_differences if difference["field"]=="Case ID"})
                issue["relatedCases"]=[{"caseId":candidate_id,"caseAvailable":case_available(candidate_id)} for candidate_id in candidate_ids]
                covered_platform_ids.update(candidate_ids)
        results=[issue for issue in results if not (
            issue["note"]=="Case ID available in platform but missing from Excel"
            and issue["beneficiaryId"] in covered_platform_ids
        )]
        compared_fields=[label for label in platform_fields if label!="Beneficiary ID" and platform_columns.get(label) and external_columns.get(label)]
        warnings=[f"Column not compared because it is missing: {name}" for name in missing]
        for label in ("Date of birth","Detention governorate"):
            if not platform_columns.get(label):warnings.append(f"Platform Assessments column not found, so it was not compared: {label}")
        return {"month":selection_caption(months),"months":months,"project":selection_caption(projects),"projects":projects,"filename":filename,"sheet":selected_sheet,"sheets":available_sheets,"platformRecords":len(platform_by_id),"comparisonRecords":len(external_by_id),"missingCaseIds":{"assessments":len(platform_missing_id),"excel":len(external_missing_id)},"matched":matched,"unmatched":len(results),"comparedFields":compared_fields,"rows":results,"warnings":warnings}

    def detention_reconciliation_export(self, raw:bytes, filename:str, month:str, project:str|list[str]="", sheet_name:str="") -> bytes:
        comparison=self.detention_reconciliation(raw,filename,month,project,sheet_name)
        output=io.BytesIO()
        palette=("E8F1FB","FDF0E7","EAF6EE","F3ECFA","FFF7D9","E8F5F5")
        with pd.ExcelWriter(output,engine="openpyxl",date_format=EXCEL_DATE_FORMAT,datetime_format=EXCEL_DATE_FORMAT) as writer:
            sheet=writer.book.create_sheet("Comparison issues")
            sheet.merge_cells("A1:G1");sheet["A1"]="INTERSOS | Detention Excel comparison issues"
            sheet["A1"].font=Font(bold=True,color="FFFFFF",size=14);sheet["A1"].fill=PatternFill("solid",fgColor="0B5C95");sheet["A1"].alignment=Alignment(horizontal="left",vertical="center")
            sheet.merge_cells("A2:G2");sheet["A2"]=f"Assessment month(s): {comparison['month']}  |  Project(s): {comparison['project'] or 'All'}  |  Workbook: {comparison['filename']}"
            sheet["A2"].font=Font(italic=True,color="526777");sheet["A2"].alignment=Alignment(wrap_text=True)
            headers=("Lawyer","Note group","Case ID","Name","Different field","Platform Value","Excel value")
            for column,header in enumerate(headers,1):
                cell=sheet.cell(4,column,header);cell.font=Font(bold=True,color="FFFFFF");cell.fill=PatternFill("solid",fgColor="1D4ED8");cell.alignment=Alignment(wrap_text=True,vertical="center")
            row_number=5
            notes=list(dict.fromkeys(row["note"] for row in comparison["rows"]))
            for group_index,note in enumerate(notes):
                fill=PatternFill("solid",fgColor=palette[group_index%len(palette)])
                for issue in (item for item in comparison["rows"] if item["note"]==note):
                    for difference in issue["differences"] or [{"field":"Record","assessment":"","excel":""}]:
                        values=(issue.get("lawyer","") or "—",note,issue.get("beneficiaryId","") or "—",display_value(issue.get("name","")) or "—",difference["field"],display_value(difference["assessment"]) or "—",display_value(difference["excel"]) or "—")
                        for column,value in enumerate(values,1):
                            cell=sheet.cell(row_number,column,value);cell.fill=fill;cell.alignment=Alignment(wrap_text=True,vertical="top")
                            cell.border=Border(bottom=Side(style="thin",color="D5DFE8"))
                        row_number+=1
            if row_number==5:
                sheet.merge_cells("A5:G5");sheet["A5"]="No comparison issues found.";sheet["A5"].alignment=Alignment(horizontal="center")
            sheet.freeze_panes="A5";sheet.auto_filter.ref=f"A4:G{max(5,row_number-1)}";sheet.row_dimensions[1].height=26;sheet.row_dimensions[2].height=30
            for column,width in enumerate((22,44,18,28,25,30,30),1):sheet.column_dimensions[get_column_letter(column)].width=width
            format_excel_dates(writer.book)
        return output.getvalue()

    def export(self,dataset:str)->bytes:
        if dataset not in self.frames: raise ValueError("Dataset not loaded")
        frame=_safe_export(self.frames[dataset])
        output=io.BytesIO()
        workbook=Workbook();sheet=workbook.active;sheet.title="Data"
        append_frame(sheet,frame)
        sheet.freeze_panes="A2";sheet.auto_filter.ref=sheet.dimensions
        for cell in sheet[1]:cell.font=Font(bold=True,color="FFFFFF");cell.fill=PatternFill("solid",fgColor="2563EB");cell.alignment=Alignment(wrap_text=True)
        for index,column in enumerate(frame.columns,1):sheet.column_dimensions[get_column_letter(index)].width=min(38,max(12,len(str(column))+2))
        format_excel_dates(workbook)
        workbook.save(output)
        return output.getvalue()
