class HealthBannerController < ApplicationController
  before_action :require_login

  # Dismiss the data-health banner for this browser session. The cookie has no
  # expiry, so it dies with the session; nothing is stored and no audit data is
  # hidden from /audit, which remains one click away.
  def dismiss
    cookies[:health_banner_dismissed] = { value: "1" }
    redirect_back fallback_location: root_path
  end
end