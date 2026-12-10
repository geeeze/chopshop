"""Stdlib-only client for the LTX API (issue #52, LTX-2.3 Fast).

The LTX API is asynchronous: POST to /v2/{endpoint} returns 202 with a job
id, GET /v2/{endpoint}/{id} is polled until status is ``completed``, and the
result carries a ``video_url`` to download. Image-to-video takes the first
frame as ``image_uri`` (a data URI or an HTTPS URL); text-to-video takes the
prompt alone.

Stdlib only (urllib, json, time, uuid) to match the rest of the package: the
service is deployed in a slim image and must not gain a heavy dependency for
one provider. The network is touched in exactly two seams (_post / _get) so
tests can stub them and exercise the whole contract with no network.

The model id is pinned to ``ltx-2-3-fast``: an image-bearing or otherwise
unpinned request must not ride ``latest``. Danger-zone/accuracy can change
between releases, so the entry names the release it was validated against.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import uuid

MODEL = "ltx-2-3-fast"
DEFAULT_BASE_URL = "https://api.ltx.io"
DEFAULT_TIMEOUT = 30.0
POLL_INTERVAL = 2.0
MAX_POLL_SECONDS = 600.0

# The API's resolution strings are width x height; the registry's are the
# size classes. Only the classes the LTX-2.3 Fast 720p entry declares are
# accepted here, and the aspect picks the orientation.
_RESOLUTIONS = {
    ("720p", "16:9"): "1280x720",
    ("720p", "9:16"): "720x1280",
}


class LtxError(Exception):
    """An LTX API failure: HTTP error, missing key, or an unexpected body."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class LtxClient:
    """Client for the LTX async video endpoints.

    Reads its key from the environment at construction time (via
    ``ltx_api_key``) so a test or a long-lived service can change the
    environment and get the new value without reloading the module.
    """

    def __init__(self, api_key: str | None = None,
                 base_url: str | None = None,
                 timeout: float | None = None):
        self.api_key = api_key if api_key is not None else ltx_api_key()
        self.base_url = (base_url if base_url is not None
                         else DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout if timeout is not None else DEFAULT_TIMEOUT

    # -- the network seams ---------------------------------------------------

    def _headers(self, *, signed: bool = False) -> dict:
        headers = {"Content-Type": "application/json",
                   "User-Agent": "chopshop-flux/1"}
        if not signed and self.api_key:
            headers["Authorization"] = "Bearer %s" % self.api_key
        return headers

    def _post_json(self, path: str, payload: dict) -> dict:
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path, data=data, method="POST",
            headers=self._headers())
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            raise LtxError(_error_message(body, exc.code), exc.code) from None
        except urllib.error.URLError as exc:
            raise LtxError("ltx: %s" % (exc.reason if hasattr(exc, "reason") else exc)) from None

    def _get_json(self, path: str) -> dict:
        request = urllib.request.Request(self.base_url + path,
                                        headers=self._headers())
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            raise LtxError(_error_message(body, exc.code), exc.code) from None
        except urllib.error.URLError as exc:
            raise LtxError("ltx: %s" % (exc.reason if hasattr(exc, "reason") else exc)) from None

    def _get_bytes(self, url: str) -> bytes:
        # The result URL is signed by the API; send the key too, but some
        # signed URLs reject it, so fall back once without the header.
        attempts = (self._headers(), {"User-Agent": "chopshop-flux/1"})
        last = None
        for headers in attempts:
            request = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return response.read()
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code != 401:
                    raise LtxError(_error_message(
                        exc.read().decode("utf-8", "replace"), exc.code),
                        exc.code) from None
            except urllib.error.URLError as exc:
                raise LtxError("ltx download: %s" % (
                    exc.reason if hasattr(exc, "reason") else exc)) from None
        raise LtxError("ltx download: unauthorized")

    # -- the contract ---------------------------------------------------------

    def generate(self, *, prompt: str, image: str | None = None,
                 last_image: str | None = None,
                 reference_images: list[str] | tuple[str, ...] | None = None,
                 duration_s: float | int | None = None,
                 resolution: str | None = None,
                 fps: int | None = None,
                 aspect: str | None = None) -> dict:
        """Submit one job and return its bytes plus a small provenance dict.

        ``last_image`` is the second frame for first/last conditioning; the
        LTX API names it ``last_frame_uri``. ``reference_images`` is refused:
        LTX-2.3 does not document reference-image input, and silently dropping
        references would change what is being judged. The caller records that
        as a caller error (the studio preflight and this check agree).

        Raises LtxError with the API's own message (or a transport description)
        on any failure; the caller records that in the job's spec rather than
        turning it into a generic timeout.
        """
        if not self.api_key:
            raise LtxError("LTX_API_KEY is not set; the LTX entry needs an API key")
        if not prompt or not prompt.strip():
            raise LtxError("prompt must be a non-empty string")
        if reference_images:
            raise LtxError(
                "ltx-2-3-fast does not accept reference images; it offers "
                "text, img2vid and first_last_frame only")
        if last_image and not image:
            raise LtxError("a last frame requires a first frame (image)")

        endpoint = "image-to-video" if (image or last_image) else "text-to-video"
        body: dict = {
            "prompt": prompt,
            "model": MODEL,
            "generate_audio": True,
        }
        if image:
            body["image_uri"] = image
        if last_image:
            body["last_frame_uri"] = last_image
        if duration_s is not None:
            body["duration"] = int(duration_s)
        if resolution is not None or aspect is not None:
            key = (resolution or "720p", aspect or "16:9")
            try:
                body["resolution"] = _RESOLUTIONS[key]
            except KeyError:
                raise LtxError(
                    "ltx: resolution %r / aspect %r is not offered by ltx-2-3-fast "
                    "(offers 720p 16:9 and 9:16)" % (resolution, aspect)) from None
        if fps is not None:
            body["fps"] = int(fps)

        submitted = self._post_json("/v2/" + endpoint, body)
        job_id = submitted.get("id")
        if not job_id:
            raise LtxError("ltx: submission returned no job id: %r" % (submitted,))

        deadline = time.monotonic() + MAX_POLL_SECONDS
        while True:
            status = self._get_json("/v2/%s/%s" % (endpoint, job_id))
            state = str(status.get("status", "")).lower()
            if state in ("completed", "succeeded", "done"):
                result = status.get("result") or {}
                url = result.get("video_url")
                if not url:
                    raise LtxError("ltx: job %s completed with no video_url: %r"
                                   % (job_id, status))
                body_bytes = self._get_bytes(url)
                returned = {
                    "bytes": body_bytes,
                    "job_id": job_id,
                    "endpoint": endpoint,
                    "model": MODEL,
                    "video_url": url,
                }
                # A provider that reports its own spend is recorded verbatim
                # when it does; the studio prefers this over price arithmetic
                # and labels the source. Nothing here invents a number when
                # the provider reports none.
                usage = status.get("usage") or result.get("usage") or {}
                reported = result.get("cost_usd") or usage.get("cost_usd") or usage.get("cost")
                if (isinstance(reported, (int, float))
                        and not isinstance(reported, bool) and reported >= 0):
                    returned["cost_usd"] = float(reported)
                    returned["cost_source"] = "provider reported"
                return returned
            if state in ("failed", "error", "content_filtered_error",
                         "insufficient_funds_error"):
                raise LtxError("ltx job %s failed: %s"
                               % (job_id, status.get("error") or status.get("failure_reason") or state))
            if time.monotonic() > deadline:
                raise LtxError("ltx: job %s did not complete within %ds"
                               % (job_id, int(MAX_POLL_SECONDS)))
            time.sleep(POLL_INTERVAL)


def ltx_api_key() -> str | None:
    import os
    key = os.environ.get("LTX_API_KEY")
    return key.strip() if key and key.strip() else None


def _error_message(body: str, status: int) -> str:
    """The API's own message, not a generic one: the sidecar must show why."""
    try:
        payload = json.loads(body)
    except ValueError:
        return "ltx HTTP %d: %s" % (status, body[:300])
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        return "ltx HTTP %d: %s" % (status, error.get("message") or error)
    if isinstance(error, str):
        return "ltx HTTP %d: %s" % (status, error)
    return "ltx HTTP %d: %s" % (status, body[:300])