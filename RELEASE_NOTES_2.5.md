# Command Center v2.5 — shell rebuild

**Date:** 2026-12-04 · **Status:** deployed (Netlify + GitHub Pages)

## What changed (visible on first load)

- **New shell:** left rail with brand, vertical navigation, live pipeline stats and
  quick controls; a compact sticky command bar across the top instead of the old
  stacked header. Mobile collapses the rail to two rows (brand + actions, then a
  horizontally scrolling tab strip) with no horizontal page overflow.
- **KPI deck on Today:** six headline numbers — To apply, Active applications,
  Follow-ups due, Ghost risk, Docs ready, Fresh <72h — replacing the four duplicated
  summary cards.
- **Queue: table view.** Toggle **Cards / Table** and **Compact / Detailed**; the
  table shows track, role & company, pay, location, closing date, match % and the
  ⚡ Prepare / ↗ Open actions in one row.
- **Command palette (⌘K / Ctrl+K):** jump to any tab, add an application, open the
  Answer Bank, retry docs, toggle theme, or jump straight to any of the top queue
  jobs. Arrow keys move, Enter runs, Esc closes.
- Version badge and `app-version` now read **v2.5**.

## Fixed during QA

- Mobile horizontal overflow (390 px) on Insights — grid columns now use
  `minmax(0,1fr)` and the queue table uses a fixed layout, so wide tables scroll
  inside their card instead of stretching the page.
- Duplicate "Active pipeline / Needs action / Momentum" cards removed (superseded by
  the KPI deck).

## Verification

- Unit suite **204 passed / 23 subtests**; headless UI `test_02` + `test_03` pass
  (desktop 1280, mobile 390, zero JS errors, no `/api/*` probes in static mode).
- Screenshots checked for Today (KPIs + rail), Table view, Command palette, mobile.
- Netlify bundle hash matches the committed build; Pages workflow green.

## Notes

- Theme choice, filters and queue view are per session (`localStorage` for theme).
- `qView` (Cards/Table) and density are view state only — no data change.
