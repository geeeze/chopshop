require "test_helper"

# A CLIP IN THE SCRAPBOOK (#54).
#
# A video job's deliverable lives in storage/uploads, not on a runner, so it is
# favourited through scrapbook/save_upload — the same local-copy path a flux
# variation already uses — and not through the runner-fetch create path. Once
# saved, the sidebar must render a <video>, offer no raster editor for it, and
# serve the copy with a video content type so it plays after the job is gone.
class ScrapbookVideoTest < ActionDispatch::IntegrationTest
  MODERN_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 " \
              "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36".freeze

  def sign_in
    post login_path, params: { password: "test-password" },
                     headers: { "User-Agent" => MODERN_UA }
    assert_response :redirect
  end

  setup do
    @original_password = ENV["CHOPSHOP_PASSWORD"]
    ENV["CHOPSHOP_PASSWORD"] = "test-password"
  end

  teardown do
    ENV["CHOPSHOP_PASSWORD"] = @original_password
    cleanup_test_uploads(/\Atest_scrapvid_/)
    # The scrapbook copy is named video_<hex>.mp4; remove only what this test made.
    Dir[Rails.root.join("storage", "scrapbook", "video_*")].each { |f| File.delete(f) }
  end

  def write_clip
    name = "test_scrapvid_#{SecureRandom.hex(4)}.mp4"
    File.binwrite(uploads_dir.join(name), "MP4BYTES")
    name
  end

  test "a saved clip is a video item, not an upload" do
    name = write_clip
    assert_equal "video",
                 ScrapbooksController.new.send(:kind_from_name, name),
                 "a clip is recognised by extension, whatever its prefix"
  end

  test "saving an upload that is a clip stores it as the video kind" do
    sign_in
    name = write_clip
    post scrapbook_save_upload_path,
         params: { name: name, job_id: nil },
         headers: { "Accept" => "application/json" }
    assert_response :created
    body = JSON.parse(response.body)
    assert_equal "video", body["kind"]
    assert_equal true, body["video"],
                 "the grid needs the flag to render <video> rather than a broken <img>"
    assert_match(/\.mp4\z/, body["name"])
  end

  test "the scrapbook file route serves the copy as video" do
    sign_in
    name = write_clip
    post scrapbook_save_upload_path,
         params: { name: name, job_id: nil },
         headers: { "Accept" => "application/json" }
    item = ScrapbookItem.find(JSON.parse(response.body)["id"])

    get scrapbook_item_file_path(item)
    assert_response :success
    assert_match(%r{\Avideo/mp4}, response.headers["Content-Type"],
                 "the copy must play from the scrapbook's own route")
  end

  test "the model knows a clip from its extension, like vector?" do
    assert ScrapbookItem.new(kind: "video", file: "video_abc.mp4").video?
    assert ScrapbookItem.new(kind: "upload", file: "x.webm").video?
    refute ScrapbookItem.new(kind: "flux", file: "flux_abc.png").video?
  end
end
