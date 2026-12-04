# PETFA: notes for AI assistants

Server-rendered Django 5.2 app for a primary school. See README.md for setup, domain rules and architecture.

Settings live in `config/settings/{common,dev,prod}.py` (python-decouple). `dev` is the default and uses SQLite; local runs need a `.env` with `SECRET_KEY` and `DJANGO_SETTINGS_MODULE` (copy `.env.example`). `prod` is used by the Docker image and reads `DATABASE_URL`.

## Commands

- Tests: `uv run pytest`
- Lint/format: `uv run ruff check` and `uv run ruff format`
- CSS: `uv run python manage.py tailwind` after changing any template, `static/js/*.js`, `static/src/app.css` or a Python file that emits classes (`apps/**/forms.py`, `apps/core/templatetags/ui.py`, `apps/students/views.py`). Commit the rebuilt `static/css/app.css`; CI fails if it is stale (`tailwind --check`).

## Frontend stack

Django templates + Tailwind CSS 4 + daisyUI 5 + HTMX + Alpine.js. No React/JSX, no Node. Use the `daisyui` skill before writing markup.

- **Theme:** one light theme, `petfa` ("Sage + Charcoal"), defined in `static/src/app.css`: a soft grey canvas (`bg-base-200`), white panels that float on it, a charcoal sidebar and one sage-green accent for data. Use daisyUI semantic colours (`bg-base-100`, `text-base-content`, `btn-primary`) plus the project tokens `text-muted`, `border-hairline`, `bg-accent-soft`, `text-accent-ink`, `text-accent-strong`, and `bg-side` / `text-side-ink` / `text-side-muted` / `bg-side-active` for the charcoal surfaces. Sage `accent` is for marks and fills only; sage text is `text-accent-ink`. Muted text is `text-muted`, never `text-gray-*` or low-opacity text below 4.5:1. Headings are Inter (no serif, except the printed report card).
- **Layout:** extend `base.html` (daisyUI drawer with a floating charcoal sidebar on wide screens, a quiet sticky top bar, and a charcoal `tabbar` of `tabbar-link`s at the bottom on phones). Pages start with `<header class="page-header">` (`eyebrow` kicker + `h1.page-title`) and an optional `page-actions` group. Public pages (landing, sign-in) end with `components/site_footer.html`.
- **Containers:** one `panel` per section (rounded, borderless, soft `--shadow-panel`), with `panel-header` / `panel-body` / `panel-row` / `panel-footer`. Group rows with `divide-y divide-hairline`; don't nest cards or wrap list items in bordered boxes. Headline numbers use `stat-tile` / `stat-value` / `stat-hero`, with a `delta` line.
- **Motion:** soft and short, always off under `prefers-reduced-motion`. App pages get it for free: the direct children of `.app-enter` (in `base.html`) rise in one after another, `bar-fill` and `bar-grow` bars grow in, and `app.js` fades in every HTMX swap. The landing page uses `reveal` / `grow-x` / `grow-y` with `static/js/motion.js` (scroll reveals, counting `data-count` figures, the `data-steps` timeline). Stagger with `[--d:n]` (or `--i` on bars); don't add new keyframes for one page.
- **Buttons:** pill-shaped. At most one `btn-primary` per page header, form or modal. Secondary actions are `btn-subtle` (white, hairline border), tertiary `btn-ghost`, filter or "apply" buttons `btn-neutral`, destructive `btn-outline btn-error`.
- **Components** (`templates/components/`, include them with `only` where possible):
  - `field.html` is the label, control, help text and inline error, with ARIA wiring. Never use `form.as_p` or `form.as_div`.
  - `form_errors.html` is the error summary; `app.js` focuses it on load.
  - `toasts.html` shows Django messages (Alpine dismiss; success and info auto-hide).
  - `empty_state.html` handles every empty list (`{% empty %}` / no rows): one sentence plus at most one CTA.
  - `pagination.html`, `status_badge.html` and `sidebar.html` cover the rest.
- **Forms:** `apps/core/forms.StyledFormMixin` adds daisyUI classes (`input`, `select`, `textarea`, `toggle`, `checkbox`) and the error classes. Use `{% render_field %}` from widget-tweaks when a template must change attributes.
- **Numbers:** `body` already uses tabular figures; add `figure` for emphasised numbers. Student IDs and codes use `font-mono`.
- **Grades:** `grade grade-good|mid|low|none` (from the `grade_class` filter). Always show the letter, never colour alone. Highlight one mark in a chart (this week, the current value) with `fill-sage-stripe`.
- **HTMX** handles server round-trips (search, dependent selects, admission-number check). Give each request an `htmx-indicator` (spinner or `loading` element).
- **Alpine** is for local UI state only: dropdowns, filter collapse, toasts, the password reveal, copy to clipboard.
- **Interaction states:** every interactive element needs `hover:`, `active:` and `focus-visible:` states, using `transition-colors duration-150`. The global focus ring is a 3px amber outline. Keep touch targets at least 40px.
- **Custom CSS:** only in `static/src/app.css`, as `@layer components` rules or `@utility` blocks for genuinely shared primitives. No `<style>` blocks; inline `style=""` only for data-driven values (bar widths).
- **Avoid:** purple/blue gradients, glows, neon accents, card grids of icon-in-circle features, filler marketing copy, and decorative icons on every heading.
