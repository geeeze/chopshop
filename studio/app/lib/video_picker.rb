# Resolves a scrapbook multi-select into a video run's conditioning inputs.
#
# The picker's contract (issue #53): 2+ picked items become first frame, last
# frame, and a reference set, in pick order, and their prompts ride the run as
# source_prompts for the per-request merge layer. The order is semantic — it
# is not sorted, de-duplicated away, or reduced to a set — because the first
# and last frames are the ends of the clip, not a bag of images.
#
# Prompts: an item's own prompt is the prompt of the job that produced it (its
# provenance job_id), when that job has one; otherwise the item's name. That
# is a recorded default, not an inference: the spec records the prompts, so a
# reader can see where each came from. Nothing here invents a prompt from
# pixels or runs a new model.
class VideoPicker
  class Error < StandardError; end

  # item_ids: the picked ScrapbookItem ids, in pick order.
  # Returns { image:, last_image:, references:, source_prompts: } with data URLs
  # for the images and one prompt per picked item.
  def self.resolve(item_ids)
    ids = Array(item_ids).map { |id| id.to_i }.reject(&:zero?).uniq
    raise Error, "pick at least two scrapbook items for a video" if ids.length < 2

    items = ScrapbookItem.where(id: ids).to_a
    missing = ids - items.map(&:id)
    raise Error, "scrapbook item(s) not found: #{missing.join(', ')}" if missing.any?

    first, last, *rest = items
    {
      image: data_url(first),
      last_image: data_url(last),
      references: rest.map { |item| data_url(item) },
      source_prompts: items.map { |item| prompt_for(item) },
      names: items.map(&:name),
    }
  end

  # The item's own prompt: the source job's flux prompt when it has one, else
  # the item name. The source job is provenance, not a dependency (see
  # ScrapbookItem#job_id), so a deleted job falls back to the name rather
  # than failing the pick.
  def self.prompt_for(item)
    job = item.job_id && Job.find_by(id: item.job_id)
    spec = job.respond_to?(:spec) ? job.spec : nil
    prompt = nil
    if spec.is_a?(Hash)
      flux = spec["flux"].is_a?(Hash) ? spec["flux"] : {}
      prompt = flux["prompt"] || spec["prompt"]
    end
    prompt = prompt.to_s.strip
    prompt.empty? ? item.name.to_s : prompt
  rescue ActiveRecord::RecordNotFound
    item.name.to_s
  end

  def self.data_url(item)
    path = item.stored_path
    raise Error, "scrapbook item #{item.id} has no file at #{path}" unless path.exist?

    mime = case File.extname(path.to_s).downcase
           when ".png" then "image/png"
           when ".jpg", ".jpeg" then "image/jpeg"
           when ".webp" then "image/webp"
           else raise Error, "unsupported frame type #{File.extname(path).inspect} for #{item.id}"
           end
    require "base64"
    "data:#{mime};base64:#{Base64.strict_encode64(path.binread)}"
  end
end