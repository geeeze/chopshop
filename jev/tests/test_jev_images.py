"""Issue #57: images in the envelope, and the API's own image limits.

What is pinned here is the CONTRACT, not a live answer:

  * an image-bearing request carries `assets`, the danger-zone header and a
    PINNED model, and a request without images is byte-identical to before;
  * the header is DERIVED from the body, so it can never be sent on a text-only
    request (the backend without the feature answers 400 to it);
  * an unreferenced asset and an unknown envelope key are refused locally,
    before the request is paid for;
  * a picture the API would reject (too small, too large, wrong type) is REFUSED
    here with the limit named, never silently resized -- this annotator is
    stdlib-only and a resized picture is a different question's answer;
  * the fold still reports `requires: [image_visible]` questions as unevidenced
    when the image is absent, and answers them when it is supplied.

Nothing here contacts a network: `urlopen` is replaced, and the image path is
exercised through the request it WOULD have sent.
"""

import json
import struct
import urllib.request

import pytest

import jev_annotate as jev


# -- image fixtures ----------------------------------------------------------
#
# The annotator reads headers, not pixels, so a signature plus a header chunk is
# a valid input for every check here. That is deliberate: it keeps the test
# stdlib-only and makes the DIMENSIONS the thing under test, which is the fact
# the API actually rejects on.

def png(width: int, height: int) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return sig + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


def jpeg(width: int, height: int) -> bytes:
    # SOI, then an APP0 we skip, then SOF0 carrying the size. Height then width,
    # at offsets 5..9 inside the segment -- the layout _jpeg_size reads.
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof = b"\xff\xc0" + struct.pack(">H", 11) + b"\x08" + \
        struct.pack(">HH", height, width) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


GOOD = png(512, 512)          # inside every bound
GOOD_JPEG = jpeg(640, 480)


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture()
def sent(monkeypatch):
    """Capture the Request call_jev would send, answering 200 with a fake body."""
    captured = []

    def fake_urlopen(request, timeout=None):
        captured.append(request)
        return _Resp({"model": "jev-1.14.0", "answers": {}})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return captured


def _headers(request):
    return {k.lower(): v for k, v in request.header_items()}


# -- the envelope ------------------------------------------------------------


def test_a_request_without_images_is_byte_identical_to_the_three_key_envelope():
    request = jev.build_request({"summary": {"hard": 1}})
    assert set(request) == set(jev.ENVELOPE_KEYS)
    assert request["model"] == jev.DEFAULT_MODEL
    # The whole point of ENVELOPE_KEYS: nothing was added.
    assert "assets" not in request


def test_an_image_request_carries_assets_and_pins_the_model():
    asset = jev.asset_for(GOOD, format="png")
    request = jev.build_request(
        {"summary": {"hard": 1}, "reference": "0f8b2c1e"},
        assets={"0f8b2c1e": asset},
    )
    assert request["assets"] == {"0f8b2c1e": asset}
    assert request["model"] == jev.IMAGE_MODEL == "jev-1.14.0"
    assert set(request) == set(jev.ENVELOPE_KEYS_WITH_ASSETS)


def test_an_explicit_model_is_not_overwritten_by_the_pin():
    request = jev.build_request(
        {"reference": "abc"}, model="jev-1.13.0",
        assets={"abc": jev.asset_for(GOOD_JPEG, format="jpg")},
    )
    assert request["model"] == "jev-1.13.0"


# -- the asset shape ---------------------------------------------------------


def test_asset_for_base64s_the_bytes_and_names_the_format():
    asset = jev.asset_for(GOOD_JPEG, format="jpg")
    assert asset["type"] == "image"
    assert asset["format"] == "jpg"
    assert asset["data_base64"].startswith("/9j/")  # JPEG's base64 prefix


@pytest.mark.parametrize("bad", ["gif", "PNG", ""])
def test_asset_for_refuses_a_format_the_api_does_not_take(bad):
    with pytest.raises(ValueError):
        jev.asset_for(GOOD, format=bad)


def test_asset_for_refuses_empty_bytes():
    with pytest.raises(ValueError):
        jev.asset_for(b"", format="png")


# -- the API's image limits (issue #57) --------------------------------------


def test_a_png_below_the_per_side_floor_is_refused():
    with pytest.raises(jev.AssetRefused, match="at least 280px"):
        jev.check_image(png(279, 400), format="png")


def test_a_png_over_the_per_side_ceiling_is_refused():
    # 1600x400: the side is over 1568 and the total is under the pixel cap, so
    # this pins the PER-SIDE bound specifically.
    with pytest.raises(jev.AssetRefused, match="at most 1568px"):
        jev.check_image(png(1600, 400), format="png")


def test_the_total_pixel_bounds_are_the_side_bounds_squared():
    # 280^2 = 78,400 and 1568^2 = 2,458,624: the API states a per-side range and
    # a total range, and they coincide at the corners. Pinned because that is
    # WHY the total checks below can never fire on a legal-sided image -- if a
    # future edit moves one number without the other, this test says so instead
    # of the studio discovering it from a 400.
    assert jev.IMAGE_LIMITS["min_side"] ** 2 == jev.IMAGE_LIMITS["min_pixels"]
    assert jev.IMAGE_LIMITS["max_side"] ** 2 == jev.IMAGE_LIMITS["max_pixels"]


def test_a_large_but_legal_image_passes():
    jev.check_image(png(1024, 1024), format="png")  # 1,048,576 pixels


def test_a_file_over_16_mib_is_refused_before_its_header_is_read():
    too_big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (16 * 1024 * 1024)
    with pytest.raises(jev.AssetRefused, match="MiB file limit"):
        jev.check_image(too_big, format="png")


def test_a_jpeg_size_is_read_from_its_frame_header():
    assert jev.image_size(jpeg(640, 480)) == (640, 480)


def test_a_non_image_is_refused_by_signature_not_by_its_label():
    with pytest.raises(jev.AssetRefused, match="neither a PNG nor a JPEG"):
        jev.check_image(b"GIF89a" + b"\x00" * 32, format="png")


# -- the local guards --------------------------------------------------------


def test_an_unreferenced_asset_is_refused_before_sending():
    request = jev.build_request(
        {"summary": {"hard": 1}},  # names nothing
        assets={"deadbeef": jev.asset_for(GOOD, format="png")},
    )
    with pytest.raises(ValueError, match="unreferenced"):
        jev.call_jev(request, api_key="k", endpoint="http://x.invalid/v1/systemone")


def test_an_unknown_envelope_key_is_refused_before_sending():
    request = {"model": "jev-1.14.0", "state": {}, "questions": {}, "profile": "x"}
    with pytest.raises(ValueError, match="envelope key"):
        jev.call_jev(request, api_key="k", endpoint="http://x.invalid/v1/systemone")


# -- the header is derived, never toggled ------------------------------------


def test_a_text_only_request_sends_no_danger_zone_header(sent):
    jev.call_jev(jev.build_request({"summary": {"hard": 1}}),
                 api_key="k", endpoint="http://x.invalid/v1/systemone")
    headers = _headers(sent[0])
    assert jev.DANGER_ZONE_HEADER.lower() not in headers


def test_an_image_request_sends_the_danger_zone_header(sent):
    request = jev.build_request(
        {"reference": "cafe01"},
        assets={"cafe01": jev.asset_for(GOOD, format="png")},
    )
    jev.call_jev(request, api_key="k", endpoint="http://x.invalid/v1/systemone")
    headers = _headers(sent[0])
    assert headers[jev.DANGER_ZONE_HEADER.lower()] == "true"


# -- the fold is unchanged ---------------------------------------------------


def _image_question():
    return {"modality": {"type": "choice", "requires": ["image_visible"],
                         "criteria": {"a": "A.", "b": "B."}}}


def test_a_requires_image_question_is_unevidenced_without_the_image():
    verdict = jev.compose_annotation_verdict(
        {"modality": {"type": "choice", "choice": "a",
                      "probabilities": {"a": 0.9, "b": 0.1}}},
        _image_question(),
        {"summary": {"hard": 1}},
    )
    assert verdict["unevidenced"] == ["modality"]
    assert "modality" not in verdict["values"]


def test_the_same_question_is_answered_when_the_evidence_is_supplied():
    """Supplying the image is what flips it -- the fold logic itself is not
    changed by #57, which is the point of the acceptance line."""
    verdict = jev.compose_annotation_verdict(
        {"modality": {"type": "choice", "choice": "a",
                      "probabilities": {"a": 0.9, "b": 0.1}}},
        _image_question(),
        {"summary": {"hard": 1}, "evidence": {"image_visible": True}},
    )
    assert verdict["values"]["modality"] == "a"
    assert "modality" not in verdict["unevidenced"]
