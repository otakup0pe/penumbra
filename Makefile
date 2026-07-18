# penumbra make targets.
#
# Docker-based test infra -- portable and reproducible, no host-python venv:
# `make test` builds the Dockerfile `test` stage and runs pytest inside it,
# so the suite runs identically on any host with docker. `make image` builds
# the runtime exporter image.
#
# Local dev against a real gateway:
#   1. cp penumbra.env.example penumbra.env   # edit IP/port/etc (NO secrets)
#   2. mkdir -p secrets && printf '%s' '<16-char-key>' > secrets/gateway_key
#   3. make list-blinds                       # discover mac=name pairs
#   4. make run                               # exporter on :9915, /metrics
# The gateway key is mounted as a slim cred file, never passed as an env var.
#
# Invoke the suite via `make test` (shedu run_target, target=test).

IMAGE ?= penumbra
ENV_FILE ?= penumbra.env
KEY_FILE ?= secrets/gateway_key

# Shared `docker run` wiring for the local-dev targets: host networking (the
# gateway speaks UDP on the LAN), non-secret config from $(ENV_FILE), and the
# gateway key bind-mounted read-only as a cred file the exporter reads via
# PENUMBRA_GATEWAY_KEY_FILE.
RUN_ARGS = --rm --network host \
	--env-file $(ENV_FILE) \
	-v $(CURDIR)/$(KEY_FILE):/run/secrets/penumbra_gateway_key:ro \
	-e PENUMBRA_GATEWAY_KEY_FILE=/run/secrets/penumbra_gateway_key

.PHONY: test image run list-blinds identify clean

test:
	docker build --target test -t $(IMAGE)-test .
	docker run --rm $(IMAGE)-test

image:
	docker build --target runtime -t $(IMAGE) .

run: image
	docker run $(RUN_ARGS) $(IMAGE)

list-blinds: image
	docker run $(RUN_ARGS) $(IMAGE) --list-blinds

# Jog one blind so you can see which window it is: make identify MAC=abc0001
identify: image
	@test -n "$(MAC)" || { echo "usage: make identify MAC=<blind-mac>"; exit 2; }
	docker run $(RUN_ARGS) $(IMAGE) --identify $(MAC)

clean:
	-docker rmi $(IMAGE)-test $(IMAGE) 2>/dev/null || true
