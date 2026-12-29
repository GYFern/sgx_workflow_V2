"""Unit tests of the screening rules, with made-up quotes (no Yahoo calls).

Results go to LangSmith through its pytest plugin (`@pytest.mark.langsmith`):
each run is an experiment on the dataset `sgx-workflow-v2-search.rules`,
with pass/fail per test. Each test's trace holds its `search.stock` run
too, inside the experiment -- never in the sgx-workflow-v2 tracing project
the eval loop reads.

    python -m pytest tests                              # from search_agent/, results to LangSmith
    $env:LANGSMITH_TEST_TRACKING="false"; python -m pytest tests   # local only, nothing sent
"""

import os
import sys
from pathlib import Path

# Local-only run: also switch off the agent's own tracing, so evaluate()'s
# `search.stock` runs aren't sent to the tracing project as real stocks.
if os.environ.get("LANGSMITH_TEST_TRACKING", "").lower() == "false":
    os.environ["LANGSMITH_TRACING"] = "false"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # search_agent/, for `import app`
