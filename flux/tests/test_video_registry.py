"""The video registry and its validation rules (issue #52, V1).

No video model is registered yet -- the draft-tier choice is the operator's --
so these tests exercise the RULES against a synthetic entry rather than
asserting facts about a real model. What is pinned here is the shape every
future entry must satisfy and the sentences a refusal carries, because the
studio mirror (`FluxConf.validate_video`) is kept word-identical with the
service's `validate_video_request`.
"""

import dataclasses
import json
import threading
import urllib.error
import urllib.request

import pytest

from chopshop_flux import models
from chopshop_flux.models import (VIDEO_CONDITIONING, VIDEO_FIELDS,
                                  VideoModelSpec, validate_video_request,
                                  video_models_as_dict)
from chopshop_flux.server import build_server


def synthetic() -> VideoModelSpec:
    return VideoModelSpec(
        key="synthetic-draft",
        provider_model="vendor/synthetic-draft",
        access_mode="self_hosted",
        price_class="draft",
        duration_cap_s=10.0,
        resolutions=("480p", "720p"),
        fps_allowed=(24, 30),
        aspects=("16:9", "9:16"),
        conditioning=("text", "img2vid"),
    )


# -- the registry shape ------------------------------------------------------


def test_the_field_list_is_exactly_the_dataclass_fields():
    """VIDEO_FIELDS is the wire shape the studio pins; if a field is added to
    the dataclass without being listed (or listed without existing), the two
    registries drift in silence -- the failure class the parity test exists
    to stop."""
    assert list(VIDEO_FIELDS) == [f.name for f in dataclasses.fields(VideoModelSpec)]


def test_every_registered_entry_is_well_formed():
    """Whatever entries exist today (possibly none, until the tier is
    chosen): each key matches its slot, each conditioning word is in the
    closed vocabulary, and the wire dict carries exactly VIDEO_FIELDS."""
    for key, spec in models.VIDEO_MODELS.items():
        assert spec.key == key
        assert set(spec.conditioning) <= set(VIDEO_CONDITIONING)
        assert spec.access_mode in ("serverless_api", "self_hosted")
        assert spec.price_class in ("draft", "final")
    for row in video_models_as_dict():
        assert list(row) == list(VIDEO_FIELDS)
        assert isinstance(row["resolutions"], list)


# -- validation --------------------------------------------------------------


def test_a_request_inside_every_constraint_passes():
    assert validate_video_request(
        synthetic(), duration_s=5.0, fps=24, aspect="16:9",
        resolution="480p", conditioning=("text", "img2vid")) == []


def test_unset_fields_are_not_asked_about():
    """None means 'the model's own default' -- only a field the caller named
    can refuse, so a bare request is always valid against any entry."""
    assert validate_video_request(synthetic()) == []


@pytest.mark.parametrize("overrides,needle", [
    ({"duration_s": 12.0}, "exceeds the 10.0s cap"),
    ({"duration_s": 0}, "must be positive"),
    ({"duration_s": -1.0}, "must be positive"),
    ({"fps": 60}, "fps 60 is not offered"),
    ({"aspect": "1:1"}, "aspect '1:1' is not offered"),
    ({"resolution": "1080p"}, "resolution '1080p' is not offered"),
    ({"conditioning": ("first_last_frame",)}, "does not offer conditioning"),
    ({"conditioning": ("smell-o-vision",)}, "unknown conditioning"),
])
def test_each_constraint_refuses_in_its_own_sentence(overrides, needle):
    problems = validate_video_request(synthetic(), **overrides)
    assert len(problems) == 1
    assert needle in problems[0]


def test_every_problem_is_reported_at_once():
    """A caller fixing several fields should not have to resubmit per fix."""
    problems = validate_video_request(
        synthetic(), duration_s=99.0, fps=60, aspect="21:9")
    assert len(problems) == 3


# -- the HTTP route ----------------------------------------------------------


class _StubEngine:
    def __init__(self, out_dir):
        self.out_dir = out_dir

    def status(self):
        return {"loaded_model": None, "busy": False}

    def unload(self):
        pass

    def release(self):
        pass

    def generate(self, **kwargs):  # pragma: no cover - the route never calls it
        raise AssertionError("video_generate must not reach the image engine")


@pytest.fixture()
def live(tmp_path):
    server = build_server(_StubEngine(str(tmp_path)), bind="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _call(url, route, payload):
    req = urllib.request.Request(
        url + route, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_video_generate_refuses_an_unknown_model_as_a_caller_error(live):
    status, body = _call(live, "/video_generate", {"model": "nope", "prompt": "x"})
    assert status == 400
    assert body["kind"] == "bad_request"
    assert "unknown video model" in body["error"]


def test_video_generate_validates_then_says_not_built(live, monkeypatch):
    """A registered key with a legal request reaches the 501 (no engine wired
    for its access_mode yet); the same key with an illegal duration is a 400
    naming the cap -- 'not built' and 'bad request' stay distinguishable."""
    monkeypatch.setitem(models.VIDEO_MODELS, "synthetic-draft", synthetic())

    status, body = _call(live, "/video_generate",
                         {"model": "synthetic-draft", "prompt": "x",
                          "duration_s": 99.0})
    assert status == 400
    assert "exceeds the 10.0s cap" in body["error"]

    status, body = _call(live, "/video_generate",
                         {"model": "synthetic-draft", "prompt": "x",
                          "duration_s": 5.0})
    assert status == 501
    assert body["kind"] == "not_implemented"


def test_models_route_carries_the_video_registry(live, monkeypatch):
    monkeypatch.setitem(models.VIDEO_MODELS, "synthetic-draft", synthetic())
    req = urllib.request.Request(live + "/models")
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = json.loads(resp.read())
    assert body["video_models"][0]["key"] == "ltx-2-3-fast-720p"
    entry = [m for m in body["video_models"] if m["key"] == "synthetic-draft"]
    assert len(entry) == 1
    assert entry[0]["conditioning"] == ["text", "img2vid"]
    # The image registry is untouched by the new key.
    assert body["models"]


def test_the_registered_ltx_entry_is_the_operator_tier():
    spec = models.VIDEO_MODELS["ltx-2-3-fast-720p"]
    assert spec.provider_model == "ltx-2-3-fast"
    assert spec.access_mode == "serverless_api"
    assert spec.price_class == "draft"
    assert spec.duration_cap_s == 20.0
    assert spec.resolutions == ("720p",)
    assert spec.fps_allowed == (24, 25)
    assert spec.aspects == ("16:9", "9:16")
    assert spec.conditioning == ("text", "img2vid", "first_last_frame")


def test_registered_ltx_entry_accepts_a_legal_request_and_refuses_the_rest():
    spec = models.VIDEO_MODELS["ltx-2-3-fast-720p"]
    assert validate_video_request(
        spec, duration_s=20, fps=24, aspect="16:9", resolution="720p",
        conditioning=("img2vid",)) == []
    problems = validate_video_request(
        spec, duration_s=21, fps=30, aspect="1:1", resolution="1080p",
        conditioning=("reference_images",))
    assert any("exceeds the 20.0s cap" in p for p in problems)
    assert any("fps 30 is not offered" in p for p in problems)
    assert any("aspect '1:1' is not offered" in p for p in problems)
    assert any("resolution '1080p' is not offered" in p for p in problems)
    assert any("does not offer conditioning 'reference_images'" in p for p in problems)


def test_client_submits_image_to_video_and_downloads(monkeypatch):
    from chopshop_flux.ltx import LtxClient

    calls = []
    client = LtxClient(api_key="k", base_url="https://ltx.test")
    monkeypatch.setattr(
        client, "_post_json",
        lambda path, payload: calls.append((path, payload)) or {"id": "j1"})
    monkeypatch.setattr(
        client, "_get_json",
        lambda path: {"status": "completed", "result": {"video_url": "https://cdn/v.mp4"}}
        if path.endswith("/j1") else {"status": "running"})
    monkeypatch.setattr(client, "_get_bytes", lambda url: b"video-bytes")

    out = client.generate(prompt="p", image="data:image/png;base64,AA",
                          duration_s=5, resolution="720p", fps=24,
                          aspect="9:16")
    assert out["bytes"] == b"video-bytes"
    assert out["job_id"] == "j1"
    path, payload = calls[0]
    assert path == "/v2/image-to-video"
    assert payload["image_uri"].startswith("data:")
    assert payload["resolution"] == "720x1280"
    assert payload["model"] == "ltx-2-3-fast"


def test_client_sends_last_frame_and_refuses_references(monkeypatch):
    from chopshop_flux.ltx import LtxClient, LtxError

    calls = []
    client = LtxClient(api_key="k", base_url="https://ltx.test")
    monkeypatch.setattr(
        client, "_post_json",
        lambda path, payload: calls.append((path, payload)) or {"id": "j2"})
    monkeypatch.setattr(
        client, "_get_json",
        lambda path: {"status": "completed", "result": {"video_url": "https://cdn/v.mp4"}})
    monkeypatch.setattr(client, "_get_bytes", lambda url: b"v")

    out = client.generate(prompt="p", image="data:image/png;base64,AA",
                          last_image="data:image/png;base64,BB",
                          duration_s=5, resolution="720p", aspect="16:9")
    assert out["bytes"] == b"v"
    assert calls[0][1]["last_frame_uri"].startswith("data:")

    with pytest.raises(LtxError, match="does not accept reference images"):
        client.generate(prompt="p", image="data:image/png;base64,AA",
                        reference_images=["data:image/png;base64,CC"])
    with pytest.raises(LtxError, match="last frame requires a first frame"):
        client.generate(prompt="p", last_image="data:image/png;base64,BB")


def test_registered_ltx_entry_offers_first_last_but_not_references():
    spec = models.VIDEO_MODELS["ltx-2-3-fast-720p"]
    assert "first_last_frame" in spec.conditioning
    assert "reference_images" not in spec.conditioning
    assert validate_video_request(spec, conditioning=("first_last_frame",)) == []
    problems = validate_video_request(spec, conditioning=("reference_images",))
    assert any("does not offer conditioning 'reference_images'" in p for p in problems)


def test_client_refuses_without_a_key(monkeypatch):
    from chopshop_flux.ltx import LtxClient, LtxError
    monkeypatch.delenv("LTX_API_KEY", raising=False)
    with pytest.raises(LtxError, match="LTX_API_KEY"):
        LtxClient().generate(prompt="p")


def test_video_generate_returns_a_file_for_the_registered_ltx_entry(live, monkeypatch):
    import chopshop_flux.server as server

    class Fake:
        def generate(self, **kwargs):
            return {"bytes": b"mp4-bytes", "job_id": "job-1",
                    "endpoint": "text-to-video"}

    monkeypatch.setattr(server, "LtxClient", Fake)
    status, body = _call(live, "/video_generate", {
        "model": "ltx-2-3-fast-720p", "prompt": "p", "duration_s": 5,
        "fps": 24, "aspect": "16:9", "resolution": "720p",
        "conditioning": ["img2vid"]})
    assert status == 200
    name = body["video"]["name"]
    assert name.endswith(".mp4")
    with urllib.request.urlopen(live + "/files/" + name) as resp:
        assert resp.read() == b"mp4-bytes"
