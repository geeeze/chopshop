require "test_helper"

# The video slice of the flux registry (issue #52, V1).
#
# No video model is registered yet — the draft-tier choice is the operator's —
# so these exercise the RULES against a synthetic entry and the PLUMBING that
# already reads whichever entry lands. What is pinned:
#
#   * FluxConf.validate_video refuses each unmet constraint in the service's
#     own sentence, and reports every problem at once;
#   * the `video_generate` template exists, is a flux-kind job, sets
#     mode=video, and only names levers BOUNDS defines;
#   * Job#flux_mode / #flux_video? route a mode=video spec to the clip path;
#   * RunJob.validate_flux_spec! refuses a video request against the VIDEO
#     registry before anything is enqueued.
class FluxVideoTest < ActiveSupport::TestCase
  # A runner LABEL is data, not a KIND: `Job#flux?` resolves the label through
  # the deployment's configured runners, and a runner with no declared kind is
  # an svg pipeline runner. So the fixture declares one, exactly as
  # flux_multi_reference_test does, and clears every other CHOPSHOP_RUNNER_*
  # so a runner another file configured cannot change what "configured" means.
  RUNNER_ENV = { "CHOPSHOP_RUNNER_FLUX_URL" => "http://127.0.0.1:65535",
                 "CHOPSHOP_RUNNER_FLUX_KIND" => "flux" }.freeze

  def setup
    super
    @saved_runner_env = {}
    ENV.keys.grep(/\ACHOPSHOP_RUNNER_/).each { |key| @saved_runner_env[key] = ENV.delete(key) }
    RUNNER_ENV.each { |key, value| ENV[key] = value }
    Job.reset_runners_cache!
  end

  def teardown
    ENV.keys.grep(/\ACHOPSHOP_RUNNER_/).each { |key| ENV.delete(key) }
    @saved_runner_env.each { |key, value| ENV[key] = value }
    Job.reset_runners_cache!
    super
  end

  def synthetic
    {
      "key" => "synthetic-draft",
      "provider_model" => "vendor/synthetic-draft",
      "access_mode" => "serverless_api",
      "price_class" => "draft",
      "duration_cap_s" => 10.0,
      "resolutions" => %w[480p 720p],
      "fps_allowed" => [24, 30],
      "aspects" => %w[16:9 9:16],
      "conditioning" => %w[text img2vid],
      "notes" => ""
    }
  end

  # -- the rules ------------------------------------------------------------

  test "a request inside every constraint passes" do
    problems = FluxConf.validate_video(
      entry: synthetic, duration_s: 5.0, fps: 24, aspect: "16:9",
      resolution: "480p", conditioning: %w[text img2vid])
    assert_empty problems
  end

  test "unset fields are not asked about" do
    assert_empty FluxConf.validate_video(entry: synthetic)
  end

  test "each unmet constraint is named in its own sentence" do
    {
      { duration_s: 12.0 } => "exceeds the 10.0s cap",
      { duration_s: 0 } => "must be positive",
      { fps: 60 } => "fps 60 is not offered",
      { aspect: "1:1" } => "is not offered",
      { resolution: "1080p" } => "is not offered",
      { conditioning: %w[first_last_frame] } => "does not offer conditioning",
      { conditioning: %w[smell-o-vision] } => "unknown conditioning"
    }.each do |overrides, needle|
      problems = FluxConf.validate_video(entry: synthetic, **overrides)
      assert_equal 1, problems.size, "#{overrides.inspect} should be exactly one problem"
      assert_includes problems.first, needle, "#{overrides.inspect} should name #{needle.inspect}"
    end
  end

  test "several problems come back together" do
    problems = FluxConf.validate_video(
      entry: synthetic, duration_s: 99.0, fps: 60, aspect: "21:9")
    assert_equal 3, problems.size
  end

  test "an unknown model key names what is registered" do
    problems = FluxConf.validate_video(model_key: "nope")
    assert_equal 1, problems.size
    assert_includes problems.first, "unknown video model"
    assert_includes problems.first, "ltx-2-3-fast-720p"
  end

  test "the registered LTX entry is the operator tier and carries its constraints" do
    entry = FluxConf::VIDEO_MODELS["ltx-2-3-fast-720p"]
    assert entry
    assert_equal "ltx-2-3-fast", entry["provider_model"]
    assert_equal "serverless_api", entry["access_mode"]
    assert_equal "draft", entry["price_class"]
    assert_equal 20, entry["duration_cap_s"]
    assert_equal ["720p"], entry["resolutions"]
    assert_equal [24, 25], entry["fps_allowed"]
    assert_equal %w[16:9 9:16], entry["aspects"]
    assert_equal %w[text img2vid first_last_frame], entry["conditioning"]
    assert_empty FluxConf.validate_video(
      model_key: "ltx-2-3-fast-720p", conditioning: %w[first_last_frame])
    assert_includes FluxConf.validate_video(
      model_key: "ltx-2-3-fast-720p", conditioning: %w[reference_images]).first,
      "does not offer conditioning"

    assert_empty FluxConf.validate_video(
      model_key: "ltx-2-3-fast-720p", duration_s: 20, fps: 24,
      aspect: "16:9", resolution: "720p")
    assert_includes FluxConf.validate_video(
      model_key: "ltx-2-3-fast-720p", duration_s: 21).first, "exceeds the 20s cap"
    assert_includes FluxConf.validate_video(
      model_key: "ltx-2-3-fast-720p", fps: 30).first, "fps 30 is not offered"
    assert_includes FluxConf.validate_video(
      model_key: "ltx-2-3-fast-720p", aspect: "1:1").first, "is not offered"
    assert_includes FluxConf.validate_video(
      model_key: "ltx-2-3-fast-720p", resolution: "1080p").first, "is not offered"
  end

  test "the video_generate template offers the registered model lever" do
    tpl = PipelineConf::TEMPLATES["video_generate"]
    assert_includes tpl[:levers], "flux_video_model"
    bound = PipelineConf::BOUNDS["flux_video_model"]
    assert_equal :enum, bound[:type]
    assert_includes bound[:values], "ltx-2-3-fast-720p"
  end

  # -- the template ---------------------------------------------------------

  test "the video_generate template is a flux job that sets mode=video" do
    tpl = PipelineConf::TEMPLATES["video_generate"]
    assert tpl, "a video_generate template must exist"
    assert_equal "flux", tpl[:kind]
    assert_equal "video", tpl[:spec]["flux"]["mode"]
    assert tpl[:levers].any?, "the template must expose at least the duration lever"
    tpl[:levers].each do |lever|
      assert PipelineConf::BOUNDS.key?(lever),
             "video_generate names #{lever.inspect}, which BOUNDS does not define"
    end
  end

  test "the video levers are declared as flux levers" do
    %w[flux_video_duration flux_video_fps flux_video_aspect flux_video_resolution].each do |lever|
      assert_equal "flux", PipelineConf::BOUNDS[lever][:kind],
                   "#{lever} must be a flux lever"
    end
  end

  # -- the job seam ---------------------------------------------------------

  test "a mode=video flux spec is a video job, not a raster or a trace" do
    # `runner: "flux"` is the label flux_multi_reference_test uses and it
    # resolves to kind flux, so the assertion below is not vacuous.
    job = Job.new(name: "clip", runner: "flux",
                  spec: { "flux" => { "mode" => "video", "prompt" => "a kite" } })
    assert job.flux?, "the label must resolve to kind flux for this to mean anything"
    assert_equal "video", job.flux_mode
    assert job.flux_video?
    refute job.raster_only?
  end

  test "validate_flux_spec! refuses a video request with no registered model" do
    spec = { "flux" => { "mode" => "video", "prompt" => "a kite",
                         "video_model" => "nope", "duration_s" => 4.0 } }
    error = assert_raises(FluxClient::FluxError) { RunJob.validate_flux_spec!(spec) }
    assert_includes error.message, "unknown video model"
  end

  test "video_plan maps the frame count to conditioning and frame roles" do
    assert_equal ["text"], RunJob.video_plan({})[:conditioning]
    assert_equal ["img2vid"], RunJob.video_plan({ "image" => "a" })[:conditioning]
    assert_equal ["first_last_frame"],
                 RunJob.video_plan({ "image" => "a", "references" => ["b"] })[:conditioning]
    plan = RunJob.video_plan({ "image" => "a", "references" => %w[b c] })
    assert_equal ["first_last_frame", "reference_images"], plan[:conditioning]
    assert_equal 3, plan[:frames].size
  end

  test "validate_flux_spec! accepts a first/last pick and refuses a reference set LTX lacks" do
    ok = { "flux" => { "mode" => "video", "prompt" => "x",
                       "video_model" => "ltx-2-3-fast-720p",
                       "duration_s" => 4.0, "image" => "a", "references" => ["b"] } }
    RunJob.validate_flux_spec!(ok) # no raise

    refused = { "flux" => { "mode" => "video", "prompt" => "x",
                            "video_model" => "ltx-2-3-fast-720p",
                            "duration_s" => 4.0,
                            "image" => "a", "references" => %w[b c] } }
    error = assert_raises(FluxClient::FluxError) { RunJob.validate_flux_spec!(refused) }
    assert_includes error.message, "reference_images"
    assert_includes error.message, "does not offer"
  end

  test "validate_flux_spec! refuses a video job over the per-job cost cap" do
    previous = ENV[VideoCost::CAP_ENV]
    ENV[VideoCost::CAP_ENV] = "0.50"
    over = { "flux" => { "mode" => "video", "prompt" => "x",
                        "video_model" => "ltx-2-3-fast-720p", "duration_s" => 20.0 } }
    error = assert_raises(FluxClient::FluxError) { RunJob.validate_flux_spec!(over) }
    assert_includes error.message, "cost cap"
    assert_includes error.message, "0.6000"

    within = { "flux" => { "mode" => "video", "prompt" => "x",
                          "video_model" => "ltx-2-3-fast-720p", "duration_s" => 5.0 } }
    RunJob.validate_flux_spec!(within) # no raise
  ensure
    ENV[VideoCost::CAP_ENV] = previous
  end

  test "validate_flux_spec! still judges a plain image spec by the image rules" do
    # A raster request is NOT diverted to the video rules: an illegal width is
    # still refused by FluxConf.validate, which is the behaviour that predates
    # #52 and must not regress.
    spec = { "flux" => { "model" => "klein-4b", "prompt" => "x",
                         "width" => 3, "height" => 3 } }
    assert_raises(FluxClient::FluxError) { RunJob.validate_flux_spec!(spec) }
  end

  test "run_video stores the clip as an upload and marks the job done" do
    job = Job.create!(name: "clip", runner: "flux", source_kind: "raster",
                      input_path: "a.png",
                      spec: { "flux" => { "mode" => "video", "prompt" => "a kite",
                                          "video_model" => "synthetic-draft",
                                          "duration_s" => 4.0 } })
    job.update!(state: "running")
    fake = { name: "clip-1.mp4", bytes: "MP4BYTES".b, content_type: "video/mp4",
             meta: {}, entry: { "model" => "synthetic-draft", "duration_s" => 4.0,
                                "fps" => 24 } }
    original = FluxClient.method(:generate_video)
    FluxClient.define_singleton_method(:generate_video) { |*_a, **_k| fake }
    begin
      RunJob.new.send(:run_video, job)
    ensure
      FluxClient.singleton_class.send(:remove_method, :generate_video)
      FluxClient.define_singleton_method(:generate_video, original)
    end

    job.reload
    assert_equal "done", job.state
    rendered = job.spec["flux"]["rendered"]
    assert rendered["file"].start_with?("video_"), "the clip is stored as an upload"
    assert_equal "synthetic-draft", rendered["model"]
    assert_equal ["text"], rendered["conditioning"],
                 "with no reference the clip is text-conditioned, derived not trusted"
    assert File.exist?(job.input_path), "input_path points at the stored clip"
  ensure
    cleanup_test_uploads("video_*")
  end

  test "run_video prefers a provider-reported cost over the price arithmetic" do
    job = Job.create!(name: "clip-cost", runner: "flux", source_kind: "raster",
                      input_path: "a.png",
                      spec: { "flux" => { "mode" => "video", "prompt" => "a kite",
                                          "video_model" => "synthetic-draft",
                                          "duration_s" => 4.0 } })
    job.update!(state: "running")
    fake = { name: "clip-2.mp4", bytes: "MP4BYTES".b, content_type: "video/mp4",
             meta: { "video" => { "cost_usd" => 1.25,
                                  "cost_source" => "provider reported" } },
             entry: { "model" => "synthetic-draft", "duration_s" => 4.0,
                      "fps" => 24 } }
    original = FluxClient.method(:generate_video)
    FluxClient.define_singleton_method(:generate_video) { |*_a, **_k| fake }
    begin
      RunJob.new.send(:run_video, job)
    ensure
      FluxClient.singleton_class.send(:remove_method, :generate_video)
      FluxClient.define_singleton_method(:generate_video, original)
    end

    rendered = job.reload.spec["flux"]["rendered"]
    assert_equal 1.25, rendered["cost_usd"],
                 "a provider-reported cost is recorded verbatim"
    assert_equal "provider reported", rendered["cost_source"],
                 "and labelled as reported, not as price arithmetic"
  ensure
    cleanup_test_uploads("video_*")
  end

  test "run_video carries a picker pick as first/last/reference and their prompts" do
    dir = Rails.root.join("storage", "scrapbook")
    dir.mkpath
    mk = lambda do |name, prompt|
      path = dir.join("test_pick_#{SecureRandom.hex(4)}.png")
      File.binwrite(path, "\x89PNG\r\n\x1a\nx")
      job = Job.create!(name: "src-#{name}", runner: "mock", source_kind: "raster",
                        input_path: "x.png", spec: { "flux" => { "prompt" => prompt } })
      ScrapbookItem.create!(name: name, kind: "upload", file: File.basename(path),
                            owner: "test", job_id: job.id)
    end
    a = mk.call("a", "one")
    b = mk.call("b", "two")
    c = mk.call("c", "three")

    job = Job.create!(name: "clip-pick", runner: "mock", source_kind: "raster",
                      input_path: "a.png",
                      spec: { "flux" => { "mode" => "video", "prompt" => "ignored",
                                          "video_model" => "synthetic-draft",
                                          "duration_s" => 4.0,
                                          "source_item_ids" => [a.id, b.id, c.id] } })
    job.update!(state: "running")

    captured = {}
    fake = { name: "clip-3.mp4", bytes: "MP4BYTES".b, content_type: "video/mp4",
             meta: {}, entry: { "model" => "synthetic-draft", "duration_s" => 4.0, "fps" => 24 } }
    original_generate = FluxClient.method(:generate_video)
    FluxClient.define_singleton_method(:generate_video) { |*_a, **kw| captured[:kw] = kw; fake }
    plan_struct = Struct.new(:prompt, :shots, :rationale)
    original_plan = VideoPlanClient.method(:synthesize)
    VideoPlanClient.define_singleton_method(:synthesize) { |_sources| plan_struct.new("merged prompt", ["s1"], "why") }
    begin
      RunJob.new.send(:run_video, job)
    ensure
      FluxClient.singleton_class.send(:remove_method, :generate_video)
      FluxClient.define_singleton_method(:generate_video, original_generate)
      VideoPlanClient.singleton_class.send(:remove_method, :synthesize)
      VideoPlanClient.define_singleton_method(:synthesize, original_plan)
    end

    kw = captured[:kw]
    assert_equal kw[:image], VideoPicker.data_url(a)
    assert_equal kw[:last_image], VideoPicker.data_url(c)
    assert_equal [VideoPicker.data_url(b)], kw[:reference_images]
    assert_equal "merged prompt", kw[:prompt], "the picked items' prompts reach the merge layer"

    rendered = job.reload.spec["flux"]["rendered"]
    assert_equal "a", rendered["first_frame"]
    assert_equal "c", rendered["last_frame"]
    assert_equal ["b"], rendered["reference_set"]
    assert_equal ["s1"], rendered["shot_list"]
  ensure
    Dir.glob(dir.join("test_pick_*")).each { |f| File.delete(f) } if defined?(dir) && dir
    cleanup_test_uploads("video_*")
  end

  test "run_video plans the picked prompts and records the shot list" do
    job = Job.create!(name: "clip", runner: "flux", source_kind: "raster",
                      input_path: "a.png",
                      spec: { "flux" => { "mode" => "video", "prompt" => "operator prompt",
                                          "video_model" => "synthetic-draft",
                                          "duration_s" => 4.0,
                                          "source_prompts" => ["one", "two"] } })
    job.update!(state: "running")
    fake = { name: "clip-1.mp4", bytes: "MP4BYTES".b, content_type: "video/mp4",
             meta: {}, entry: { "model" => "synthetic-draft", "duration_s" => 4.0,
                                "fps" => 24 } }
    captured = {}
    original_generate = FluxClient.method(:generate_video)
    original_plan = VideoPlanClient.method(:synthesize)
    FluxClient.define_singleton_method(:generate_video) { |*_a, **kw| captured[:kw] = kw; fake }
    VideoPlanClient.define_singleton_method(:synthesize) do |sources, **_|
      captured[:sources] = sources
      VideoPlanClient::Result.new(prompt: "merged", shots: ["s1"], rationale: "r")
    end
    begin
      RunJob.new.send(:run_video, job)
    ensure
      FluxClient.singleton_class.send(:remove_method, :generate_video)
      FluxClient.define_singleton_method(:generate_video, original_generate)
      VideoPlanClient.singleton_class.send(:remove_method, :synthesize)
      VideoPlanClient.define_singleton_method(:synthesize, original_plan)
    end

    assert_equal ["one", "two"], captured[:sources]
    assert_equal "merged", captured[:kw][:prompt]
    rendered = job.reload.spec["flux"]["rendered"]
    assert_equal ["s1"], rendered["shot_list"]
    assert_equal "r", rendered["plan_rationale"]
  ensure
    cleanup_test_uploads("video_*")
  end
end
