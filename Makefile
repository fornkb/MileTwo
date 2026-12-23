# Thin wrappers. The same targets work without make: python -m tools.tasks <target>
PYTHON ?= python
TARGETS := setup db migrate dev check test faults build smoke probe write-check smoke-eval \
	profile guard
.PHONY: $(TARGETS)
$(TARGETS):
	$(PYTHON) -m tools.tasks $@ $(ARGS)
