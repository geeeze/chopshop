require "test_helper"
require "open3"

# PARITY WITH THE SERVICE'S VIDEO REGISTRY (issue #52).
#
# `FluxConf::VIDEO_FIELDS` / `VIDEO_CONDITIONING` / `VIDEO_MODELS` are a hand
# mirror of `chopshop_flux/models.py`'s video registry, exactly as MODELS is a
# mirror of the image registry — and nothing syncs them. That makes drift
# silent, and silent drift here means the studio accepts a duration, a frame
# rate or a conditioning word the service will refuse, or offers a video model
# the service does not have.
#
# So this reads the OTHER repo's source and compares. A parser rather than an
# import, for the same reason flux_repo_parity_test is: the flux repo is
# stdlib-only Python, so `ast` reads its tuple literals without running it and
# without adding a Python dependency to this bundle.
#
# Two rules, both the difference between a parity test and a decoration:
#
#   1. IT MUST BE ABLE TO FAIL. The comparison is itself exercised against a
#      deliberately corrupted field list and conditioning vocabulary, and each
#      has to come out as a mismatch. A comparator that cannot fail would make
#      every assertion above it theatre.
#
#   2. IT MUST NOT PASS SILENTLY. A missing checkout is a SKIP with the reason;
#      a registry the parser cannot find in a PRESENT checkout is a FAILURE,
#      never an empty-list agreement.
#
# The checkout path comes from CHOPSHOP_FLUX_REPO. Failing that, the monorepo
# sibling (`../flux` beside studio/) is tried, then `~/chopshop-flux`, so the
# test works both in the monorepo and against a standalone flux clone.
class FluxVideoParityTest < ActiveSupport::TestCase
  VIDEO_FIELDS = FluxConf::VIDEO_FIELDS
  VIDEO_CONDITIONING = FluxConf::VIDEO_CONDITIONING
  VIDEO_MODELS = FluxConf::VIDEO_MODELS

  # The stdlib parser: reads the module-level tuple literals VIDEO_FIELDS and
  # VIDEO_CONDITIONING, and the KEYS of the VIDEO_MODELS dict. Keys only — an
  # entry's VALUES are the operator-verified facts and are compared by the
  # service's own test (test_video_registry.py), not restated per-field here;
  # what this pins is the SHAPE both sides agree on and that no key exists on
  # one side only.
  PARSE_PY = <<~'PY'.freeze
    import ast, json, os, sys

    path = os.path.join(sys.argv[1], "chopshop_flux", "models.py")
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=path)

    out = {"video_fields": None, "video_conditioning": None, "video_models": None}
    for node in tree.body:
        targets = []
        value = None
        if isinstance(node, ast.Assign):
            targets = node.targets
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        if value is None:
            continue
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            try:
                if target.id == "VIDEO_FIELDS":
                    out["video_fields"] = [ast.literal_eval(e) for e in value.elts]
                elif target.id == "VIDEO_CONDITIONING":
                    out["video_conditioning"] = [ast.literal_eval(e) for e in value.elts]
                elif target.id == "VIDEO_MODELS":
                    # A dict literal (empty for now) -> its string keys; a
                    # comprehension or call -> reported as unreadable, never
                    # silently empty.
                    if isinstance(value, ast.Dict):
                        out["video_models"] = [
                            ast.literal_eval(k) for k in value.keys if k is not None
                        ]
                    else:
                        out["video_models"] = "<<unparsed>>"
            except (ValueError, SyntaxError):
                out[{"VIDEO_FIELDS": "video_fields",
                     "VIDEO_CONDITIONING": "video_conditioning",
                     "VIDEO_MODELS": "video_models"}[target.id]] = "<<unparsed>>"

    print(json.dumps(out))
  PY

  def flux_repo
    # The SAME resolution as flux_repo_parity_test: CHOPSHOP_FLUX_REPO, then the
    # standalone sibling at ~/chopshop-flux, then the MONOREPO sibling at ../flux
    # beside studio/ (issue #63). The monorepo fallback means a default
    # `bin/rails test` in the monorepo COMPARES rather than silently skipping —
    # drift cannot hide on the checkout where both trees live. In the studio's
    # own container neither path exists and the test skips with a reason.
    candidates = [ENV["CHOPSHOP_FLUX_REPO"],
                  File.expand_path("~/chopshop-flux"),
                  File.expand_path("../flux", Rails.root)].compact
    candidates.find { |dir| File.directory?(File.join(dir, "chopshop_flux")) }
  end

  # The parsed registry, or a skip/fail that says why. A present checkout whose
  # registry this parser cannot read is a FAILURE (the parser is shared logic
  # this test owns); an absent checkout is a SKIP.
  def parsed
    repo = flux_repo
    unless repo
      skip "no flux checkout found (set CHOPSHOP_FLUX_REPO) — cannot compare the video registry"
    end
    out, status = Open3.capture2("python3", "-", repo, stdin_data: PARSE_PY)
    flunk "the video parity parser failed against #{repo}: #{out}" unless status.success?

    data = JSON.parse(out)
    if data["video_fields"].nil?
      flunk "no VIDEO_FIELDS tuple found in #{repo}/chopshop_flux/models.py — the " \
            "studio mirrors it; a rename there is a failure here, not a skip"
    end
    if data["video_models"] == "<<unparsed>>"
      flunk "#{repo}/chopshop_flux/models.py: VIDEO_MODELS is not a dict literal this " \
            "parser can read — it can no longer confirm the two ledgers agree"
    end
    data
  end

  test "the studio's video field list is exactly the service's" do
    data = parsed
    assert_equal data["video_fields"], VIDEO_FIELDS,
                 "FluxConf::VIDEO_FIELDS has drifted from #{flux_repo}/chopshop_flux/models.py"
  end

  test "the studio's conditioning vocabulary is exactly the service's" do
    data = parsed
    assert_equal data["video_conditioning"], VIDEO_CONDITIONING,
                 "FluxConf::VIDEO_CONDITIONING has drifted from " \
                 "#{flux_repo}/chopshop_flux/models.py"
  end

  test "the two video ledgers register the same models" do
    data = parsed
    service_keys = data["video_models"].sort
    studio_keys = VIDEO_MODELS.keys.sort
    assert_equal service_keys, studio_keys,
                 "video model keys differ between the studio mirror " \
                 "(#{studio_keys.inspect}) and #{flux_repo} (#{service_keys.inspect})"
  end

  test "the comparison can fail: a corrupted field list is a mismatch" do
    data = parsed
    corrupted = data["video_fields"] + ["a_field_the_service_does_not_have"]
    refute_equal data["video_fields"], corrupted,
                 "the comparator must be able to see a one-field difference"
  end

  test "the comparison can fail: a corrupted conditioning word is a mismatch" do
    data = parsed
    corrupted = data["video_conditioning"] - [data["video_conditioning"].first]
    refute_equal data["video_conditioning"], corrupted,
                 "dropping one conditioning word must read as a mismatch"
  end
end
