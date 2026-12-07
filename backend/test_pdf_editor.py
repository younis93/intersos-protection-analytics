import io
import json
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject, TextStringObject

from .pdf_editor import router


def sample_pdf(password=None):
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    }))
    for line in ("Alpha", "Bravo"):
        page = writer.add_blank_page(420, 595)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 14 Tf 46 530 Td ({line}) Tj ET".encode("ascii"))
        page.replace_contents(content)
    writer.add_attachment("original.txt", b"original attachment")
    if password:
        writer.encrypt(password, algorithm="AES-256")
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


def test_pdf_reorder_preview_text_comments_and_attachments():
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.post("/api/pdf-editor/documents", files={"pdf": ("example.pdf", sample_pdf(), "application/pdf")})
        assert response.status_code == 200, response.text
        metadata = response.json()
        assert len(metadata["pages"]) == 2
        token = metadata["id"]
        prefix = f"/api/pdf-editor/documents/{token}"
        assert client.get(prefix + "/pages/0").json()["text"] == "Alpha"
        preview = client.get(prefix + "/pages/0/preview?width=180")
        assert preview.status_code == 200, preview.text
        with Image.open(io.BytesIO(preview.content)) as image:
            assert image.width == 180
        assert client.get(prefix + "/attachments/0").content == b"original attachment"
        job = {
            "pages": [
                {"doc": token, "index": 1, "turn": 90, "replace_text": [["Bravo", "Changed"]],
                 "comments": [[[20, 25, 40, 45], "A note"]]},
                {"doc": token, "index": -1}, {"doc": token, "index": 0},
            ],
            "attachments": ["added.txt"],
            "compression": "lossless",
        }
        result = client.post("/api/pdf-editor/export", data={"recipe": json.dumps(job)},
                             files={"attachments": ("added.txt", b"added attachment", "text/plain")})
        assert result.status_code == 200, result.text
        edited = PdfReader(io.BytesIO(result.content))
        assert [page.extract_text() for page in edited.pages] == ["Changed", "", "Alpha"]
        assert edited.pages[0].rotation == 90
        assert edited.pages[0]["/Annots"][0].get_object()["/Contents"] == "A note"
        assert set(edited.attachments) == {"original.txt", "added.txt"}
        assert client.delete(prefix).status_code == 204
        assert client.get(prefix + "/pages/0").status_code == 404


def test_pdf_editor_opens_encrypted_pdf_and_exports_protected_split():
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        files = {"pdf": ("protected.pdf", sample_pdf("original"), "application/pdf")}
        assert client.post("/api/pdf-editor/documents", files=files).status_code == 401
        opened = client.post("/api/pdf-editor/documents", data={"password": "original"}, files=files)
        assert opened.status_code == 200, opened.text
        token = opened.json()["id"]
        try:
            recipe = {"pages": [{"doc": token, "index": i} for i in range(2)], "split": 1, "passwords": "new-password"}
            result = client.post("/api/pdf-editor/export", data={"recipe": json.dumps(recipe)})
            assert result.status_code == 200, result.text
            with zipfile.ZipFile(io.BytesIO(result.content)) as split:
                assert split.namelist() == ["page-1.pdf", "page-2.pdf"]
                for name, expected in zip(split.namelist(), ["Alpha", "Bravo"]):
                    document = PdfReader(io.BytesIO(split.read(name)), password="new-password")
                    assert document.is_encrypted
                    assert document.pages[0].extract_text() == expected
        finally:
            client.delete(f"/api/pdf-editor/documents/{token}")


def test_pdf_editor_fills_form_and_keeps_layer_configuration():
    writer = PdfWriter()
    page = writer.add_blank_page(240, 320)
    font = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"), NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
    }))
    field = writer.add_annotation(0, DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Widget"),
        NameObject("/FT"): NameObject("/Tx"), NameObject("/T"): TextStringObject("Full name"),
        NameObject("/V"): TextStringObject(""), NameObject("/DA"): TextStringObject("/F1 12 Tf 0 g"),
        NameObject("/Rect"): ArrayObject([NumberObject(20), NumberObject(40), NumberObject(200), NumberObject(64)]),
    }))
    writer.root_object[NameObject("/AcroForm")] = DictionaryObject({
        NameObject("/Fields"): ArrayObject([field.indirect_reference]),
        NameObject("/DR"): DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}),
    })
    group = writer._add_object(DictionaryObject({NameObject("/Type"): NameObject("/OCG"), NameObject("/Name"): TextStringObject("Labels")}))
    writer.root_object[NameObject("/OCProperties")] = DictionaryObject({
        NameObject("/OCGs"): ArrayObject([group]),
        NameObject("/D"): DictionaryObject({NameObject("/BaseState"): NameObject("/ON")}),
    })
    assert len(page["/Annots"]) == 1
    source = io.BytesIO()
    writer.write(source)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        opened = client.post("/api/pdf-editor/documents", files={"pdf": ("form.pdf", source.getvalue(), "application/pdf")})
        assert opened.status_code == 200, opened.text
        token = opened.json()["id"]
        assert opened.json()["fields"][0]["name"] == "Full name"
        assert opened.json()["layers"] == [{"name": "Labels", "visible": True}]
        edit = {"pages": [{"doc": token, "index": 0}], "fields": {token: {"Full name": "Alex"}}, "layers": {token: [False]}}
        saved = client.post("/api/pdf-editor/export", data={"recipe": json.dumps(edit)})
        assert saved.status_code == 200, saved.text
        result = PdfReader(io.BytesIO(saved.content))
        field = result.pages[0]["/Annots"][0].get_object()
        assert result.get_fields()["Full name"]["/V"] == "Alex"
        assert field["/V"] == "Alex" and field["/AP"]["/N"].get_data()
        assert result.root_object["/OCProperties"]["/D"]["/OFF"][0].get_object()["/Name"] == "Labels"
        client.delete(f"/api/pdf-editor/documents/{token}")


def test_pdf_editor_replaces_an_existing_image():
    source, replacement = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (60, 60), (210, 30, 20)).save(source, "PDF")
    Image.new("RGB", (60, 60), (20, 130, 220)).save(replacement, "PNG")
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        opened = client.post("/api/pdf-editor/documents", files={"pdf": ("image.pdf", source.getvalue(), "application/pdf")})
        token = opened.json()["id"]
        prefix = f"/api/pdf-editor/documents/{token}"
        image, = client.get(prefix + "/pages/0").json()["images"]
        edit = {"pages": [{"doc": token, "index": 0, "images": {image: 0}}]}
        saved = client.post("/api/pdf-editor/export", data={"recipe": json.dumps(edit)},
                            files={"images": ("replacement.png", replacement.getvalue(), "image/png")})
        assert saved.status_code == 200, saved.text
        output = PdfReader(io.BytesIO(saved.content)).pages[0].images[image].image
        assert output.getpixel((20, 20))[2] > 200
        client.delete(prefix)
