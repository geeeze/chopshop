require "test_helper"

# Per-job video spend and the per-job cap (issue #55, part 1). The flux service
# does not report cost, so the studio prices from a recorded rate; the cap is
# checked before enqueue. No provider is contacted.
class VideoCostTest < ActiveSupport::TestCase
  LTX_SPEC = { "video_model" => "ltx-2-3-fast-720p", "duration_s" => 20.0 }.freeze

  setup do
    @saved_cap = ENV[VideoCost::CAP_ENV]
  end

  teardown do
    if @saved_cap
      ENV[VideoCost::CAP_ENV] = @saved_cap
    else
      ENV.delete(VideoCost::CAP_ENV)
    end
  end

  test "the recorded rate and basis are exposed for a priced model" do
    rate, basis = VideoCost.rate_for("ltx-2-3-fast-720p")
    assert_in_delta 0.03, rate, 0.0001
    assert_includes basis, "LTX-2.3 Fast"
    assert_nil VideoCost.rate_for("a-model-without-a-rate")
  end

  test "the estimate is duration times the recorded rate, with its source" do
    est = VideoCost.estimate(LTX_SPEC)
    assert_in_delta 0.60, est[:cost_usd], 0.0001
    assert_equal 20.0, est[:duration_s]
    assert_includes est[:source], "arithmetic"
    assert_includes est[:basis], "2026-10-12"
  end

  test "an unpriced model or a non-positive duration is nil, not zero" do
    assert_nil VideoCost.estimate({ "video_model" => "unknown", "duration_s" => 10.0 })
    assert_nil VideoCost.estimate({ "video_model" => "ltx-2-3-fast-720p", "duration_s" => 0 })
  end

  test "no cap configured means no refusal (unset is not a zero budget)" do
    assert_nil VideoCost.cap_usd
    assert_nil VideoCost.refusal(LTX_SPEC)
  end

  test "an over-cap estimate is refused with the arithmetic and the cap" do
    ENV[VideoCost::CAP_ENV] = "0.50"
    refusal = VideoCost.refusal(LTX_SPEC)
    assert_includes refusal, "cost cap"
    assert_includes refusal, "0.6000"
    assert_includes refusal, "0.50"
  end

  test "an under-cap estimate passes" do
    ENV[VideoCost::CAP_ENV] = "0.50"
    assert_nil VideoCost.refusal({ "video_model" => "ltx-2-3-fast-720p", "duration_s" => 5.0 })
  end

  test "an unparseable cap is nil, not a crash" do
    ENV[VideoCost::CAP_ENV] = "not-a-number"
    assert_nil VideoCost.cap_usd
    assert_nil VideoCost.refusal(LTX_SPEC)
  end
end