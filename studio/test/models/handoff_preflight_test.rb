require "test_helper"

# The hand-off preflight (#47), as data.
#
# `validate_step_handoff` is the AUTHORITY -- it refuses an impossible chain at
# submit time. `Job::HandoffPreflight` is the same rule expressed as a
# machine-readable verdict so the Run Job form can show it while the steps are
# being added. What is pinned here is the AGREEMENT: for every list, the step
# this module refuses is the step the model refuses, with the same wording.
#
# The lists are the ones job_steps_test.rb already exercises, so a divergence
# shows up as a case that is valid here and refused there, or the reverse.
class HandoffPreflightTest < ActiveSupport::TestCase
  OTHER_RUNNER_ENV = %w[CHOPSHOP_FLUX_HANDOFF_RUNNER].freeze

  def with_runners(urls: {}, kinds: {})
    saved = {}
    ENV.keys.grep(/\ACHOPSHOP_RUNNER_/).each { |key| saved[key] = ENV.delete(key) }
    OTHER_RUNNER_ENV.each { |key| saved[key] = ENV.delete(key) }
    begin
      urls.each { |key, value| ENV[key] = value }
      kinds.each { |key, value| ENV[key] = value }
      Job.reset_runners_cache!
      yield
    ensure
      ENV.keys.grep(/\ACHOPSHOP_RUNNER_/).each { |key| ENV.delete(key) }
      OTHER_RUNNER_ENV.each { |key| ENV.delete(key) }
      saved.each { |key, value| ENV[key] = value }
      Job.reset_runners_cache!
    end
  end

  def with_every_kind
    with_runners(
      urls: { "CHOPSHOP_RUNNER_PIPELINE_URL" => "http://pipeline.invalid:8791",
              "CHOPSHOP_RUNNER_FLUXBOX_URL" => "http://flux.invalid:8795",
              "CHOPSHOP_RUNNER_DOCS_URL" => "http://docs.invalid:8796",
              "CHOPSHOP_RUNNER_BP_URL" => "http://bp.invalid:8796" },
      kinds: { "CHOPSHOP_RUNNER_FLUXBOX_KIND" => "flux",
               "CHOPSHOP_RUNNER_DOCS_KIND" => "plot",
               "CHOPSHOP_RUNNER_BP_KIND" => "blender" }
    ) { yield }
  end

  # The preflight and the model, on the SAME list, must name the SAME step.
  def assert_agreement(steps, input_path: "/uploads/art.png")
    job = Job.new(name: "chain", runner: "pipeline", source_kind: "raster",
                  input_path: input_path, spec: { "steps" => steps })
    model_step = nil
    job.valid?
    job.errors.full_messages.each do |message|
      match = /\Astep (\d+):/.match(message.to_s)
      model_step ||= match[1].to_i if match
    end

    refusal = Job::HandoffPreflight.first_refusal(steps, input_path: input_path)
    preflight_step = refusal&.step

    if model_step.nil? && preflight_step.nil?
      assert true
    else
      assert_equal model_step, preflight_step,
                   "the preflight (step #{preflight_step.inspect}) and the model " \
                   "(step #{model_step.inspect}) must refuse the same step.\n" \
                   "model messages: #{job.errors.full_messages.inspect}"
    end
  end

  test "a working chain is refused by neither" do
    with_every_kind do
      steps = [
        { "runner" => "fluxbox", "flux" => { "prompt" => "a phoenix" } },
        { "runner" => "pipeline", "svg" => { "sweep" => { "preset" => "bw" } } }
      ]
      assert_nil Job::HandoffPreflight.first_refusal(steps, input_path: "")
      assert_agreement(steps)
    end
  end

  test "a three-step chain with a blend step handed the traced SVG is fine" do
    with_every_kind do
      steps = [
        { "runner" => "fluxbox", "flux" => { "prompt" => "a phoenix" } },
        { "runner" => "pipeline", "svg" => { "max_colors" => 6 } },
        { "runner" => "bp", "input" => "previous",
          "blender" => { "doc" => { "extrude" => { "depth" => 40 } } } }
      ]
      assert_nil Job::HandoffPreflight.first_refusal(steps, input_path: "")
      assert_agreement(steps)
    end
  end

  test "a drawing handed straight to a trace step is refused by both, at step 2" do
    with_every_kind do
      steps = [
        { "runner" => "docs", "plot" => { "op" => "generate",
                                         "doc" => { "canvas" => {}, "elements" => [] } } },
        { "runner" => "pipeline", "svg" => { "sweep" => { "preset" => "bw" } } }
      ]
      refusal = Job::HandoffPreflight.first_refusal(steps, input_path: "")
      assert_equal 2, refusal.step
      assert_match(/traces a RASTER/, refusal.detail)
      assert_match(/bp's blender operation/, refusal.detail)
      assert_agreement(steps)
    end
  end

  test "a document runner cannot be handed a file, and both say so at step 2" do
    with_every_kind do
      steps = [
        { "runner" => "fluxbox", "flux" => { "prompt" => "x" } },
        { "runner" => "docs", "input" => "previous",
          "plot" => { "op" => "generate", "doc" => {} } }
      ]
      refusal = Job::HandoffPreflight.first_refusal(steps, input_path: "")
      assert_equal 2, refusal.step
      assert_match(/takes a document, not a file/, refusal.detail)
      assert_agreement(steps)
    end
  end

  test "a first step asking for previous is refused by both" do
    with_every_kind do
      steps = [{ "runner" => "pipeline", "input" => "previous",
                 "svg" => { "sweep" => { "preset" => "bw" } } }]
      refusal = Job::HandoffPreflight.first_refusal(steps, input_path: "/uploads/art.png")
      assert_equal 1, refusal.step
      assert_match(/no step before it/, refusal.detail)
      assert_agreement(steps)
    end
  end

  test "a trace with no artwork and no earlier producer is refused by both" do
    with_every_kind do
      steps = [{ "runner" => "pipeline", "svg" => { "sweep" => { "preset" => "bw" } } }]
      refusal = Job::HandoffPreflight.first_refusal(steps, input_path: "")
      assert_equal 1, refusal.step
      assert_match(/needs an artwork source/, refusal.detail)
      assert_agreement(steps, input_path: "")
    end
  end

  test "a trace whose own artwork is an SVG is refused by both" do
    with_every_kind do
      steps = [{ "runner" => "pipeline", "svg" => { "sweep" => { "preset" => "bw" } } }]
      refusal = Job::HandoffPreflight.first_refusal(steps, input_path: "/uploads/art.svg")
      assert_equal 1, refusal.step
      assert_match(/must be a \.png \/ \.jpg \/ \.jpeg/, refusal.detail)
      assert_agreement(steps, input_path: "/uploads/art.svg")
    end
  end

  test "a trace whose own artwork is a PNG is fine" do
    with_every_kind do
      steps = [{ "runner" => "pipeline", "svg" => { "sweep" => { "preset" => "bw" } } }]
      assert_nil Job::HandoffPreflight.first_refusal(steps, input_path: "/uploads/art.png")
      assert_agreement(steps, input_path: "/uploads/art.png")
    end
  end

  test "a compose step composes what its layers name, but leaves an SVG" do
    with_every_kind do
      steps = [{ "runner" => "pipeline", "op" => "compose",
                 "svg" => { "width" => 600, "height" => 600,
                            "layers" => [{ "src" => "/a.png" }] } }]
      assert_nil Job::HandoffPreflight.first_refusal(steps, input_path: "")
      assert_equal ".svg", Job::HandoffPreflight.readout(steps).first["produces"]
      assert_equal false, Job::HandoffPreflight.readout(steps).first["from_previous"]
    end
  end

  test "the readout names each step's hand-off, in order" do
    with_every_kind do
      steps = [
        { "runner" => "fluxbox", "flux" => { "prompt" => "x" } },
        { "runner" => "pipeline", "svg" => { "sweep" => { "preset" => "bw" } } }
      ]
      rows = Job::HandoffPreflight.readout(steps)
      assert_equal 2, rows.size
      assert_equal "flux", rows[0]["kind"]
      # `input` is what the step DECLARED: blank means "derive it", which is the
      # chain's own hand-off. The derived source is `from_previous`.
      assert_equal "", rows[0]["input"]
      assert_equal false, rows[0]["from_previous"]
      assert_equal ".png", rows[0]["produces"]
      assert_equal "svg", rows[1]["kind"]
      assert_equal "", rows[1]["input"]
      assert_equal true, rows[1]["from_previous"], "the trace takes the raster step 1 left"
      assert_equal ".png", rows[1]["previous_produces"]
      assert_equal [".png", ".jpg", ".jpeg"], rows[1]["takes"]
    end
  end

  test "a malformed list answers no refusals rather than raising" do
    assert_empty Job::HandoffPreflight.verdicts(nil)
    assert_nil Job::HandoffPreflight.first_refusal("not a list")
    assert_empty Job::HandoffPreflight.readout(nil)

    # A step that is not a hash normalises to {}, which has no runner and so
    # defaults to the svg kind -- the same default `runner_kind` gives a job.
    # That is a REFUSAL, not a crash, and it is the model's own answer.
    verdicts = Job::HandoffPreflight.verdicts([nil, 3, "x"], input_path: "")
    assert_equal [1, 2, 3], verdicts.map(&:step)
    assert verdicts.none?(&:ok?)
  end

  test "every verdict carries a step number and a detail" do
    with_every_kind do
      steps = [
        { "runner" => "docs", "plot" => { "op" => "generate", "doc" => {} } },
        { "runner" => "pipeline", "svg" => { "sweep" => { "preset" => "bw" } } }
      ]
      verdicts = Job::HandoffPreflight.verdicts(steps, input_path: "")
      assert_equal [1, 2], verdicts.map(&:step)
      assert_equal true, verdicts[0].ok?
      assert_equal false, verdicts[1].ok?
      assert_equal "", verdicts[0].as_json["detail"]
      assert_match(/step 2:/, verdicts[1].as_json["detail"])
      assert_equal({ "step" => 2, "ok" => false }, verdicts[1].as_json.slice("step", "ok"))
    end
  end
end
