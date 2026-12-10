require "test_helper"

# The picker contract (issue #53): 2+ scrapbook items become first frame, last
# frame, reference set, and prompts, in pick order. The order is semantic — the
# ends of the clip — so it is not sorted or reduced to a set.
class VideoPickerTest < ActiveSupport::TestCase
  setup do
    @dir = Rails.root.join("storage", "scrapbook")
    @dir.mkpath
  end

  teardown do
    Dir.glob(@dir.join("test_pick_*")).each { |f| File.delete(f) }
  end

  def item(name, kind: "upload", prompt: nil, job_id: nil)
    path = @dir.join("test_pick_#{SecureRandom.hex(4)}.png")
    File.binwrite(path, "\x89PNG\r\n\x1a\n" + "fakepix")
    owner_id = job_id
    if owner_id.nil? && prompt
      job = Job.create!(name: "src-#{name}", runner: "mock", source_kind: "raster",
                        input_path: "x.png", spec: { "flux" => { "prompt" => prompt } })
      owner_id = job.id
    end
    ScrapbookItem.create!(name: name, kind: kind, file: File.basename(path),
                          owner: "test", job_id: owner_id)
  end

  test "two picks become first, last, and no references, in order" do
    first = item("first", prompt: "a red kite")
    last = item("last", prompt: "a blue kite")

    resolved = VideoPicker.resolve([first.id, last.id])

    assert_equal VideoPicker.data_url(first), resolved[:image]
    assert_equal VideoPicker.data_url(last), resolved[:last_image]
    assert_equal [], resolved[:references]
    assert_equal ["a red kite", "a blue kite"], resolved[:source_prompts]
  end

  test "three picks put the middle in the reference set, order preserved" do
    a = item("a", prompt: "one")
    b = item("b", prompt: "two")
    c = item("c", prompt: "three")

    resolved = VideoPicker.resolve([a.id, b.id, c.id])

    assert_equal VideoPicker.data_url(a), resolved[:image]
    assert_equal VideoPicker.data_url(c), resolved[:last_image]
    assert_equal [VideoPicker.data_url(b)], resolved[:references]
    assert_equal ["one", "two", "three"], resolved[:source_prompts]
  end

  test "one pick is refused, not silently a one-frame clip" do
    error = assert_raises(VideoPicker::Error) { VideoPicker.resolve([item("solo").id]) }
    assert_includes error.message, "at least two"
  end

  test "a missing item is named in the refusal" do
    assert_raises(VideoPicker::Error) { VideoPicker.resolve([10_000_001, 10_000_002]) }
  end

  test "a prompt falls back to the item name when the source job is gone" do
    it = item("fallback", job_id: 999_999_999)
    assert_equal "fallback", VideoPicker.prompt_for(it)
  end
end