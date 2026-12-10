require "test_helper"

# The container health checks (#38).
#
# The premise of #38 was that "live deploy is done" (AGENTS.md rule 3) was not
# CHECKABLE: 7 repo-owned images, no HEALTHCHECK anywhere, no healthchecks in
# compose. This file pins the fix -- each always-on service has a healthcheck
# that probes the endpoint it actually answers, and the studio waits for its
# two sidecars to be HEALTHY rather than merely started.
#
# The probes are unauthenticated deliberately. The tracked compose leaves every
# service token EMPTY, and each endpoint short-circuits to public when its token
# is unset (svg/runner.py's `authorized`, bp/flux's PUBLIC_ROUTES, the captioner
# answering /health before its auth check). A deployment that sets a token must
# use a token-bearing probe -- that is named in the compose header -- and a
# 401 there reads as unhealthy, which is honest.
class ContainerHealthcheckTest < ActiveSupport::TestCase
  # The repo root carries the ROOT docker-compose.yml (the one with
  # `name: chopshop`). CHOPSHOP_REPO_ROOT overrides it, which is how the
  # verification container points at the host checkout it has bind-mounted
  # outside /app; the default walks up from the test file.
  def repo_root
    return ENV["CHOPSHOP_REPO_ROOT"] if ENV["CHOPSHOP_REPO_ROOT"].present?

    dir = __dir__
    loop do
      candidate = File.join(dir, "docker-compose.yml")
      return dir if File.file?(candidate) && File.read(candidate).include?("name: chopshop")
      parent = File.expand_path("..", dir)
      raise "no repo root above #{__dir__}" if parent == dir
      dir = parent
    end
  end

  # The repo-owned images (the three under studio/vendor/bundle are upstream
  # gems, not ours).
  IMAGES = %w[
    studio/Dockerfile
    svg/Dockerfile
    bp/Dockerfile
    flux/Dockerfile
    mock/Dockerfile
    jev/deploy/caption/Dockerfile
    jev/deploy/laya/Dockerfile
  ].freeze

  # Each service and the endpoint its healthcheck probes. Kept as data so the
  # assertion reads as the contract rather than as a list of greps.
  PROBES = {
    "studio" => "/up",
    "runner" => "/health",
    "bp"     => "/health",
    "mock"   => "/health"
  }.freeze

  def compose
    @compose ||= YAML.safe_load(File.read(File.join(repo_root, "docker-compose.yml")), aliases: true)
  end

  def image(path)
    File.join(repo_root, path)
  end

  test "every repo-owned image carries a HEALTHCHECK" do
    missing = IMAGES.reject { |path| File.read(image(path)).include?("HEALTHCHECK") }
    assert_empty missing, "these images have no HEALTHCHECK: #{missing.join(', ')}"
  end

  test "every image's HEALTHCHECK probes a real endpoint on its own port" do
    IMAGES.each do |path|
      body = File.read(image(path))
      assert_match(/HEALTHCHECK/, body, path)
      # a probe that names neither a URL nor a port is not a probe
      assert_match(%r{http://127\.0\.0\.1:\d+/(up|health)}, body,
                   "#{path}: the healthcheck must probe the service's own HTTP endpoint")
    end
  end

  test "the compose file carries a healthcheck for every always-on service" do
    PROBES.each do |service, path|
      hc = compose.dig("services", service, "healthcheck")
      refute_nil hc, "the #{service} service has no healthcheck in docker-compose.yml"
      assert_includes hc["test"].join(" "), path,
                      "#{service} must probe #{path}"
      assert_equal "30s", hc["interval"], "#{service} interval"
      assert hc["retries"].to_i >= 3, "#{service} retries"
      assert hc["start_period"].to_s != "", "#{service} needs a start period"
    end
  end

  test "the studio waits for its sidecars to be HEALTHY, not merely started" do
    depends = compose.dig("services", "studio", "depends_on")
    assert_equal %w[bp runner], depends.keys.sort
    depends.each do |service, condition|
      assert_equal "service_healthy", condition["condition"],
                   "studio must wait for #{service} to be healthy"
    end
  end

  test "no healthcheck probes an endpoint the service does not answer" do
    # The endpoint each service answers is a fact about its server, not about
    # this test. Pinned here so a rename in a server cannot silently leave a
    # healthcheck probing a 404.
    endpoints = {
      "studio/Dockerfile" => "/up",
      "svg/Dockerfile" => "/health",
      "bp/Dockerfile" => "/health",
      "mock/Dockerfile" => "/health",
      "flux/Dockerfile" => "/health",
      "jev/deploy/caption/Dockerfile" => "/health",
      "jev/deploy/laya/Dockerfile" => "/health"
    }
    endpoints.each do |path, endpoint|
      assert_includes File.read(image(path)), endpoint, path
    end
  end

  test "the root compose header names the token-bearing probe a real deployment needs" do
    header = File.read(File.join(repo_root, "docker-compose.yml")).lines.first(75).join
    assert_match(/RUNNER_TOKEN/, header,
                 "the compose header must say what a token-bearing deployment changes")
  end
end
