# chopshop-svg — containerised stack (runs anywhere Docker/podman does)
#
# Debian 13 (trixie) base: Inkscape 1.4, Ghostscript, qpdf, potrace, Python 3.13
# venv. Build, then mount your inputs and run the pipeline through it — no host
# installs beyond a container runtime.

FROM debian:13

# System tools the back half shells out to (see requirements.txt notes).
# fonts-dejavu-core avoids headless Inkscape font-fallback surprises.
# imagemagick is the chopshop-im filter bench's engine (scripts/im_filters.py):
# it runs BEFORE the tracer, so the front half needs it, not the back half.
# GIMP is deliberately NOT installed -- see the note below.
#
# pngquant and rembg are baked in deliberately: spec.print.tools.* makes every
# optional transform OPT-IN, and an enabled step whose tool is absent is a hard
# stop (prep_raster.py exits 3) rather than a silent skip. Baking them turns
# "the spec asked for it" into "it runs", instead of a job that dies naming a
# remedy. svgo is NOT baked: the svgo step is registered and version-tracked but
# scripts/svgo_clean.py is not wired to the switch yet (svg#60, remaining work).
RUN apt-get update && apt-get install -y --no-install-recommends \
        inkscape \
        ghostscript \
        qpdf \
        poppler-utils \
        potrace \
        imagemagick \
        colord-data \
        7zip \
        pngquant \
        python3 \
        python3-venv \
        python3-pip \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Layer the Python deps first so source edits don't bust the cache.
COPY requirements.txt ./
RUN python3 -m venv .venv \
    && .venv/bin/pip install --no-cache-dir --upgrade pip \
    && .venv/bin/pip install --no-cache-dir -r requirements.txt

# Copy the project (respects .dockerignore), then prove the stack assembled.
COPY . .
RUN .venv/bin/python -m pytest tests/ -q

# Inkscape writes user config on first run; give it a stable, writable HOME.
ENV HOME=/root

# Deliberately NOT installed: GIMP.  The filter bench (scripts/im_filters.py)
# uses ImageMagick, and GIMP would add roughly a gigabyte plus a versioned
# batch API (gimp -i -b) for filters that GEGL/ImageMagick already cover.  If a
# specific GEGL-only filter is ever needed, add it here AND give it the
# optional-tool treatment the rest of the front half uses (skip + warn +
# record in the sidecar) rather than making it a hard dependency.

# No entrypoint: the container is a tool. Run it like:
#   docker compose run --rm chopshop ./pipeline.sh 00_source/art.svg
#   docker compose run --rm chopshop ./front_pipeline.sh 00_source/art.png
#   docker compose run --rm chopshop .venv/bin/python scripts/im_filters.py \
#       00_source/art.png --contact-sheet
# HEALTHCHECK (#38): the runner's own /health. The venv python is baked
# in and needs no third-party module for this probe, so the check works
# even before the pipeline deps finish importing.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD .venv/bin/python -c "import os,urllib.request as u;raise SystemExit(0 if u.urlopen('http://127.0.0.1:8787/health',timeout=4).status==200 else 1)" \
    || exit 1
CMD ["/bin/bash"]
