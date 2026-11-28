# Route Planner Page Overrides

> **PROJECT:** FuelPath
> **Generated:** 2026-11-28 10:15:41 (decisions below added while building `planner/templates/planner/map.html`)
> **Page Type:** Dashboard / Data View

> ⚠️ **IMPORTANT:** Rules in this file **override** the Master file (`design-system/fuelpath/MASTER.md`).
> Only deviations from the Master are documented here. For all other rules, refer to the Master.

---

## Page-Specific Rules

### Layout Overrides

- **Desktop (>= 960px):** two columns. Left (380-440px): form, trip summary, fuel-stop list, scrolling with the page.
  Right: the map, `position: sticky`, full viewport height.
- **Below 960px:** one column in the order form -> summary -> map -> stops. The map is `clamp(300px, 56svh, 560px)`
  tall so the headline cost and the route are visible together.
- DOM order equals visual order in both layouts (tab order follows reading order).

### Spacing Overrides

- **Content Density:** High: 8/12/16px gaps, stop rows 64px tall (touch target), stat tiles 3 across.

### Typography Overrides

- Fira Code is used only for numerals (cost, mile markers, prices, numbered pins) and the wordmark;
  Fira Sans carries all running text. Body 16px, line-height 1.5; smallest text 13px.

### Color Overrides (all for contrast, WCAG 2.2 AA)

- **Primary button:** `--color-primary` #2563EB with white text (5.2:1). The Master's `.btn-primary`
  (orange background) would need black text (white on #EA580C is only 3.6:1).
- **Accent orange** is reserved for fuel stops: markers, stop numbers and money figures. Where it is text
  or a marker with white text it is the darker `#C2410C` (5.2:1 on white).
- **Input borders:** `#64748B` (4.8:1) instead of #E2E8F0 (1.2:1): UI component boundaries need 3:1.
- Error state: text `#B91C1C` / `#7F1D1D` on `#FEF2F2`.

### Component Overrides

- **Cards** do not lift or translate on hover (layout-shifting hovers are forbidden by the Master);
  stop rows change background, border and shadow only.
- Hover/focus transitions are 200ms; everything respects `prefers-reduced-motion`.

---

## Page-Specific Components

- **Stop row:** a real `<button>` (number badge, station, cost, then three unbreakable fragments: "city, ST",
  "mile N", "gallons at price"); on narrow screens the detail line wraps between fragments, never inside one.
  Selecting it pans the map to the stop, opens its popup and marks both with `aria-current`.
- **Pins:** 30px circles, `A`/`B` in `--color-foreground`, stops numbered in `#C2410C`.
- **Example chips:** `<button type="button">` that fill the form and run it.
- **Notices:** empty state, error (`role="alert"`, receives focus, always offers a way forward), skeleton while loading.
- **Map legend:** decorative (`aria-hidden`); the stop list is the accessible equivalent of the map. It is shown
  only while a route is drawn (hidden in the empty and error states, when there is nothing to explain).
- **Popups:** selecting a stop jumps the map to it (no pan animation) and then opens the popup. Opening a popup
  while the map is still sliding makes Leaflet's autopan cancel the slide, which left the pin half off the map when
  moving from one stop to another. The zoom control and the legend are drawn above popups, so autopan keeps 68px
  clear on the right and 72px at the bottom, and the popup narrows on small maps so that margin always fits.
- **Text wrapping:** use `text-wrap-style: balance | pretty`, not the `text-wrap` shorthand. The shorthand also
  resets `text-wrap-mode` to `wrap`, which defeats the `white-space: nowrap` Leaflet applies while it sizes a
  popup (stop popups came out 64px wide). Keep numbers next to their labels with a non-breaking space.

---

## Recommendations

- Effects: hover tooltips, row highlighting on hover, data loading skeleton.
- Deep link: `/?start=...&finish=...` re-runs the trip, which is what the API's `map_url` points to.
