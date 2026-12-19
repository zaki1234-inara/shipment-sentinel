PY ?= python3
# Fixed reference time so the demo is reproducible. Omit it to use the current time.
AS_OF ?= 2026-12-15T12:00:00Z

.PHONY: install test demo agent-demo serve docker clean

install:
	$(PY) -m pip install -r requirements-dev.txt

test:
	$(PY) -m pytest -q

demo:
	$(PY) -m sentinel generate --as-of $(AS_OF)
	$(PY) -m sentinel run --as-of $(AS_OF)
	$(PY) -m sentinel report --top 8

agent-demo: demo
	$(PY) -m sentinel investigate --as-of $(AS_OF)
	$(PY) -m sentinel drafts --status pending

serve:
	SENTINEL_AS_OF=$(AS_OF) $(PY) -m sentinel serve

docker:
	docker build -t shipment-sentinel .
	docker run --rm -p 8000:8000 -v sentinel-data:/data shipment-sentinel

clean:
	rm -rf data/sentinel.db* data/raw/* .pytest_cache
