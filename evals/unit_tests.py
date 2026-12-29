"""Unit tests of code-only rules -- metrics no trace can show, such as the
search agent's "rules applied correctly". Each suite is a pytest folder in
an agent, run in that agent's folder (its own `app` package), with made-up
inputs: free, no Gemini, no Yahoo.

With a LangSmith key, the tests' own LangSmith plugin logs each run as an
experiment on the dataset `<project>-<suite>` (pass/fail per test, with its
inputs and outputs). Local-only: set LANGSMITH_TEST_TRACKING=false.
"""

import sys
import xml.etree.ElementTree as ET

from . import config, progress

# suite name -> agent folder holding tests/
SUITES = {"search.rules": config.WORKFLOW_DIR / "search_agent"}


def run_suite(name: str, out_dir) -> dict:
    """{'suite', 'dataset', 'tests', 'passed', 'failed': [test names], 'error'?}"""
    folder = SUITES[name]
    xml_path = out_dir / f"unit_tests_{name}.xml"
    # Same as regress.py: output through this process (terminal / evals.log / loop.log), no window.
    code = progress.run_child([sys.executable, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider",
                               f"--junitxml={xml_path}"], cwd=folder, timeout=600)
    out = {"suite": name, "dataset": f"{config.PROJECT}-{name}"}
    if not xml_path.exists():
        return {**out, "error": f"pytest produced no results (exit {code})"}
    cases = ET.parse(xml_path).getroot().iter("testcase")
    failed, total = [], 0
    for c in cases:
        total += 1
        if c.find("failure") is not None or c.find("error") is not None:
            failed.append(c.get("name"))
    return {**out, "tests": total, "passed": total - len(failed), "failed": failed}


def describe(s: dict, url: str = "") -> list[str]:
    """Report lines (markdown) for one suite's result `s` from run_suite(); `url` links it in LangSmith."""
    link = f" -- [LangSmith]({url})" if url else ""
    if "error" in s:
        return [f"- **{s['suite']}**: {s['error']}"]
    verdict = "PASS" if not s["failed"] else "FAIL"
    lines = [f"- **{s['suite']}**: **{verdict}** -- {s['passed']} of {s['tests']} tests passed "
             f"(dataset `{s['dataset']}`){link}"]
    lines += [f"  - failed: `{n}`" for n in s["failed"][:10]]
    return lines
