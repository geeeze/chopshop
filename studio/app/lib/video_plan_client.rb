# Plans a video shot list from picked source prompts via the per-request LLM
# layer (issue #68; the planning layer #15 records). Same OpenAI-compatible
# /v1/chat/completions + response_format pattern as MashupClient: stdlib
# net/http, env-configured base/model/token, structured output, low temperature
# and a fixed seed for the deterministic first plan, every failure a distinct
# error. No model alias is baked in.
#
# The pure mapping (parse_answer) is separate from the transport so a test can
# pin the contract without a socket: a malformed or partial answer is a failed
# plan, not a mangled prompt and not a silent fallback to concatenation.
require "net/http"
require "json"

module VideoPlanClient
  TIMEOUT = 15
  READ_TIMEOUT = 120
  DEFAULT_TEMPERATURE = 0.2
  DEFAULT_SEED = 20_260_102

  URL_ENV = "CHOPSHOP_STUDIO_LMSTUDIO_URL".freeze
  MODEL_ENV = "CHOPSHOP_STUDIO_LMSTUDIO_MODEL".freeze
  TOKEN_ENV = "CHOPSHOP_STUDIO_LMSTUDIO_TOKEN".freeze
  DEFAULT_MODEL = "".freeze

  SCHEMA = {
    "name" => "video_plan",
    "strict" => true,
    "schema" => {
      "type" => "object",
      "properties" => {
        "prompt" => { "type" => "string" },
        "shots" => { "type" => "array", "items" => { "type" => "string" } },
        "rationale" => { "type" => "string" }
      },
      "required" => %w[prompt shots rationale],
      "additionalProperties" => false
    }
  }.freeze

  SYSTEM_PROMPT = <<~TEXT.freeze
    You plan video generation from source prompts. The sources are numbered: the
    first is the first frame, the last is the last frame, and any middle sources
    are reference frames. Combine them into ONE continuous video: keep the
    concrete subjects the sources share, preserve the first/last roles, and write
    an ordered shot list (one string per shot, in order) plus a single merged
    generation prompt. Do NOT introduce any subject, object, person, place, or
    action that is absent from every source. Answer with JSON only: "prompt" is
    the merged generation prompt, "shots" is a non-empty ordered array of shot
    descriptions, and "rationale" is one or two sentences in third person
    explaining the merge.
  TEXT

  Result = Struct.new(:prompt, :shots, :rationale, keyword_init: true).freeze

  class Error < StandardError; end

  module_function

  def synthesize(sources, base: nil, model: nil,
                 temperature: DEFAULT_TEMPERATURE, seed: DEFAULT_SEED)
    list = Array(sources).map { |p| p.to_s.strip }.reject(&:empty?)
    if list.length < 2
      raise Error, "a video plan needs at least two source prompts"
    end

    url = configured_url(base)
    body = {
      model: chosen_model(model),
      messages: [
        { role: "system", content: SYSTEM_PROMPT },
        { role: "user", content: user_message(list) }
      ],
      temperature: temperature,
      seed: seed,
      stream: false,
      response_format: { type: "json_schema", json_schema: SCHEMA }
    }
    res = post("#{url}/v1/chat/completions", body, read_timeout: READ_TIMEOUT)
    parse_answer(parse_response(res))
  end

  # Pure contract mapping: the parsed JSON body -> Result, or Error. No transport,
  # no defaults that hide a malformed answer.
  def parse_answer(payload)
    content = payload.is_a?(Hash) && payload.dig("choices", 0, "message", "content")
    raise Error, "planning answer had no content" if content.blank?

    raw = parse_json(content.to_s)
    raise Error, "planning answer was not JSON" unless raw.is_a?(Hash)

    prompt = raw["prompt"].to_s.strip
    shots = raw["shots"]
    rationale = raw["rationale"].to_s.strip
    if prompt.empty? || !shots.is_a?(Array) || shots.empty? ||
       shots.any? { |s| s.to_s.strip.empty? } || rationale.blank?
      raise Error, "planning answer did not match the contract (prompt/shots/rationale)"
    end
    Result.new(prompt: prompt, shots: shots.map { |s| s.to_s.strip }, rationale: rationale)
  end

  def configured_url(base = nil)
    url = base.presence || ENV[URL_ENV].to_s.strip
    url = url.sub(%r{/+\z}, "")
    raise Error, "LM Studio is not configured for video planning: set #{URL_ENV} " \
                 "to the server's base URL (no hostname is baked into the app)" if url.empty?
    url
  end

  def chosen_model(override)
    model = override.presence || ENV[MODEL_ENV].presence || DEFAULT_MODEL
    return model if model.present?

    raise Error, "no LM Studio model is configured for video planning: set #{MODEL_ENV} " \
                 "to the alias your server serves (no alias is baked into the app)"
  end

  def token
    ENV[TOKEN_ENV].presence
  end

  def user_message(sources)
    list = sources.each_with_index.map { |p, i| "#{i + 1}. #{p}" }.join("\n")
    "Plan a continuous video from these #{sources.length} source prompt(s). " \
    "The first is the first frame, the last the last frame, middle ones are " \
    "reference frames.\n\n#{list}"
  end

  # TRANSPORT SEAM: tests stub this and return a response object; the parse is
  # separate so a stubbed pass cannot mask a real parse bug.
  def post(url, body, read_timeout: READ_TIMEOUT)
    uri = URI(url)
    req = Net::HTTP::Post.new(uri)
    req["Content-Type"] = "application/json"
    req["Accept"] = "application/json"
    req["Authorization"] = "Bearer #{token}" if token
    req.body = JSON.generate(body)
    Net::HTTP.start(uri.hostname, uri.port, use_ssl: uri.scheme == "https") do |http|
      http.open_timeout = TIMEOUT
      http.read_timeout = read_timeout
      http.request(req)
    end
  rescue Error
    raise
  rescue StandardError => e
    raise Error, "LM Studio connection failed: #{e.message}"
  end

  def parse_response(res)
    body = res.body.to_s
    parsed = parse_json(body)
    return parsed || {} if res.is_a?(Net::HTTPSuccess)

    message = parsed.is_a?(Hash) ? (parsed["error"] || parsed["message"]) : nil
    message = body if message.blank?
    raise Error, "LM Studio returned #{res.code}: #{message.to_s.strip[0, 300]}"
  end

  def parse_json(text)
    JSON.parse(text)
  rescue JSON::ParserError
    nil
  end
end