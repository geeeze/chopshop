require "test_helper"

# The scheduler's own step count, mirrored from `chopshop_flux/models.py`
# (issue #63).
#
# Two checkpoints — the Sana SCM pair — have a FIXED 2-step schedule. The
# service refuses any other count with a 500 *after* the weights are loaded
# (`validate_steps`), so the studio must refuse it at file time or the operator
# pays for a load and gets an error that looks retry-able. This mirrors the
# service's `steps_allowed` and refuses in its own sentence.
class FluxStepsTest < ActiveSupport::TestCase
  SANA = %w[sana-sprint-0.6b sana-sprint-1.6b].freeze

  def problems(model_key, steps)
    FluxConf.validate(width: "1024", height: "1024", images: "1",
                      model_key: model_key, guidance: nil, ack: "1",
                      steps: steps)[:problems]
  end

  test "every model entry names steps_allowed, so the mirror is complete" do
    FluxConf::MODELS.each do |key, spec|
      assert spec.key?("steps_allowed"),
             "#{key}: steps_allowed must be mirrored — the service reports it per " \
             "entry and the studio cannot refuse a fixed schedule it does not know"
    end
  end

  test "only the Sana SCM pair is fixed-schedule" do
    FluxConf::MODELS.each do |key, spec|
      if SANA.include?(key)
        assert_equal [2], Array(spec["steps_allowed"]),
                     "#{key} runs a fixed 2-step SCM schedule"
      else
        assert_nil spec["steps_allowed"],
                   "#{key} has no fixed schedule; claiming one would refuse legal requests"
      end
    end
  end

  test "a steps count the model's scheduler refuses is refused in its own sentence" do
    result = problems("sana-sprint-0.6b", 30)
    assert_equal 1, result.size
    assert_includes result.first, "steps must be 2 on sana-sprint-0.6b"
    assert_includes result.first, "fixed 2-step schedule"
  end

  test "the fixed step count itself and an omitted value both pass" do
    assert_empty problems("sana-sprint-0.6b", 2)
    assert_empty problems("sana-sprint-0.6b", nil)
  end

  test "a model with no fixed schedule accepts any step count the lever allows" do
    assert_empty problems("klein-4b", 30)
    assert_empty problems("klein-4b", 1)
  end

  test "validate_flux_spec! refuses a fixed-schedule violation before enqueue" do
    spec = { "flux" => { "model" => "sana-sprint-1.6b", "prompt" => "x",
                         "width" => 1024, "height" => 1024, "steps" => 20 } }
    error = assert_raises(FluxClient::FluxError) { RunJob.validate_flux_spec!(spec) }
    assert_includes error.message, "steps must be 2 on sana-sprint-1.6b"
  end
end
