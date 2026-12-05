# petfa: Primary School Records & Assessment System

A small, server-rendered Django app for a Nigerian primary school (Creche → Basic 6). It handles:

- student records
- subjects for each class
- configurable assessment schemes: any number of tests, plus an examination worth the remaining marks out of 100
- score entry for a whole class at once
- automatic totals, grades and class results
- school fees: fees per class per term, cash payments with receipts, and who has paid or still owes

It works on phones and laptops.

**Stack:** Python 3.13 · Django 5.2 · Django templates · Tailwind CSS 4 + daisyUI 5 · HTMX 2 · Alpine.js 3 · SQLite. Everything is managed with [uv](https://docs.astral.sh/uv/), with no Node.js needed. HTMX, Alpine.js, Bootstrap Icons and the fonts are vendored in `static/vendor/`, and the compiled stylesheet is committed, so the app works offline.

## Installation

### Requirements
- **uv**, the Python package manager: https://docs.astral.sh/uv/. It installs the right Python (3.13) and every dependency for you.
- **Git**, to download the code.

You don't need Node.js or npm. The compiled stylesheet is already in the repository.

### 1. Install uv (once per computer)

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

macOS or Linux:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Close and reopen the terminal afterwards so the `uv` command is found.

### 2. Get the code and install dependencies

```bash
git clone https://github.com/JoseSholly/petfa.git
```

```bash
cd petfa
```

```bash
uv sync
```

`uv sync` creates a virtual environment in `.venv`. It installs Python 3.13 if needed and the locked dependencies from `uv.lock`, including Django and `argon2-cffi` (used to hash passwords).

Then create your local settings file. The app reads its secret key from `.env`, which is never committed:

```bash
cp .env.example .env
```

```bash
uv run python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
```

Paste the printed value after `SECRET_KEY=` in `.env`. The other values in `.env.example` are for production and can stay empty locally.

### 3. Create the database and the first Admin

```bash
uv run python manage.py migrate
```

```bash
uv run python manage.py create_admin --email head@school.ng --name "Head Teacher"
```

`create_admin` prints a temporary password **once**. Note it down. You'll be asked to choose your own password the first time you sign in.

### 4. Load the school's subjects

```bash
uv run python manage.py seed_subjects
```

This creates the subjects for every class (Creche, KG 1–2, Nursery 1–2, Basic 1–6) from the school's lists in `apps/academics/curriculum.py`, and sets up each one's assessment for the current term from the school default. It's safe to run again: it only adds, reuses subjects that already exist, never removes or changes anything, and prints zeros the second time. Add `--dry-run` to see what it would do without saving anything.

### 5. (Optional) Load demo data

```bash
uv run python manage.py seed_demo --with-scheme --with-results --with-staff --with-payments
```

### 6. Run the app

```bash
uv run python manage.py runserver
```

Open http://127.0.0.1:8000 to see the public landing page, then sign in (signed-in staff go straight to `/dashboard/`). `seed_demo` is optional and safe to run more than once. It adds 7 subjects, assigns them to classes and tops every class up to 50 pupils (550 across the eleven classes, with the same generated names each run). `--with-scheme` sets up a Basic 3 Mathematics scheme from the school default (2 tests × 30 + exam 40 unless changed). `--with-payments` sets this term's and last term's fees for every class and records a mix of full, part and no payments. `--with-results` adds sample scores for the Basic 3 pupils: three terms of 2025/2026 (in Basic 2) and the first term of 2026/2027, so the student profile has history to show. The eleven classes (Creche, KG 1–2, Nursery 1–2, Basic 1–6) are always created by data migrations.

### Updating an existing install

After pulling new code, install any new dependencies and apply database changes:

```bash
git pull
```

```bash
uv sync
```

```bash
uv run python manage.py migrate
```

Existing passwords keep working after the switch to Argon2. Each one is re-hashed with Argon2 the next time that person signs in.

After upgrading, set the **current session and term** in **Settings → General** (or leave them on *From the date*), and check the **assessment default**.

If your copy predates `config/settings/`, create `.env` with a `SECRET_KEY` as in step 2. The app won't start without it.

### Settings

Settings live in `config/settings/`:

- `common.py`: shared by every environment. Secrets and hosts come from environment variables or `.env` (read by `python-decouple`).
- `dev.py`: the default for `manage.py`, `runserver` and tests. Debug on, SQLite (`db.sqlite3`).
- `prod.py`: used by the Docker image. Debug off, an external Postgres from `DATABASE_URL`, static files served by WhiteNoise, HTTPS redirect, secure cookies and HSTS.

Pick one with `DJANGO_SETTINGS_MODULE`, set in `.env` or the environment (default `config.settings.dev`). The environment wins over `.env`.

### Deploying (Docker + Railway)

The app ships as a Docker image, `josesholly/petfa`. It runs on Railway with **Deploy an image from a Docker registry**, using a Postgres database hosted elsewhere (for example Neon or Supabase). When the container starts, it applies migrations and then starts `gunicorn`.

**Production variables:**

| Variable | Value |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `config.settings.prod` (the image already sets this; setting it in Railway too makes it explicit). |
| `SECRET_KEY` | A long random secret, different from your local one. |
| `DATABASE_URL` | The Postgres URL, e.g. `postgres://user:password@host:5432/petfa?sslmode=require` |
| `ALLOWED_HOSTS` | The site's host name(s), comma-separated, e.g. `petfa.up.railway.app` |
| `CSRF_TRUSTED_ORIGINS` | The same hosts with `https://`, e.g. `https://petfa.up.railway.app` |
| `SCHOOL_NAME` | The school's name as shown in the app (default `PETFA`) |
| `SECURE_SSL_REDIRECT` | Leave unset (default `True`). Set `False` only to run the image over plain HTTP for a local test. |
| `WEB_CONCURRENCY` | Optional. Number of gunicorn workers (default 3). |

**Build and push the image by hand:**

```bash
docker build --platform linux/amd64 -t josesholly/petfa:latest .
```

```bash
docker push josesholly/petfa:latest
```

**Or let GitHub Actions do it.** After lint and tests pass on `main`, CI pushes `josesholly/petfa:latest` and `josesholly/petfa:sha-<commit>`. Add these repository secrets in GitHub (Settings → Secrets and variables → Actions):

- `DOCKERHUB_USERNAME`
- `DOCKERHUB_TOKEN`: a Docker Hub access token (Account settings → Personal access tokens) with read and write access.

The image contains the app's source code. If the Docker Hub repository is public, anyone can pull it. Make the repository private and add the registry credentials to the Railway service.

**Set up Railway (once):**

1. Create a service with **Deploy an image from a Docker registry**, image `josesholly/petfa:latest`.
2. Add the production variables above.
3. Under Networking, generate a domain. Put that host in `ALLOWED_HOSTS`, and `https://` plus the host in `CSRF_TRUSTED_ORIGINS`.
4. Deploy. The logs show the migrations, then gunicorn listening on Railway's `PORT`.

After each new image is pushed, redeploy the service in Railway to pick it up.

**First-time data in the production database.** Run these once against the external database: create the first Admin, load the subjects, and import the pupils. Either run them from your own computer with the production settings:

```bash
DJANGO_SETTINGS_MODULE=config.settings.prod DATABASE_URL="postgres://..." SECRET_KEY="..." SECURE_SSL_REDIRECT=False   uv run python manage.py create_admin --email head@school.ng --name "Head Teacher"
```

Or run them through the image, with the production variables in a file such as `.env.prod` (never committed):

```bash
docker run --rm --env-file .env.prod josesholly/petfa:latest python manage.py create_admin --email head@school.ng --name "Head Teacher"
```

Use the same pattern for `seed_subjects`, and for `import_students <file.csv> --dry-run`. For the import through the image, mount the CSV with `-v "$PWD/responses.csv:/data/responses.csv"` and pass `/data/responses.csv`.

## Report cards

Open **Report cards** in the sidebar, then choose a class, a session and a term.

- **The class page** lists each pupil's average, grade and position (e.g. "3rd of 28"). From there you can edit remarks, open one pupil's card, or **Print whole class**.
- **Printing:** each card is one A4 page, and the browser's Print or Save as PDF produces the file.
- **What a card shows:**
  - every subject's tests, exam and total, with the grade, class average and the pupil's position in that subject
  - the overall average, grade and class position; ties share a place (1st, 2nd, 2nd, 4th)
  - a grading key
  - the class teacher's and head teacher's remarks, with signature lines
  - the next term's start date
- **Every term has its own card**, showing only that term's results. The **Third Term** card also shows the session average (the same figure used for promotion) and the promotion outcome once it's confirmed.
- **Remarks** are pre-filled from the pupil's grade and can be edited for the whole class on one page. Class teachers write their own remark, and only Admins write the head teacher's remark.
- **Who can see report cards:** only Admins and a class's **class teacher**. Subject teachers can't see them, because a card shows every subject. Staff also need the *Print report cards* permission, and editing remarks needs *Write teacher remarks*.
- **Settings → General** holds the details printed on every card: school address, motto, head teacher's name and the date next term begins.
- **School calendar (Settings → General):** the current session and term.
  - An Admin sets them when a term starts. They drive the dashboard, the sidebar, score-sheet and report-card defaults, and when promotion opens (Third Term).
  - Left on *From the date*, they follow the calendar: September–December First Term, January–April Second, May–August Third.
  - Changes are recorded in the audit log.
- **Grading scale:** A 70–100 (Excellent) · B 60–69 (Very Good) · C 50–59 (Credit) · D 45–49 (Pass) · E 40–44 (Fair) · F 0–39 (Fail).
  - It is defined once, in `GradingScale.DEFAULT_BANDS` in `apps/assessments/calculations.py`.
  - Grades are never stored. Every page, report card and score sheet works them out from this scale when shown, so a change applies everywhere at once, including past results.

## Accounts, roles and access

- **Sign-in is by email and password.** There's no "forgot password" page; an Admin resets passwords.
  - `create_admin` makes the first Admin and prints a random temporary password once.
  - `seed_demo --with-staff` adds two demo staff accounts:
    - a Basic 3 class teacher
    - a Basic 4 Maths teacher
- **There are two roles:**
  - **Admin** runs the school and can do everything.
  - **Staff** are teachers, who see only what they're assigned.
- **Settings → Staff (Admin only):**
  - **Add staff** generates a random password and shows it once, with a copy button. The staff member must choose their own password at first sign-in.
  - **Assign classes**, for each session: make someone **class teacher** of a whole class, or tick **specific subjects** in a class.
  - Reset a password: this signs the user out everywhere and shows the new password once.
  - Deactivate or reactivate an account, and change roles. The last Admin can't be removed.
- **Settings → Permissions (Admin only)** switches each Staff ability on or off:
  - **on by default:** enter scores, view results, view students, write teacher remarks, print report cards
  - **off by default:** register students, edit students, set up assessments, record payments

  Staff abilities only ever apply inside their own assignments.
- **Settings → Audit log** (Admins only, 50 events per page) records sign-ins and failed sign-in attempts, student registrations and edits (with the fields changed), score entry, staff, passwords, assignments, permissions, promotion, subjects, fee changes, payments and voided payments. Score saves by one person on one score sheet within 30 minutes are merged into a single event with running counts.
- **The Django admin** (`/admin/`, styled with Jazzmin) is **Admins only**. Staff accounts are created in the app, not the admin.

**Security model**, enforced on the server, not by hiding buttons:
- **Deny by default.** Every view declares an access rule (`@admin_required`, `@capability_required(...)`, `@signed_in` or `@public`). Middleware refuses any view without one.
- **One access policy.** All lookups, lists, counts, search and HTMX endpoints go through `AccessPolicy` (`apps/accounts/policy.py`).
  - An object outside your scope returns **404**, and a missing ability returns **403**.
  - IDs in form bodies are checked against scope too, and services re-check before writing.
- **Sign-in protection:** five failed sign-ins lock that email and IP for 15 minutes. Deactivating an account signs it out immediately.
- **Tests that guard it:**
  - `tests/test_access_matrix.py` requests every URL as anonymous, Admin, class teacher, subject teacher, unassigned staff and deactivated user, and checks the result against each view's rule.
  - Other tests swap in UUIDs from other classes, and check that no out-of-scope pupil data appears in any page.
- **HTTPS:** production settings (`config/settings/prod.py`) redirect to HTTPS and send HSTS. They trust Railway's `X-Forwarded-Proto` header and mark cookies secure.
- **Passwords** are hashed with **Argon2** (`argon2-cffi`). Older PBKDF2 hashes still work and are re-hashed with Argon2 the next time each person signs in. The test suite uses a fast hasher instead, for tests only.

## Tests

```bash
uv run pytest
```

The suite covers:
- the assessment arithmetic and grade boundaries
- the service rules: scheme validation, locking, score ranges, class membership
- authentication: login redirects, `next`, logout is POST-only
- UUID-only URLs
- the full demo journey
- query-count tests proving that no page gets slower as a class grows (no N+1 queries)

## Lint and format

[ruff](https://docs.astral.sh/ruff/) handles linting and formatting. Its settings are in `pyproject.toml`.

```bash
uv run ruff check
```

```bash
uv run ruff format
```

## Styles (Tailwind CSS + daisyUI)

The stylesheet source is `static/src/app.css`. It holds the daisyUI theme (`petfa`), the fonts and a few shared components such as panels, grades and the score grid. The compiled, minified `static/css/app.css` is committed, so running or deploying the app needs no build step.

After you change a template, a script or the source CSS, rebuild:

```bash
uv run python manage.py tailwind
```

While you work, rebuild on every save:

```bash
uv run python manage.py tailwind --watch
```

The command uses the standalone Tailwind CLI, which `pytailwindcss` (a dev dependency) downloads once into the virtualenv. daisyUI is vendored as `static/src/vendor/daisyui*.mjs`, so there's no Node.js or npm. Shared template pieces live in `templates/components/` (field, form errors, toasts, empty state, pagination, sidebar, status badge). Forms are styled in `apps/core/forms.StyledFormMixin` and `django-widget-tweaks`.

## Continuous integration

GitHub Actions (`.github/workflows/ci.yml`) runs on every pull request and every push to `main`. It runs:
- the ruff lint and format checks
- a check that `static/css/app.css` matches its sources
- Django's system checks
- a check that no migrations are missing
- Django's deploy checks against the production settings
- the full test suite

On a push to `main`, once those pass, it builds the Docker image and pushes it to Docker Hub (see *Deploying*).

## Demo journey

1. **Students → Register student.** Choose a class, here Basic 3, and the admission session. The student gets a PETFA student ID automatically (see below).
2. **Subjects → New subject.** Tick the classes that take it. You can also add subjects from a class page.
3. **Assessments (optional).** Every subject uses the school's **default assessment** (Settings → General; it starts as 2 tests × 30 + exam 40). It's set up automatically when the subject is assigned to a class (for the current term), and opening a score sheet for a later term does the same. To use a different structure for one subject, use **Structure** on its score sheet before any scores exist: set the number of tests and each test's maximum mark, and the examination mark updates live (100 − tests). The server checks the scheme again when you save.
4. **Enter scores.** Use the grid for the whole class. *Find a student* filters the rows by name or ID, and Enter jumps to the first match. Totals and grades update as you type. Each score saves as soon as you leave its box (or press Enter), and the server checks the whole sheet each time. A box with an impossible mark is highlighted, and nothing saves until it's fixed. The *Save* button saves anything still pending. On phones, switch to *One student* mode.
5. **View results.** Shows totals, grades and remarks, the class average, highest and lowest scores, and the grade distribution.
6. **Student profile.** Click any student to see their details and every result, grouped by session and then term. Each term shows tests, exam, total and grade per subject, plus a term average, and each session shows a session average. Filter by session and term to narrow it down, or print it.

## School fees and payments

The school is paid in cash (or by transfer or POS) at the office. The app doesn't take payments: it records what was received, so everyone can see who has paid and who still owes. Open **Payments** in the sidebar.

- **Fees (Settings → Fees, Admins only).** Set what every pupil in a class pays for a term, e.g. Basic 2 ₦16,000 for First Term 2026/2027. "Fill every class" applies one amount to all classes, and an empty term is pre-filled from the last term that had fees. Fees can be changed at any time; balances are never stored, so every balance updates straight away. A class's fee can't be removed once payments exist for that term (change the amount instead). The page also shows the fee history and the note printed on receipts.
- **Record payment.** Find the pupil by name, student ID or admission number. The balance card shows the class fee, what's been paid and what's left. Enter the amount, date and method (cash, bank transfer or POS). Part payments are fine; an amount above the balance, or a payment for a term with no fee set, is refused. Saving opens a printable receipt numbered `RCT/2026/00001` (year of the session, then a running number).
- **Mistakes** are voided, not deleted (Admins only, with a reason). A voided receipt stays on record, crossed out, and stops counting towards the balance.
- **Balances** lists every pupil for a term with fee, paid, balance, arrears and status (Paid, Part-paid, Not paid). Search by name or ID; filter by class, session, term and status, or only pupils owing from earlier terms; sort by any column; export the filtered list as CSV.
- **Payments log** lists every receipt, searchable by pupil or receipt number and filterable by session, term, class, method and dates, with totals and CSV export.
- **Overview** is the analytics page: collected vs expected, still owed, collection rate compared with last term, pupils fully paid, the paid / part-paid / not-paid split, money received per week, each class's collection, how families paid, the largest balances and recent payments. Choose any session, term or class.
- **Statement.** Each pupil has a fee statement (every term, its payments and balance), linked from the balances list and from a School fees panel on their profile.
- **Arrears.** Each term has its own balance, and whatever is unpaid from an earlier term shows as arrears until it's paid. A payment is always recorded against a specific term. A pupil is billed for the terms in which they were in a class, from the term they were registered in, so pupils who join mid-session aren't shown owing for terms before they arrived. Pupils who have left aren't billed (unless they already paid something for that term).
- **Who can see it:** Admins, and staff with the **Record payments** permission (off by default). Payments are school-wide, so a bursar's account sees every pupil's fees, but only names, classes and payments, never results. Only Admins set fees, edit the receipt note and void payments. The dashboard shows a fees tile, and the top search finds receipt numbers, for the same people.

## Subjects (Settings → Subjects)

Admins manage subjects in one place:
- add a subject
- rename it or change its code
- tick the classes that take it
- switch off a subject that's no longer taught

A switched-off subject disappears from new assessments and score-sheet pickers, but its past results stay. Old `/subjects/` links redirect to the new page.

**The school's subject lists.** `uv run python manage.py seed_subjects` creates every class's subjects in one go (19 subjects, 107 class assignments). The lists live in `apps/academics/curriculum.py`. Run it with `--dry-run` first to see what it would do; it only ever adds, so demo subjects and anything you've set up stay. `--no-assessments` skips the assessments, and `--session` and `--term` choose a different term for them.

**Assessments are set up when a subject is assigned.** Assigning a subject to a class (here, from a class page, or in the Django admin) creates its assessment for the **current session and term** from the school default (Settings → General), so the score sheet is ready straight away. Later terms are set up from the default of the day when their score sheet is first opened. The structure can be changed (**Structure** on the score sheet, or Assessments → Set up assessment) until the first score is saved, and changing the school default never alters assessments that already exist.

**Removing a subject from a class** is only blocked once scores have been recorded for it there (it shows a lock). Until then the unscored assessment is removed with it. After that, switch the subject off instead.

## Promotion and repeating (Settings → Promotion)

Every pupil has a **class history**: one record per session saying which class they were in and how that session ended (Promoted, Repeated or Graduated). It shows on the student's profile. A pupil sitting the same class two sessions in a row is marked **Repeating**.

At the end of a session (after Third Term), open Settings → Promotion, choose the session, then review each class:

- **Basic 1–6 pupils** are suggested for **Promote** when their session average reaches the pass mark (Settings → General, default 40), and **Repeat** when it's below.
- **Creche, KG and Nursery pupils** are always suggested to move up.
- **Pupils with no results** get no suggestion, and staff must choose for them.
- **Basic 6 pupils who are promoted graduate.** They're marked "Graduated 2026/2027", leave the active lists, and keep their records.

Staff can change any suggestion, then **Confirm** the class. Nothing moves until then. Confirming moves each pupil into next session's class (or keeps them in the same class) and records the outcome. A class can only be confirmed once.

- **When promotion opens:**
  - The current session can only be confirmed in **Third Term**. Before that, a class page is a read-only preview of the suggestions.
  - Earlier sessions can be promoted at any time, to catch up.
  - Future sessions are closed.
- **Undo:**
  - A confirmed class has an **Undo promotion** button. It puts every pupil back in the class for that session, clears the outcomes, removes next session's class records, and makes graduates active again.
  - Undo stays available until the next session starts, and only while no results have been entered for those pupils in the next session.
  - After undoing, the class can be reviewed and confirmed again. Score sheets use the class history, so earlier sessions' sheets still list the pupils who sat in that class at the time.

The session average is the mean of the term averages, and each term average is the mean of that term's subject totals. The profile page uses the same calculation.

## Starting a new session (Settings → New session)

A session is just a label like `2026/2027`, so starting one means moving the school calendar on and making sure the new session isn't empty. Do it after every class has been promoted.

1. Finish **Settings → Promotion** for the current session. Promotion enrols pupils in the new session, so a class that isn't confirmed leaves its pupils off the new session's score sheets.
2. Open **Settings → New session**. It lists any class still to confirm and shows what will be set up. Admins also see a banner when every class is promoted, or when the calendar is behind the date.
3. Choose what to carry forward and click **Start 2027/2028**:
   - **The calendar** moves to First Term of the next session.
   - **Staff assignments** are copied from the old session. Anything already set for the new session is left alone. Switched-off staff, Admins, inactive classes and subjects a class no longer offers are skipped, and the page lists them.
   - **First Term assessments** are set up from the school default (Settings → General). Second and Third Term sheets set themselves up when first opened.

Notes:
- Starting is refused until every class is promoted and it is Third Term, so nobody is left out of the new session. There is no override. Undo promotion closes once the new session starts.
- It only ever moves to the next session, and a second click does nothing. Last session's scores, results and report cards are not touched.
- It's recorded in the audit log. To go back, set the session in Settings → General.

## Student IDs

Every student gets a matric-style **student ID** in the form `PET/2026/0001`:

- `PET` stands for PETFA.
- `2026` is the admission year: the start year of the session the student joined (2026/2027 → 2026).
- `0001` is a 4-digit number that restarts each year.

The ID is assigned when the student is registered and never changes, even when they move class. When registering, staff can pick an earlier admission session for pupils who joined before the system existed, and the form previews the ID the student will get.

The **admission number** is now optional. It holds the school's own number (e.g. from paper records) and must be unique when filled in. Students can be searched by name, student ID or admission number, and the student list can be filtered by admission session.

## Design notes

- **Look and feel:**
  - Warm off-white canvas, white panels split by hairline dividers rather than nested cards, ink-black primary buttons, tabular figures, and one burnt-orange accent for data.
  - Type: Source Serif 4 for page titles, Inter for everything else.
  - The theme and shared components are in `static/src/app.css`. Each page header has at most one primary button.
  - Sidebar sections: Overview, Records, Assessment and Manage. The top bar has a ⌘K / Ctrl K search and quick actions.
  - The dashboard's activity chart is SVG drawn on the server (`apps/core/charts.py`), with a hover tooltip and a line/bar toggle. No chart library is needed.
- **Landing page** (`templates/landing.html`): copy on the left with an email field that opens the sign-in page pre-filled, and a static score-sheet preview on the right, built from the same components as the app.

- **Layout:** `config/` holds the settings. The domain apps are `apps/students`, `apps/academics` (classes, subjects, class–subject links), `apps/assessments` (schemes, components, scores, results) and `apps/core` (dashboard, base model, shared helpers).
- **Service classes hold the business logic.** Views stay thin. The services are:
  - `StudentService`
  - `SubjectAllocationService` and `ClassService`
  - `AssessmentSchemeService`, `ScoreEntryService`, `ResultService` and `StudentResultService`
  - `DashboardService`

  The pure arithmetic is in `apps/assessments/calculations.py` (`AssessmentCalculator`, `GradingScale`) and has no database access.
- **Identifiers:** models keep an integer primary key for internal use. Every model also has a `uuid` (`apps/core/models.BaseModel`), and that is the only identifier used in URLs, form values, query strings and HTMX requests.
- **Marks are the weights.** Component maximum marks always add up to 100, so a student's total is just the sum of their scores. Grading is a separate class, so it can be made configurable later.
- **Safeguards:**
  - The test marks must leave at least one mark for the exam.
  - Scores must be between 0 and the component's maximum.
  - Students must belong to the scheme's class.
  - Score entry saves everything or nothing.
  - A scheme's structure is locked once any score exists.
  - A subject can't be removed from a class once it has an assessment.
- **Authentication:** Django's built-in auth. `LoginRequiredMiddleware` protects every page by default, logout is a POST form, and sessions last 8 hours.

Out of scope for this version: parents' portal, online payments, attendance, SMS, PDF report cards, promotion, multiple roles, an API, and multi-school support.
