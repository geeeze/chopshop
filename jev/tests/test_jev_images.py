"""Issue #57: images in the envelope.

What is pinned here is the CONTRACT, not a live answer:

  * an image-bearing request carries `assets`, the danger-zone header and a
    PINNED model, and a request without images is byte-identical to before;
  * the header is DERIVED from the body, so it can never be sent on a text-only
    request (the backend without the feature answers 400 to it);
  * an unreferenced asset and an unknown envelope key are refused locally,
    before the request is paid for;
  * the fold still reports `requires: [image_visible]` questions as unevidenced
    when the image is absent, and answers them when it is supplied -- unchanged
    behaviour, reached the same way.

Nothing here contacts a network: `urlopen` is replaced, and the image path is
exercised through the request it WOULD have sent.
"""

import json
import urllib.request

import pytest

import jev_annotate as jev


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
    asset = jev.asset_for(b"\x89PNG\r\n\x1a\nfake", format="png")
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
        assets={"abc": jev.asset_for(b"x", format="jpg")},
    )
    assert request["model"] == "jev-1.13.0"


# -- the asset shape ---------------------------------------------------------


def test_asset_for_base64s_the_bytes_and_names_the_format():
    asset = jev.asset_for(b"hello", format="jpg")
    assert asset["type"] == "image"
    assert asset["format"] == "jpg"
    assert asset["data_base64"] == "aGVsbG8="


@pytest.mark.parametrize("bad", ["gif", "PNG", ""])
def test_asset_for_refuses_a_format_the_api_does_not_take(bad):
    with pytest.raises(ValueError):
        jev.asset_for(b"x", format=bad)


def test_asset_for_refuses_empty_bytes():
    with pytest.raises(ValueError):
        jev.asset_for(b"", format="png")


# -- the local guards --------------------------------------------------------


def test_an_unreferenced_asset_is_refused_before_sending():
    request = jev.build_request(
        {"summary": {"hard": 1}},  # names nothing
        assets={"deadbeef": jev.asset_for(b"x", format="png")},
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
        assets={"cafe01": jev.asset_for(b"\x89PNG", format="png")},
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
