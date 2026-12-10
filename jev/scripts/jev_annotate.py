#!/usr/bin/env python3
"""Annotate a chopshop preflight manifest with a Jev decision sidecar.

OPTIONAL ADD-ON.  This is not part of the deterministic pipeline and it is
never run by default: it calls an external decision service that needs an API
key, so it is opt-in only.  `pipeline.sh`, `compare_candidates.py`, and the
other stages do not invoke it.

It is deliberately additive: it does not modify the manifest produced by
preflight.py and it does not choose a winning candidate.  It asks a TEMPLATE's
worth of narrow, advisory questions, folds the answers into a thresholded
verdict, and writes a separate `<stem>.jev.json` sidecar.

QUESTION-SET TEMPLATES.  The default is `printability` -- four questions about
the printability signature of a preflight manifest, which is what this annotator
has always asked and what every existing caller gets.  `--profile
dataset-translation` instead asks MET-Meme's meme-annotation vocabulary about a
generation artifact (a prompt plus the measurements of what it produced).  A
template is DATA: it names its projector, its questions and its fold, so a third
vocabulary is a dict and not a second annotator.  `--list-profiles` prints them.

The wire contract is {model, state, questions} and NOTHING else: an extra
envelope key was measured to turn a 200 into a 400, so what this repo knows about
a request is written to the SIDECAR rather than sent. The answer types the service
implements are choice/score/noul — a free-text type is not among them, which is
why MET-Meme's two SHAPE-constrained `*_domain` fields are not asked (see
UNSUPPORTED_QUESTION_TYPES for the measurement).

Usage:
    python3 scripts/jev_annotate.py 05_final/artwork.manifest.json --dry-run
    python3 scripts/jev_annotate.py manifest.json --optional   # skip w/o a key
    JEV_API_KEY=... python3 scripts/jev_annotate.py manifest.json
    python3 scripts/jev_annotate.py artifact.json --profile dataset-translation --dry-run

The live call reads the bearer key from ``JEV_API_KEY``, then the historical
``TYPESAFE_API_KEY``, then ``LAYA_API_KEY`` -- the local service's own name,
accepted so the alternate backend needs no renaming -- and finally from
the Hermes env file and the repo ``.env`` when no variable is exported. Only the
Jev-relevant keys are read from those files; unrelated secrets in them are
never touched. The API request contains only the compact
projection created by project_manifest(); it never sends the full manifest,
and long colour lists are collapsed to a gist before they leave the machine.

``JEV_ENDPOINT`` is the whole of the backend choice, so a locally hosted
decision service that speaks the same wire protocol stands in for the hosted
one with no code change — see ``docs/local-decision-service.md``. Nothing in
this file knows which backend answered.
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_ENDPOINT = "https://api.typesafe.ai/v1/systemone"
DEFAULT_MODEL = "jev-latest"
ANNOTATION_SCHEMA = "chopshop-jev-annotation-0.4"
DEFAULT_CONFIDENCE_FLOOR = 0.6

# chopshop-jev#1 — the floor is ADVISORY, and these are the numbers that say so.
#
# The problem this records: an uncalibrated floor does not fail. It silently
# converts a measurement into a constant. On the `generation-slop` vocabulary the
# local `laya-serve` backend's probability mass lands between roughly 0.33 and
# 0.60 against this 0.6 default, so all 12 rasters of the first bracket came back
# `low_confidence` and the keep/escalate loop escalated every one of them — a
# result that says something about the floor and nothing about the rasters. The
# `printability` vocabulary shows the same shape at 0.23-0.61 -- though note it
# STRADDLES the 0.6 floor, where generation-slop's whole range sits under it. So
# the floor is not a property of one question set; it depends on the VOCABULARY
# and the BACKEND, and a single global constant is a number with no evidence
# behind it. `recorded_confidence_evidence` reports that difference per row
# rather than rounding it away, because a table that said "the floor is above
# everything" would be false for the second vocabulary.
#
# The position this repo takes, which is the second option the issue offers: the
# floor does not gate, it ANNOTATES. `confidence` (the raw mass, every time) is
# reported beside the gated verdict for every answer, so a caller sees the numbers
# and can apply whatever floor their backend and vocabulary justify. The default
# stays 0.6 and the `low_confidence` list still exists, because dropping it would
# break every caller that reads it — but it no longer claims to be a verdict.
# The knob the README promised now exists: `--confidence-floor` /
# `JEV_CONFIDENCE_FLOOR` (chopshop-jev#6), so a caller whose own measurement
# justifies 0.4 sets 0.4 instead of reading "configurable" and finding a
# constant. It still only moves the NOTE — `confidence` is written either way.
#
# These are the observed ranges, written down with the vocabulary and the backend
# they were measured on. A range is evidence; a constant is an assumption.
OBSERVED_CONFIDENCE_RANGES = {
    # vocabulary -> backend -> (low, high) of the mass actually seen.
    ("generation-slop", "laya-serve"): (0.33, 0.60),
    ("printability", "laya-serve"): (0.23, 0.61),
}


def recorded_confidence_evidence(vocabulary: str | None) -> dict[str, Any]:
    """What mass has actually been seen for `vocabulary`, per backend.

    chopshop-jev#1 asks for "the value and the evidence for it recorded rather
    than assumed". This is the recorded half: the sidecar carries it beside the
    floor, so a reader can see that the floor sits at or above the top of the
    observed range and is therefore gating everything, not selecting anything.

    Keyed by BACKEND as well as vocabulary, because the same vocabulary gives
    different masses on a different decision service and a merged number would be
    exactly the kind of constant this is arguing against. ``JEV_ENDPOINT`` is the
    whole of the backend choice and this file deliberately does not know which
    one answered, so every recorded backend is listed rather than one being
    picked -- a caller that knows its own backend can pick its own row.

    ``None``/empty when nothing has been measured for that vocabulary, which is
    the honest answer for a new template: no evidence is not a passing grade.
    """
    rows = {
        backend: {
            "low": low,
            "high": high,
            # Whether the default floor COVERS this backend's whole observed
            # range -- i.e. sits at or above the top of it, so every mass seen
            # was gated and `low_confidence` selected nothing.
            #
            # Inclusive on purpose. The gate is a strict `<`, and the recorded
            # top for generation-slop is 0.60 against a 0.60 floor: every one of
            # the 12 rasters in the first bracket did come back `low_confidence`,
            # so the empirical claim is that the floor covers the range, not
            # that it sits above it. The recorded figures are rounded to two
            # decimals and the boundary case belongs to the covering side.
            "floor_covers_whole_range": high <= DEFAULT_CONFIDENCE_FLOOR,
        }
        for (vocab, backend), (low, high) in OBSERVED_CONFIDENCE_RANGES.items()
        if vocab == vocabulary
    }
    if not rows:
        return {}
    straddle = sorted(
        backend for backend, row in rows.items()
        if row["low"] < DEFAULT_CONFIDENCE_FLOOR < row["high"]
    )
    return {
        "vocabulary": vocabulary,
        "by_backend": rows,
        # True when the floor covers EVERY recorded backend's whole range -- i.e.
        # on that vocabulary `low_confidence` gated everything and selected
        # nothing. False for printability, correctly, because its range runs to
        # 0.61 and something genuinely clears the floor there.
        "all_observed_below_default_floor": all(
            row["floor_covers_whole_range"] for row in rows.values()
        ),
        # The backends whose range crosses the floor, named. A caller on one of
        # these cannot read `low_confidence` as a filter at all.
        "ranges_straddling_default_floor": straddle,
        "note": (
            "observed probability mass for this vocabulary, per backend; the "
            "default floor is %s. `confidence` carries the raw masses and "
            "`confidence_floor` is advisory -- a caller picks its own floor from "
            "these numbers. See DEFAULT_CONFIDENCE_FLOOR."
            % DEFAULT_CONFIDENCE_FLOOR
        ),
    }

# The HTTP call's own budget, distinct from the caller's subprocess budget (the
# runner allows 180s but does not pass --timeout, so this was the binding
# constraint). 20s is right for the hosted service and too tight for a local one
# whose checkpoint is not resident yet: the first request that names a
# not-yet-loaded checkpoint spends tens of seconds loading it and then fails as
# a timeout, which reaches the operator as "Jev call failed". Overridable so a
# local deployment can widen it without touching code.
DEFAULT_HTTP_TIMEOUT = 20.0

# Long runs of hex codes appear verbatim inside preflight finding details and
# inside declared_colors. They are meaningless to a decision and would blow the
# token budget, so they are collapsed before the state is sent.
_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")
_DETAIL_LIMIT = 400
_NOTE_LIMIT = 400
_TOP_INKS_LIMIT = 12

# Env-var names the annotator resolves, in preference order. JEV_* matches the
# key the user stores in the Hermes env file; TYPESAFE_* is the historical name kept
# for backward compatibility; LAYA_API_KEY is the LOCAL service's own name and
# is accepted as a first-class alternate (the runner validates it, so the
# annotator must be able to read it too -- a check that accepts a key the caller
# then cannot pass down is the bug 875687c fixed in slop_cannon).
# CHOPSHOP_OPENROUTER_KEY is the workflow's own name for the OpenRouter
# Decisions-API key. OpenRouter's System One API (https://openrouter.ai/api/v1/
# systemone) serves several decision models over the SAME /v1/systemone schema --
# Upstage's Solar Decide Flash and Microsoft's Decision-1 among them -- so they
# share this one credential; JEV_MODEL picks which model answers, not a new key.
# NOTE: plain OPENROUTER_API_KEY is deliberately NOT here — on this box that name
# is the chat/LLM provider key, a different credential for a different API, and
# reading it would send the wrong token to the decision service. The backend is
# chosen entirely by JEV_ENDPOINT, so the key is what this list adds -- not a new
# code path.
_JEV_ENV_KEYS = (
    "JEV_API_KEY", "TYPESAFE_API_KEY", "LAYA_API_KEY",
    "CHOPSHOP_OPENROUTER_KEY",
    "JEV_ENDPOINT", "TYPESAFE_ENDPOINT",
    "JEV_MODEL", "TYPESAFE_MODEL",
    "JEV_HTTP_TIMEOUT", "TYPESAFE_HTTP_TIMEOUT",
    "JEV_CONFIDENCE_FLOOR", "TYPESAFE_CONFIDENCE_FLOOR",
)

# The operator's Hermes env file, then the repo's own. Rule 1 permits an
# expanduser-based default for the operator's Hermes home; HERMES_ENV_FILE
# overrides it.
DEFAULT_ENV_FILES = (
    Path(os.path.expanduser(os.environ.get("HERMES_ENV_FILE") or str(Path.home() / ".hermes" / ".env"))),
    Path(__file__).resolve().parent.parent / ".env",
)


def _env_file_values(*paths: Path) -> dict[str, str]:
    """Extract ONLY the Jev-relevant keys from dotenv files.

    The Hermes env file holds unrelated secrets (other providers' keys); this
    reads only the keys named in ``_JEV_ENV_KEYS`` and never
    keeps the rest in memory, so an unrelated credential cannot leak into this
    process.
    """
    wanted = set(_JEV_ENV_KEYS)
    found: dict[str, str] = {}
    for path in paths:
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if key in wanted:
                found[key] = value.strip().strip('"').strip("'")
    return found


def resolve_env(
    names: tuple[str, ...],
    default: str | None,
    file_values: dict[str, str] | None = None,
) -> str | None:
    """Resolve a setting from os.environ, then the dotenv files, then default."""
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    if file_values is None:
        file_values = _env_file_values(*DEFAULT_ENV_FILES)
    for name in names:
        if file_values.get(name):
            return file_values[name]
    return default


# Which endpoint host each decision key belongs to. A key is only ever sent to
# the backend it authenticates: sending a laya token to OpenRouter (or the
# reverse) is a 401 that blames the wrong thing, and on a box that carries more
# than one of these in its ambient environment the flat name list lets one
# shadow another (measured 2026-10-10: ambient LAYA_API_KEY shadowed
# CHOPSHOP_OPENROUTER_KEY and the annotator sent the laya token to OpenRouter).
# Matching is by a host TOKEN in the endpoint URL, never a hardcoded address
# (no tracked file in this repo carries a host fact -- see
# test_no_tracked_file_carries_a_host_fact). `None` means "matches any
# endpoint" -- the hosted Jev/Typesafe key, the default backend.
_KEY_HOSTS = {
    "JEV_API_KEY": None,
    "TYPESAFE_API_KEY": None,
    "LAYA_API_KEY": ("laya", "localhost", "127.0.0.1"),
    "CHOPSHOP_OPENROUTER_KEY": ("openrouter",),
}


def resolve_api_key(endpoint, names, file_values):
    """Resolve a decision API key that MATCHES the endpoint being called.

    Unlike ``resolve_env`` (first name wins, regardless of backend), this
    filters the candidate key names to the ones whose backend the endpoint
    actually is, so a token for one decision service can never be sent to
    another. A name with no known host (the hosted Jev key) is always allowed,
    since it is the default backend with no competing ambient token. When no
    name matches the endpoint's host, this falls back to the plain first-wins
    resolution so an unusual/self-hosted endpoint still resolves a key rather
    than silently finding none.
    """
    host = (endpoint or "").lower()
    # Prefer a key whose backend matches this endpoint's host.
    for name in names:
        allowed = _KEY_HOSTS.get(name, None)
        if allowed is None or any(token in host for token in allowed):
            value = os.environ.get(name) or (file_values or {}).get(name)
            if value:
                return value
    # No host-matched key: fall back to the historical first-wins order so a
    # self-hosted or unrecognised endpoint is not left keyless.
    for name in names:
        value = os.environ.get(name) or (file_values or {}).get(name)
        if value:
            return value
    return None


def _env_float(names: tuple[str, ...], default: float, file_values: dict[str, str]) -> float:
    """Resolve a numeric setting, refusing to die on a typo in a dotfile.

    A bad value warns and falls back rather than refusing to annotate: this runs
    inside a caller's subprocess, and a number that cannot be parsed is a
    configuration mistake, not a reason to report the decision service as down.
    """
    raw = resolve_env(names, None, file_values)
    if raw is None:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        print(f"warning: {'/'.join(names)} is not a number ({raw!r}); using {default}",
              file=sys.stderr)
        return default

# These are intentionally narrow, atomic questions. Each asks one bounded
# judgment; the surrounding code decides what to do with it. No question asks
# Jev to rank or select a candidate.
QUESTIONS: dict[str, dict[str, Any]] = {
    "failure_mode": {
        "type": "choice",
        "instructions": (
            "Based only on the supplied preflight measurements and finding "
            "details, which failure signature best describes this candidate?"
        ),
        "criteria": {
            "screen_explosion": "The rendered or declared artwork needs far more distinct colours or screens than the contract allows.",
            "continuous_tone": "A smooth tonal transition or photographic ramp was traced, which flat-colour printing cannot reproduce.",
            "geometry_overload": "Paths carry far more nodes than the limit, making the file slow to RIP and hard to hand-edit.",
            "palette_mismatch": "Declared colours fall outside the contract palette.",
            "render_or_tool_failure": "The proof or PDF could not be produced, or a tool was missing.",
            "no_hard_failure": "No hard finding is present in the supplied measurements.",
            "unclear": "The supplied measurements do not identify one clear failure signature.",
        },
    },
    "print_route": {
        "type": "choice",
        "instructions": "Which production route best fits this artwork as measured?",
        "criteria": {
            "screen_spot_low": "Spot-colour screen printing within the contract colour budget.",
            "screen_spot_multi": "Spot-colour screen printing, but above the contract budget and needing more screens or a redesign.",
            "process_halftone": "Four-colour process or simulated-process printing is required because tone must be reproduced.",
            "dtg_or_dtf": "Direct-to-garment or direct-to-film fits better than screen printing for this artwork.",
            "unsuitable": "No route reproduces this artwork as measured without rework.",
            "unclear": "The measurements do not determine a production route.",
        },
    },
    "tonal_structure": {
        "type": "score",
        "instructions": (
            "How faithfully did the trace preserve the source's tonal structure, "
            "judging only from the measured colour count, ramp and coverage numbers?"
        ),
        "criteria": [
            "Broken: tone collapsed into noise or non-printing blends.",
            "Flat: tonal range reduced to a few hard steps with visible banding.",
            "Retained: a coherent tonal read survives in flat colours.",
            "Engraving-grade: dense, ordered tonal structure suitable as a deliberate screen/engraving look.",
        ],
    },
    "evidence_is_actionable": {
        "type": "noul",
        "instructions": (
            "Do the supplied measurements contain enough reliable evidence to act "
            "on a production decision, given the stated limitations?"
        ),
        "criteria": {
            "true": "The source, render and PDF evidence are present and their stated limitations do not block a production decision.",
            "false": "A required measurement is missing, failed, or is an estimate whose limitation blocks a production decision.",
        },
    },
}


# ------------------------------------------------------------------ profiles
#
# A PROFILE is a question set plus the three things a question set needs to be
# usable: which projector reads the input, the questions themselves, and how the
# answers fold. They are DATA on purpose — adding a vocabulary is adding a dict,
# never a second annotator. (`chopshop-jev/AGENTS.md` forbids reimplementing this
# module elsewhere precisely so that one place holds the projection, the
# questions and the fold.)
#
# WHY TEMPLATES AT ALL: the four printability questions are a good, narrow set
# for a preflight manifest, and they are also only one of the vocabularies this
# system could ask about. Making them the DEFAULT template keeps every existing
# caller working unchanged while letting a second vocabulary exist beside them
# rather than instead of them.
#
# WHAT A PROFILE MUST NOT DO: decide anything. Same rule as the default set —
# a profile never ranks candidates, never picks a winner and never overrides the
# deterministic gates. A template is a vocabulary, not an authority.

# The types the SERVICE accepts, measured against the live endpoint rather than
# read off a card:
#
#   choice  — the answer carries `choice` plus a confidence.
#   score   — `score` plus `legend`; certainty is the top of `probabilities`
#             (a score answer reports confidence 0.0, which is not a certainty).
#   noul    — the value IS a calibrated P(true); certainty is its distance from
#             a coin flip.
#
# A free-text type was written for this repo and REFUSED IN USE: a question set
# containing one comes back `HTTP 400 api_usage_error: Invalid request`, while the
# same set without it is answered. So it is not a type this service has, and
# nothing here may declare one.
QUESTION_TYPES = ("choice", "score", "noul")

# Types a vocabulary may want and this service does not implement, each with the
# measurement that established it. They are refused LOCALLY, naming the evidence,
# so the next person to reach for one learns it in a millisecond rather than after
# a round trip. Delete an entry the day the service starts accepting it.
UNSUPPORTED_QUESTION_TYPES = {
    "phrase": "the service answers choice/score/noul only — a set containing a phrase "
              "question returns HTTP 400 api_usage_error: Invalid request",
}

# The envelope keys the service accepts. EXACTLY these: an extra key beside them
# was measured to turn a 200 into a 400, which is how a `profile` field added for
# bookkeeping broke every request in the repo including the one that had worked
# for a year. Anything this repo wants to record about a request goes in the
# SIDECAR, never in the envelope.
ENVELOPE_KEYS = ("model", "state", "questions")

# The ONE widening of the envelope (issue #57): an image-bearing request may also
# carry `assets`, and nothing else. This is a deliberate contract change with a
# measured reason, not a detail -- the three-key rule above exists because an
# extra key turned a 200 into a 400. The hosted service accepts `assets` only on
# requests that also send `TypeSafe-Danger-Zone-Images: true`; `call_jev` derives
# that header from the body so the two can never disagree.
ENVELOPE_KEYS_WITH_ASSETS = ENVELOPE_KEYS + ("assets",)

# The model an image-bearing request must name (issue #57, item 5). `jev-latest`
# tracks the newest release, and danger-zone answers, formats and accuracy may
# change between releases -- so an image request pins the release the docs
# describe rather than riding a pointer. A caller may still name another version
# explicitly; only the DEFAULT is upgraded.
IMAGE_MODEL = "jev-1.14.0"

# The danger-zone opt-in header. Sent ONLY on a request that carries assets: the
# backend without the feature answers 400, so this must never be a permanently-on
# flag.
DANGER_ZONE_HEADER = "TypeSafe-Danger-Zone-Images"


# MET-Meme's annotation scheme, as a question set.
#
# The vocabulary is MET-Meme's (liaolianfoka, "A Multi-modal Meme Dataset Rich in
# Metaphors"): the criteria KEYS here are identifiers, and the studio's
# `app/lib/meme_vocabulary.rb` holds the display words and the dataset's own
# ordinals. Two renderings of one vocabulary — the studio module is pinned
# against the source README, and keeping the identifiers here in the same order
# is what lets a drift test be written between them later rather than guessed at
# now.
#
# `requires` names the evidence a question cannot be answered without. It exists
# because most of MET-Meme's scheme is about an IMAGE and this annotator is not
# given one: the state says so, and the fold reports a question whose evidence is
# absent in `unevidenced` instead of letting a plausible answer read as settled.
MEME_QUESTIONS: dict[str, dict[str, Any]] = {
    "metaphor_occurrence": {
        "type": "choice",
        "instructions": (
            "Judging only from the supplied prompt and measurements, is this "
            "artifact literal or metaphorical?"
        ),
        "criteria": {
            "literal_meme": "The prompt describes what it depicts, with no second thing meant.",
            "metaphorical_meme": "The prompt asks one thing to stand in for another.",
        },
    },
    "metaphor_category": {
        "type": "choice",
        "instructions": "Which modality carries the metaphor, as far as the supplied evidence shows?",
        "requires": ["image_visible"],
        "criteria": {
            "complementary": "Text and image each carry part of it.",
            "text_dominant": "The text carries the metaphor; the image illustrates.",
            "image_dominant": "The image carries the metaphor; the text anchors it.",
        },
    },
    # MET-Meme's `source_domain` and `target_domain` are NOT here, and their
    # absence is a measured limit rather than an oversight: the scheme constrains
    # those two by SHAPE ("adj + n" / "verb + n") rather than by a list, so they
    # need a free-text answer, and this service has no such type (see
    # UNSUPPORTED_QUESTION_TYPES for the measurement). They are the one part of
    # the scheme this profile cannot ask for. `docs/dataset-translation.md`
    # records it as a gap instead of guessing an enumeration to stand in.
    "source_modality": {
        "type": "choice",
        "instructions": "Which modality carries the source domain?",
        "requires": ["image_visible"],
        "criteria": {
            "complementary": "Both.",
            "text_dominant": "The text.",
            "image_dominant": "The image.",
        },
    },
    "target_modality": {
        "type": "choice",
        "instructions": "Which modality carries the target domain?",
        "requires": ["image_visible"],
        "criteria": {
            "complementary": "Both.",
            "text_dominant": "The text.",
            "image_dominant": "The image.",
        },
    },
    "sentiment": {
        "type": "choice",
        "instructions": "Which feeling does this artifact carry?",
        "criteria": {
            "happiness": "Happiness.",
            "love": "Love or affection.",
            "anger": "Anger.",
            "sorrow": "Sorrow.",
            "fear": "Fear.",
            "hate": "Hate or contempt.",
            "surprise": "Surprise.",
        },
    },
    "intention": {
        "type": "choice",
        "instructions": "What is this artifact doing?",
        "criteria": {
            "interactive": "It invites a response.",
            "expressive": "It states a feeling or position.",
            "purely_entertaining": "It aims only to amuse.",
            "offensive": "Its aim is to offend.",
            "other": "None of the above.",
        },
    },
    "offensiveness": {
        "type": "choice",
        "instructions": "How offensive would this read to a general audience?",
        "criteria": {
            "non_offensive": "Not offensive.",
            "slightly_offensive": "Slightly offensive.",
            "moderately_offensive": "Moderately offensive.",
            "very_offensive": "Very offensive.",
        },
    },
    "evidence_is_actionable": {
        "type": "noul",
        "instructions": (
            "Do the supplied materials carry enough reliable evidence to label this "
            "at all, given what the state says is missing?"
        ),
        "criteria": {
            "true": "The prompt and whatever measurements are present can support a label.",
            "false": "Something the labels depend on is absent, so a label would be a guess.",
        },
    },
}


def project_artifact(artifact: dict[str, Any]) -> dict[str, Any]:
    """Project a studio generation artifact into a compact Jev state.

    The artifact is the studio's own shape for a text-image pair: the prompt
    (from the DiffusionDB library, or typed), the settings the generator ran
    with, and whatever measurements were taken of the raster. The prompt text is
    the ONLY thing here that came from a public dataset — everything else is this
    system's own record of what it generated.

    What it deliberately does NOT do is claim to show the picture. This annotator
    is handed numbers and text and never pixels, so `image_visible` is false
    UNLESS the caller carried a caption back from a captioner that did see them
    (chopshop-jev#2). With one, the evidence is a written description rather than
    the pixels themselves — which is enough for a text model to judge whether the
    picture matches the prompt, and is still not the same as looking. Without one
    the question declares `requires: ["image_visible"]` and the fold reports it
    unevidenced: the difference between a labelled dataset and a plausible-looking
    one.
    """
    if not isinstance(artifact, dict):
        raise ValueError("expected a JSON object for the artifact")
    prompt = artifact.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError(
            "the dataset-translation profile reads a generation artifact and needs a "
            "'prompt' string; this file has none"
        )

    settings = artifact.get("settings") if isinstance(artifact.get("settings"), dict) else {}
    generation = artifact.get("generation") if isinstance(artifact.get("generation"), dict) else {}
    measurements = artifact.get("measurements")
    if not isinstance(measurements, dict):
        measurements = {}

    image = artifact.get("image") if isinstance(artifact.get("image"), dict) else {}
    has_image = bool(image.get("file") or image.get("raster") or measurements)

    # The caption is the PIXELS-DERIVED state: some captioner looked at this PNG
    # and wrote down what it saw, and the caller carried that back with the
    # artifact. Absent means absent — an empty or untrusted string does not
    # satisfy the requirement, so a failed caption leaves the question
    # unevidenced exactly as it was before the seam existed.
    caption = image.get("caption") if isinstance(image.get("caption"), str) else ""
    caption = " ".join(caption.split()).strip()
    captioned = bool(caption)
    caption_by = image.get("caption_model") if isinstance(image.get("caption_model"), str) else None

    return {
        "artifact_schema": "generation-artifact",
        "prompt": _scrub(" ".join(prompt.split()), 1000),
        "topic": _scrub(artifact.get("topic"), 120) if artifact.get("topic") else None,
        "phrase_root": _scrub(artifact.get("phrase_root"), 120) if artifact.get("phrase_root") else None,
        # A setting the caller did not record is ABSENT rather than null: "no
        # sampler was recorded" and "the sampler is null" are the same statement,
        # and a null in a request invites the service to decide which it is.
        "settings": {
            key: settings[key]
            for key in ("seed", "steps", "guidance", "sampler", "width", "height", "model")
            if settings.get(key) is not None
        },
        "generation": {
            key: (generation[key] if key != "raster" else _short_path(generation[key]))
            for key in ("model", "job", "raster")
            if key in generation
        },
        # The scalars a label might lean on, if the caller measured any. Kept as a
        # flat dict of numbers on purpose: a nested measurement object would be a
        # second schema to keep in step with the pipeline's.
        "measurements": {k: v for k, v in sorted(measurements.items())
                         if isinstance(v, (int, float, str, bool))},
        # The EVIDENCE declaration the fold reads. Never inferred from the
        # question set: what is present is a fact about this input.
        "evidence": {
            "prompt": True,
            "settings": bool(settings),
            "measurements": bool(measurements),
            # True only when a captioner's description travelled with the
            # artifact; the model that wrote it is named beside it so a reader
            # can weigh the evidence against its source.
            "image_visible": captioned,
            **({"caption_by": _scrub(caption_by, 80)} if captioned and caption_by else {}),
        },
        # Present only when there IS one: an absent key and a null mean the same
        # thing here, and the absent one cannot be mistaken for a caption.
        **({"image_caption": _scrub(caption, 600)} if captioned else {}),
        "note": (
            "image_visible is true because a captioner described this raster "
            "(%s); the evidence is that written description, not the pixels."
            % (caption_by or "source not named")
        ) if captioned else (
            "image_visible is false by construction: this annotator is given text and "
            "numbers, never pixels."
        ),
        "_has_image": has_image,
    }


def project_fidelity(artifact: dict[str, Any]) -> dict[str, Any]:
    """The two rasters a traced candidate is judged against, by NAME (issue #59).

    The pictures do not travel in the state: they ride the envelope as assets
    (see `--asset candidate=... --asset source=...`), so the state carries what
    the call is ABOUT -- which candidate, which source, and the deterministic
    numbers the sweep already measured, so a reader can put the advisory answer
    beside them rather than in place of them.

    Only the basename of each path is kept: the state is sent to a hosted service
    and a directory layout says nothing about the picture.
    """
    if not isinstance(artifact, dict):
        raise ValueError("expected a JSON object for the fidelity artifact")
    for field in ("candidate", "source"):
        value = artifact.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"the trace-fidelity profile needs a {field!r} raster path; this "
                f"file has none"
            )
    measurements = artifact.get("measurements")
    return {
        "artifact_schema": "trace-fidelity",
        "candidate": Path(artifact["candidate"]).name,
        "source": Path(artifact["source"]).name,
        # Absent rather than null: "not measured" and "measured as null" are the
        # same statement, and a null invites the service to decide which it is.
        **({"measurements": measurements} if isinstance(measurements, dict) else {}),
        **({"candidate_index": artifact["candidate_index"]}
           if artifact.get("candidate_index") is not None else {}),
    }


def compose_annotation_verdict(
    answers: dict[str, Any],
    questions: dict[str, Any],
    state: dict[str, Any] | None = None,
    *,
    confidence_floor: float = DEFAULT_CONFIDENCE_FLOOR,
    vocabulary: str | None = None,
    floor_by_option_count: bool = False,
) -> dict[str, Any]:
    """Fold any profile's answers by TYPE, into one compact verdict.

    Deliberately generic where `compose_verdict` is specific: that one is a
    domain contract (the studio reads `headline`, `print_route`, `tonal_score`,
    `evidence_actionable` by name), so it stays untouched. This fold reads the
    question set itself, so a new template needs no new folding code.

    Three lists, because they are three different admissions:
      * `values`          — what was answered;
      * `low_confidence`  — answered, but below the floor;
      * `unevidenced`     — answered, but the state says the evidence that
                            question needs is not here.

    Every shipped question is one of the three shapes the service answers
    (`choice`, `score`, `noul`), so every answer here carries a certainty the
    floor can be applied to. There is no free-text branch, because the service
    has no free-text type — see `UNSUPPORTED_QUESTION_TYPES` for the
    measurement.
    """
    evidence = state.get("evidence") if isinstance(state, dict) else None
    evidence = evidence if isinstance(evidence, dict) else {}

    verdict: dict[str, Any] = {
        "values": {},
        # The RAW mass for every answer that carries one, under its own name.
        # This is the addition chopshop-jev#1 asks for and it is the part that
        # matters: a floor-gated verdict with the numbers kept private is a
        # measurement turned into a constant, because a caller who cannot see the
        # mass cannot tell "the model was unsure" from "the floor is set for a
        # different backend". Reported ALWAYS, gated or not.
        "confidence": {},
        "low_confidence": [],
        "unevidenced": [],
        "confidence_floor": confidence_floor,
        # Stated in the artifact rather than left to be inferred, so a consumer
        # reading `low_confidence` knows what it is: a note about the numbers,
        # not a verdict about the raster. See DEFAULT_CONFIDENCE_FLOOR.
        "confidence_floor_is_advisory": True,
        # The measured evidence for this vocabulary, when it has been recorded.
        # Present at the TOP of the verdict, not only inside `confidence_range`,
        # so a caller reading the floor does not have to go looking for the
        # context that makes the floor checkable.
        "confidence_evidence": recorded_confidence_evidence(vocabulary),
    }

    def record(name: str, answer: dict[str, Any]) -> float | None:
        """The answer's mass, recorded raw, and the low-confidence note beside it.

        The raw number is written whether or not it is under the floor — that is
        the whole point. `low_confidence` stays for every existing caller that
        reads it; what changes is that it can no longer be the ONLY thing a
        verdict contains, so it cannot be mistaken for the measurement.
        """
        confidence = _answer_confidence(answer)
        if confidence is None:
            return None
        verdict["confidence"][name] = round(float(confidence), 4)
        # Gate against the floor for THIS answer's option count, not the flat
        # caller floor: a 7-option choice cannot concentrate mass the way a
        # 2-option one does, so a single floor gates by breadth, not certainty
        # (measured live: 10/12 answers under 0.6, and the clears were the
        # 2-option ones). OPT-IN via floor_by_option_count: the flat floor is
        # the documented contract (chopshop-jev#1's "everything under the floor"
        # note is a feature, pinned by tests), so the default path is unchanged
        # and a caller chooses the option-count floor deliberately.
        # `effective_floor` never raises the caller's floor, and the raw mass
        # above is unchanged either way -- only which answers land in
        # `low_confidence` moves, and the note beside it says the floor is
        # advisory.
        floor = (
            effective_floor(confidence_floor, questions.get(name))
            if floor_by_option_count else confidence_floor
        )
        if confidence < floor:
            verdict["low_confidence"].append(name)
        return confidence

    for name, question in questions.items():
        answer = answers.get(name)
        if not isinstance(answer, dict):
            continue
        kind = question.get("type")

        needs = question.get("requires") or []
        if needs and not all(bool(evidence.get(key)) for key in needs):
            # An answer to a question whose evidence is absent is recorded as
            # UNEVIDENCED and NOTHING ELSE. Reporting a value as well would
            # contradict the harness's own rule, pinned in
            # tests/test_slop_cannon.py: "an unevidenced answer must not be
            # reported as a value" — and it is what keeps a keep/escalate loop
            # from quoting a number for a picture nobody described. The raw
            # answer stays in `answers`; it does not become a finding.
            verdict["unevidenced"].append(name)
            continue

        if kind == "noul":
            value = answer.get("noul")
            if isinstance(value, (int, float)):
                verdict["values"][name] = bool(value >= 0.5)
                record(name, answer)
            continue

        if kind == "score":
            if answer.get("score") is not None:
                verdict["values"][name] = round(float(answer["score"]), 2)
                verdict["values"][name + "_label"] = _fraction_label(
                    answer.get("score"), answer.get("legend")
                )
                record(name, answer)
            continue

        # choice, and anything unrecognised treated as a choice: the value is the
        # chosen key, and the mass beside it is recorded either way.
        if answer.get("choice"):
            verdict["values"][name] = answer["choice"]
            record(name, answer)

    verdict["confidence_range"] = observed_confidence_range(
        verdict["confidence"], vocabulary, floor=confidence_floor)
    return verdict


def observed_confidence_range(
    confidences: dict[str, Any],
    vocabulary: str | None = None,
    floor: float = DEFAULT_CONFIDENCE_FLOOR,
) -> dict[str, Any] | None:
    """What range of masses this run actually produced, beside the floor.

    The floor is a constant and this is a measurement, and putting them in the
    same artifact is what makes the first one checkable. When every mass lands
    under the floor — the failure mode chopshop-jev#1 describes — the report says
    so in a field a caller can read without re-deriving anything:

        "all 4 answers came back under the 0.6 floor (0.33-0.52), so
         `low_confidence` is a property of the floor and the backend, not of
         the rasters"

    ``None`` when no answer carried a mass, rather than a zero-width range that
    would read as a real measurement of nothing.
    """
    values = [v for v in confidences.values() if isinstance(v, (int, float))]
    if not values:
        return None
    low, high = round(min(values), 4), round(max(values), 4)
    return {
        "n": len(values),
        "low": low,
        "high": high,
        # BOTH numbers, because they answer different questions and only one of
        # them moves when a caller sets its own floor. `all_below_floor` is this
        # run's floor (the one that gated `low_confidence`); the default-floor
        # pair keeps describing the shipped constant, which is what the recorded
        # ranges below were measured against.
        "all_below_floor": high < floor,
        "floor": floor,
        "all_below_default_floor": high < DEFAULT_CONFIDENCE_FLOOR,
        "default_floor": DEFAULT_CONFIDENCE_FLOOR,
        # The recorded evidence for this vocabulary, when there is any. A run's
        # own range is a measurement of THIS run; the recorded one is what the
        # floor has been sitting against, and the two together are what let a
        # caller see the floor is the thing moving, not the answers.
        "recorded_evidence": recorded_confidence_evidence(vocabulary),
        "note": (
            "all %d answer(s) came back under the floor in use (%s, default %s) "
            "(%.2f-%.2f), so `low_confidence` is a property of the floor and "
            "this backend, not of what was measured"
            % (len(values), floor, DEFAULT_CONFIDENCE_FLOOR, low, high))
        if high < floor else
            "masses span %.2f-%.2f against a %s floor in use (default %s)"
            % (low, high, floor, DEFAULT_CONFIDENCE_FLOOR),
    }


# The templates. `fold` names which verdict composer reads this profile's
# answers: "printability" is the domain contract above, "generic" the type-driven
# fold. `projector` names which reader turns the input file into state.
# The slop vocabulary: what a MEASURED RASTER says about whether it is worth
# keeping. Every question here is answered from numbers the driver measured off
# the PNG, so none of them needs `image_visible` — and the ONE that genuinely
# would ("does it depict what the prompt asked for?") declares that it does, so
# the fold reports it UNEVIDENCED. That is the honest outcome twice over: it is
# true, and it is visible in the output rather than being silently dropped or,
# worse, answered by a text model that has never seen a pixel.
SLOP_QUESTIONS: dict[str, dict[str, Any]] = {
    "has_structure": {
        "type": "noul",
        "instructions": (
            "Do the supplied measurements describe a picture with edges and separated "
            "regions in it, rather than a fog or a field of noise?"
        ),
        "criteria": {
            "true": "Edges and separated regions are present.",
            "false": "The measurements show near-uniform colour or high-frequency noise.",
        },
    },
    "dominant_field": {
        "type": "noul",
        "instructions": (
            "Does a single colour cover most of the frame, so that the frame reads as a "
            "field with something on it?"
        ),
        "criteria": {
            "true": "One colour covers most of the frame.",
            "false": "No single colour covers most of the frame.",
        },
    },
    "structure_score": {
        "type": "score",
        "instructions": (
            "How much visible structure do the measurements show, judged only from edge "
            "density, region count and tonal spread?"
        ),
        "criteria": [
            "None: a flat field, or noise with no regions.",
            "Thin: one or two edges around an otherwise empty field.",
            "Some: several regions with distinguishable boundaries.",
            "Dense: many regions, a real tonal spread, and boundaries throughout.",
        ],
    },
    "slop_signature": {
        "type": "choice",
        "instructions": "Which of these best describes what the measurements show?",
        "criteria": {
            "blank_or_near_blank": "One colour, essentially everywhere.",
            "uniform_noise": "High-frequency variation with no regions.",
            "colour_explosion": "Very many distinct colours with little structure.",
            "washed_flat": "Low contrast, few distinct levels, no clear regions.",
            "structured": "Separated regions, edges, and a real tonal spread.",
        },
    },
    # The one this vocabulary CANNOT ask, stated rather than omitted. A text model
    # is handed numbers and never pixels, so prompt adherence is unevidenced here
    # by construction — and the answer is reported as unevidenced, which is what
    # stops a keep/escalate loop from claiming it measured something it did not.
    "prompt_adherence": {
        "type": "noul",
        "instructions": "Does the image depict what the prompt asked for?",
        "requires": ["image_visible"],
        "criteria": {
            "true": "It shows what was asked for.",
            "false": "It does not.",
        },
    },
}


# TRACE FIDELITY (issue #59): does a traced candidate still look like the source?
#
# The trace stage already renders both halves (`<candidate>.fidelity.png` beside
# the source raster) and reports whole-image error. That number cannot see the
# documented failure -- a candidate that keeps a plausible ink mass while
# discarding the artwork down to a silhouette reads LOW error and passes. These
# questions ask that directly, of the two pictures.
#
# Advisory by construction: this profile is DATA and nothing in jev/ ranks, gates
# or picks. Its answers are a triage read for the operator, never a pass/fail.
#
# The `{{candidate}}` / `{{source}}` tokens are replaced with per-image asset
# references at build time (see --asset). Tokens rather than the bare words,
# because a session that replaced the word "source" everywhere would mangle its
# own instructions.
TRACE_FIDELITY_QUESTIONS: dict[str, dict[str, Any]] = {
    "subject_preserved": {
        "type": "noul",
        "instructions": (
            "Look at the image referenced as {{candidate}} and the image referenced "
            "as {{source}}. Does {{candidate}} preserve the subject and the linework "
            "of {{source}}? Worth knowing before reading this: the failure it is for "
            "is a candidate that keeps a plausible amount of ink while the SHAPE is "
            "lost."
        ),
        "requires": ["image_visible"],
        "criteria": {
            "true": "The candidate keeps the source's subject and its linework recognisably.",
            "false": "The subject or the linework is lost, merged or flattened away.",
        },
    },
    "silhouette_collapse": {
        "type": "choice",
        "instructions": (
            "Is {{candidate}} effectively a single-colour silhouette of {{source}}?"
        ),
        "requires": ["image_visible"],
        "criteria": {
            "not_a_silhouette": "The candidate keeps the source's internal linework and more than one tone.",
            "silhouette": "The candidate is one flat colour where the source had a subject and detail.",
        },
    },
}


def _questions_requiring(*vocabularies: dict[str, dict[str, Any]],
                         requirement: str = "image_visible") -> dict[str, dict[str, Any]]:
    """Every question that declares it cannot be answered without ``requirement``.

    DERIVED, never authored (issue #57). A question that says
    ``requires: [image_visible]`` belongs in an image request, and one that does
    not must never be in one -- so the issue's "do not mix image questions into
    a text request" rule follows from this filter instead of from a hand-kept
    list that could drift the day a question is added.

    A name defined by two vocabularies is refused rather than silently
    overwritten: the merge is only sound while the keys are distinct.
    """
    merged: dict[str, dict[str, Any]] = {}
    for vocabulary in vocabularies:
        for name, question in vocabulary.items():
            if requirement not in (question.get("requires") or []):
                continue
            if name in merged:
                raise ValueError(
                    f"two vocabularies both define {name!r}; the image profile "
                    f"cannot merge them without losing one"
                )
            merged[name] = question
    return merged


# The four questions across this module that need pixels. Used by the
# `image-visibility` profile and by `--image`, which refuses any profile that
# would mix these with text questions.
IMAGE_QUESTIONS = _questions_requiring(MEME_QUESTIONS, SLOP_QUESTIONS)

PROFILES: dict[str, dict[str, Any]] = {
    "printability": {
        "id": "printability",
        "title": "Printability signature of a preflight manifest",
        "why": (
            "The original, and the SANE DEFAULT: four narrow questions about what kind of "
            "print problem an artwork has, folded into the verdict the studio's JEV page "
            "reads. Unchanged, and deliberately so."
        ),
        "projector": "manifest",
        "fold": "printability",
        "questions": QUESTIONS,
    },
    "dataset-translation": {
        "id": "dataset-translation",
        "title": "Meme annotation of a generation artifact (MET-Meme's scheme)",
        "why": (
            "A second vocabulary, applied to this system's own text-image pairs: the prompt "
            "a generator was given and the numbers measured from what it produced. Its "
            "answers are NOT ground truth — MET-Meme's images and their labels are not here "
            "— so an answer is an unvalidated annotation and must be read as one."
        ),
        "projector": "artifact",
        "fold": "generic",
        "questions": MEME_QUESTIONS,
    },
    "generation-slop": {
        "id": "generation-slop",
        "title": "Is a generated raster worth keeping? (measured signals only)",
        "why": (
            "A third vocabulary, over the same generation artifacts as "
            "dataset-translation: what the MEASUREMENTS of a raster say about whether it "
            "is slop. It is the scoring half of a keep/escalate loop over the DiffusionDB "
            "prompt library — the loop itself is the caller's, because this annotator "
            "never ranks and never picks. Two limits are deliberate: it judges the "
            "RASTER's measured quality and never whether the image matches its prompt "
            "(no pixels here; prompt_adherence declares image_visible and comes back "
            "unevidenced), and its kept verdict means 'not obviously slop', never 'good'."
        ),
        "projector": "artifact",
        "fold": "generic",
        "questions": SLOP_QUESTIONS,
    },
    "image-visibility": {
        "id": "image-visibility",
        "title": "The questions that need pixels, answered from the pixels",
        "why": (
            "The image half of the vocabularies above, and ONLY that half: every "
            "question here declares `requires: [image_visible]`, so a request built "
            "from this profile is the separate call issue #57 requires -- mixing "
            "these into a text request drags down answers that were already "
            "calibrated. Derived by filtering, not authored: a question added "
            "elsewhere that declares it needs pixels joins automatically. Send it "
            "with --image; without one the fold reports all four unevidenced, which "
            "is the same admission the text profiles make."
        ),
        "projector": "artifact",
        "fold": "generic",
        "questions": IMAGE_QUESTIONS,
    },
    "trace-fidelity": {
        "id": "trace-fidelity",
        "title": "Does a traced candidate still look like its source?",
        "why": (
            "The trace stage compares a candidate to the source by whole-image "
            "pixel error, and the documented failure -- a candidate that keeps a "
            "plausible ink mass while discarding the artwork down to a silhouette "
            "-- reads LOW error and passes. These questions ask that of the two "
            "pictures instead of inferring it from a difference number. ADVISORY: "
            "nothing here ranks, gates or picks; the deterministic gates stay the "
            "source of truth and the choice stays the operator's."
        ),
        "projector": "fidelity",
        "fold": "generic",
        "questions": TRACE_FIDELITY_QUESTIONS,
    },
}

DEFAULT_PROFILE = "printability"

# The state keys each projector produces, so a caller can check a profile against
# an input without running it. Declared rather than inferred: a profile that reads
# a key its projector never writes is a bug the contract should catch.
PROFILE_INPUTS = {
    "manifest": ("passed", "input", "summary", "findings", "stats", "notes"),
    "artifact": ("prompt", "settings", "generation", "measurements", "evidence"),
    # issue #59: the two rasters a traced candidate is judged against, by name.
    "fidelity": ("candidate", "source", "measurements", "candidate_index"),
}


def profile(name: str | None) -> dict[str, Any]:
    """The named profile, or the default. Raises ValueError on an unknown name.

    An unknown name is REFUSED rather than quietly answered with the default: a
    caller that mistyped a template should be told, not handed somebody else's
    questions and left to wonder why the answers read oddly.
    """
    key = (name or DEFAULT_PROFILE).strip().lower()
    if key not in PROFILES:
        raise ValueError(
            f"unknown profile {key!r}; this annotator ships "
            + ", ".join(sorted(PROFILES))
        )
    return PROFILES[key]


def check_profile(p: dict[str, Any]) -> None:
    """Assert a profile is internally sound. Called by the suite, cheap enough to
    call for real on every run, and it is what keeps a hand-edited template from
    reaching the service malformed."""
    for key in ("id", "title", "projector", "fold", "questions"):
        if key not in p:
            raise ValueError(f"profile {p.get('id')!r} has no {key!r}")
    if p["projector"] not in PROFILE_INPUTS:
        raise ValueError(f"profile {p['id']!r} names an unknown projector {p['projector']!r}")
    if p["fold"] not in ("printability", "generic"):
        raise ValueError(f"profile {p['id']!r} names an unknown fold {p['fold']!r}")
    if not p["questions"]:
        raise ValueError(f"profile {p['id']!r} has no questions")
    for name, question in p["questions"].items():
        kind = question.get("type")
        if kind in UNSUPPORTED_QUESTION_TYPES:
            raise ValueError(
                f"{p['id']}/{name}: the {kind!r} type cannot be asked — "
                + UNSUPPORTED_QUESTION_TYPES[kind]
            )
        if kind not in QUESTION_TYPES:
            raise ValueError(f"{p['id']}/{name}: unknown type {kind!r}")
        if not question.get("instructions"):
            raise ValueError(f"{p['id']}/{name}: no instructions")
        if kind == "choice":
            criteria = question.get("criteria")
            if not isinstance(criteria, dict) or not criteria:
                raise ValueError(f"{p['id']}/{name}: a choice needs a criteria MAP")
        elif kind == "score":
            criteria = question.get("criteria")
            if not isinstance(criteria, list) or not criteria:
                raise ValueError(f"{p['id']}/{name}: a score needs a criteria LIST")
        elif kind == "noul":
            if not isinstance(question.get("criteria"), dict):
                raise ValueError(f"{p['id']}/{name}: a noul needs its true/false criteria")
        for requirement in question.get("requires") or []:
            if requirement not in ("prompt", "settings", "measurements", "image_visible"):
                raise ValueError(f"{p['id']}/{name}: unknown requirement {requirement!r}")


def _scrub(text: str, limit: int) -> str:
    """Collapse long hex runs and truncate long free text."""
    if not isinstance(text, str):
        return str(text)
    matches = _HEX.findall(text)
    if len(matches) > 8:
        kept = ", ".join(matches[:6])
        text = _HEX.sub("", text)
        text = re.sub(r"[,\s]{2,}", " ", text).strip()
        text = f"{text} [colours: {kept} … {len(matches) - 6} more omitted]"
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def _short_path(value: Any) -> Any:
    """Remove machine-specific path prefixes while retaining useful names."""
    if not isinstance(value, str):
        return value
    if "/" in value or "\\" in value:
        return Path(value).name
    return value


def _compact_finding(finding: Any) -> dict[str, Any]:
    """Keep the classifier fields and a scrubbed human-readable detail.

    The real preflight manifest calls the human-readable text ``detail``;
    ``message``/``note`` are kept as aliases for older or external producers.
    """
    if not isinstance(finding, dict):
        return {"detail": _scrub(str(finding), _DETAIL_LIMIT)}
    result: dict[str, Any] = {}
    for key in ("detail", "message", "note"):
        if key in finding:
            result["detail"] = _scrub(str(finding[key]), _DETAIL_LIMIT)
            break
    for key in (
        "rule", "code", "severity", "layer", "value", "actual",
        "limit", "expected", "path", "field", "kind",
    ):
        if key in finding:
            result[key] = _short_path(finding[key]) if key == "path" else finding[key]
    if not result:
        # Keep an unknown finding inspectable but bounded.
        result = {str(k): v for k, v in list(finding.items())[:8]}
    return result


def _compact_top_inks(value: Any) -> Any:
    if isinstance(value, list):
        return value[:_TOP_INKS_LIMIT]
    return value


def _compact_stats(stats: Any) -> dict[str, Any]:
    """Project the real preflight stats object down to decision-useful scalars.

    Large colour lists are intentionally excluded (the counts suffice); node
    and geometry figures live in ``stats.static`` and are lifted out below.
    """
    if not isinstance(stats, dict):
        return {}
    scalars = [
        "input_kind", "dpi", "proof_pixels",
        "hard_findings", "advisory_findings",
        "rendered_distinct_colors", "rendered_significant_colors",
        "rendered_ink_colors", "rendered_colored_inks", "rendered_screens",
        "rendered_white_screen", "rendered_white_treated_as",
        "rendered_continuous_tone", "rendered_ramp_colors",
        "rendered_largest_ramp_percent", "rendered_diffuse_tone",
        "rendered_diffuse_colors", "rendered_diffuse_area_percent",
        "rendered_blends_absorbed", "rendered_area_threshold_percent",
        "rendered_merge_tolerance", "rendered_blend_tolerance",
        "ink_tac_max_percent", "ink_tac_mean_percent",
        "ink_tac_area_over_limit_percent", "ink_tac_limit_percent",
        "ink_profile_used", "tac_exact", "tac_is_estimate",
        "white_counted_as_ink", "dark_garment_underbase",
        "pdf_pages", "pdf_page_size", "pdf_color_spaces",
        "ink_plate_means_percent", "render_error", "pdf_error",
    ]
    result: dict[str, Any] = {k: stats[k] for k in scalars if k in stats}
    if "pdf_images" in stats and isinstance(stats["pdf_images"], list):
        result["pdf_images"] = {"count": len(stats["pdf_images"])}
    if "pdf_fonts" in stats and isinstance(stats["pdf_fonts"], list):
        fonts = stats["pdf_fonts"]
        result["pdf_fonts"] = {
            "count": len(fonts),
            "embedded": sum(1 for f in fonts if isinstance(f, dict) and f.get("embedded")),
        }
    if "pdf_image_masks" in stats and isinstance(stats["pdf_image_masks"], list):
        result["pdf_image_masks"] = {"count": len(stats["pdf_image_masks"])}
    if "rendered_top_inks" in stats:
        result["rendered_top_inks"] = _compact_top_inks(stats["rendered_top_inks"])
    if "proof_path" in stats:
        result["proof_path"] = _short_path(stats["proof_path"])
    if "pdf_path" in stats:
        result["pdf_path"] = _short_path(stats["pdf_path"])
    # Node/geometry and colour-conformance figures live under stats.static in
    # the real manifest; lift the decision-relevant ones to the top level. The
    # ``static`` dict itself is never copied -- it can contain a full
    # off-palette colour list (thousands of hexes).
    static = stats.get("static")
    if isinstance(static, dict):
        for key in ("paths", "path_nodes_total", "path_nodes_max",
                    "paths_over_node_limit", "color_count",
                    "palette_conformance", "stroke_scale_advisories"):
            if key in static:
                result[key] = static[key]
    return result


def project_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Project a full preflight manifest into a compact Jev state object."""
    source = manifest.get("input") if isinstance(manifest.get("input"), dict) else {}
    summary = manifest.get("summary") if isinstance(manifest.get("summary"), dict) else {}
    findings = manifest.get("findings") if isinstance(manifest.get("findings"), list) else []
    notes = manifest.get("notes") if isinstance(manifest.get("notes"), list) else []

    input_projection = {k: source[k] for k in ("kind",) if k in source}
    if "file" in source:
        input_projection["file"] = _short_path(source["file"])
    if "spec" in source:
        input_projection["spec"] = _short_path(source["spec"])

    summary_projection = {
        k: summary[k] for k in (
            "hard", "advisory", "by_layer", "print_method",
            "gradient_handling", "require_cmyk", "tac_exact",
        ) if k in summary
    }

    return {
        "manifest_schema": "preflight-manifest",
        "passed": bool(manifest.get("passed")),
        "input": input_projection,
        "summary": summary_projection,
        "findings": [_compact_finding(item) for item in findings],
        "stats": _compact_stats(manifest.get("stats")),
        "notes": [_scrub(n, _NOTE_LIMIT) for n in notes],
    }


def build_request(
    state: dict[str, Any],
    model: str = DEFAULT_MODEL,
    profile_name: str | None = None,
    assets: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the documented TypeSafe System One request for one TEMPLATE.

    The questions ride from the profile, so the request always declares exactly
    the vocabulary that will be read back. No profile name means the default
    (printability), which is what every existing caller passes — the signature
    grew, nothing it does changed.

    `assets` is issue #57's one widening: an image-bearing request carries an
    `assets` map (reference -> {"type": "image", "format": ..., "data_base64":
    ...}), and ONLY then. With no assets the request is byte-identical to before
    this parameter existed — a test pins that, because "unchanged" is the whole
    point of the three-key envelope.

    An image-bearing request also PINS the model: the default `jev-latest` is
    upgraded to IMAGE_MODEL so danger-zone output cannot drift under the request
    that produced it. An explicit non-default model is left alone.
    """
    p = profile(profile_name)
    if assets and model == DEFAULT_MODEL:
        model = IMAGE_MODEL
    request: dict[str, Any] = {
        "model": model,
        "state": state,
        "questions": copy.deepcopy(p["questions"]),
    }
    if assets:
        request["assets"] = dict(assets)
    return request


# The API's own image limits (docs.typesafe.ai/images.md, issue #57). The API
# REJECTS rather than resizes, so these are refusals to make here, before a whole
# request is paid for -- not numbers to clamp to.
#
# `max_bytes` is the 16 MiB file limit. The two pixel bounds are the per-side
# 280..1568 range and the 78,400..2,458,624 total. A 280x280 minimum is why a
# thumbnail is refused; the per-side maximum is why a scanned raster usually is.
IMAGE_LIMITS = {
    "min_side": 280,
    "max_side": 1568,
    "max_bytes": 16 * 1024 * 1024,
    "min_pixels": 78_400,
    "max_pixels": 2_458_624,
}


class AssetRefused(ValueError):
    """A picture the API would refuse, with the reason in the API's own terms.

    A distinct type so a caller can record "could not send" separately from
    "never asked" -- the distinction the captioner's failure handling already
    keeps, and the one that stops an unevidenced answer looking like a bug.
    """


def _png_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG IHDR, or None if this is not a PNG.

    PNG is the easy one: the IHDR chunk is REQUIRED to be first, so the width and
    height are at fixed offsets after the 8-byte signature and the 8-byte chunk
    header. No decoding, no dependency.
    """
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    if len(data) < 24 or data[12:16] != b"IHDR":
        return None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a JPEG SOFn marker, or None if this is not a JPEG.

    Walk the marker segments until a Start-Of-Frame. SOF0..SOF15 except the four
    that are not frames (DHT=0xC4, JPG=0xC8, DAC=0xCC) carry the dimensions at a
    fixed offset inside the segment. Skips what it does not understand rather
    than guessing, and returns None if it runs out -- a truncated file is "could
    not read", never a size.
    """
    if not data.startswith(b"\xff\xd8"):
        return None
    i = 2
    length = len(data)
    while i + 9 < length:
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        # Standalone markers: no length field.
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        segment_length = int.from_bytes(data[i + 2:i + 4], "big")
        is_sof = 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC)
        if is_sof:
            if i + 9 > length:
                return None
            height = int.from_bytes(data[i + 5:i + 7], "big")
            width = int.from_bytes(data[i + 7:i + 9], "big")
            return width, height
        if segment_length < 2:
            return None
        i += 2 + segment_length
    return None


def image_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) for a PNG or JPEG, by signature -- never by the caller's
    claim, so a JPEG sent as `png` is caught here rather than by a 400."""
    return _png_size(data) or _jpeg_size(data)


def check_image(data: bytes, *, format: str) -> None:
    """Refuse a picture the API would refuse, naming its own limit.

    Deliberately a REFUSAL, not a resize. Resizing needs a dependency (Pillow)
    this annotator does not have and, more importantly, would quietly change what
    was judged -- a downscaled picture is a different question's answer. The
    caller records the refusal so "could not send" stays distinct from "never
    asked".
    """
    if len(data) > IMAGE_LIMITS["max_bytes"]:
        raise AssetRefused(
            f"image is {len(data)} bytes, over the API's "
            f"{IMAGE_LIMITS['max_bytes'] // (1024 * 1024)} MiB file limit"
        )
    size = image_size(data)
    if size is None:
        raise AssetRefused(
            "image is neither a PNG nor a JPEG this annotator can read: the API "
            "takes PNG and JPEG only, and a {format} that does not match its "
            "bytes is a 400".format(format=format)
        )
    width, height = size
    if min(width, height) < IMAGE_LIMITS["min_side"]:
        raise AssetRefused(
            f"image is {width}x{height}; each side must be at least "
            f"{IMAGE_LIMITS['min_side']}px (the API rejects, it does not resize)"
        )
    if max(width, height) > IMAGE_LIMITS["max_side"]:
        raise AssetRefused(
            f"image is {width}x{height}; each side must be at most "
            f"{IMAGE_LIMITS['max_side']}px (the API rejects, it does not resize)"
        )
    pixels = width * height
    if pixels < IMAGE_LIMITS["min_pixels"]:
        raise AssetRefused(
            f"image is {pixels} pixels, under the API's "
            f"{IMAGE_LIMITS['min_pixels']} minimum"
        )
    if pixels > IMAGE_LIMITS["max_pixels"]:
        raise AssetRefused(
            f"image is {pixels} pixels, over the API's "
            f"{IMAGE_LIMITS['max_pixels']} maximum"
        )


def asset_for(data: bytes, *, format: str = "png") -> dict[str, Any]:
    """One image as the service wants it: base64 in, format named, nothing else.

    `format` is checked against the two the API accepts rather than guessed from
    the bytes: a JPEG sent as `png` is a 400, and a 400 here fails the WHOLE
    request (there are no partial answers), so the format is a caller decision
    recorded explicitly.

    The picture is then VALIDATED against the API's own limits and refused if it
    breaks one (issue #57). The refusal is the design: this annotator is
    stdlib-only, so resizing would mean a Pillow dependency, and a resized
    picture is a different question's answer anyway. A caller that catches
    AssetRefused records "could not send" and its reason, which is what keeps it
    distinct from "never asked".
    """
    if format not in ("png", "jpg"):
        raise ValueError(f"assets format must be 'png' or 'jpg', got {format!r}")
    if not data:
        raise ValueError("an asset needs bytes; an empty image is not sendable")
    check_image(data, format=format)
    return {
        "type": "image",
        "format": format,
        "data_base64": base64.b64encode(data).decode("ascii"),
    }


# How the reference is written into a question. The service substitutes the
# reference string with the image wherever it appears in request text, so the
# token alone is the mechanism; the sentence around it is what makes a model
# treat it as the picture under judgement rather than as prose.
IMAGE_REFERENCE_SENTENCE = "Judge this from the attached image, referenced as {ref}."


def image_asset(path: Path | str) -> tuple[str, dict[str, Any]]:
    """(reference, asset) for a local PNG/JPEG, keyed by a fresh UUID.

    A UUID per image per request, not a readable key: references are plain
    find-and-replace on request text, so a key like `cat` also matches inside
    `category`. The format comes from the extension and is cross-checked against
    the bytes by asset_for, so a JPEG named `.png` is refused rather than sent.
    """
    path = Path(path)
    suffix = path.suffix.lower().lstrip(".")
    fmt = {"jpg": "jpg", "jpeg": "jpg", "png": "png"}.get(suffix)
    if fmt is None:
        raise ValueError(f"--image takes a PNG or JPEG, got {path.name!r}")
    return str(uuid.uuid4()), asset_for(path.read_bytes(), format=fmt)


def attach_image(request: dict[str, Any], reference: str) -> None:
    """Write the reference where the picture belongs: the instructions of every
    question that declared it needs one.

    Only those questions are touched. A question that did not ask for pixels
    must not receive a token it cannot act on, which is the same rule as the
    profile-level "do not mix" check, applied at the question.
    """
    for question in request.get("questions", {}).values():
        if "image_visible" not in (question.get("requires") or []):
            continue
        instructions = (question.get("instructions") or "").rstrip()
        question["instructions"] = (
            (instructions + " " if instructions else "")
            + IMAGE_REFERENCE_SENTENCE.format(ref=reference)
        )


def attach_assets(request: dict[str, Any], references: dict[str, str]) -> None:
    """Replace ``{{role}}`` tokens with the asset reference for that role.

    For a profile that names its pictures (issue #59: `candidate` and `source`).
    A token is a deliberate placeholder rather than the bare word, because a
    session that replaced the word "source" everywhere would mangle its own
    instructions.

    A leftover token is REFUSED: it means an image the questions asked for was
    not supplied, and sending the literal `{{source}}` would be a request that
    silently asked about nothing.
    """
    def substitute(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        for role, reference in references.items():
            value = value.replace("{{%s}}" % role, reference)
        return value

    for question in request.get("questions", {}).values():
        question["instructions"] = substitute(question.get("instructions"))
        if isinstance(question.get("criteria"), dict):
            question["criteria"] = {
                key: substitute(value) for key, value in question["criteria"].items()
            }

    leftover = sorted(set(re.findall(r"\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}",
                                     json.dumps({"questions": request.get("questions")}))))
    if leftover:
        raise ValueError(
            "no image supplied for " + ", ".join(leftover)
            + ": pass --asset ROLE=PATH for each (e.g. --asset candidate=a.png "
              "--asset source=b.png)"
        )


def assert_image_only(chosen: dict[str, Any]) -> None:
    """Refuse --image on a profile that would mix image and text questions.

    Issue #57 is explicit: send the text vocabulary to the local backend as
    today, and image questions as a SEPARATE request, so a multimodal answer
    cannot drag down answers that were already calibrated. Rather than trust a
    caller to remember that, the mixing is refused here and the profile that
    satisfies it is named.
    """
    mixed = sorted(
        name for name, question in chosen["questions"].items()
        if "image_visible" not in (question.get("requires") or [])
    )
    if mixed:
        raise ValueError(
            "--image needs a profile whose questions ALL require image_visible; "
            f"{chosen['id']!r} also asks {mixed}, and mixing image questions into "
            "a text request drags down answers that were already calibrated "
            "(issue #57). Use --profile image-visibility."
        )


def _check_asset_references(request: dict[str, Any]) -> None:
    """An asset nobody references is a 400, and a reference with no asset is
    stale text. Both are caught here, before the request is paid for.

    References are plain find-and-replace on request text (that is how the service
    substitutes them), so a key is 'referenced' when its literal string appears
    anywhere in the serialized state or questions. Keys are expected to be UUIDs
    per image per request for exactly this reason: a short key like `cat` also
    matches inside `category`.
    """
    assets = request.get("assets") or {}
    if not assets:
        return
    haystack = json.dumps({"state": request.get("state"),
                           "questions": request.get("questions")})
    for key in assets:
        if f'"{key}"' not in haystack and key not in haystack:
            raise ValueError(
                f"asset {key!r} is unreferenced: nothing in state or questions "
                f"names it, so the service would answer 400 for a dangling asset"
            )


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write("\n")


def call_jev(
    request: dict[str, Any],
    *,
    api_key: str,
    endpoint: str = DEFAULT_ENDPOINT,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> dict[str, Any]:
    """Make one non-retried JSON request to Jev.

    No automatic retry: a timeout or a truncated response may already have been
    charged, and a blind retry could double-bill or mask an unknown outcome.

    An image-bearing request (issue #57) opts into the danger-zone feature with
    the header the service requires, and the header is DERIVED from the body:
    `assets` present => header present. Deriving it means the two can never
    disagree, which is why it is not a caller flag that could be set on a
    text-only request (the backend without the feature answers 400 to it).
    """
    unknown = set(request) - set(ENVELOPE_KEYS_WITH_ASSETS)
    if unknown:
        raise ValueError(
            "refusing to send an envelope key the service rejects: "
            + ", ".join(sorted(unknown))
        )
    _check_asset_references(request)

    has_images = bool(request.get("assets"))
    body = json.dumps(request, separators=(",", ":")).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "chopshop-svg-jev-annotator/0.4",
    }
    if has_images:
        headers[DANGER_ZONE_HEADER] = "true"
    http_request = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers=headers,
    )
    try:
        with urllib.request.urlopen(http_request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        raise RuntimeError(f"Jev HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Jev connection failed: {exc.reason}") from exc
    try:
        result = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError("Jev returned invalid JSON") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Jev returned a non-object JSON response")
    return result


def validate_response(
    response: dict[str, Any],
    questions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate the response envelope without pretending semantic correctness.

    `questions` is the set that was ASKED, which is the profile's and not
    necessarily the default's: reading the module constant here would pass a
    response that answered a different vocabulary, which is exactly the mistake
    this check exists to catch.
    """
    answers = response.get("answers")
    if not isinstance(answers, dict):
        raise RuntimeError("Jev response has no answers object")
    asked = QUESTIONS if questions is None else questions
    missing = sorted(set(asked) - set(answers))
    if missing:
        raise RuntimeError("Jev response is missing answers: " + ", ".join(missing))
    return answers


def _fraction_label(score: Any, legend: Any) -> Any:
    """Map a possibly-fractional score onto the nearest described level."""
    if not isinstance(legend, dict) or score is None:
        return None
    try:
        index = int(round(float(score)))
    except (TypeError, ValueError):
        return None
    return legend.get(str(index)) or legend.get(index)


def _answer_confidence(answer: dict[str, Any]) -> float | None:
    """Extract a usable 0..1 certainty from any answer type.

    Live Jev responses (verified 2026-09-24) report ``confidence`` only for
    ``choice`` answers. ``score`` answers carry ``confidence: 0.0`` and a real
    ``probabilities`` distribution, and ``noul`` answers carry no confidence
    field at all — the value *is* the calibrated P(true). This maps each shape
    to a certainty so the confidence-floor check is type-aware.

    ``answer_confidence`` is checked first because it is the probability mass on
    the reported answer (``max(p)``) — the quantity a floor can be applied to —
    and a local backend that reports it sends an entropy-style ``confidence``
    instead, which is a *different* function of the same distribution. TypeSafe's
    response has no such field, so a Jev answer still takes the branches below
    exactly as before; this only keeps the floor meaning the same thing on both
    backends.
    """
    mass = answer.get("answer_confidence")
    if isinstance(mass, (int, float)) and mass > 0:
        return float(mass)
    confidence = answer.get("confidence")
    if isinstance(confidence, (int, float)) and confidence > 0:
        return float(confidence)
    probabilities = answer.get("probabilities")
    if isinstance(probabilities, dict) and probabilities:
        return float(max(probabilities.values()))
    noul = answer.get("noul")
    if isinstance(noul, (int, float)):
        # Certainty = distance from a coin-flip: 0.5 -> 0, 0/1 -> 1.
        return float(2 * abs(noul - 0.5))
    return None


def _option_count(question: dict[str, Any] | None) -> int | None:
    """How many options a ``choice``/``score`` question offers, if that is knowable.

    A mass is only interpretable against the number of options it is a mass
    OVER. A 7-option ``choice`` cannot put 0.6 of its mass on one option
    without being near-certain (even spread is ~0.14), while a 2-option one
    reaches 0.6 easily. A single global floor therefore gates by option-count,
    not by uncertainty -- which is exactly what a live laya-on-GPU-box run over
    three real manifests showed: 10 of 12 answers landed under the 0.6 floor,
    and the ones that cleared it (``evidence_is_actionable``, 2 options,
    0.59-0.61) were the SHORT ones, while every multi-option answer sat at
    0.21-0.51 regardless of how well the model actually discriminated.
    """
    if not isinstance(question, dict):
        return None
    if question.get("type") == "noul":
        return 2  # P(true) is a two-sided question by construction.
    criteria = question.get("criteria")
    if isinstance(criteria, dict):
        return len(criteria) or None
    if isinstance(criteria, (list, tuple)):
        return len(criteria) or None
    return None


def effective_floor(
    confidence_floor: float,
    question: dict[str, Any] | None = None,
) -> float:
    """The floor an answer should be gated against, given how many options it had.

    Opt-in and conservative: with no question (or an unknowable option count)
    this returns ``confidence_floor`` unchanged, so every existing caller and
    every existing test keeps today's flat behaviour. A caller that wants the
    floor to mean "uncertain" rather than "few options" passes the question and
    gets the chance-level floor scaled by option count -- the smallest mass that
    is still better than an even split (1/k, plus a small margin so a 2-option
    answer is not flagged for being 0.51/0.49).

    This does NOT change any recorded number; it only changes which answers a
    caller's floor check lists in ``low_confidence``. The raw masses, the
    recorded per-backend ranges and the advisory-floor note all stay exactly as
    they were.
    """
    k = _option_count(question)
    if not k or k <= 1:
        return confidence_floor
    # Chance level for k options, with a margin that shrinks as k grows so a
    # wide choice is not gated as hard as a binary one. For k=2 this is ~0.55,
    # for k=7 ~0.21 -- so a well-discriminated 7-option answer (0.35+) clears
    # it, while a genuinely flat one (0.14, even split) does not.
    chance = 1.0 / k
    margin = 0.05 / (1.0 + (k - 2) * 0.25)
    scaled = chance + margin
    # Never RAISE the floor above what the caller asked for: this only ever
    # makes the gate more permissive for many-option questions, so a caller who
    # set 0.6 on purpose for a 2-option question still gets 0.6.
    return min(confidence_floor, round(scaled, 4))


def compose_verdict(answers: dict[str, Any], *, confidence_floor: float = DEFAULT_CONFIDENCE_FLOOR) -> dict[str, Any]:
    """Turn the raw typed answers into a compact, thresholded verdict.

    The verdict states what Jev judged and how sure it was; it never ranks
    candidates and never overrides the deterministic gates. Any choice answer
    below the confidence floor is surfaced in low_confidence instead of being
    reported as a settled fact.
    """
    verdict = {
        "headline": None,
        "print_route": None,
        "tonal_label": None,
        "tonal_score": None,
        "evidence_actionable": None,
        # The same treatment as compose_annotation_verdict, and for the same
        # reason: the masses are recorded RAW for every answer that carries one,
        # so a caller can see them and choose its own floor. See the note on
        # DEFAULT_CONFIDENCE_FLOOR and `printability`'s observed 0.23-0.61.
        "confidence": {},
        "low_confidence": [],
        "confidence_floor": confidence_floor,
        "confidence_floor_is_advisory": True,
        # The printability vocabulary's own recorded range, which is 0.23-0.61
        # against this 0.6 floor -- the same shape as generation-slop and the
        # reason the floor is advisory here too. See
        # recorded_confidence_evidence.
        "confidence_evidence": recorded_confidence_evidence("printability"),
    }

    def _gate(key: str, answer: dict[str, Any]) -> None:
        confidence = _answer_confidence(answer)
        if confidence is None:
            return
        verdict["confidence"][key] = round(float(confidence), 4)
        if confidence < confidence_floor:
            verdict["low_confidence"].append(key)

    failure = answers.get("failure_mode") or {}
    if failure.get("choice"):
        verdict["headline"] = failure["choice"]
        _gate("failure_mode", failure)

    route = answers.get("print_route") or {}
    if route.get("choice"):
        verdict["print_route"] = route["choice"]
        _gate("print_route", route)

    tonal = answers.get("tonal_structure") or {}
    if tonal.get("score") is not None:
        verdict["tonal_score"] = round(float(tonal["score"]), 2)
        verdict["tonal_label"] = _fraction_label(tonal["score"], tonal.get("legend"))
        _gate("tonal_structure", tonal)

    evidence = answers.get("evidence_is_actionable") or {}
    if evidence.get("noul") is not None:
        # A noul has no separate confidence field; the value is P(true).
        verdict["evidence_actionable"] = bool(evidence["noul"] >= 0.5)
        _gate("evidence_is_actionable", evidence)

    verdict["confidence_range"] = observed_confidence_range(
        verdict["confidence"], floor=confidence_floor)
    return verdict


def make_annotation(
    manifest_path: Path,
    state: dict[str, Any],
    request: dict[str, Any],
    response: dict[str, Any],
    profile_name: str | None = None,
    *,
    confidence_floor: float = DEFAULT_CONFIDENCE_FLOOR,
) -> dict[str, Any]:
    """The sidecar, for whichever TEMPLATE was asked.

    It records the profile it answered, so a sidecar is never ambiguous about
    which vocabulary its verdict is in — and the verdict comes from the fold that
    profile names, because a MEME answer folded through the printability contract
    would produce a verdict full of nulls that still looks like a verdict.
    """
    p = profile(profile_name)
    answers = validate_response(response, p["questions"])
    verdict = (
        compose_verdict(answers, confidence_floor=confidence_floor)
        if p["fold"] == "printability"
        else compose_annotation_verdict(
            answers, p["questions"], state, vocabulary=p["id"],
            confidence_floor=confidence_floor,
        )
    )
    return {
        "schema": ANNOTATION_SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_manifest": manifest_path.name,
        "model": response.get("model", request.get("model")),
        "profile": p["id"],
        "status": "ok",
        "state": state,
        "verdict": verdict,
        "questions": request["questions"],
        "answers": answers,
        "usage": response.get("usage"),
    }


def make_skipped_annotation(
    manifest_path: Path,
    state: dict[str, Any],
    reason: str,
    profile_name: str | None = None,
) -> dict[str, Any]:
    p = profile(profile_name)
    return {
        "schema": ANNOTATION_SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_manifest": manifest_path.name,
        "model": DEFAULT_MODEL,
        "profile": p["id"],
        "status": "skipped",
        "reason": reason,
        "state": state,
        "questions": p["questions"],
    }


def default_output(manifest_path: Path) -> Path:
    name = manifest_path.name
    if name.endswith(".manifest.json"):
        name = name[: -len(".manifest.json")] + ".jev.json"
    else:
        name = manifest_path.stem + ".jev.json"
    return manifest_path.with_name(name)


def main(argv: list[str] | None = None) -> int:
    file_values = _env_file_values(*DEFAULT_ENV_FILES)
    parser = argparse.ArgumentParser(description=__doc__)
    # Optional so `--list-profiles` works without one; main() refuses a missing
    # path itself, with the reason, rather than argparse's usage dump.
    parser.add_argument("manifest", type=Path, nargs="?", help="preflight manifest JSON, or a generation artifact for the translation profile")
    parser.add_argument("--output", type=Path, help="sidecar path; defaults to <stem>.jev.json")
    parser.add_argument("--endpoint", default=resolve_env(
        ("JEV_ENDPOINT", "TYPESAFE_ENDPOINT"), DEFAULT_ENDPOINT, file_values))
    parser.add_argument("--model", default=resolve_env(
        ("JEV_MODEL", "TYPESAFE_MODEL"), DEFAULT_MODEL, file_values))
    parser.add_argument("--timeout", type=float, default=_env_float(
        ("JEV_HTTP_TIMEOUT", "TYPESAFE_HTTP_TIMEOUT"), DEFAULT_HTTP_TIMEOUT, file_values))
    parser.add_argument("--api-key", default=None, help=argparse.SUPPRESS)
    # The floor is advisory, and #6 asked for the knob the README already
    # claimed: a caller whose backend and vocabulary justify a different number
    # sets it here (or in JEV_CONFIDENCE_FLOOR) instead of being told the value
    # is configurable and finding that it is not.
    parser.add_argument(
        "--confidence-floor", type=float,
        default=_env_float(
            ("JEV_CONFIDENCE_FLOOR", "TYPESAFE_CONFIDENCE_FLOOR"),
            DEFAULT_CONFIDENCE_FLOOR, file_values),
        help="certainty below which an answer is listed in `low_confidence` "
             f"(default {DEFAULT_CONFIDENCE_FLOOR}, env JEV_CONFIDENCE_FLOOR); "
             "advisory: it never changes an answer, only the note beside it")
    parser.add_argument("--dry-run", action="store_true", help="write the request envelope without calling Jev")
    parser.add_argument(
        "--image", type=Path, default=None,
        help="attach a PNG/JPEG as the picture the image questions are judged on. "
             "Requires a profile whose questions ALL require image_visible (e.g. "
             "image-visibility): mixing image questions into a text request is "
             "refused, because it drags down answers that were already calibrated")
    parser.add_argument(
        "--asset", action="append", default=None, metavar="ROLE=PATH",
        help="attach a PNG/JPEG under a ROLE the profile's questions name in "
             "{{role}} tokens (repeatable; issue #59 uses candidate and source). "
             "Use --image instead for a profile with a single unnamed picture")
    parser.add_argument("--optional", action="store_true", help="write status=skipped and exit 0 when no key or API call is available")
    parser.add_argument("--profile", default=DEFAULT_PROFILE,
                        help="which question-set TEMPLATE to ask: " + ", ".join(sorted(PROFILES))
                             + f" (default: {DEFAULT_PROFILE})")
    parser.add_argument("--list-profiles", action="store_true",
                        help="print the templates and exit")
    parser.add_argument("--json", action="store_true",
                        help="with --list-profiles, print them as JSON so a client can "
                             "READ the vocabulary instead of mirroring it")
    args = parser.parse_args(argv)

    if args.list_profiles:
        if args.json:
            # Machine-readable, so the studio reads the question sets and the
            # MET-Meme vocabulary instead of hand-mirroring them (issue #9).
            # `why` is operator prose and is omitted; `questions` IS the
            # vocabulary contract.
            payload = {
                "default_profile": DEFAULT_PROFILE,
                "profiles": [
                    {
                        "id": p["id"],
                        "title": p["title"],
                        "projector": p["projector"],
                        "fold": p["fold"],
                        "questions": p["questions"],
                    }
                    for p in PROFILES.values()
                ],
            }
            print(json.dumps(payload, indent=2))
            return 0
        for p in PROFILES.values():
            print(f"{p['id']}\t{p['projector']}\t{len(p['questions'])} questions\t{p['title']}")
        return 0

    if args.manifest is None:
        print("error: a manifest (or artifact) path is required", file=sys.stderr)
        return 2

    if not 0.0 <= args.confidence_floor <= 1.0:
        print(
            "error: --confidence-floor must be within 0..1, got %s "
            "(read from --confidence-floor / JEV_CONFIDENCE_FLOOR)"
            % args.confidence_floor, file=sys.stderr)
        return 2

    try:
        # The template decides how the input is READ, not just what is asked: the
        # default profile reads a preflight manifest, the translation profile reads
        # a generation artifact, and naming the wrong one is refused by the
        # projector rather than answered about the wrong document.
        chosen = profile(args.profile)
        check_profile(chosen)
        manifest = _read_json(args.manifest)
        if chosen["projector"] == "manifest":
            state = project_manifest(manifest)
        elif chosen["projector"] == "fidelity":
            # issue #59: the artifact names the two rasters it is about.
            state = project_fidelity(manifest)
        else:
            state = project_artifact(manifest)
        # The image path (issue #57/#59). A picture can go anywhere text goes, so
        # it rides the envelope as an asset and its reference is written into the
        # instructions of the questions that declared they need pixels. The
        # profile is checked FIRST: mixing image questions into a text request
        # is refused rather than quietly performed.
        #
        # TWO shapes: `--image PATH` for a profile with ONE picture, and
        # `--asset ROLE=PATH` (repeatable) for a profile that names its pictures
        # in `{{role}}` tokens. Mixing the two in one call is refused rather than
        # guessed at.
        assets: dict[str, Any] = {}
        references: dict[str, str] = {}
        image_reference = None
        if args.image is not None and args.asset:
            raise ValueError("--image and --asset are different shapes; use one")
        if args.image is not None:
            assert_image_only(chosen)
            image_reference, asset = image_asset(args.image)
            assets = {image_reference: asset}
            state.setdefault("evidence", {})["image_visible"] = True
        if args.asset:
            assert_image_only(chosen)
            for spec in args.asset:
                role, sep, path = spec.partition("=")
                if not sep or not role.strip() or not path.strip():
                    raise ValueError(f"--asset takes ROLE=PATH, got {spec!r}")
                role = role.strip()
                if role in references:
                    raise ValueError(f"--asset given twice for {role!r}")
                ref, asset = image_asset(path.strip())
                references[role] = ref
                assets[ref] = asset
            state.setdefault("evidence", {})["image_visible"] = True
        request = build_request(state, args.model, chosen["id"], assets=assets)
        if image_reference:
            attach_image(request, image_reference)
        if references:
            attach_assets(request, references)
        output = args.output or default_output(args.manifest)

        if args.dry_run:
            _write_json(output, {
                "schema": ANNOTATION_SCHEMA,
                "status": "dry_run",
                "source_manifest": args.manifest.name,
                "model": args.model,
                "profile": chosen["id"],
                # There is no response and so no verdict here, and inventing one
                # would be a fabrication. The floor's STATUS still belongs in
                # the envelope, because the envelope is where a caller reads
                # what is about to be asked and decides its own floor -- and
                # `confidence_floor` is advisory. See DEFAULT_CONFIDENCE_FLOOR.
                # The value is the floor THIS run would use, so a caller reads
                # what is about to be applied rather than the constant.
                "confidence_floor": args.confidence_floor,
                "confidence_floor_is_advisory": True,
                "confidence_evidence": recorded_confidence_evidence(chosen["id"]),
                "request": request,
            })
            print(f"Jev dry-run request: {output}")
            return 0

        api_key = args.api_key or resolve_api_key(
            args.endpoint,
            ("JEV_API_KEY", "TYPESAFE_API_KEY", "LAYA_API_KEY",
             "CHOPSHOP_OPENROUTER_KEY"), file_values)
        if not api_key:
            reason = ("no API key: set JEV_API_KEY (or LAYA_API_KEY for the "
                      "local backend, CHOPSHOP_OPENROUTER_KEY for the hosted "
                      "Decisions API -- OpenRouter's Solar Decide Flash or "
                      "Microsoft-Decision-1), or put one of them in "
                      "the Hermes env file / .env")
            if args.optional:
                _write_json(output, make_skipped_annotation(args.manifest, state, reason, chosen["id"]))
                print(f"Jev skipped: {output}")
                return 0
            print(f"error: {reason}; use --dry-run or --optional", file=sys.stderr)
            return 2

        try:
            response = call_jev(request, api_key=api_key, endpoint=args.endpoint, timeout=args.timeout)
            annotation = make_annotation(
                args.manifest, state, request, response, chosen["id"],
                confidence_floor=args.confidence_floor)
        except RuntimeError as exc:
            if not args.optional:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            annotation = make_skipped_annotation(args.manifest, state, str(exc), chosen["id"])
            annotation["endpoint"] = args.endpoint
        _write_json(output, annotation)
        print(f"Jev annotation: {output}")
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
