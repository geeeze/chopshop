require "test_helper"

# THE JOB PAGE FOR A VIDEO JOB (#52/#54).
#
# A clip is not a raster: there is no source/inverse pair, no candidates and
# nothing to trace. Before this, a finished video job's page had nowhere to put
# its deliverable — the artifact row is built for images. The player is the
# output surface: `<video>` at the top of the body, `preload="metadata"` so
# opening a job does not pull the whole file, and a download link for the same
# bytes. Both are served by the login-gated upload_preview route, which is why
# that route gained the two video MIME types.
class JobPageVideoOutputTest < ActionDispatch::IntegrationTest
  MODERN_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 " \
              "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36".freeze

  def with_flux_kind
    saved = {}
    keys = { "CHOPSHOP_RUNNER_VIDTEST_URL" => "http://flux.invalid:8795",
             "CHOPSHOP_RUNNER_VIDTEST_KIND" => "flux" }
    keys.each { |k, _| saved[k] = ENV[k] }
    ENV.keys.grep(/\ACHOPSHOP_RUNNER_/).each { |k| saved[k] = ENV.delete(k) }
    begin
      keys.each { |k, v| ENV[k] = v }
      Job.reset_runners_cache!
      yield
    ensure
      ENV.keys.grep(/\ACHOPSHOP_RUNNER_/).each { |k| ENV.delete(k) }
      saved.each { |k, v| v.nil? ? ENV.delete(k) : ENV[k] = v }
      Job.reset_runners_cache!
    end
  end

  def login!
    post login_path, params: { password: "test-password" },
                     headers: { "User-Agent" => MODERN_UA }
    assert_response :redirect
  end

  def write_clip(name)
    File.binwrite(uploads_dir.join(name), "MP4BYTES")
    name
  end

  def video_job(rendered:)
    Job.create!(name: "vid-page-test", state: "done", source_kind: "raster",
                input_path: Rails.root.join("storage/uploads/#{rendered['file']}").to_s,
                stem: "vid-page-test", runner: "vidtest",
                spec: { "flux" => { "mode" => "video", "prompt" => "a kite",
                                    "video_model" => "synthetic-draft",
                                    "rendered" => rendered } })
  end

  test "a finished video job's page renders a player and a download link" do
    with_flux_kind do
      login!
      file = write_clip("test_vid_#{SecureRandom.hex(4)}.mp4")
      job = video_job(rendered: { "file" => file, "model" => "synthetic-draft",
                                  "duration_s" => 4.0, "fps" => 24,
                                  "resolution" => "480p", "aspect" => "16:9",
                                  "conditioning" => ["text"] })
      assert job.flux_video?, "the job must resolve to a video job for this page to be its page"
      assert_equal file, job.video_output_file

      get job_path(job)
      assert_response :success
      assert_includes response.body, "<video",
                      "the clip is playable, not a link that opens a download"
      assert_includes response.body, 'preload="metadata"',
                      "opening the page must not pull the whole file"
      assert_includes response.body, upload_preview_jobs_path(name: file),
                      "the player points at the login-gated upload route"
      assert_includes response.body, "Download clip"
      assert_includes response.body, "4.0s", "the clip's own duration is stated"
      cleanup_test_uploads(/\Atest_vid_/)
    end
  end

  test "a finished video job's page shows its recorded spend and its source" do
    with_flux_kind do
      login!
      file = write_clip("test_vid_cost_#{SecureRandom.hex(4)}.mp4")
      job = video_job(rendered: { "file" => file, "model" => "synthetic-draft",
                                 "duration_s" => 20.0, "fps" => 24,
                                 "resolution" => "720p", "aspect" => "16:9",
                                 "conditioning" => ["text"],
                                 "cost_usd" => 0.6,
                                 "cost_source" => "price_class arithmetic (provider did not report)" })
      get job_path(job)
      assert_response :success
      assert_includes response.body, "$0.6000",
                      "the finished job shows the recorded spend"
      assert_includes response.body, "price_class arithmetic",
                      "and the source of that number, not just the number"
      cleanup_test_uploads(/\Atest_vid_cost_/)
    end
  end

  test "an image job's page renders no player" do
    with_flux_kind do
      login!
      # A raster job stores mode="raster" and must not grow a video element.
      job = Job.create!(name: "raster-page-test", state: "done",
                        source_kind: "raster", input_path: "",
                        stem: "raster-page-test", runner: "vidtest",
                        spec: { "flux" => { "mode" => "raster", "prompt" => "x" } })
      refute job.flux_video?
      assert_nil job.video_output_file

      get job_path(job)
      assert_response :success
      refute_includes response.body, "class=\"job-video",
                      "an image job must not render the clip player"
    end
  end

  test "upload_preview serves a clip with a video content type" do
    login!
    file = write_clip("test_vid_ct_#{SecureRandom.hex(4)}.mp4")
    get upload_preview_jobs_path(name: file)
    assert_response :success
    assert_match(%r{\Avideo/mp4}, response.headers["Content-Type"])
    cleanup_test_uploads(/\Atest_vid_/)
  end
end
