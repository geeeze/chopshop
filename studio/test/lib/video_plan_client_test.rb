require "test_helper"

# The video planning client (issue #68). No server is contacted: the transport
# is swapped out and the arguments it receives are what gets asserted -- the
# same seam as MashupClientTest. The contract mapping is pinned separately so a
# stubbed pass cannot mask a parse bug.
class VideoPlanClientTest < ActiveSupport::TestCase
  BASE = "http://127.0.0.1:1234".freeze

  SOURCES = ["a red phoenix rising from ashes", "snow over a quiet lake"].freeze
  PROMPT = "a red phoenix rises over a snow-covered lake".freeze
  SHOTS = ["phoenix descends", "phoenix rises over the lake"].freeze
  RATIONALE = "Both sources share the phoenix and the lake; the rise is kept.".freeze

  setup do
    @saved_model = ENV[VideoPlanClient::MODEL_ENV]
    ENV[VideoPlanClient::MODEL_ENV] = "test-alias"
  end

  teardown do
    if @saved_model
      ENV[VideoPlanClient::MODEL_ENV] = @saved_model
    else
      ENV.delete(VideoPlanClient::MODEL_ENV)
    end
  end

  def stub_transport(post: nil)
    swaps = { post: post }.compact
    originals = swaps.keys.to_h { |name| [ name, VideoPlanClient.method(name) ] }
    swaps.each do |name, block|
      VideoPlanClient.define_singleton_method(name) { |*args, **kwargs| block.call(*args, **kwargs) }
    end
    yield
  ensure
    originals.each { |name, original| VideoPlanClient.define_singleton_method(name, original) }
  end

  def ok_response(prompt: PROMPT, shots: SHOTS, rationale: RATIONALE)
    content = { "prompt" => prompt, "shots" => shots, "rationale" => rationale }.to_json
    ok_choice(content)
  end

  def ok_choice(content)
    res = Net::HTTPOK.new("1.1", 200, "OK")
    res.instance_variable_set(:@body, { "choices" => [ { "message" => { "content" => content } } ] }.to_json)
    def res.body; @body; end
    res
  end

  def http_error(code, message)
    klass = {
      "400" => Net::HTTPBadRequest, "401" => Net::HTTPUnauthorized,
      "500" => Net::HTTPInternalServerError
    }.fetch(code.to_s)
    res = klass.new("1.1", code.to_s, message)
    res.instance_variable_set(:@body, { "error" => message }.to_json)
    def res.body; @body; end
    res
  end

  # --- the request --------------------------------------------------------

  test "two sources plan a merged prompt, an ordered shot list and a rationale" do
    calls = []
    result = nil
    stub_transport(post: ->(url, body, **_) { calls << [ url, body ]; ok_response }) do
      result = VideoPlanClient.synthesize(SOURCES, base: BASE)
    end
    assert_equal PROMPT, result.prompt
    assert_equal SHOTS, result.shots
    assert_equal RATIONALE, result.rationale

    url, body = calls.last
    assert_equal "#{BASE}/v1/chat/completions", url
    assert_equal "test-alias", body[:model]
    assert_equal 0.2, body[:temperature]
    assert_equal VideoPlanClient::DEFAULT_SEED, body[:seed]
    schema = body[:response_format][:json_schema]
    assert_equal "video_plan", schema["name"]
    assert_equal %w[prompt shots rationale], schema["schema"]["required"]
    assert_includes body[:messages].last[:content], "first frame"
    assert_includes body[:messages].last[:content], "a red phoenix rising from ashes"
  end

  test "fewer than two sources is refused before any configuration" do
    error = assert_raises(VideoPlanClient::Error) { VideoPlanClient.synthesize(["only one"], base: BASE) }
    assert_includes error.message, "at least two"
  end

  # --- the contract -------------------------------------------------------

  test "a malformed answer is a planning failure, not a mangled prompt" do
    bad = [
      { "choices" => [ { "message" => { "content" => "not json" } } ] },
      { "choices" => [ { "message" => { "content" => { "prompt" => "", "shots" => SHOTS, "rationale" => RATIONALE }.to_json } } ] },
      { "choices" => [ { "message" => { "content" => { "prompt" => PROMPT, "shots" => [], "rationale" => RATIONALE }.to_json } } ] },
      { "choices" => [ { "message" => { "content" => { "prompt" => PROMPT, "shots" => [SHOTS.first, "  "], "rationale" => RATIONALE }.to_json } } ] },
      { "choices" => [ { "message" => { "content" => { "prompt" => PROMPT, "shots" => SHOTS }.to_json } } ] }
    ]
    bad.each do |payload|
      error = assert_raises(VideoPlanClient::Error) { VideoPlanClient.parse_answer(payload) }
      assert_includes error.message, "planning", payload.inspect
    end
  end

  test "a non-200 carries the service's own message" do
    stub_transport(post: ->(*) { http_error(500, "planner down") }) do
      error = assert_raises(VideoPlanClient::Error) do
        VideoPlanClient.synthesize(SOURCES, base: BASE)
      end
      assert_includes error.message, "planner down"
    end
  end
end