# Chopshop Studio — adding a runner kind


# Adding a runner kind to chopshop-studio

## When to Use

Use when chopshop-studio needs a NEW RUNNER KIND — a new value in
`Job::RUNNER_KINDS` / `Job::JOB_KINDS` with a client, a config page, a RunJob
branch and a form panel (the shape `plot` and `blender` already have). Not for
adding a runner LABEL to an existing kind (that is one env var), and not for a
new stage inside chopshop-svg's runner (see `chopshop-runner-integration`).

## FIRST: an alternate BACKEND is a runner LABEL, not a kind

A runner is a **URL plus a kind** (`CHOPSHOP_RUNNER_<LABEL>_URL` / `_KIND`), and the
job's own runner label selects which URL answers (`Job#generator_base_url` is
`runners.fetch(runner)`). So a second service doing the SAME class of work is a new
LABEL on the existing kind, and the studio offers it with **zero code**: the existing
panel, validation, preview, hand-off and archive all apply, because the whole request
already lives in `spec[<kind>]` and the worker is backend-agnostic.

**The test is whether the new thing produces the SAME artifact from the SAME request
fields.** If it does, the work belongs in the new service, which must answer the
existing kind's client contract — for flux that is `POST /generate`, `POST /edit`,
`GET /models`, `GET /health`, `GET /files/<name>`, plus the refusal shape (`503` with
`{"error": …, "kind": "gpu_busy"}`) that `FluxClient#parse` classifies. Only when the
REQUEST SHAPE or the ARTIFACT differs does a kind earn its keep.

Adding a kind for an equivalent backend instead makes the studio learn that service's
own API (body shape, image-path scheme, port drift) and duplicates an entire panel to
say the same things — the coupling a dedicated service exists to remove.

Two guards a new backend joins rather than builds: the studio's serial gate covers it
for free (one `:runs` worker thread), and the busy-accelerator retry is keyed on the
REFUSAL SHAPE, not the service identity — so answer the existing kind's refusal
verbatim rather than inventing one.

chopshop-studio (Rails 8.1, private, container `chopshop-app`) already has kinds
`svg` (the runner contract), `flux`, `plot` and `blender`. A new kind means a new
JOB TARGET: `Job::RUNNER_KINDS` + `JOB_KINDS`, `self.<kind>_runner?/runners`,
`Job#<kind>?`, a validation, a stdlib client in `app/lib/`, a `<KIND>Conf`
model, a page, a `RunJob` branch, and a form panel.

**Copy the closest existing kind end-to-end; do not design from scratch.** Read
`app/models/job.rb`, `app/lib/plot_client.rb`, `app/models/plot_conf.rb`,
`app/controllers/pages_controller.rb#plot`, `app/views/pages/plot.html.erb`,
`app/jobs/run_job.rb#run_plot`, then the test registries below.

## The registries a new kind MUST join

A visual change is a CONTRACT change: these files fail the moment a page, a nav
link or a kind list is added without them.

- `test/controllers/page_head_uniformity_test.rb` — PAGES hash.
- `test/controllers/head_action_size_test.rb` — the paths hash ("house size").
- `test/controllers/head_alignment_test.rb` — RUN_JOB_PAGES, the paths hash, and
  `assert_equal N, RUN_JOB_PAGES.size`.
- `test/controllers/responsive_head_test.rb` — the ordering list and the
  short-blurb list (a new page's blurb is short unless it is long).
- `test/controllers/status_page_test.rb` — asserts the OTHER files contain the
  literal `assert_equal N, RUN_JOB_PAGES.size`; bump it here too.
- `test/controllers/engine_light_test.rb` and `test/controllers/plot_page_test.rb`
  — both assert the LAST nav link by name. The newest page takes that slot and
  the previous holder's test has to say so.
- `test/models/job_runner_kind_test.rb` — the kind registries
  (`assert_equal %w[...], Job::RUNNER_KINDS` and `Job::JOB_KINDS`) plus the
  per-kind section (job target, never pipeline or hand-off target).
- `test/controllers/flux_job_test.rb` — `assert_equal %w[...],
  doc.css("[data-run-fields]")` counts the form's panels: one per job kind.

Grep is not enough: `grep -rn "<previous kind>" test/` in BOTH `test/controllers`
and `test/models`, then run the FULL suite and diff the failure profile against
baseline (1 failure + 9 errors, all JevHelp/JevRemediation ENOENT
`/chopshop-jev/scripts/jev_annotate.py`). Any other failure is yours.

## Client (app/lib/<kind>_client.rb)

- Ruby stdlib only (`net/http`, `json`, `digest`), `module_function` PLUS a
  bearer token read from `ENV["CHOPSHOP_<KIND>_TOKEN"]`. `module_function` must
  come BEFORE every method it should expose, `token` included.
- One `request(method, url, headers:, body:, read_timeout:)` that wraps every
  transport error into the client's base error class; response STATUS
  classification belongs to the method that knows the expected shape.
- Read the answer by CONTENT TYPE and by what it IS (magic bytes), never by
  guessing: a 200 that is not the expected document is an error, not bytes to
  store. Classify refusals into named subclasses of one base error (503 ->
  `Unavailable`, 400/422 -> `SpecError`) so RunJob rescues ONE thing.
- Test it over a REAL loopback socket (`TCPServer.new("127.0.0.1", 0)`, one
  connection per canned response): `Net::HTTPResponse#body=` is a no-op, so a
  hand-built response cannot carry a body. Mirror `test/lib/plot_client_test.rb`.

## Conf model + page

- `<KIND>Conf`: transcribed constants, `CARDS` (four setting cards, `grid-2`),
  a full-width answers card, `PLACEMENT`, `facts` for the browser, and a
  `validate(...)` returning `{problems:, notes:}`. The view renders cards AND
  the `?` help blocks from `CARDS`, so the help cannot drift; JS reads every
  list out of `facts` rather than restating it.
- The page head is contract markup: `.page-head` > `.page-head-row
  page-head-row--split page-head-row--stacked`, h1, `head-action--top` Run Job,
  `head-action-pair head-action--below` with FIELDS + JSON, blurb LAST in the
  row. Keep a card outside `.grid-2` when it only answers.
- Card fields must be live controls ONLY when something reads them: a `:number`
  or `:select` on a card that feeds nothing is a dead control — make it
  `:static`, and put the live control (and any option list) in the model.

## RunJob

- Branch in `perform` (`return run_<kind>(job) if job.<kind>?`), add a `rescue
  <Kind>Client::<BaseError>` prefixing the kind, and an `activity_line`.
- Store outputs into `storage/uploads`, write the ask AND the answer into
  `spec["<kind>"]["rendered"]`, finish the job (`state: "done"`,
  `candidate_count: 0`), and reuse the existing job-page preview path
  (`upload_preview` + `Job#preview_file`/`#preview_from_upload?` and the
  `.variations-grid` tile in `_source_stack`) rather than adding new markup.
- Dispatch needs a runner: raise the client's Unavailable when none is
  configured, and remember `Job` validates `runner` against the LIVE env, so a
  job whose runner was removed fails every `update!`. `RunJob#fail_job` uses
  `update_columns` for exactly this reason — a failure that cannot be written
  down is a failure nobody can see.

## Form panel

`app/views/jobs/new.html.erb`: add `[data-run-intro="<kind>"]`, a
`[data-run-fields="<kind>"]` panel with ids `<kind>_*`, a `problemTarget()`
branch, `render<Kind>Summary()`, a `writePanels()` branch that composes the spec
block only from text that PARSES, a `missingForRun()` branch, and hydration on
load. Mirror the plot panel function-for-function.

## Verification

Run the full suite: `podman exec chopshop-app sh -lc 'cd /app && bin/rails test'`.
There is no node in the container, so validate inline JS by extracting the last
`<script>` block and checking delimiter and string balance in Python before
believing it runs.
