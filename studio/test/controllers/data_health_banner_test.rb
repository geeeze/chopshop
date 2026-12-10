require "test_helper"

# The one-line data-layer health banner (#3) -- the kb's `.banner.warn` under
# the header, backported.
#
# The contracts pinned here:
#
#   * PLACEMENT -- the banner is rendered by the LAYOUT, under the header, on
#     every authed page: a partial rendered once in the layout, not per-page
#     markup. The header is the one chrome every page shares, which is why the
#     kb's banner lives there and why the studio's does too;
#   * FED BY THE AUDIT -- `AuditGaps.banner` is a projection of
#     `AuditGaps.report`, the SAME document /audit renders. A unit test pins the
#     two agree, so the banner cannot drift from the page it links to;
#   * ONLY WHEN THERE IS DEBT -- a clean data layer renders no banner at all. A
#     banner that is always there is chrome, not a warning;
#   * THE LINK -- the banner links to /audit, the full picture, and lists the
#     checks compactly by name and count.
class DataHealthBannerTest < ActionDispatch::IntegrationTest
  MODERN_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 " \
              "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36".freeze

  def sign_in
    post login_path, params: { password: "test-password" },
                     headers: { "User-Agent" => MODERN_UA }
    assert_response :redirect
  end

  # A CLEAN data layer: one project that has a source, a run and an output, and
  # a settled job whose candidate was proved. Every check in AuditGaps::GAPS
  # must leave it alone, so the banner has nothing to say. (The project needs
  # all three of source/run/output: `projects.no_sources`, `.no_runs` and
  # `.no_outputs` are checks too, and a project missing any of them is debt.)
  def seed_clean
    project = Project.create!(name: "clean-#{rand(1_000_000)}", is_test: false)
    source = Source.create!(name: "src-#{rand(1_000_000)}", source_type: "raster",
                            project_id: project.id)
    job = Job.create!(name: "clean", state: "done", source_kind: "svg",
                      input_path: "/data/clean.svg", stem: "clean",
                      runner: "mock", runner_stem: "clean",
                      finished_at: Time.current, project_id: project.id,
                      source_id: source.id)
    candidate = job.candidates.create!(file: "candidate_01.svg", preset: "poster",
                                       layer_a: "done", layer_b: "done")
    job.validations.create!(file: "candidate_01.svg", state: "done",
                            candidate_id: candidate.id, manifest: { "gates" => [] })
    Output.create!(file_name: "clean-proof-01.png", output_kind: "proof",
                   job_id: job.id, project_id: project.id, sha256: "a" * 64)
    project
  end

  # A THIN job on top of the clean one: settled with no runner stem, no finish
  # stamp and no source (blank input_path, no Source row) -- three gaps the
  # banner must name. Its project is the clean one, so the project-level checks
  # stay satisfied.
  def seed_debt
    project = seed_clean
    Job.create!(name: "thin", state: "done", source_kind: "svg",
                input_path: "", stem: "thin", runner: "mock",
                runner_stem: nil, finished_at: nil, project_id: project.id,
                source_id: nil)
    project
  end

  # -- placement ------------------------------------------------------------

  test "the layout renders the banner partial under the header" do
    src = Rails.root.join("app/views/layouts/application.html.erb").read
    assert_includes src, 'render "shared/data_health_banner"',
                    "the banner is layout chrome, not per-page markup"
    # Under the header: the render call comes after the nav the header closes,
    # so the banner is below the header rather than above it.
    assert_operator src.index("</nav>"), :<, src.index('render "shared/data_health_banner"'),
                   "the banner sits under the header, not above it"
  end

  # -- only when there is debt ----------------------------------------------

  test "a clean data layer renders no banner on any authed page" do
    seed_clean
    sign_in
    [root_path, about_path, audit_path].each do |path|
      get path, headers: { "User-Agent" => MODERN_UA }
      assert_response :success
      assert_nil Nokogiri::HTML(response.body).at_css("[data-health-banner]"),
                   "#{path}: a clean data layer renders no banner"
    end
  end

  test "an anonymous visitor is offered no banner" do
    seed_debt
    get login_path, headers: { "User-Agent" => MODERN_UA }
    assert_response :success
    assert_nil Nokogiri::HTML(response.body).at_css("[data-health-banner]"),
                 "the banner is gated on current_user, like the /audit page it links to"
  end

  # -- the debt case ---------------------------------------------------------

  test "debt renders the one-line banner with the checks and the audit link" do
    seed_debt
    sign_in
    get root_path, headers: { "User-Agent" => MODERN_UA }
    assert_response :success

    banner = Nokogiri::HTML(response.body).at_css("[data-health-banner]")
    refute_nil banner, "the seeded debt produced a banner"
    assert_equal "banner warn", banner["class"], "it carries the kb's .banner.warn"

    text = banner.text.gsub(/\s+/, " ")
    assert_includes text, "data debt"
    # The checks the thin job trips, by name and count.
    assert_includes text, "terminal jobs with no runner stem (1)"
    assert_includes text, "terminal jobs with no finished_at (1)"
    assert_includes text, "jobs with no source (1)"
    # The clean job's debt is NOT named -- the banner is the audit, not a guess.
    refute_includes text, "candidates with no proof"

    # The full audit link is still there, and each debt item now links to its
    # own filtered id list rather than only the aggregate page.
    links = banner.css("a").map { |a| a["href"] }
    assert_includes links, "/audit", "the full audit link is present"
    %w[jobs.missing_runner_stem jobs.missing_finished_at jobs.missing_source].each do |gap|
      assert_includes links, "/audit?gap=#{gap}", "#{gap} links to its id list"
    end
    refute_includes links, "/audit?gap=candidates.no_proof",
                   "coverage is not presented as debt"
  end

  test "the banner is app-wide, not one page's markup" do
    seed_debt
    sign_in
    [root_path, about_path, audit_path].each do |path|
      get path, headers: { "User-Agent" => MODERN_UA }
      assert_response :success
      assert Nokogiri::HTML(response.body).at_css("[data-health-banner]"),
             "#{path}: the debt shows on every authed page, not only the index"
    end
  end

  # -- fed by the audit ------------------------------------------------------

  test "the banner is a projection of the report /audit renders, split by debt and coverage" do
    seed_debt
    report = AuditGaps.report
    data = AuditGaps.banner_data

    expected = ->(debt) do
      report[:groups].flat_map do |group|
        checks = AuditGaps::GAPS.select { |c| c[:group].to_s == group[:key] }
        checks.filter_map do |check|
          n = group[:gaps][check[:key]]
          next unless n&.positive?
          is_coverage = AuditGaps.coverage_check?(check[:group], check[:key])
          next unless debt ? !is_coverage : is_coverage
          [check[:name], n]
        end
      end
    end

    refute_empty data[:debt]
    assert_equal expected.call(true), data[:debt].map { |i| [i[:name], i[:n]] }
    assert_equal expected.call(false), data[:coverage].map { |i| [i[:name], i[:n]] }

    # The banner reads `report`: swap the report and both lists follow. An
    # empty report is an empty banner, so the two cannot come apart.
    original = AuditGaps.method(:report)
    AuditGaps.define_singleton_method(:report) { { groups: [] } }
    assert_empty AuditGaps.banner_data[:debt]
    assert_empty AuditGaps.banner_data[:coverage]
  ensure
    AuditGaps.define_singleton_method(:report, original)
  end

  test "coverage-only renders a neutral not-yet note, not data debt" do
    project = Project.create!(name: "coverage-#{rand(1_000_000)}", is_test: false)
    Job.create!(name: "uncost", state: "done", source_kind: "svg",
                input_path: "/data/coverage.svg", stem: "coverage",
                runner: "mock", runner_stem: "coverage",
                finished_at: Time.current, project_id: project.id,
                source_id: nil)
    sign_in
    get root_path, headers: { "User-Agent" => MODERN_UA }
    assert_response :success

    banner = Nokogiri::HTML(response.body).at_css("[data-health-banner]")
    refute_nil banner, "coverage still deserves a banner"
    text = banner.text.gsub(/\s+/, " ")
    assert_includes text, "not yet"
    refute_includes text, "data debt", "coverage is not debt"
    assert_includes text, "projects with no sources (1)"
    assert_includes text, "projects with no outputs (1)"
  end

  test "debt and coverage render as separate labels" do
    project = Project.create!(name: "both-#{rand(1_000_000)}", is_test: false)
    Job.create!(name: "broken", state: "done", source_kind: "svg",
                input_path: "", stem: nil, runner: "mock",
                runner_stem: nil, finished_at: nil,
                project_id: project.id, source_id: nil)
    sign_in
    get root_path, headers: { "User-Agent" => MODERN_UA }
    assert_response :success

    text = Nokogiri::HTML(response.body).at_css("[data-health-banner]").text.gsub(/\s+/, " ")
    assert_includes text, "data debt"
    assert_includes text, "not yet"
    assert_includes text, "jobs with no runner stem (1)"
    assert_includes text, "projects with no outputs (1)"
  end

  test "the debt list is capped at three with a more link" do
    Job.create!(name: "many", state: "done", source_kind: "svg",
                input_path: "", stem: nil, runner: "mock",
                runner_stem: nil, finished_at: nil,
                project_id: nil, source_id: nil)
    sign_in
    get root_path, headers: { "User-Agent" => MODERN_UA }
    assert_response :success

    banner = Nokogiri::HTML(response.body).at_css("[data-health-banner]")
    refute_nil banner
    links = banner.css("a").map { |a| a["href"] }
    assert_includes links, "/audit?gap=jobs.missing_runner_stem"
    assert_includes links, "/audit?gap=jobs.missing_finished_at"
    assert_includes links, "/audit?gap=jobs.missing_project"
    refute_includes links, "/audit?gap=jobs.missing_source",
                   "the fourth debt item is behind +N more, not inline"
    assert_includes banner.text, "+1 more"
  end

  test "dismiss hides the banner for this session but leaves /audit intact" do
    seed_debt
    sign_in
    get root_path, headers: { "User-Agent" => MODERN_UA }
    assert Nokogiri::HTML(response.body).at_css("[data-health-banner]"),
           "the banner is there before dismiss"

    post dismiss_health_banner_path, headers: { "User-Agent" => MODERN_UA }
    assert_response :redirect

    get root_path, headers: { "User-Agent" => MODERN_UA }
    assert_response :success
    assert_nil Nokogiri::HTML(response.body).at_css("[data-health-banner]"),
               "the banner is dismissed for this session"

    get audit_path, headers: { "User-Agent" => MODERN_UA }
    assert_response :success
    assert_includes response.body, "jobs with no runner stem",
                   "dismissing the banner does not hide the audit"
  end
end
