"""Static tests: the mobile swipe deck exists, reuses existing paths, and is built."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
TEMPLATE = ROOT / "app" / "template.html"
BUILT = ROOT / "app" / "command_center.html"


def _deck_source() -> str:
    """The swipe deck's JS block only, so assertions cannot match unrelated code."""
    t = TEMPLATE.read_text(encoding="utf-8")
    start = t.index("const SWIPE_DECIDE_PX")
    end = t.index("else ensureSwipeEls();", start)
    return t[start:end]


def test_deck_functions_defined():
    t = TEMPLATE.read_text(encoding="utf-8")
    for fn in (
        "function openSwipeDeck",
        "function closeSwipeDeck",
        "function renderSwipeDeck",
        "function swipeCardBody",
        "function swipeCardHtml",
        "function bindSwipeDrag",
        "function swipeDecide",
        "function swipeUndo",
        "function openSwipeSheet",
        "function closeSwipeSheet",
    ):
        assert fn in t, f"missing {fn}"


def test_swipe_reuses_existing_reject_and_open_paths():
    deck = _deck_source()
    # Left swipe rejects via the new decision-based folder system.
    assert "rejectListing(" in deck
    # Right swipe matches — decision written + docs generation triggered.
    assert "matchListing(" in deck
    # Up-swipe prioritizes via priorityMatchListing.
    assert "priorityMatchListing(" in deck
    # Undo clears the decision from swipeHistory stack.
    assert "clearListingDecision(" in deck
    # The deck may remember its position, but only in its own key - never by
    # writing into `ov`, which is the override store that syncs to the server.
    assert "const SWIPE_POS_KEY = 'jcc.swipe'" in deck
    assert "localStorage.setItem(SWIPE_POS_KEY" in deck
    # Details tap opens the job card sheet; the sheet offers the real ad + actions.
    assert "openSwipeSheet(id)" in deck
    assert "Open job ad" in deck
    for reuse in ("prepareApplication(", "submitted(", "jobExtraFactsHtml(l)"):
        assert reuse in deck, f"sheet should reuse {reuse}"


def test_deck_has_progress_and_resumes_where_you_left_off():
    deck = _deck_source()
    assert 'role="progressbar"' in deck
    assert "swipeResumeIdx(swipePool())" in deck, "opening the deck should resume position"
    assert "swipeRemember(cur.id)" in deck, "the visible card is the resume point"


def test_sources_view_reports_channel_mix():
    t = TEMPLATE.read_text(encoding="utf-8")
    assert "📊 Channel mix" in t
    assert "chan-row" in t and "chan-name" in t
    # Derived from live listings, not a hardcoded table.
    assert "list.filter(isDirectCh).length" in t
    assert 'onclick="tab=\'queue\';qf=\'direct\'' in t


def test_gesture_and_keyboard_wiring():
    deck = _deck_source()
    for ev in ("pointerdown", "pointermove", "pointerup", "pointercancel"):
        assert ev in deck, f"missing {ev} handler"
    assert "SWIPE_DECIDE_PX" in deck
    assert "ArrowLeft" in deck and "ArrowRight" in deck and "Escape" in deck
    # Gestures must not hijack taps on links or buttons inside the card.
    assert "closest('a,button,select,input')" in deck


def test_entry_points_and_mobile_visibility():
    t = TEMPLATE.read_text(encoding="utf-8")
    # Toolbar entry point in the queue view switch + floating button for phones.
    assert 'aria-label="Open swipe view"' in t, "the queue toolbar needs a Swipe entry point"
    assert "👆 Swipe" in t
    assert "swipe-fab" in t and "Swipe through job ads" in t
    # The floating button is phone-only; tablets/desktop use the toolbar button.
    css = t.split(".swipe-fab{", 1)[1].split("@media (prefers-reduced-motion", 1)[0]
    assert "display:none" in css and ".swipe-fab{display:inline-flex" in css
    # Accessibility: dialogs labelled, counter announced, buttons not gesture-only.
    assert 'role="dialog"' in t and 'aria-modal' in t
    assert 'aria-live="polite"' in t
    assert "✕ Reject" in t and "💚 Match" in t and "📋 Details" in t


def test_built_dashboard_contains_the_deck():
    """Generated-vs-source drift guard: a template edit without a build fails here."""
    if not BUILT.exists():
        return
    built = BUILT.read_text(encoding="utf-8")
    for marker in ("swipe-layer", "swipe-fab", "swipe-backdrop", "function openSwipeDeck"):
        assert marker in built, f"built dashboard is stale: missing {marker}"