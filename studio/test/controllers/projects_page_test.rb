require "test_helper"

# The Projects container — a stored table (not a tag view) that owns the
# sources, sequences the jobs, and holds outputs back. Minimal verification
# of the head contract and the list, plus an owner-scoped read.
class ProjectsPageTest < ActionDispatch::IntegrationTest
  MODERN_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 " \
              "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36".freeze

  def login
    ENV["CHOPSHOP_PASSWORD"] = "test-password"
    post login_path, params: { password: "test-password" }, headers: { "User-Agent" => MODERN_UA }
  end

  def fetch(path)
    ENV["CHOPSHOP_PASSWORD"] = "test-password"
    login
    get path, headers: { "User-Agent" => MODERN_UA }
    assert_response :success
    Nokogiri::HTML(response.body)
  ensure
    ENV["CHOPSHOP_PASSWORD"] = nil
  end

  test "the Projects page carries the standard stacked head" do
    doc = fetch(projects_path)
    head = doc.at_css(".page-head-row--stacked")
    refute_nil head, "the head row must use the stacked grid"
    assert_includes doc.at_css(".section-title").text.strip, "Projects",
      "the heading is the container's name"
  end

  test "a new project creates with a real is_test column and is owner-scoped" do
    p = Project.create!(name: "test-project-verify", is_test: false)
    assert_equal "test-project-verify", p.name
    assert p.id.present?
    # Owned scope: the same handle as the session's Current user.
    assert Project.for_owner(p.owner).where(name: "test-project-verify").exists?
  end

  test "the project head stacks Run Job then Compose, with Projects under the blurb on the left and List/Grid under the actions on the right" do
    p = Project.create!(name: "head-layout-probe", is_test: true)
    doc = fetch(project_path(p))
    head = doc.at_css(".page-head-row--stacked.project-head")
    refute_nil head, "the project head must use the stacked grid with the .project-head scope"

    run = head.at_css(".head-action--top")
    compose = head.at_css(".head-action--below")
    refute_nil run, "Run Job is the top action"
    refute_nil compose, "Compose is the action under Run Job"
    assert_equal "Run Job", run.text.strip
    assert_equal "Compose", compose.text.strip

    # Projects (back) sits under the blurb on the LEFT; the toggle under the
    # right-column actions. Both on line 3, opposite columns -- never crammed
    # side by side in one wrapper.
    back = head.at_css(".project-back")
    refute_nil back, "the Projects back button is placed on its own line"
    assert_equal "Projects", back.text.strip
    refute_nil head.at_css("> .project-back"), "Projects is a direct grid child, not wrapped"
    toggle = head.at_css("> .view-toggle")
    refute_nil toggle, "the List/Grid toggle is its own grid child"
    refute head.at_css(".project-head-actions"), "no cram-everything-in-one-pair wrapper"
  end

  test "the projects index head carries the List/Grid toggle under New Project" do
    doc = fetch(projects_path)
    head = doc.at_css(".page-head-row--stacked")
    refute_nil head, "the index head must use the stacked grid"
    assert_includes head.text, "New Project"
    toggle = head.at_css(".view-toggle")
    refute_nil toggle, "the List/Grid toggle lives under New Project"
    assert_equal %w[List Grid], toggle.css("button").map(&:text)
    # Both views render: the list table and the (hidden until toggled) grid.
    refute_nil doc.at_css("#projects-list"), "the list view is the default"
    refute_nil doc.at_css("#projects-grid[hidden]"), "the grid view is hidden until chosen"
  end

  test "a project with no contents shows the large scissor in its thumbnail" do
    p = Project.create!(name: "empty-project-thumb", is_test: true)
    doc = fetch(projects_path)
    card = doc.at_css(".project-card")
    refute_nil card, "the project renders as a card"
    thumb = card.at_css(".job-card-thumb")
    refute_nil thumb, "the card has a thumbnail box"
    refute_nil card.at_css(".project-card-scissor"),
      "an empty project shows the scissor, not a folder emoji"
    refute card.at_css(".project-card-icon"), "the folder-emoji placeholder is gone"
  end

  test "a project with a job preview shows a mosaic of its contents" do
    p = Project.create!(name: "content-project-thumb", is_test: true)
    Job.create!(name: "probe-job", state: "done", source_kind: "raster",
                runner: "mock", input_path: "source.png", project_id: p.id)
    doc = fetch(projects_path)
    card = doc.at_css(".project-card a.project-card-thumb")
    refute_nil card, "the project card exists"
    refute_nil card.at_css(".project-thumb-grid"), "the thumbnail is a mosaic of the job previews"
    refute card.at_css(".project-card-scissor"), "a project with contents does not show the scissor"
  end

  test "the project page lists the project's composites" do
    p = Project.create!(name: "composites-probe", is_test: true)
    Composite.create!(name: "probe-composite", width: 100, height: 100,
                      background: "transparent", layers: [], project_id: p.id)
    doc = fetch(project_path(p))
    section = doc.at_css(".composites-section")
    refute_nil section, "a composites section must render"
    assert_includes section.text, "probe-composite"
    assert_includes section.at_css("a[href]")["href"], "composite"
  end

  # The index lists LIVE workspaces, so the pill's class and label must both say
  # what the surface means (issue #7): `status-active` / "active" for a live
  # project, `status-cancelled` / "test" for a test one. The old markup said
  # `status-done` while the label read "active" -- the state word contradicted
  # the surface.
  test "the projects index pill is surface-honest: a live project is status-active, a test project is status-cancelled" do
    Project.create!(name: "honest-pill-live", is_test: false)
    Project.create!(name: "honest-pill-test", is_test: true)
    doc = fetch(projects_path)

    live_row = doc.css("#projects-list tbody tr").find do |tr|
      tr.at_css("td a.cs-job-name")&.text == "honest-pill-live"
    end
    test_row = doc.css("#projects-list tbody tr").find do |tr|
      tr.at_css("td a.cs-job-name")&.text == "honest-pill-test"
    end
    refute_nil live_row, "the live project is listed"
    refute_nil test_row, "the test project is listed"

    live_pill = live_row.at_css("td.col-center .status-pill")
    assert_includes live_pill["class"], "status-active",
      "a live project's pill carries status-active, not the done state word"
    refute_includes live_pill["class"], "status-done",
      "the pill no longer reuses job.state's done vocabulary"
    assert_equal "active", live_pill.text.strip

    test_pill = test_row.at_css("td.col-center .status-pill")
    assert_includes test_pill["class"], "status-cancelled",
      "the test variant stays visually distinct"
    assert_equal "test", test_pill.text.strip
  end

  test "the projects grid card carries the same honest pill as the list table" do
    Project.create!(name: "honest-pill-card-live", is_test: false)
    doc = fetch(projects_path)

    card = doc.css("#projects-grid .project-card").find do |c|
      c.at_css("a.cs-job-name strong")&.text == "honest-pill-card-live"
    end
    refute_nil card, "the live project renders as a card"
    pill = card.at_css(".job-card-meta .status-pill")
    assert_includes pill["class"], "status-active",
      "the card's pill says active, not done"
    assert_equal "active", pill.text.strip
  end

  # --- ?q=<text>: the search the missing-record page links to ----------------
  # The missing-record page renders "Search for <stem>" -> /?q=<stem> (#4); the
  # index ignored the parameter and always showed the whole workspace, so the
  # link looked like it did nothing. The match is over the project's NAME.

  test "?q matching a project name shows that project and not the others" do
    Project.create!(name: "search-needle-project", is_test: false)
    Project.create!(name: "search-other-project", is_test: false)
    doc = fetch(projects_path(q: "needle"))

    names = doc.css("#projects-list tbody tr td a.cs-job-name").map(&:text)
    assert_equal ["search-needle-project"], names,
      "only the project whose name matches the query is listed"
    assert_includes doc.at_css(".page-head-query").text, "needle",
      "the query is echoed back, so a narrowed list reads as a search"
  end

  test "?q is case-insensitive and matches a substring of the name" do
    Project.create!(name: "CaseInsensitive-Probe", is_test: false)
    doc = fetch(projects_path(q: "caseinsensitive-pro"))
    names = doc.css("#projects-list tbody tr td a.cs-job-name").map(&:text)
    assert_equal ["CaseInsensitive-Probe"], names,
      "a query the operator half-remembers still finds the project"
  end

  test "?q matching nothing says so honestly, rather than looking like an empty workspace" do
    Project.create!(name: "search-present-project", is_test: false)
    doc = fetch(projects_path(q: "no-such-project-anywhere"))

    assert_empty doc.css("#projects-list tbody tr"), "nothing matched, so nothing is listed"
    empty = doc.at_css("#projects-list .empty-state")
    refute_nil empty, "the empty-state card renders"
    assert_includes empty.text, "no-such-project-anywhere",
      "the empty state NAMES the term that found nothing"
    assert_includes empty.text, "Show every project",
      "and offers the way out of the search"
    refute_includes empty.text, "No projects yet",
      "an empty search is not an empty workspace"
  end

  test "?q on a workspace with no projects at all still says the search found nothing" do
    doc = fetch(projects_path(q: "anything"))
    assert_includes doc.at_css("#projects-list .empty-state").text, "anything",
      "the honest state is about the search, whatever the workspace holds"
  end

  test "a blank ?q is no filter at all: the page is unchanged" do
    Project.create!(name: "plain-page-project", is_test: false)
    doc = fetch(projects_path(q: ""))

    assert_equal ["plain-page-project"],
                 doc.css("#projects-list tbody tr td a.cs-job-name").map(&:text)
    refute doc.at_css(".page-head-query"), "a blank query echoes nothing"
    refute doc.at_css(".empty-state"), "and shows no empty state"
  end

  test "without ?q the index is unchanged" do
    Project.create!(name: "no-query-project-a", is_test: false)
    Project.create!(name: "no-query-project-b", is_test: true)
    doc = fetch(projects_path)

    assert_equal %w[no-query-project-a no-query-project-b],
                 doc.css("#projects-list tbody tr td a.cs-job-name").map(&:text),
                 "every project for the owner is listed, in name order"
    refute doc.at_css(".page-head-query")
    refute doc.at_css(".empty-state")
  end

  test "a ?q of only LIKE metacharacters searches for them literally" do
    Project.create!(name: "literal-percent-%", is_test: false)
    Project.create!(name: "literal-underscore_x", is_test: false)
    doc = fetch(projects_path(q: "%"))

    assert_equal ["literal-percent-%"],
                 doc.css("#projects-list tbody tr td a.cs-job-name").map(&:text),
                 "a % in the query is the character, not a match-everything wildcard"
  end

  test "the search does not leak another operator's project" do
    Project.create!(name: "owner-scoped-project", is_test: false, owner: "someone-else")
    doc = fetch(projects_path(q: "owner-scoped"))
    assert_empty doc.css("#projects-list tbody tr"),
      "another operator's project is not reachable through the search either"
    assert_includes doc.at_css("#projects-list .empty-state").text, "owner-scoped"
  end

  # --- the first-job checklist (#49) ---------------------------------------
  # Shown only on a project with no jobs, dismissed per-user forever.

  test "an empty project shows the first-job checklist with its five steps linking onward" do
    p = Project.create!(name: "first-job-empty", is_test: true)
    doc = fetch(project_path(p))
    card = doc.at_css("#first-job-checklist")
    refute_nil card, "an empty project workspace carries the checklist"
    steps = card.css(".first-job-steps li").map(&:text)
    assert_equal 5, steps.size, "pick a template, give a picture, run, read the proof, pick a candidate"
    assert_includes steps[0], "Pick a template"
    assert_includes steps[1], "a picture"
    assert_includes steps[2], "Run it"
    assert_includes steps[3], "proof"
    assert_includes steps[4], "candidate"
    assert card.at_css("a[href*='#{new_job_path(project_id: p.id)}']"),
           "a step links to Run Job for this project"
    refute_nil card.at_css("form[action*='first-job-checklist/dismiss']"),
               "the dismiss control posts to the dismissal route"
  end

  test "a project with a job does not show the checklist" do
    p = Project.create!(name: "first-job-filled", is_test: true)
    Job.create!(name: "probe-job", state: "done", source_kind: "raster",
                runner: "mock", input_path: "source.png", project_id: p.id)
    doc = fetch(project_path(p))
    assert_nil doc.at_css("#first-job-checklist"),
               "the checklist is for an empty workspace only"
  end

  test "dismissing stamps only the signed-in user, and the checklist never reappears for them" do
    other = User.create!(handle: "other", password: "other-password")
    p = Project.create!(name: "first-job-dismiss", is_test: true)

    login
    post dismiss_first_job_checklist_path, params: { project_id: p.id },
         headers: { "User-Agent" => MODERN_UA }
    assert_redirected_to project_path(p)

    me = User.find_by!(handle: "test")
    assert me.first_job_checklist_dismissed?,
           "the dismissal is recorded on the user who dismissed"
    refute other.reload.first_job_checklist_dismissed?,
           "dismissal is per-user: another operator's flag is untouched"

    doc = fetch(project_path(p))
    assert_nil doc.at_css("#first-job-checklist"),
               "a dismissed checklist does not reappear on the next visit"
  end
end
