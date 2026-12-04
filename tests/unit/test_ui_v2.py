"""Static checks for the V2 design layer and theme switch."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def _template() -> str:
    return (ROOT / "app" / "template.html").read_text(encoding="utf-8")


def test_v2_design_layer_present():
    t = _template()
    assert "V2 DESIGN LAYER" in t
    assert '--grad-acc:linear-gradient(135deg,#22D3EE,#818CF8)' in t
    assert 'html[data-theme="light"]{' in t
    assert "@media (prefers-reduced-motion: reduce)" in t
    assert '.card.q::before' in t                    # track rail
    assert 'nav button.on::after' in t               # segmented nav indicator


def test_theme_bootstrap_and_toggle_wired():
    t = _template()
    assert '<meta name="app-version" content="2.5.0">' in t
    assert "localStorage.getItem('jcc.theme')" in t
    assert 'id="theme-btn"' in t
    assert "function toggleTheme" in t
    assert "function applyTheme" in t
    assert "applyTheme(currentTheme())" in t


def test_version_badge_is_v2():
    t = _template()
    assert 'class="ver-badge"' in t
    assert ">v2.5<" in t


def test_v25_shell_and_features_wired():
    t = _template()
    for marker in (
        'class="app-shell"', 'class="rail"', 'id="rail-stats"',
        'id="cmdk"', "function openCmdk", "function renderCmdk",
        "function qTableHtml", "let qView = 'cards'",
        'class="kpi-grid"', "function kpiDeck", "function renderRail",
    ):
        assert marker in t, f"missing {marker}"
