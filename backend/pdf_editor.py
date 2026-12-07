from __future__ import annotations

import io
import itertools
import math
import secrets
import threading
import time
import zipfile
from dataclasses import dataclass, field
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel, Field, ValidationError
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Text
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject

from .legal_attachment_compression import optimize_pdf_images

router = APIRouter(prefix="/api/pdf-editor")
MAX_PDF = 75 * 1024 * 1024
MAX_PAGES = 500
SESSION_AGE = 3600
DOCUMENT_BUDGET = 512 * 1024 * 1024


@dataclass
class Document:
    data: bytes
    password: str
    expires: float
    thumbs: dict[tuple[int, int], bytes] = field(default_factory=dict)


_documents: dict[str, Document] = {}
_sessions_lock = threading.Lock()
_render_lock = threading.Lock()  # PDFium calls must be serialized across threads.


def expire_documents():
    now = time.monotonic()
    for key in [key for key, entry in _documents.items() if entry.expires < now]:
        del _documents[key]


def document(token: str) -> Document:
    with _sessions_lock:
        expire_documents()
        item = _documents.get(token)
        if item is None:
            raise HTTPException(404, "This PDF session expired. Open the file again.")
        item.expires = time.monotonic() + SESSION_AGE
        return item


def read_pdf(data: bytes, password: str = ""):
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(password):
            raise HTTPException(401, "Enter the PDF password to open this document.")
        return reader
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "This PDF could not be read.") from None


def describe(reader: PdfReader):
    pages = []
    notes = []
    for index, page in enumerate(reader.pages):
        box = page.cropbox
        pages.append({"box": [float(value) for value in box], "rotation": page.rotation})
        annotations = page.get("/Annots")
        for ref in annotations.get_object() if annotations else []:
            note = ref.get_object()
            if note.get("/Subtype") == "/Text":
                notes.append({"page": index, "text": str(note.get("/Contents", ""))})
    fields = []
    for name, item in (reader.get_fields() or {}).items():
        kind = str(item.get("/FT", ""))
        value = item.get("/V")
        fields.append({
            "name": name, "type": kind,
            "value": str(value) if value is not None and kind in ("/Tx", "/Ch", "/Btn") else "",
            "options": [str(option[0] if isinstance(option, list) else option) for option in item.get("/Opt", [])],
            "readOnly": bool(int(item.get("/Ff", 0)) & 1) or kind == "/Btn" and bool(int(item.get("/Ff", 0)) & 65536),
            "states": [str(state) for state in item.get("/_States_", [])],
        })
    properties = reader.root_object.get("/OCProperties", {})
    properties = properties.get_object() if hasattr(properties, "get_object") else properties
    view = properties.get("/D", {}).get_object() if properties.get("/D") else {}
    off = {ref.idnum for ref in view.get("/OFF", []) if hasattr(ref, "idnum")}
    on = {ref.idnum for ref in view.get("/ON", []) if hasattr(ref, "idnum")}
    base_on = view.get("/BaseState") != "/OFF"
    layers = [{"name": str(ref.get_object().get("/Name", "")),
               "visible": ref.idnum in on or base_on and ref.idnum not in off}
              for ref in properties.get("/OCGs", []) if hasattr(ref, "idnum")]
    return {"pages": pages, "comments": notes, "fields": fields, "layers": layers,
            "attachments": [str(item.name) for item in reader.attachment_list],
            "encrypted": reader.is_encrypted,
            "signed": any(item.get("/FT") == "/Sig" and item.get("/V") for item in (reader.get_fields() or {}).values())}


@router.post("/documents")
def open_document(pdf: UploadFile = File(...), password: str = Form("", max_length=256)):
    data = pdf.file.read(MAX_PDF + 1)
    if len(data) > MAX_PDF:
        raise HTTPException(413, "Choose a PDF up to 75 MB.")
    reader = read_pdf(data, password)
    if not 0 < len(reader.pages) <= MAX_PAGES:
        raise HTTPException(422, "Choose a PDF with 1 to 500 pages.")
    metadata = describe(reader)
    key = secrets.token_urlsafe(24)
    with _sessions_lock:
        expire_documents()
        if sum(len(item.data) for item in _documents.values()) + len(data) > DOCUMENT_BUDGET:
            raise HTTPException(413, "Close other PDFs before opening this file.")
        _documents[key] = Document(data, password, time.monotonic() + SESSION_AGE)
    return {"id": key, **metadata}


@router.delete("/documents/{token}", status_code=204)
def close_document(token: str):
    with _sessions_lock:
        _documents.pop(token, None)


@router.get("/documents/{token}/pages/{index}/preview")
def preview_page(token: str, index: int, width: int = 850):
    item = document(token)
    width = min(1800, max(120, width))
    with _render_lock:
        cache_key = index, width
        if width <= 240 and cache_key in item.thumbs:
            return Response(item.thumbs[cache_key], media_type="image/jpeg")
        try:
            import pypdfium2 as pdfium
        except ImportError:
            raise HTTPException(503, "The PDF renderer is unavailable in this installation.") from None
        try:
            with pdfium.PdfDocument(item.data, password=item.password or None) as pdf:
                if pdf.get_formtype() == pdfium.raw.FORMTYPE_ACRO_FORM:
                    pdf.init_forms()
                if not 0 <= index < len(pdf):
                    raise HTTPException(404, "Page was not found.")
                page = pdf[index]
                if min(page.get_size()) <= 0:
                    raise HTTPException(422, "This page has invalid dimensions.")
                scale = min(width / page.get_width(), 2200 / page.get_height())
                bitmap = page.render(scale=scale, rev_byteorder=True, draw_annots=True)
                result = io.BytesIO()
                bitmap.to_pil().convert("RGB").save(result, "JPEG", quality=91)
                data = result.getvalue()
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(422, "This page could not be rendered.") from None
        if width <= 240 and len(item.thumbs) < 160:
            item.thumbs[cache_key] = data
    return Response(data, media_type="image/jpeg")


@router.get("/documents/{token}/pages/{index}")
def page_details(token: str, index: int):
    item = document(token)
    reader = read_pdf(item.data, item.password)
    if not 0 <= index < len(reader.pages):
        raise HTTPException(404, "Page was not found.")
    page = reader.pages[index]
    images = [key for key in page.images.keys() if isinstance(key, str) and key.startswith("/")]
    return {"text": (page.extract_text() or "")[:100000], "images": images}


@router.get("/documents/{token}/attachments/{index}")
def attachment(token: str, index: int):
    item = document(token)
    reader = read_pdf(item.data, item.password)
    for number, item in enumerate(reader.attachment_list):
        if index == number:
            return Response(item.content, media_type="application/octet-stream")
    raise HTTPException(404, "Attachment was not found.")


class PageEdit(BaseModel):
    doc: str
    index: int = Field(ge=-1)
    turn: Literal[0, 90, 180, 270] = 0
    overlay: int | None = Field(default=None, ge=0)
    matrix: tuple[float, float, float, float, float, float] | None = None
    replace_text: list[tuple[str, str]] = Field(default_factory=list, max_length=50)
    images: dict[str, int] = Field(default_factory=dict, max_length=50)
    comments: list[tuple[tuple[float, float, float, float], str]] = Field(default_factory=list, max_length=100)


class ExportEdit(BaseModel):
    pages: list[PageEdit] = Field(min_length=1, max_length=MAX_PAGES)
    fields: dict[str, dict[str, str]] = Field(default_factory=dict)
    layers: dict[str, list[bool]] = Field(default_factory=dict)
    attachments: list[str] = Field(default_factory=list, max_length=20)
    passwords: str = Field(default="", max_length=127)
    compression: Literal["none", "lossless", "balanced", "smaller", "maximum"] = "none"
    split: int = Field(default=0, ge=0, le=MAX_PAGES)


def replace_page_text(page, writer, changes):
    """Edit unambiguous simple-font PDF text operators without repainting the page."""
    if not changes:
        return
    content = page.get_contents()
    fonts = page.get("/Resources", {}).get_object().get("/Font", {}) if page.get("/Resources") else {}
    active_font = None
    runs = []
    for operands, operator in content.operations if content is not None else []:
        if operator == b"Tf":
            active_font = fonts.get_object().get(operands[0]) if hasattr(fonts, "get_object") else None
        elif operator in (b"Tj", b"TJ", b"'", b'"') and active_font is not None:
            font = active_font.get_object()
            if font.get("/Subtype") not in ("/Type1", "/TrueType") or font.get("/ToUnicode"):
                continue
            encoding = font.get("/Encoding")
            if encoding not in (None, "/WinAnsiEncoding", "/StandardEncoding"):
                continue
            array = operands[0] if operator == b"TJ" else operands
            positions = range(len(array)) if operator == b"TJ" else [len(array) - 1]
            runs.extend((array, position) for position in positions if isinstance(array[position], TextStringObject))
    for old, new in changes:
        if not old or len(old) > 500 or len(new) > 500 or not old.isascii() or not new.isascii():
            raise HTTPException(422, "Direct text replacement supports simple Latin text. Use Add text for Arabic or complex text.")
        matches = [(items, pos) for items, pos in runs if old in str(items[pos])]
        if len(matches) != 1 or str(matches[0][0][matches[0][1]]).count(old) != 1:
            raise HTTPException(422, "Text replacement requires a unique editable text run on the page.")
        items, position = matches[0]
        items[position] = TextStringObject(str(items[position]).replace(old, new, 1))
    page[NameObject("/Contents")] = writer._add_object(content)


def replace_page_images(page, writer, changes, assets):
    if not changes:
        return
    resources = DictionaryObject(page["/Resources"].get_object())
    xobjects = DictionaryObject(resources["/XObject"].get_object())
    resources[NameObject("/XObject")] = xobjects
    page[NameObject("/Resources")] = resources
    for name, index in changes.items():
        if name not in xobjects or xobjects[name].get_object().get("/Subtype") != "/Image" or not 0 <= index < len(assets):
            raise HTTPException(422, "The image to replace was not found.")
        xobjects[NameObject(name)] = xobjects[name].get_object().clone(writer, force_duplicate=True).indirect_reference
        with Image.open(io.BytesIO(assets[index])) as image:
            # pypdf's image replacement writes a PDF image from Pillow.
            # Use RGB for replacements. Transparent PNG insertion uses PDF overlays.
            page.images[name].replace(image.convert("RGB"))


def clone_layers(writer, readers, overrides):
    groups, off = ArrayObject(), ArrayObject()
    for token, reader in readers.items():
        if not reader.root_object.get("/OCProperties"):
            continue
        props = reader.root_object["/OCProperties"]
        source = props.get("/OCGs", [])
        default = props["/D"] if props.get("/D") else {}
        original_off = {ref.idnum for ref in default.get("/OFF", [])}
        original_on = {ref.idnum for ref in default.get("/ON", [])}
        chosen = overrides.get(token, [])
        for index, ref in enumerate(source):
            cloned = ref.clone(writer)
            groups.append(cloned)
            enabled = chosen[index] if index < len(chosen) else (
                ref.idnum in original_on or default.get("/BaseState") != "/OFF" and ref.idnum not in original_off)
            if not enabled:
                off.append(cloned)
    if groups:
        writer.root_object[NameObject("/OCProperties")] = DictionaryObject({
            NameObject("/OCGs"): groups,
            NameObject("/D"): DictionaryObject({NameObject("/BaseState"): NameObject("/ON"),
                                               NameObject("/OFF"): off, NameObject("/Order"): groups}),
        })


def build_pdf(edits, recipe, documents, overlays, assets, attachments):
    writer = PdfWriter()
    tokens = list(dict.fromkeys(edit.doc for edit in edits if edit.index >= 0))
    readers = {token: read_pdf(documents[token].data, documents[token].password) for token in tokens}
    if len(tokens) > 1:
        for number, reader in enumerate(readers.values(), 1):
            if reader.get_fields():
                reader.add_form_topname(f"Document {number}")
    original_order = len(tokens) == 1 and len(edits) == len(readers[tokens[0]].pages) and all(
        edit.doc == tokens[0] and edit.index == number for number, edit in enumerate(edits)
    )
    if original_order:
        writer.clone_document_from_reader(readers[tokens[0]])
    else:
        for (token, blank), group in itertools.groupby(edits, key=lambda edit: (edit.doc, edit.index < 0)):
            run = list(group)
            if blank:
                for _ in run:
                    writer.add_blank_page(595.28, 841.89)
                continue
            if any(edit.index >= len(readers[token].pages) for edit in run):
                raise HTTPException(422, "A page in the export was not found.")
            writer.append(readers[token], pages=[edit.index for edit in run], import_outline=True,
                          outline_item=f"Document {tokens.index(token) + 1}" if len(tokens) > 1 else None)
    for number, edit in enumerate(edits):
        page = writer.pages[number]
        replace_page_text(page, writer, edit.replace_text)
        replace_page_images(page, writer, edit.images, assets)
        if edit.overlay is not None:
            if overlays is None or edit.overlay >= len(overlays.pages) or not edit.matrix or not all(math.isfinite(v) for v in edit.matrix):
                raise HTTPException(422, "The page overlay could not be applied.")
            page.merge_transformed_page(overlays.pages[edit.overlay], edit.matrix)
        for rect, comment in edit.comments:
            if comment.strip() and all(math.isfinite(value) for value in rect):
                writer.add_annotation(page, Text(rect=rect, text=comment[:4000]))
        if edit.turn:
            page.rotate(edit.turn)
    for number, token in enumerate(tokens, 1):
        values = recipe.fields.get(token, {})
        if values:
            prefix = f"Document {number}." if len(tokens) > 1 else ""
            writer.update_page_form_field_values(None, {prefix + name: value for name, value in values.items()},
                                                 auto_regenerate=False)
        if not original_order:
            for item in readers[token].attachment_list:
                writer.add_attachment(str(item.name), item.content)
    for name, data in attachments:
        writer.add_attachment(name, data)
    if recipe.layers or not original_order:
        clone_layers(writer, readers, recipe.layers)
    if recipe.compression != "none":
        if recipe.compression != "lossless":
            optimize_pdf_images(writer, recipe.compression)
        for page in writer.pages:
            page.compress_content_streams()
        writer.compress_identical_objects()
    encrypted = next((token for token, reader in readers.items() if reader.is_encrypted), None)
    if recipe.passwords or encrypted:
        writer.encrypt(recipe.passwords or documents[encrypted].password, algorithm="AES-256")
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


def export_pages(edits, recipe, documents, overlays, assets, attachments):
    output = build_pdf(edits, recipe, documents, overlays, assets, attachments)
    if recipe.compression == "none":
        return output
    baseline = build_pdf(edits, recipe.model_copy(update={"compression": "none"}), documents, overlays, assets, attachments)
    return output if len(output) < len(baseline) else baseline


@router.post("/export")
def export_document(
    recipe: str = Form(..., max_length=2_000_000),
    overlay: UploadFile | None = File(None),
    images: list[UploadFile] = File(default_factory=list),
    attachments: list[UploadFile] = File(default_factory=list),
):
    try:
        job = ExportEdit.model_validate_json(recipe)
    except ValidationError:
        raise HTTPException(422, "The PDF export settings are invalid.") from None
    documents = {token: document(token) for token in {page.doc for page in job.pages if page.index >= 0}}
    asset_limit = 12 * 1024 * 1024
    if len(images) > 50 or len(attachments) != len(job.attachments):
        raise HTTPException(422, "The PDF export has an invalid number of images or attachments.")
    if any((file.size or 0) > asset_limit for file in [*images, *attachments]):
        raise HTTPException(413, "Added images and attachments must be 12 MB or smaller.")
    if sum(file.size or 0 for file in [*images, *attachments]) > MAX_PDF:
        raise HTTPException(413, "Added images and attachments exceed the export limit.")
    assets = [file.file.read(asset_limit) for file in images]
    attached = [(name, file.file.read(asset_limit)) for name, file in zip(job.attachments, attachments)]
    overlay_data = overlay.file.read(MAX_PDF + 1) if overlay else None
    if overlay_data and len(overlay_data) > MAX_PDF:
        raise HTTPException(413, "The page edits exceed the export limit.")
    overlays = read_pdf(overlay_data) if overlay_data else None
    try:
        if not job.split:
            return Response(export_pages(job.pages, job, documents, overlays, assets, attached), media_type="application/pdf")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for start in range(0, len(job.pages), job.split):
                end = min(start + job.split, len(job.pages))
                name = f"page-{start + 1}.pdf" if end == start + 1 else f"pages-{start + 1}-{end}.pdf"
                archive.writestr(name, export_pages(job.pages[start:end], job, documents, overlays, assets, attached))
        return Response(output.getvalue(), media_type="application/zip")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "The PDF could not be saved with these edits.") from None
