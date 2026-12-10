# Per-job video spend: a recorded rate per model, the arithmetic, and the
# per-job cap (issue #55, part 1).
#
# The flux service does not report what a generation cost, so the studio prices
# a job from the model's price class and duration using a rate that is recorded
# here with its basis. When a provider later reports its own cost, that reported
# number must win over this arithmetic — the `source` field is there so the two
# can never be confused. Nothing here guesses a rate for a model that has none:
# an unpriced model is nil, and the cap does not apply to it rather than
# silently pricing it at zero.
module VideoCost
  # model key => [rate per second, basis]. The basis is the record: where the
  # number came from and when, so a reader can tell a measured price from an
  # estimate. Rates are per second at the entry's resolution (the LTX 720p
  # entry), not a blended average.
  RATES = {
    "ltx-2-3-fast-720p" => [
      0.03,
      "LTX-2.3 Fast $0.03/s at 720p (issue #23 price table, 2026-10-12; draft class)",
    ],
  }.freeze

  CAP_ENV = "CHOPSHOP_VIDEO_COST_CAP_USD".freeze

  module_function

  # The recorded rate for a model key, or nil when this studio has no priced
  # entry for it. Returns [rate, basis].
  def rate_for(model_key)
    RATES[model_key.to_s]
  end

  # The estimated spend for a video spec, or nil when it cannot be priced
  # (no rate, or no duration). Cost is duration_s × rate; the arithmetic is
  # returned with the number so a reader can re-derive it.
  def estimate(spec)
    rate = rate_for(spec["video_model"])
    return nil unless rate

    duration = spec["duration_s"].to_f
    return nil if duration <= 0

    cost = (duration * rate[0]).round(6)
    { cost_usd: cost, rate_per_s: rate[0], duration_s: duration,
      basis: rate[1], source: "price_class arithmetic (provider did not report)" }
  end

  # The configured per-job cap in USD, or nil when no cap is set (unset means
  # un-capped, not zero — a missing config is not a budget of nothing).
  def cap_usd
    raw = ENV[CAP_ENV].to_s.strip
    return nil if raw.empty?

    Float(raw)
  rescue ArgumentError
    nil
  end

  # A readable refusal when the estimate is over the cap, else nil. The cap is
  # checked before anything is enqueued, so a capped job never starts.
  def refusal(spec)
    cap = cap_usd
    return nil if cap.nil? || cap <= 0

    est = estimate(spec)
    return nil if est.nil? || est[:cost_usd] <= cap

    "cost cap: #{spec['video_model']} at #{est[:duration_s]}s estimates $" \
      "#{format('%.4f', est[:cost_usd])}, over the $" \
      "#{format('%.2f', cap)} per-job cap (#{est[:basis]}). " \
      "Raise the cap or shorten the clip."
  end
end