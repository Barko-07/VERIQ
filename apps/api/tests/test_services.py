import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from veriq.config import API_ROOT
from veriq.services.face import FaceEngine
from veriq.services.images import ImageRejected, sanitize_image, to_bgr

MB = 1024 * 1024


def _jpeg(w=800, h=600, color=(200, 200, 200), exif=False) -> bytes:
    img = Image.new("RGB", (w, h), color)
    out = io.BytesIO()
    kw = {}
    if exif:
        ex = Image.Exif()
        ex[0x010F] = "SecretCameraMaker"
        kw["exif"] = ex.tobytes()
    img.save(out, "JPEG", **kw)
    return out.getvalue()


def test_sanitize_reencodes_and_strips_exif():
    data = _jpeg(exif=True)
    assert b"SecretCameraMaker" in data
    clean = sanitize_image(data, max_bytes=10 * MB)
    assert clean[:3] == b"\xff\xd8\xff"
    assert b"SecretCameraMaker" not in clean


def test_sanitize_rejects_non_images():
    with pytest.raises(ImageRejected, match="unsupported_type"):
        sanitize_image(b"%PDF-1.7 not an image", max_bytes=10 * MB)
    with pytest.raises(ImageRejected, match="unsupported_type"):
        sanitize_image(b"<script>alert(1)</script>", max_bytes=10 * MB)


def test_sanitize_rejects_truncated_jpeg():
    with pytest.raises(ImageRejected):
        sanitize_image(_jpeg()[:200], max_bytes=10 * MB)


def test_sanitize_limits():
    with pytest.raises(ImageRejected, match="file_too_large"):
        sanitize_image(_jpeg(), max_bytes=100)
    with pytest.raises(ImageRejected, match="image_too_small"):
        sanitize_image(_jpeg(100, 100), max_bytes=10 * MB)


def test_sanitize_downscales_huge_images():
    clean = sanitize_image(_jpeg(5000, 3000), max_bytes=50 * MB)
    with Image.open(io.BytesIO(clean)) as im:
        assert max(im.size) <= 2400


def test_face_engine_no_face_on_blank():
    eng = FaceEngine(API_ROOT / "models")
    blank = np.full((480, 640, 3), 180, dtype=np.uint8)
    res = eng.compare(blank, blank)
    assert res.doc_face_found is False
    assert res.selfie_face_count == 0
    assert res.score is None


FONT = Path("C:/Windows/Fonts/consola.ttf")


@pytest.mark.skipif(not FONT.exists(), reason="needs a monospace TTF")
def test_ocr_reads_rendered_passport_mrz():
    from veriq.services.document import analyze_document

    lines = [
        "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
        "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
    ]
    img = Image.new("RGB", (1400, 500), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(FONT), 48)
    d.text((40, 60), "UTOPIA PASSPORT", fill="black", font=font)
    d.text((40, 300), lines[0], fill="black", font=font)
    d.text((40, 370), lines[1], fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    res = analyze_document([to_bgr(buf.getvalue())])
    assert res.found, "MRZ not detected"
    assert res.mrz.document_number == "L898902C3"
    assert res.mrz.valid


def test_ocr_rows_do_not_merge_full_mrz_lines_on_tilted_photos():
    from veriq.services.document import _rows

    # Two full-length MRZ lines with tall (tilted) boxes whose centres are close.
    l1, l2 = "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"
    out = [
        [[[0, 100], [900, 60], [900, 110], [0, 150]], l1, 0.9],
        [[[0, 140], [900, 100], [900, 150], [0, 190]], l2, 0.9],
    ]
    assert _rows(out) == [l1, l2]


def test_ocr_rows_still_join_fragments_of_one_line():
    from veriq.services.document import _rows

    out = [
        [[[500, 100], [900, 100], [900, 130], [500, 130]], "ZE184226B<<<<<10", 0.9],
        [[[0, 102], [480, 102], [480, 132], [0, 132]], "L898902C36UTO7408122F1204159", 0.9],
    ]
    assert _rows(out) == ["L898902C36UTO7408122F1204159ZE184226B<<<<<10"]


def test_box_selection_keeps_wide_lines_and_caps_count():
    import numpy as np

    from veriq.services.document import _select_boxes

    def box(x, y, w, h):
        return np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], dtype=np.float32)

    wide = [box(0, 100 + i * 40, 900, 30) for i in range(3)]       # MRZ-like lines
    narrow = [box(10 * i, 10, 40, 30) for i in range(200)]          # noise / short words
    kept = _select_boxes(np.array(narrow + wide))
    assert len(kept) == 3
    many = [box(0, i * 35, 600 + i, 30) for i in range(100)]
    assert len(_select_boxes(np.array(many))) == 40


def _render_mrz(lines, size=48):
    img = Image.new("RGB", (1400, 500), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(FONT), size)
    for i, ln in enumerate(lines):
        d.text((40, 220 + i * 70), ln, fill="black", font=font)
    return img


@pytest.mark.skipif(not FONT.exists(), reason="needs a monospace TTF")
@pytest.mark.parametrize("angle", [90, 180, 270])
def test_ocr_reads_rotated_documents(angle):
    from veriq.services.document import analyze_document

    td1 = ["I<UTOD231458907<<<<<<<<<<<<<<<", "7408122F1204159UTO<<<<<<<<<<<6", "ERIKSSON<<ANNA<MARIA<<<<<<<<<<"]
    img = _render_mrz(td1).rotate(angle, expand=True, fillcolor="white")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    res = analyze_document([to_bgr(buf.getvalue())])
    assert res.found and res.mrz.valid and res.mrz.document_number == "D23145890"


def test_read_mrz_respects_time_budget(monkeypatch):
    import time as _t

    from veriq.services import document

    calls = []

    def slow_ocr(img):
        calls.append(1)
        _t.sleep(0.3)
        return []

    monkeypatch.setattr(document, "_ocr_lines", slow_ocr)
    document.read_mrz(np.zeros((400, 600, 3), np.uint8), budget_s=0.5)
    assert len(calls) < 4  # stopped trying rotations once the budget was spent


def test_front_matches_mrz_tolerates_ocr_lookalikes(monkeypatch):
    """Audit V1: the front's printed number ties the back's MRZ to it; O/0 and I/1 misreads still match."""
    import numpy as np

    from veriq.mrz import MRZResult
    from veriq.services import document

    m = MRZResult(format="TD1", document_type="I", issuing_country="UZB", surname="X", given_names="Y",
                  document_number="AD1234567", nationality="UZB", birth_date=None, sex="M",
                  expiry_date=None, personal_number="31507951234567", raw=[], checks={})
    img = np.zeros((400, 600, 3), dtype=np.uint8)
    monkeypatch.setattr(document, "_all_text", lambda im: document._fold("ID KARTA No AD 12345G7 ... O1234"))
    assert document.front_matches_mrz(img, m) is False  # G is not a 6
    monkeypatch.setattr(document, "_all_text", lambda im: document._fold("SHAXS GUVOHNOMASI A0 I234567"))
    assert document.front_matches_mrz(img, m) is True
    monkeypatch.setattr(document, "_all_text", lambda im: document._fold("JSHSHIR 3150795I234567"))
    assert document.front_matches_mrz(img, m) is True
