# Chopshop Studio — UI verification sweep


# Changing and verifying chopshop-studio's views

> **MONOREPO ERA — read first.** The app now lives at `~/chopshop` (the
> `studio/` subtree of the single monorepo, tracker `geeeze/chopshop`), and
> `bin/rails test` runs NATIVELY on this host from that checkout — the
> "host has no Ruby" facts below describe the OLD pre-monorepo checkout at
> `~/chopshop-studio` and its `chopshop-app` container. For monorepo work use
> the `chopshop-monorepo-dev` skill (worktree bundler config, the
> `RAILS_ENV=test env -u PYTHONPATH PARALLEL_WORKERS=1 bin/rails test`
> invocation, the one-failure baseline). The view/DOM/CSS contract guidance
> below still applies; the container/DB-repair/deploy sections apply only when
> actually working on the old checkout or the live box.

chopshop-studio is a Rails app bind-mounted into the live `chopshop-app`
container, so a file edit is live on reload with no build step. Its views are
pinned by Nokogiri controller tests that assert specific columns, classes and
DOM shapes — **a visual change is a contract change**, and the tests are the
spec, not an obstacle.

## Standing rules (always apply to this class)

- **Be direct and terse.** The user reacts negatively to verbose explanations, repeated offers, filler language ("I'd be happy to"), or restating completed work. State the fix once, verify with real tool output, and stop. If a decision is ambiguous (e.g., design direction for a missing table), ask once with concrete choices, not a chain of clarifying questions.
- **Do not invent DB schema or table designs when instructions are ambiguous.** If the user says a feature came from a misreading, confirm the correction, do not synthesize a second feature. Verify externally; never present untested alternatives as validated.

## When to Use

- Removing, adding or reordering a column in a results/jobs table.
- Restyling a card, a pill or a row action.
- Adding a control to the schema page's cards: the minimal **Prep** card is
  pinned at exactly two controls by its own test; the opt-in raster benches live
  on a separate **"Prep — expanded"** card (`prep_expand_card_test.rb`, driving
  `spec.print.prep_expand`). New bench controls go on the latter, never the
  former.
- Verifying a layout change when the app has no data that renders it.

## Run the tests inside the container

```bash
podman exec chopshop-app sh -lc 'cd /app && bin/rails test'            # all
podman exec chopshop-app sh -lc 'cd /app && bin/rails test test/controllers/foo_test.rb'
```

The full suite is ~60s including boot; it is cheap enough to run every time.
Baseline to expect: **1 failure + 10 errors + 6 skips** (899 runs): the JEV set
(`JevHelpTest` 1F + 7E, `JevRemediationTest` 2E — the container carries no
`/chopshop-jev` mount, so they die on `JSON::ParserError`/ENOENT) **plus**
`JsonInjectionTest#test_the_reflected_script_block_is_still_JavaScript`, which
raises `Errno::ENOENT: No such file or directory - node` because the test pipes
the page's script block to `node --check` and the container has no node. All of
it is environmental and pre-existing. Confirm any other failure is yours before
explaining it away; re-run just the named files to prove the baseline is
unchanged. (`node` is absent by design — do not "fix" that test, and do not treat
it as a JS syntax check that passed.)

## Removing a column: the four places it lives

1. **The `<th>` and the `<td>`** in `app/views/jobs/show.html.erb`. Both tables
   (`table.candidates` and `table.candidates.proofs-tbl`) sit in one file.
2. **Positional CSS.** The proofs table is `table-layout: fixed`, so its widths
   are `nth-child(n)` indices — remove a column and every index past it must
   shift down, or a rule sizes the wrong column. A test asserts
   `td:nth-child(5)`; that assertion has to move to `(4)` too.
3. **Tests that pin the column's presence.** Flip them to pin its ABSENCE, but
   **relocate the coverage they carried** — they were often the only assertion
   that a derived value is derived. Read the popup's JSON
   (`get job_path(job, format: :json, candidate: file)`) and assert the same
   bands there, so deleting the column does not delete the guarantee.
4. **Dead CSS.** Check the removed column's rules for classes used nowhere else
   before deleting them (`grep -rn 'the-class' app/ test/`): a rule naming a
   class that matches nothing is dead weight that survives forever.

`Job.fidelity_verdict` / `Job.fidelity_status` stay even when the table column
goes — the row popup reads them.

## Adding a page: the registries it must join

A new page is not done when it renders. Four cross-page tests hold every page to
the same head and each carries its own list, so a page missing from a list passes
**silently** and is simply not covered:

- `page_head_uniformity_test.rb` — the `PAGES` hash (`"pages/flux.html.erb" => "FLUX"`)
- `head_action_size_test.rb` — the paths hash (`"flux" => flux_path`)
- `head_alignment_test.rb` — `RUN_JOB_PAGES` **and** its paths hash, plus the
  `assert_equal N` count. Bump the count; it is a deliberate tripwire.
- `responsive_head_test.rb` — three lists: the view files, the `--long` blurb
  list, and the sub-title ordering list.

`head_action_parity_test.rb` and `chrome_chrome_test.rb` are JEV/JSON-specific, no
registry to join. Then wire the page: route in `config/routes.rb`, nav `<li>` in
`app/views/layouts/application.html.erb`, action in `PagesController`
(`before_action :require_login` covers it already — do NOT add it to `except:`).

Clone the head from the closest page, not from memory: `.page-head`,
`.page-head-row--stacked`, `.head-action--top`, `.head-action-pair`, and the blurb
**last** in the row (or a test fails and the phone media query drops it below the
buttons).

## Balance the grid before calling the layout tidy

A tall panel wedged into a grid card stretches its whole row and leaves its
neighbour mostly empty — measured at 856px vs 470px, and `vision_analyze` called
it lopsided twice. Give the panel its own full-width card below the grid: the rows
then balance (659|659, 470|470) with no dead space. Explanatory text in a card is a
`dl.help-notes`, not a stack of value cards.

## Grouping a page into columns (the JSON page's shape)

A page-wide flow grid (`<div class="grid-2">` with every card as a direct child)
places cards row-major, which **interleaves groups you meant to keep together**: on
the JSON page Prep sat beside Print & tolerances, while Prep — expanded landed in
the other column under Job Spec — half a page from the card it belongs to.

When cards belong in groups, wrap each group in its own `.card-stack` and let the
page grid hold exactly two children:

```erb
<div class="grid-2" style="align-items:stretch;">
  <div class="card-stack">…cards…</div>
  <div class="card-stack">…cards…</div>
</div>
```

`.card-stack` is `grid-template-columns: minmax(0, 1fr)` (+ `gap`, +
`align-content: start`), i.e. one track, so a card takes the column whole. Keep
`min-width: 0` on both `.card-stack > .card` and `.card-stack .print-grid` — `1fr`
is `minmax(auto,1fr)`, so a wide min-content child pushes the track open. Do NOT
add a `max-width` on top: the column already caps the width, and capping twice
left a card at 300px.

**Before a restructure, grep for the tests that pin the arrangement** — they will
not fail loudly on intent, only on the DOM you moved:
`grep -rn 'cards\.index\|parent\["class"\]\|\.grid-2\|element_children' test/controllers/`.
Two pinned the JSON page's (`schema_prep_print_test.rb`,
`colour_map_and_prep_test.rb`). Rewrite them for the new contract but **keep the
CSS guarantees they carried** — each was a fix for a real bug.

**A card's height depends on whether it shares a row.** Sweep measured 938px
stretched to match Prep — expanded in a row, and 557px once it stacked alone in
its column. That is why a regroup usually shortens the page. Measure both
columns' bottom edge and report the difference honestly; the shorter column will
always have some void when the groups have different content.

## Measuring a layout change when the DB has no data

The live dev DB often holds one smoke-test job, and `results-split` (both
tables) is gated on `@job.state == "done" && @job.comparison.is_a?(Hash)`, so
the tables may not render at all. **Do not seed the live DB.** Render the real
view from a fixture instead and measure it in a browser:

1. Write a scratch integration test that builds a job with candidates AND a
   `job.validations.create!(file:, state:, manifest:)` proof, `get job_path(job)`,
   then replaces every `<link ... href="/assets/*.css">` with a `<style>` block
   inlining `app/assets/stylesheets/application.css` (+ `palette-tool.css`) and
   writes the result to `tmp/qa-results.html`. `tmp/*` is gitignored; delete the
   test file and the export when done (`git status --porcelain` must come back to
   just your intended edits).
2. Load it over `file://` with the CDP helper (a `wsmin.py` WebSocket bridge +
   a host venv that has websocket-client; launch a Playwright-bundled Chromium
   at `<playwright-cache>/chromium-*/chrome-linux64/chrome` with
   `--remote-debugging-port=9223 --headless=new --no-sandbox`).
3. Measure REAL geometry: `getBoundingClientRect()` per `thead th` and the first
   `tbody td`, plus `scrollWidth > clientWidth` per cell (clipping) and per table
   (sideways scroll). Screenshot and read it with `vision_analyze` — dark themes
   make a blurry read, so trust the numbers for geometry and the image for
   whether it looks tidy.
   **In a BACKGROUND headless tab, CSS transitions never advance** — `transform`
   and `padding-left` are transitioned in this app, so a probe reads the value
   from BEFORE the change (`translateX(-240px)` on a panel that is class-open,
   and the un-padded page) no matter how long you sleep. Geometry that comes from
   a non-transitioned property (`bottom: 45%`, `height`) lands instantly, which
   is the tell. Do not "fix" the CSS: disable the transition, then measure —
   `el.style.transition = 'none'` on the panels and the container, click, and read
   again. Class state (`classList.contains('open')`) and non-transitioned boxes
   are trustworthy in that tab; transitioned ones are not.

For a before/after, back the two files up, `git checkout --` them, re-measure,
and restore in a `trap ... EXIT` so the working tree cannot be left reverted.
Never run this while another test run is in flight against the same working
tree — reverting a view mid-suite poisons that run.

## Verifying an inline-JS gate when the box has no JS runtime

There is no node/d8/qjs on the host or in the container, so a JS syntax error or a
broken gate is only observable in a real browser. You do not need the live
session — dump the rendered page from an integration test and open it over
`file://`:

1. A scratch test (`test/controllers/tmp_*.rb`, deleted afterwards) logs in,
   `get new_job_path`, and writes `response.body` to `Rails.root.join("tmp",
   "newjob_page.html")`. `tmp/` is gitignored, and `/app/tmp` IS the host tree, so
   it is readable at `~/chopshop-studio/tmp/newjob_page.html`.
2. `new_tab("file://…")` and read state with `js(...)`: the inline script runs
   (missing assets 404 harmlessly), so a filled `#fluxSummary` proves the IIFE
   parsed and ran to completion.
3. **Select the runner first.** `writePanels()` only composes `spec.flux` when
   `currentKind() === 'flux'`, and the form opens on a PIPELINE runner, so a probe
   that starts on the model select throws `Cannot read properties of undefined`.
   Pick the `data-kind="flux"` option and dispatch a bubbling `change`.
4. Drive the gates with `new Event('change', {bubbles: true})`, then read
   `JSON.parse(#job_spec.value).flux` — that is what the form would POST, so it
   proves key present/absent, not just field visibility.
5. A closure variable (`refName`) cannot be set from outside. To test a path gated
   on one (the img2img strength needs a reference), inject the value into the
   `#job_spec` textarea in the dumped HTML and reload: `hydratePanels()` reads it
   at init.

## Judging the result

A removed column's width has to go somewhere: auto layout gives it to the
stretchy column, so **expect one column to widen and decide whether that reads
loose** before calling it tidy. Report the measured widths, and say plainly when
a number did NOT change (row height was unchanged by a column removal in one
case, contrary to the assumption that the pill was setting it).

Do not silently fix a pre-existing overflow you notice on the way past (a 68px
thumbnail in a 54px `table-layout: fixed` cell clips in BOTH before and after) —
report it as pre-existing and unrelated.

A job-level stat tile (`.job-stats`: candidates / passed / hard) is NOT a table
column and a per-row popup cannot replace it; leave it alone when asked to
remove columns.

## Driving a canvas in a browser probe (and the traps that fake a failure)

`Input.dispatchMouseEvent` is NOT reliable for this: in a background headless tab
it can hang (`Input.dispatchMouseEvent timed out after 5s waiting for the
daemon`) and there is no way to tell that from a broken handler. Dispatch the
PointerEvents yourself instead:

```js
window.__mk = (t, x, y) => new PointerEvent(t, { bubbles: true, cancelable: true,
  clientX: x, clientY: y, pointerId: 1, pointerType: 'mouse', isPrimary: true,
  buttons: t === 'pointerup' ? 0 : 1 });
c.dispatchEvent(window.__mk('pointerdown', x, y));
// ...moves... then pointerup
```

- **No-op `setPointerCapture` first.** A synthetic event has no ACTIVE pointer id,
  so the app's `canvas.setPointerCapture(e.pointerId)` throws inside the
  pointerdown listener — the state machine still latches, but every line after it
  in that handler is skipped and the drag reads as broken.
- **Compute the grab point AND the scale inside the same JS call.** The canvas
  resizes when the card's content changes, so a scale measured in an earlier turn
  gives a delta that is off by the ratio (measured: a drag meant to move 806
  composite px moved 1006). Read `getBoundingClientRect().width / compWidth` at
  drag time, in the expression doing the dispatching.
- **The hidden field is synced on POINTERUP, not during the move.** A state read
  mid-drag shows the pre-drag value and looks like "the drag did nothing"; read
  the layer fields, or assert after release.
- **A long single-line mono readout resizes the page.** The metrics line widened
  the card, moved the grid, and thereby changed the canvas width and the stage
  scale mid-session; `overflow-wrap: anywhere` on it is the fix, and any probe
  that measures geometry must re-read the rect rather than cache it.

## Ruby number traps that a green suite will not catch

Both were found by a real template run, not by a test that looked right:

- **Integer division.** `overlap_area(a, b) / small` is 0 for every partial
  overlap when both sides are whole pixels — the metric reported 0.0 on a canvas
  full of stacked layers. `.to_f` on the numerator (or denominator) is the fix.
- **`[a, b, 1.0].min` is always 1.0.** Writing a "short side, at least 1" floor as
  a `min` over a list containing the floor collapses the short side to 1 for
  every real frame, which zeroes every default derived from it (measured: the
  default margin and gap both became 0, so nothing snapped to anything). Write it
  as `[[a, b].min, 1.0].max`.

## A toggle is a CSS contract, not an attribute

The app shows and hides with the `hidden` attribute. **That only hides through
the UA stylesheet, so ANY author `display` rule outranks it.** A `display: flex`
row toggled with `hidden` stays on screen: the Run Job form showed the artwork
upload AND the FLUX prompt at once — both "panels" visible, when the whole
feature was that one replaces the other.

**The mirror case BITES HARDER: `hidden` on a panel whose visibility is a
CLASS.** The left column's drawers (scrapbook + composites) are revealed by
`.scrapbook-sidebar.open` — `transform: translateX(-100%)` closed, `translateX(0)`
open — so setting `hidden = false` on a closed drawer reveals NOTHING: the panel
is off-screen at -100% either way, and the feature is dead while every attribute
says it is open. That shipped once: the composites panel sat unreachable in the
layout for a whole commit with the suite green, because no test covered any of
it. One mechanism per element: if the CSS reveals with a class, the JS must
write that class and nothing else. When you touch a drawer/toggle, grep for BOTH
mechanisms (`\.hidden\s*=` and `classList.toggle\('open'`) and make them agree.

Corollary for the frame's cycle order: a control that only exists on an OPEN
panel (the edge orb is `display: none` until `.open`) cannot be the way INTO an
open state. Order the states so each one is reachable from a control that is on
screen while you are in it, or the cycle strands a panel nobody can open.

Rails cannot see this. Every server-side assertion passed, because the markup was
correct: the attribute was set, and a stylesheet the tests do not load overruled
it. The fix is a guard next to the reset, and it has to be `!important`:

```css
[hidden] { display: none !important; }
```

Keep a test asserting that rule exists *with* `!important`
(`run_job_layout_test.rb`), or the next `display` rule added to a toggled element
reintroduces the bug silently.

**When probing visibility in a browser, measure the rendering:**

```js
const vis = el => !!el && getComputedStyle(el).display !== 'none'
                 && el.getBoundingClientRect().height > 0;
```

Both obvious shortcuts lie. `el.hidden` reads the attribute, which is exactly the
thing that was wrong. `el.offsetParent !== null` is `null` for every
`position: fixed` element, so it reports an open modal as closed — it made the
FLUX settings popup look broken when it was fine.

**When a form's default comes from a config-driven list, pin it.** Run Job
defaulted to "first non-mock runner", which was correct until a generator was
added — a `flux` runner sorts first, so every new job would have silently become a
generation. The default is now "first real PIPELINE runner", and a test asserts
the selected option's kind. Any list an operator can extend by config will
reorder a bare `.first` eventually.

**Tests over env-driven registries must be hermetic.** `CHOPSHOP_RUNNER_*` is
read from the environment, and the box running the suite has real runners
configured, so a test that only *adds* one inherits the deployment and asserts it:
green here, red on a machine configured differently. Clear **every** variable the
registry reads (and the related ones like `CHOPSHOP_FLUX_HANDOFF_RUNNER`) in the
setup, restore in `ensure`, and call the cache reset both ways. Hoist the list of
extra names to a class constant — a constant assigned inside a method is a
`SyntaxError`, not a warning.

## A 500 on EVERY page is a DB-schema problem, and `db:prepare` lies about it

The container 500s on every route when the dev DB does not match the code:
Rails' `check_pending_migrations` refuses to serve in development. Diagnose in
this order, and do NOT reach for `db:prepare` as the fix:

1. **Read the real error**: `podman logs --tail 200 chopshop-app | grep -B5` for
   `check_pending_migrations` — it names the offending migration.
2. **`bin/rails db:migrate:status`** — but treat it as a claim, not evidence.
   `schema_migrations` records intent, so a migration can read `up` while the
   table it should have created does not exist.
3. **Compare the live DB to `db/schema.rb` directly** (this is the step that
   finds it): for each `create_table "X" ... end` block in schema.rb, diff the
   `t.<type> "col"` names against `ActiveRecord::Base.connection.columns(X)`,
   and `connection.tables` against the block names. `ar_internal_metadata` and
   `schema_migrations` are the only legitimate extras; `id` is implicit.
   Measured on this box: `db:prepare` exited clean and reported nothing to do
   while **`scrapbook_items` was missing entirely** and **`composites` still had
   an old shape** (`job_id`/`data`/`state` instead of
   `width`/`height`/`background`/`layers`/`owner`). `db:migrate:status` said
   `up` for both.
4. **Repair surgically, from schema.rb's own DDL** — `db:schema:load` rebuilds
   every table and discards local data. Prefer executing the drifted table's
   `create_table` block plus its `add_index` lines (extract with a regex from
   `db/schema.rb`, run inside `ActiveRecord::Schema.define`). **Guard it: refuse
   to rebuild a table that has rows** and print what it skipped. That makes the
   repair safe to run blind.
5. **Then check users**: a rebuilt/imported dev DB often has ZERO users, so
   every login 401s and each page reads `302` (the login redirect) rather than
   404/500 — which looks like success if you only check status codes. Create one
   with `User.create!(handle: ..., password: ENV["CHOPSHOP_PASSWORD"])`; the
   container already carries that env var, so the secret never has to be printed
   or passed on a command line.
6. **Verify with a SESSION, not with `/up`**: log in, then sweep the pages. A
   302 on `/jobs` means "redirected to login", not "healthy".

Two traps found alongside: the composite PAGE route is `/composite?id=N` (no
`:id` segment, so `/composite/1` is a correct 404) even though
`/composite/:id/recipe` IS a path segment; and `/jobs/:id/file` takes the
filename as `?name=`, not as a path segment — the docs describe the segment
form, which 404s. Reach for `bin/rails routes` before trusting a documented URL.

## A new runner KIND must update every reader of the OLD kind's spec block

A job's artifacts live under a **per-kind key in `spec`** — `spec.plot.rendered`,
`spec.blender.*`, `spec.flux.rendered.images`, `spec.bp.rendered`. When `bp`
absorbed `plot` and `blender`, the job page's source stack kept asking the two
LEGACY accessors (`plot_file` → `spec.plot.rendered`, `blender_file` →
`spec.blender.*`), so a bp job set **neither** and its page rendered no preview at
all — for 56 live jobs, while the Jobs LIST showed a thumbnail for every one of
them, because `Job#preview_file` *had* been taught about bp. `show.html.erb` now
reads `bp_output_file`/`bp_frames` and passes them, and
`job_page_bp_output_test.rb` pins page-vs-list agreement on the artifact, which is
the asymmetry that WAS the bug.

So when you add a runner kind: `grep -rn 'plot_output_file\|blender_output_file\|spec\.plot\|spec\.blender'`
and fix every reader, and add a multi-artifact case (a multi-view blender op
renders SEVERAL files; the stack's old branches showed one).

## Bounded previews (the sources must not outgrow the results)

Three ceilings, all pinned in `job_page_candidate_grid_test.rb` / `job_source_stack_test.rb`:
`.source-stack { max-width: 100% }`, `.variation-tile img { max-height: 220px }`,
and beside the candidates table `.results-side .source-stack .pv-tile { max-width: 132px }`
(it was a column-wide square that out-sized the table it is provenance for).

## The job page's candidates have a List/Grid switch (own key)

`#cs-cand-list` (table) + `#cs-cand-grid` (tiles) with `data-cand-view` buttons in
`.cand-view-bar`, swapped by `hidden`. Its localStorage key is
`chopshop.candidatesView` — deliberately NOT the index's `chopshop.jobsView`, or
switching candidates would flip the Jobs list. **A tile may carry
`data-cs-group`/`data-cs-index` safely**: the stepped viewer reads the playlist
from `#cs-candidates`'s `data-cs-playlist`, not from DOM order, so a second
rendering of one list cannot corrupt prev/next.

## Verifying a view fix when the live checkout is DIRTY (deploy blocked)

`git pull` on the live box **aborts** when another workstream has uncommitted work
there (seen: a `host_sample` model + migration, STATUS/engine tests, docs). Do NOT
`git stash` someone else's in-flight work, and do not `cp` your files over theirs —
that blocks their next pull on the same paths. Two honest alternatives:

1. **Replay the REAL spec of a live job through the fixed code in the container.**
   Dump the spec from production
   (`bin/rails runner '[ids].each { |i| puts JSON.generate(Job.unscoped.find(i).spec) }'`),
   stage it as `/tmp/live-bp-specs.txt`, and write a DISPOSABLE test
   (`test/controllers/tmp_*_test.rb`) that parses it, creates a job with it, and
   asserts the page renders the artifact + prints the legacy accessors beside it
   (they are `nil` — that is the proof of the bug and of the fix). Delete the test
   afterwards; `git status --porcelain` must come back clean.
2. **Count the blast radius from production** (read-only): how many jobs have the
   artifact and what the old readers returned for them.

A bare `ActionDispatch::Integration::Session` is the wrong probe: it 403s
(`allow_browser`, then CSRF) and `session.get` returns an Integer, not a response —
use the suite's own harness (`post login_path, headers: {User-Agent: MODERN_UA}`),
which is what the tests already do correctly.

## Pitfalls

- **A form writer that reads a control which does not exist composes `false`.**
  The spec builders do `boxOn('id')` / `fieldValue('id')`, which return
  `false`/`''` for a missing element, so a key whose control was never added is
  not merely unexposed — the block is composed with a value nobody chose. Two
  real cases: every `tune` block silently wrote `contact_sheet: false` (turning
  the bench's contact sheet off) and every `node_reduce` block `verify: false`
  against a documented default of ON. Pin the structure: for each panel, assert
  every id its writer reads exists in the DOM.
- **A cleared numeric list coerces to `[0]`, a value that means something.**
  `Number('')` is 0, so a cleared `filter_speckle` box posted a real sweep axis
  nobody asked for. Drop blank entries BEFORE the numeric coercion, on every
  page that writes a number list.
- **A control whose vocabulary belongs to the other repo must not hardcode it.**
  `validation.variants` accepts `{enabled: true, transforms: [...]}` against a
  CLOSED, ORDERED list the print check refuses an unknown name against. The
  studio has no config copy of those names (the proof page prints them from a
  finished run's manifest), so the subset is a free-text box and the runner stays
  the only source of truth — a hardcoded 12-name checkbox grid would be a second
  copy that drifts.
- **A broken upstream migration (`add_palette_to_composites`) that references a missing `composites` table blocks everything downstream (`add_steps_state_to_jobs`) and every page 500s.** The fix is not to reset the DB: create the missing table in a migration with an earlier timestamp than the broken one (e.g., `202609270...` before `20260928000500`), so the column addition runs against a real table. Verify with `podman exec chopshop-app bin/rails db:migrate:status`; do not seed the live DB.
- **A cleared-gate checklist over-claims when the ban was never on.** The proof
  page marks a gate CLEARED from the mere ABSENCE of its finding, so with
  `allow_gradients: true` in the spec it claims "no gradient declaration" for a
  check that never ran. Nothing server-side catches this: the markup is right and
  the test asserts the clearance. Gate a clearance on the spec's own banning flag
  (`stats["allow_gradients"]` exists; the raster flag is not echoed at all) or do
  not claim it.
  In `table-layout: fixed` a column's width never grows to fit its content —
  wider content overflows. `.cs-row-actions` is `flex-wrap: nowrap;
  justify-content: flex-end`, so when its buttons outgrow the column they spill
  LEFT over the cell before it (State) and the state pill reads as "under" a
  button. Adding a control to a fixed-table actions column means widening its
  `nth-child(n)` width in the SAME change — the proofs-table download button
  and the `74px → 122px` actions width (plus `58px → 54px` State) were one
  edit, not two.
- **Popups have exactly one close mechanism; do not add a second.** The
  standard is a × glyph (`.popup-close`) in the top-right of `.popup-head`
  (`justify-content: space-between`), plus backdrop click (the `.popup` element
  IS the full-viewport backdrop, so `ev.target === pop` closes it) and Escape.
  Escape must be a `keydown` listener — a `ev.key === 'Escape'` check inside a
  `click` handler never fires (dead code). A "Close" word button
  (`popup-close-text`) was a second mechanism; the fix was deleting that class
  and its CSS rule, and `popup_close_standard_test.rb` now pins it.

- **A subagent delegation can loop if a bad payload repeats (e.g., 1907 copies of the same task).** Before dispatching multiple tasks, count your entries; if `delegate_task` reports a count over the concurrent limit, stop immediately — the payload got corrupted. Verify with `action='list'` that exactly one child runs; read its live transcript (`deleg_.../task-*.log`) rather than polling results blindly. End the turn so the single result can deliver; do not re-dispatch without fixing the payload first.
- **A background process's watch pattern fires on its STARTUP line, and Hermes can
  deliver that notification late — after you have already killed the process.**
  A "listening on …" or "DevTools listening" banner arriving mid-session is
  usually not a new process: re-check the port with `ss -ltnp` (and the pid)
  before doing anything. Restarting on the strength of a stale banner starts a
  second copy on a busy port.
- **`pkill -f <pattern>` kills your own shell** when the pattern appears in the
  command line you just wrote (it did, twice). Kill by port via `ss -ltnp`.
  **`pgrep -af/-c` self-matches the same way** — a count of 1 for
  `pgrep -c -f "chopshop_flux serve"` means the shell running the command
  matched, not that a server survived. Filter the result
  (`grep -vE 'bash -c|pgrep|snap-'`) or check the port instead; the port cannot
  lie about itself.
- **The README documents the pages.** A column change makes its bullet stale, and
  the popup is called **"Findings & detail"**, not "Report". Grep the README for
  the column names you removed. Do not write a run count into it — it rots.
- **Run the page in a real browser before calling it done; structure tests pass
  while broken text ships.** A fuzzy `patch` matched the first line of a
  multi-line ERB comment and closed it early, so the comment's own body rendered
  as visible page text under the footer. Nothing in the suite noticed, because the
  structure was still correct. Check the rendered body for scaffolding (`<%#`,
  `%>`, `FluxConf::`, `card[:`) and keep a test asserting none of it appears.
- **`.help-notes` is scoped to `#csModalBody`.** The same `dl` inside a card needs
  its own `.card .help-notes` rule or it renders with browser defaults.
- **Log in over HTTP, not through the form.** The gate form is re-parented into a
  glass modal, so calling `.submit()` on it from the page is unreliable. POST
  `/login` (scrape `authenticity_token`, send `password`) with `urllib`, then
  `Network.setCookie` the session cookie into CDP.
  **On production that POST must go over HTTPS, or it 422s.** The session cookie
  is issued `secure`, so a plain `http://127.0.0.1:3001` client keeps it in the jar
  but never sends it back: the POST lands on a fresh session, the session-bound
  authenticity token mismatches, and the failure reads as "Unprocessable Content"
  (422) rather than a CSRF message. Production also `force_ssl`-redirects every
  plain GET to `https://`, so any post-login read comes back 302 with an empty
  body — indistinguishable from "not signed in". Drive `https://<public-host>`
  from the box itself: the cookie travels, the pages render, and it exercises the
  public layer (Cloudflare → nginx) at the same time. Telling a 422 (CSRF) from a
  401 (wrong password — `authenticate` renders `:unauthorized`) is what
  identifies this in one step. Embed the password with
  `json.dumps`, never `repr(...).replace("'", '"')` — that breaks on a password
  containing a quote and the failure looks like a wrong password.
- **An agent driving the studio over HTTP must (a) send CSRF as the `X-CSRF-Token`
  HEADER with the meta token from an authenticated page, not the form's
  `authenticity_token` field — that field is session-bound and goes stale the
  moment login rotates the session, and a stale one 422s; (b) send
  `Accept: application/json` ONLY to JSON endpoints (`/jobs/upload`,
  `/proofs/:id/ask_jev`), never to `POST /jobs` create — create returns an HTML
  302 redirect on success and (before the JSON-422 fix) a bare `render :new`
  had no JSON template, so an `Accept: application/json` create that hit an
  error 500'd with MissingTemplate instead of returning the reason.
- **A blurb's length is a pinned contract, not prose.** Two tests hold it:
  `page-head-blurb--long` is listed per-page in `responsive_head_test.rb` (the
  "long blurbs" array vs the "short" one) — shorten a blurb and drop `--long`,
  and you must move the page across that list or the test fails. And
  `page_head_uniformity_test.rb`'s "blurb after the row closed" check is
  indent-anchored (`\n  </div> ... \n  <p class="page-head-blurb">`, both tags
  at 2 spaces): a blurb INSIDE the row follows a nested child's `</div>` at 4
  spaces, so a loose `</div> ... <p>` regex would false-positive the moment the
  blurb loses its `--long` class and the exact `">` match breaks. Anchor to the
  row's own 2-space indent, never a bare `</div>`.
- **The container is the app, AND it is the only Ruby on the authoring box.**
  Edits under `~/chopshop-studio` are bind-mounted into
  `chopshop-app` at `/app` (`podman inspect chopshop-app` shows
  `bind <authoring-box>/chopshop-studio -> /app`), so a file written
  on the host is syntax-checkable and testable in the container with nothing
  copied, synced, or rsynced. Run everything as
  `podman exec chopshop-app sh -lc 'cd /app && …'`. The password is
  `podman exec chopshop-app printenv CHOPSHOP_PASSWORD`. Do not print it, and do
  not commit it anywhere.
  **The host itself has NO Ruby at all** — no `/usr/bin/ruby`, no `bundle`,
  no `rails` — so `bin/rails test` on the host fails with `env: 'ruby': No such
  file or directory`, and `ruby -c` is unavailable. That is expected, not a
  broken checkout. **`chopshop-app` may be EXITED** (it was, for a day): start it
  with `podman start chopshop-app` rather than concluding the box is unusable.
  **Do not go looking for the suite on another machine.** The studio is deployed
  on the live server (`ssh -p <port> -i <key> <user>@<host>`), which has
  Ruby 3.3.8, the running `chopshop-studio-1` studio container and the LIVE database (323
  jobs, 60k prompt_sources) — but it is a DEPLOY TARGET, not where the code is
  authored, and the local container already answers everything the suite needs.
  Reach for it only to read or change production data.
- **HELMET RULE:** read a context/notes file for the box's real topology BEFORE the first command, not after something fails on it. The notes claim this app is `systemd`+native-Rails on the live box with no container; the AUTHORING box has the repo bind-mounted into `chopshop-app` with Ruby 3.3.12, and that is where every `bin/rails test` belongs. Both facts are true of different boxes and the note conflates them. A failed `ruby` lookup is the cheapest possible signal that the topology was assumed rather than read — treat it as "I have the wrong box", never as "this box cannot run it".

**The container's dev DB can be behind the checkout, and then EVERY page 500s
  before your code runs.** `check_pending_migrations` raises, `/login` returns the
  Rails error page (title reads "Action Controller: Exception caught"), and
  `bin/rails test` stays green throughout because the test DB is prepared
  separately. Check `bin/rails db:migrate:status` in the container before blaming
  an edit. A DB missing a table outright (`composites`) will not migrate forward
  either — `AddPaletteToComposites` dies on `Could not find table 'composites'`.
  **Do not reset or reseed it.** Verify the real code over a static server
  instead: a scratch integration test writes `response.body` to `tmp/`, then copy
  `app/javascript/*.js` and `app/assets/stylesheets/*.css` into a scratch dir
  UNDER THE DIGEST NAMES THE DUMP'S OWN `importmap` JSON USES — read them out of
  the dump, since a renamed module silently breaks the graph —
  `python3 -m http.server`, and drive that in a browser. The inline, classic
  script and the deferred ES modules both then run for real.
- **Push with the token and verify the push via the GitHub API**, not git's
  self-report; a rejected push is easy to miss when it is behind upstream. Pushing
  to an explicit URL leaves the local tracking ref stale — refresh it with
  `git fetch <url> main:refs/remotes/origin/main`.
- **A container cannot reach a service bound to the HOST's loopback.** Measured:
  with the flux service on `127.0.0.1` the studio container gets `ECONNREFUSED`;
on `0.0.0.0` it gets 200 via `host.containers.internal`. Same-box is not the same
  as reachable when one end is in a container.
- **A test double can mask a wrong type.** `FluxClient.render` returns a Hash of
  `{name:, bytes:, content_type:, meta:, entry:}`; a probe that called
  `.bytesize` on it failed while the controller (and the double mirroring the real
  shape) were both correct. Check the real return value against the live service
  before "fixing" the caller.
- **A new scrapbook kind must be added to BOTH `ScrapbooksController#kind_from_name`
  AND `ScrapbookItem::KINDS`.** `kind_from_name` had a `flux_` -> `"flux"` branch
  long before `KINDS` listed `flux`, so the first time a generated raster was
  saved `ScrapbookItem.create!` raised RecordInvalid — surfaced as an opaque 422
  rather than the validation message. Adding the branch without the KINDS entry
  is a silent trap: grep both before shipping a new kind.
- **A flux batch (images > 1) stores every raster, not the first.**
  `FluxClient.render` returns `entries:` (all fetched rasters) plus the first at
  the top level; `RunJob` writes each to `storage/uploads` and records them in
  `spec.flux.rendered.images` (read back by `Job#flux_variations`). The job page
  shows them in a `.variations-grid` (larger than the 78x54 `.preview-grid` dock),
  and each tile's Save posts to `scrapbook/save_upload` — a LOCAL-upload copy,
  not the runner-fetching favourite, because a generated raster has no runner
  file behind it.

- **The FLUX provenance archive tests need `7z` on PATH.** `FluxArchive#build`
  shells out to `7z`/`7za`/`7zr` (array argv, never a shell string) and raises
  `Unavailable` when none is found — the model degrades, but `FluxArchiveTest`
  exercises the REAL build and does not skip, so a container without
  `p7zip-full` fails ~8 tests as `FluxArchive::Unavailable`. Fix:
  `podman exec chopshop-app sh -lc 'apt-get update && apt-get install -y p7zip-full'`
  (Debian trixie). The LIVE box needs 7z too, or the Download→7z feature
  reports `Unavailable` instead of producing an archive.
- **The scrapbook drawer's close is an orb, and the login page's sunspot effect
  is reusable.** Its full accent is the three `.login-sun-*` spans dropped
  inside `.scrapbook-close` — they are self-contained (turn rates and balance
  declared on the class, all keyframes global), so any round element wears the
  same living light with no second copy of the recipe. The thin ✕ needs
  `position: relative; z-index: 1` to stay above the absolutely-positioned
  layers, and `scrapbook_share_screen_test.rb` pins the
  `.scrapbook-close`/`.scrapbook-close-orb` structure (names, `display:none`→
  `flex` open rule, `radial-gradient`/`box-shadow` on the orb) — keep those.

- **A page's route and its NAV presence are two different registries.** STATUS
  was first added to the header nav, then moved out to a footer "check engine
  light" orb (an `<a href=status_path>`, not a popup trigger) — and the nav
  ordering lists had to DROP it while the page-head/head-alignment VIEW
  registries KEPT `pages/status.html.erb` (the page still renders, it is just
  reached from the footer). When a page leaves the nav, only the
  nav-ordering/"last link" assertions move (plot_page_test pinned PLOT as last;
  head_action_size/head_alignment/responsive_head nav lists); the PAGES
  registry and the assert_equal N head-alignment count stay.
- **The footer renders on EVERY page, including /login.** It sits OUTSIDE the
  `<% if current_user %>` block, so any footer chrome that reports the
  signed-in owner must itself be gated on `current_user` — the check-engine
  light is, and that is why it does not leak onto the login page.
- **ML/ranking config lives in `app/models/telemetry.rb`** (`Telemetry.metrics`
  + `Telemetry::CONFIG`), transcribed verbatim from chopshop-svg's
  `triage_ranker.py`/`triage.py`. The house pattern is config-in-a-model-class
  (FluxConf/PlotConf precedent), not a helper, and the values are shipped
  constants — read-only, never a settings form. `telemetry_body` escapes first
  then swaps `<mono>` markers, so a config string cannot inject markup.

- **A second `@media (max-width: 860px)` block at the top of application.css
  breaks `jev_remediation_test`** — it reads the FIRST 860px block verbatim. New
  phone rules belong INSIDE the existing 860px block, not in a fresh one.
  Likewise `page_head_uniformity_test`/`responsive_head_test` read the head row
  up to the first line that starts with two spaces + `</div>`, so a head-row
  control must close INLINE, not span multiple lines.
- **The jobs index has a List/Grid toggle now.** Both views always render
  (`#jobs-list` table + `#jobs-grid` cards); `#jobs-grid` ships `hidden` so list
  is the no-JS default. The toggle reads/writes localStorage `chopshop.jobsView`
  and toggles `hidden` + `body.jobs-view-grid` + aria-pressed via a delegated
  listener bound once behind a `window` guard (survives Turbo body swaps). The
  grid card reuses `Job#preview_file`/`#preview_from_upload?` exactly like the
  table's thumb, and the save-to-scrapbook icon splits on `preview_from_upload?`:
  the fav partial for runner files, `scrapbook_save_upload` button_to for
  uploads (the fav partial's runner-fetching handler 502s on a generated
  raster). Send-to-run-job is `button_to reuse_job_path(job, name: "source.png")`
  gated `done && !flux?`.

- **A config page that documents a runner's defaults must MIRROR the runner's
  actual constants, not invent its own.** When the BLENDER runner + page were
  added, the page's `BlenderConf` shipped `depth 0.25 / bevel_depth 0.0 / size
  800x600 / engine "BLENDER_EEVEE_NEXT"` while chopshop-plot actually defaulted
  to `0.5 / 0.02 / 1024x1024 / "workbench"` — the page lied about what was
  rendered (RunJob falls back to `BlenderConf::DEFAULT_*` when the operator
  omits a block, so the recorded facts were wrong too), and the engine-vocab
  divergence broke the round-trip outright (the service accepts only
  `workbench`/`eevee`, not Blender's internal names). This is ONE failure class
  with three faces, all caught by a cross-repo review: (a) default values,
  (b) the token env var — blender is an OPERATION on the chopshop-plot service,
  so `BlenderClient.token` reads `CHOPSHOP_PLOT_TOKEN`, never an invented
  `CHOPSHOP_BLENDER_TOKEN` (one service, one token), and (c) a spec field the
  service doesn't have — the studio advertised a `source` SVG alternative that
  the service refused for a missing `elements` list. When a new runner kind is
  wired, diff its client + config model + page against the SERVICE's actual
  contract (field vocabulary, defaults, token var, response shapes) and pin the
  verbatim values in the page test.

## References

- `references/studio-atomic-commit.md` — atomic commit verification order for multi-file studio changes (importmap pins + new modules + DB blocker separation; container vs production service distinction).

## Production job queue (Solid Queue) — not UI, but lives in this app
Jobs are serialised through Solid Queue: one `runs` queue, one worker thread
(`config/queue.yml`) = no two jobs hit a runner (or flux) at once. `RunJob` is
the gate; `MAX_QUEUE = 255` caps the waiting queue; `jobs.active_job_id` lets
`#cancel` discard a still-queued entry (`SolidQueue::Job#discard`) before it
runs, and the cooperative state check in `RunJob#perform` is the backstop.

- **A NEW ASSET 500s EVERY PAGE until `assets:precompile` runs.** This
  deployment serves `/assets` from a precompiled `public/assets` with a
  `.manifest.json`, and Propshaft resolves `image_tag` through it — so a new
  PNG is missing from the manifest and **every page** dies with
  `Propshaft::MissingAssetError`, login included. A restart does NOT help and
  is actively misleading: the file is on disk and a fresh `rails runner`
  resolves it fine, so the asset looks present to every check you would
  naturally reach for. Deploy order is `assets:precompile` THEN restart:
  `RAILS_ENV=production bin/rails assets:precompile && systemctl --user
  restart chopshop-rails`. Confirm with
  `python3 -c "import json;print('maint-worker' in open('public/assets/.manifest.json').read())"`
  rather than with the file's existence.

- **A test that POSTs params by hand cannot see a form whose `name`s are
  wrong.** `form_with url:` derives its scope from the ROUTE NAME, so a form
  built with only `url:` posts `<route>[field]` while the controller reads
  `params[:something_else]` — every field arrives empty, the request succeeds,
  the suite is green, and the only evidence is an artefact produced by a REAL
  user (here, a filed GitHub issue reading `_(not given)_` in all three
  sections). Pin the rendered `name` attributes:
  `form.css("input, select, textarea").map { |e| e["name"] }` compared against
  the exact expected list. It is the only assertion that catches the mismatch,
  and it costs one line.

- **A `fetch` submit carries no Referer, so `request.referer` is not the
  page.** Anything the popup reports about "where the reporter was" must come
  from a hidden field the JS stamps at submit (`location.pathname +
  location.search` — never `location.href`, which publishes the studio's own
  origin into every report), with the referer only as a fallback and an
  explicit "not reported" when neither exists. `request.path` is the endpoint
  itself, so the naive fallback names the wrong page.

- **Solid Queue in Puma must be `:async`, never the default `:fork`.** With the
  Solid Queue tables in the PRIMARY SQLite (the case here — `SolidQueue.connects_to`
  is nil by default, so it uses the primary connection and the tables belong in
  `db/migrate/`), forking a supervisor child that then forks workers leaves two
  processes writing one SQLite file. `config/puma.rb` needs
  `solid_queue_mode :async` beside `plugin :solid_queue if ENV["SOLID_QUEUE_IN_PUMA"]`.
  Verify a live boot by querying `SolidQueue::Process`: healthy async shows
  `Supervisor(async)`/`Dispatcher`/`Worker` all with the SAME pid.
- **`db:migrate` / `rails runner` on the live box fail with `Missing secret_key_base`**
  unless the env file is sourced first: `set -a; . ~/.chopshop-studio.env; set +a`.
  Deploy order: pull → `db:migrate` (sourced) → `RAILS_ENV=production bin/rails
  assets:precompile` (ONLY when the deploy adds or removes an asset) → ensure
  `SOLID_QUEUE_IN_PUMA=1` in the env → `systemctl --user restart chopshop-rails`
  → verify via `SolidQueue::Process`.
- **The app's environment is `~/.chopshop-studio.env`, NOT
  `~/.hermes/.env`.** The systemd unit's `EnvironmentFile` is the first; the
  second is where an agent keeps its own copy of a token. They are different
  files, so a token added only to the Hermes one is invisible to the studio —
  copy the value across (never symlink; the two are edited for different
  reasons). Any feature that reads a secret should SAY SO when it is unset
  rather than failing quietly, because that state is otherwise indistinguishable
  from a broken button.
- **A fine-grained PAT cannot push.** `geeze`'s `CHOPSHOP_GITHUB_TOKEN` carries
  `issues: write` only, so `git push` with it answers `403 Write access to
  repository not granted`. That is correct scope, not a broken token: issues
  work, pushes do not. Deploy by copying the changed paths (`tar` over ssh)
  after confirming `git status --porcelain` is clean on the live checkout and
  `git merge-base --is-ancestor <local-base> HEAD` holds.
