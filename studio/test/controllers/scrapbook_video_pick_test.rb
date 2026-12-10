require "test_helper"

# The /scrapbook/video_pick endpoint (issue #53): the form's resolver. Order is
# semantic, a short pick is a 422, and the response carries the frames and the
# prompts the run will use.
class ScrapbookVideoPickTest < ActionDispatch::IntegrationTest
  setup do
    @dir = Rails.root.join("storage", "scrapbook")
    @dir.mkpath
    login!
  end

  def login!
    post login_path, params: { password: "test-password" },
                     headers: { "User-Agent" => "Mozilla/5.0" }
    assert_response :redirect
  end

  teardown do
    Dir.glob(@dir.join("test_pick_*")).each { |f| File.delete(f) }
  end

  def item(name, prompt)
    path = @dir.join("test_pick_#{SecureRandom.hex(4)}.png")
    File.binwrite(path, "\x89PNG\r\n\x1a\nx")
    job = Job.create!(name: "src-#{name}", runner: "mock", source_kind: "raster",
                      input_path: "x.png", spec: { "flux" => { "prompt" => prompt } })
    ScrapbookItem.create!(name: name, kind: "upload", file: File.basename(path),
                          owner: Current.user_handle, job_id: job.id)
  end

  test "two picks resolve in order to first, last, and their prompts" do
    a = item("a", "one")
    b = item("b", "two")

    post video_pick_path, params: { ids: [a.id, b.id] }
    assert_response :ok
    body = response.parsed_body
    assert_equal "data:image/png;base64:", body["image"][0, 22]
    assert_equal "data:image/png;base64:", body["last_image"][0, 22]
    assert_equal [], body["references"]
    assert_equal ["one", "two"], body["source_prompts"]
    assert_equal ["a", "b"], body["names"]
  end

  test "a middle pick becomes a reference, order preserved" do
    a = item("a", "one")
    b = item("b", "two")
    c = item("c", "three")

    post video_pick_path, params: { ids: [a.id, b.id, c.id] }
    assert_response :ok
    body = response.parsed_body
    assert_equal ["a", "b", "c"], body["names"]
    assert_equal 1, body["references"].length
    assert_equal "one", body["source_prompts"][0]
  end

  test "the picker lists the owner's items with a file url" do
    a = item("a", "one")

    get scrapbook_picker_path
    assert_response :ok
    entry = response.parsed_body.find { |i| i["id"] == a.id }
    refute_nil entry, "the picked item is listed"
    assert_equal "a", entry["name"]
    assert_includes entry["url"], "scrapbook/#{a.id}/file"
  end

  test "a single pick is refused with a readable reason" do
    a = item("solo", "solo prompt")
    post video_pick_path, params: { ids: [a.id] }
    assert_response :unprocessable_entity
    assert_includes response.parsed_body["error"], "at least two"
  end
end