# Thin wrappers. The same targets work without make: python -m tools.tasks <target>
PYTHON ?= python
TARGETS := setup db migrate dev check test faults eval leak-test build smoke probe write-check \
	smoke-eval smoke-desk e2e eval-dev eval-holdout release matrix report profile guard
.PHONY: $(TARGETS)
$(TARGETS):
	$(PYTHON) -m tools.tasks $@ $(ARGS)
