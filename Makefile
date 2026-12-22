# Thin wrappers. The same targets work without make: python -m tools.tasks <target>
PYTHON ?= python
TARGETS := setup db migrate dev check test build smoke probe profile guard
.PHONY: $(TARGETS)
$(TARGETS):
	$(PYTHON) -m tools.tasks $@ $(ARGS)
