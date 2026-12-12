from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi import HTTPException

from platform_app import shared_rag


def test_office_ingest_uses_local_parser_and_platform_embedding_configuration(monkeypatch):
    document = BytesIO()
    with ZipFile(document, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>First section</w:t></w:r></w:p><w:p><w:r><w:t>Second section</w:t></w:r></w:p></w:body></w:document>')
    vectors = [[1.0, 0.0], [0.0, 1.0]]
    calls = []

    def embed(texts):
        assert texts == ["First section", "Second section"]
        return vectors

    def remote_parser(*_args, **_kwargs):
        raise AssertionError("Word uploads use the local Office parser.")

    monkeypatch.setattr(shared_rag, "pipeline", remote_parser)
    monkeypatch.setattr(shared_rag, "chunk_text", lambda text, _title: text.splitlines())
    monkeypatch.setattr(shared_rag, "create_embeddings", embed)
    monkeypatch.setattr(shared_rag.db, "save_rag_file", lambda *_args, **_kwargs: "file-1")
    monkeypatch.setattr(shared_rag.db, "replace_document_chunks", lambda *args, **kwargs: calls.append((args, kwargs)))

    result = shared_rag.ingest("course-1", {"user_id": "instructor-1"}, "lesson.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document", document.getvalue())

    assert result["file_id"] == "file-1"
    assert result["chunk_count"] == 2
    assert [chunk["text"] for chunk in calls[0][0][3]] == ["First section", "Second section"]
    assert all(chunk["metadata"]["source_type"] == "docx" for chunk in calls[0][0][3])
    assert calls[0][0][4] == vectors


def test_pdf_ingest_does_not_require_shared_parser(monkeypatch):
    vectors = [[1.0, 0.0]]
    calls = []

    monkeypatch.setattr(
        shared_rag,
        "pipeline",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("PDF should be parsed in Platform"),
        ),
    )
    monkeypatch.setattr(
        shared_rag,
        "read_pdf_pages",
        lambda _path: [(1, "A readable lesson about requirements.")],
    )
    monkeypatch.setattr(shared_rag, "chunk_text", lambda text: [text])
    monkeypatch.setattr(shared_rag, "create_embeddings", lambda texts: vectors)
    monkeypatch.setattr(shared_rag.db, "save_rag_file", lambda *_args, **_kwargs: "file-1")
    monkeypatch.setattr(
        shared_rag.db,
        "replace_document_chunks",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    result = shared_rag.ingest(
        "course-1",
        {"user_id": "instructor-1"},
        "lesson.pdf",
        "application/pdf",
        b"pdf",
    )

    assert result["file_id"] == "file-1"
    assert result["chunk_count"] == 1
    assert calls[0][0][3][0]["page_number"] == 1
    assert calls[0][0][4] == vectors


@pytest.mark.parametrize("filename", ["lesson.html", "lesson.htm"])
def test_html_ingest_uses_local_semantic_parser(monkeypatch, filename):
    captured = []
    monkeypatch.setattr(
        shared_rag,
        "pipeline",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("Uploaded HTML should be parsed in Platform")
        ),
    )
    monkeypatch.setattr(shared_rag, "create_embeddings", lambda texts: [[0.1, 0.2] for _ in texts])
    monkeypatch.setattr(shared_rag.db, "save_rag_file", lambda *_args, **_kwargs: "file-1")
    monkeypatch.setattr(
        shared_rag.db,
        "replace_document_chunks",
        lambda *args, **kwargs: captured.append((args, kwargs)),
    )

    result = shared_rag.ingest(
        "course-1",
        {"user_id": "instructor-1"},
        filename,
        "text/html",
        b"<html><body><nav>Menu</nav><h1>Version control</h1>"
        b"<p>Version control records changes to files over time.</p></body></html>",
    )

    assert result["chunk_count"] > 0
    chunks = captured[0][0][3]
    assert any("Version control records changes" in chunk["text"] for chunk in chunks)
    assert all("Menu" not in chunk["text"] for chunk in chunks)
    assert any(chunk["metadata"]["section_path"] for chunk in chunks)
    assert captured[0][0][4] == [[0.1, 0.2] for _ in chunks]


def test_html_ingest_rejects_empty_document_before_storage(monkeypatch):
    monkeypatch.setattr(
        shared_rag.db,
        "save_rag_file",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("Empty HTML must not be saved")),
    )
    with pytest.raises(HTTPException, match="no readable text") as error:
        shared_rag.ingest(
            "course-1", {"user_id": "instructor-1"}, "empty.html", "text/html",
            b"<html><body><script>hidden</script></body></html>",
        )
    assert error.value.status_code == 422
