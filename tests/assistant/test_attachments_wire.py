"""Files a model reads itself (ADR 0041, 18c): each provider's wire format for images and
PDFs on a user message."""

from app.modules.assistant.providers import anthropic_api, gemini_api, openai_api

MESSAGE = {
    "role": "user",
    "content": "Read these",
    "attachments": [
        {"mime": "image/png", "data": "aGVsbG8=", "name": "receipt.png"},
        {"mime": "application/pdf", "data": "JVBERg==", "name": "scan.pdf"},
    ],
}


def test_anthropic_sends_image_and_document_blocks() -> None:
    [wire] = anthropic_api.to_wire([MESSAGE])
    kinds = [b["type"] for b in wire["content"]]
    assert kinds == ["image", "document", "text"]
    assert wire["content"][0]["source"] == {
        "type": "base64",
        "media_type": "image/png",
        "data": "aGVsbG8=",
    }
    assert wire["content"][2]["text"] == "Read these"


def test_openai_sends_image_url_and_file_parts() -> None:
    [wire] = openai_api.to_wire([MESSAGE])
    parts = wire["content"]
    assert parts[0] == {"type": "text", "text": "Read these"}
    assert parts[1]["image_url"]["url"] == "data:image/png;base64,aGVsbG8="
    assert parts[2]["file"] == {
        "filename": "scan.pdf",
        "file_data": "data:application/pdf;base64,JVBERg==",
    }


def test_gemini_sends_inline_data() -> None:
    [wire] = gemini_api.to_wire([MESSAGE])
    assert wire["role"] == "user"
    assert wire["parts"][0] == {"inline_data": {"mime_type": "image/png", "data": "aGVsbG8="}}
    assert wire["parts"][-1] == {"text": "Read these"}


def test_text_only_messages_are_unchanged() -> None:
    plain = {"role": "user", "content": "Hello"}
    assert anthropic_api.to_wire([plain]) == [{"role": "user", "content": "Hello"}]
    assert openai_api.to_wire([plain]) == [{"role": "user", "content": "Hello"}]
