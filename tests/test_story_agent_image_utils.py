import base64

from app_backend.services.story_agent._image_utils import (
    _image_signature,
    _infer_mime_type,
    _read_image_b64,
)


def test_image_signature_empty_for_missing_value() -> None:
    assert _image_signature(None) == ""


def test_infer_mime_type_defaults_for_unknown_extension() -> None:
    assert _infer_mime_type("frame.unknownext") == "image/jpeg"


def test_read_image_b64_roundtrip(tmp_path) -> None:
    image_file = tmp_path / "frame.bin"
    image_file.write_bytes(b"hello-image")

    encoded = _read_image_b64(str(image_file))

    assert base64.b64decode(encoded) == b"hello-image"


def test_image_signature_changes_with_file_content(tmp_path) -> None:
    image_file = tmp_path / "frame.jpg"
    image_file.write_bytes(b"a")
    sig1 = _image_signature(str(image_file))

    image_file.write_bytes(b"ab")
    sig2 = _image_signature(str(image_file))

    assert sig1 != sig2
