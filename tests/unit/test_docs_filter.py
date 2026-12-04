"""Static wiring test: the 'Jobs with Docs' filter must exist in the dashboard template."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def test_docs_filter_wired_into_template():
    t = (ROOT / "app" / "template.html").read_text(encoding="utf-8")
    for marker in ("showDocsJobs", "docs-jobs-btn", "q-docs-btn",
                   "hasGeneratedDocs", "qOnlyDocs", "retryFailedDocs", "retry-docs-btn"):
        assert marker in t, f"missing {marker}"


def test_docs_filter_applied_in_queue_filter():
    t = (ROOT / "app" / "template.html").read_text(encoding="utf-8")
    # The filter must actually gate the queue, not only render a button.
    assert "if (qOnlyDocs && !hasGeneratedDocs(l)) return false;" in t
    # And it must be resettable.
    assert "qOnlyDocs = false;" in t
