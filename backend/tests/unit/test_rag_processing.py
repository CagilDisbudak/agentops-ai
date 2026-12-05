from __future__ import annotations

import json

import httpx
import pytest
from pydantic import SecretStr

from agentops.common.errors import DependencyUnavailableError, DomainValidationError
from agentops.rag.indexers import _metadata, render_incident
from agentops.rag.processing import HashEmbedder, OpenAICompatibleEmbedder, chunk, extract


def make_pdf(*pages: str) -> bytes:
    """Build a small valid PDF with one text line per page (no external libraries)."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    font_id = 3 + 2 * len(pages)
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


class TestExtraction:
    def test_markdown_title_and_type(self) -> None:
        extracted = extract(b"intro\n# Payment runbook\n\nRestart it.", "notes.md")
        assert (extracted.title, extracted.mime_type, extracted.is_markdown) == (
            "Payment runbook",
            "text/markdown",
            True,
        )

    def test_plain_text_title_from_filename(self) -> None:
        assert extract(b"hello", "on-call_handbook.txt").title == "On call handbook"

    def test_pdf_pages(self) -> None:
        extracted = extract(make_pdf("Restart the payment service", "Check the database"), "guide.pdf")
        assert extracted.mime_type == "application/pdf"
        assert [p for p, _ in extracted.pages] == [1, 2]
        assert "Check the database" in extracted.text

    @pytest.mark.parametrize(
        ("content", "name"), [(b"\xff\xfe\x00binary", "a.bin"), (b"   ", "empty.md"), (b"%PDF-1.4 garbage", "bad.pdf")]
    )
    def test_rejections(self, content: bytes, name: str) -> None:
        with pytest.raises(DomainValidationError):
            extract(content, name)


class TestChunking:
    def test_markdown_chunks_keep_section_headings(self) -> None:
        text = "# Runbook\n\n## Symptoms\n" + ("Errors appear. " * 80) + "\n\n## Remediation\nRestart the service."
        chunks = chunk(extract(text.encode(), "r.md"), size=300, overlap=50)
        assert len(chunks) > 3
        assert chunks[-1].section == "Runbook > Remediation"
        assert [c.index for c in chunks] == list(range(len(chunks)))

    def test_pdf_chunks_record_pages(self) -> None:
        chunks = chunk(extract(make_pdf("Page one text", "Page two text"), "x.pdf"), size=200, overlap=20)
        assert [c.page for c in chunks] == [1, 2]


class TestEmbeddings:
    async def test_hash_embeddings_are_deterministic_normalized_and_lexical(self) -> None:
        embedder = HashEmbedder(128)
        query, related, unrelated = await embedder.embed(
            ["database connection refused", "the database connection was refused by postgres", "orders confirmed"]
        )
        assert query == (await embedder.embed(["database connection refused"]))[0]
        assert abs(sum(v * v for v in query) - 1.0) < 1e-9

        def cosine(a: list[float], b: list[float]) -> float:
            return sum(x * y for x, y in zip(a, b, strict=True))

        assert cosine(query, related) > cosine(query, unrelated)

    async def test_openai_compatible_embedder(self) -> None:
        auth_headers: list[str | None] = []

        def server(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            auth_headers.append(request.headers.get("authorization"))
            data = [{"index": i, "embedding": [float(i)] * 4} for i in range(len(body["input"]))]
            return httpx.Response(200, json={"data": list(reversed(data))})

        embedder = OpenAICompatibleEmbedder(
            base_url="http://emb/v1",
            model="m",
            api_key=SecretStr("key"),
            dimensions=4,
            transport=httpx.MockTransport(server),
        )
        assert await embedder.embed(["a", "b"]) == [[0.0] * 4, [1.0] * 4]
        assert auth_headers == ["Bearer key"]
        wrong = OpenAICompatibleEmbedder(
            base_url="http://emb/v1", model="m", api_key=None, dimensions=8, transport=httpx.MockTransport(server)
        )
        with pytest.raises(DependencyUnavailableError, match="dimension"):
            await wrong.embed(["a"])
        await embedder.aclose()
        await wrong.aclose()


def test_runbook_metadata_and_incident_rendering() -> None:
    assert _metadata("# T\nServices: a, b\nTags: x") == (("a", "b"), ("x",))
    text = render_incident(
        {
            "key": "INC-0001",
            "title": "DB down",
            "severity": "high",
            "affected_services": ["payment-service"],
            "rule_id": "db_connection_failure",
            "description": "d",
            "created_at": "t0",
            "resolved_at": "t1",
            "resolution_summary": "Restarted",
            "ai_analysis": {"summary": "pool broken", "primary_hypothesis": {"title": "DB", "description": "x"}},
            "suggested_remediation": {"actions": [{"action": "restart_demo_service", "parameters": {"service": "p"}}]},
        },
        [{"occurred_at": "t0", "type": "created", "message": "Incident detected"}],
    )
    assert "Services: payment-service" in text and "## Root cause" in text and "Restarted" in text
