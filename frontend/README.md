# RESTOCKER frontend (Phase 5.1 foundation, 5.2 Manager, 5.3 Staff, 5.4 NGO, 5.5 workflow)

React 19 + Vite 8 + TypeScript 5.9, Tailwind CSS v4, shadcn/ui-style components
(`src/components/ui`, built on `class-variance-authority`, `clsx` and
`tailwind-merge`), Lucide icons, React Router 7, Recharts 3 (charts) and Leaflet 1.9 (NGO map,
OpenStreetMap tiles: needs internet access). Manager pages are code-split.

## Run (demo)

```powershell
# 1) backend on the DEMO database (never the operational one)
cd backend
$env:RESTOCKER_PROFILE = "demo"; .venv\Scripts\python.exe app.py      # http://127.0.0.1:5000

# 2) frontend (second terminal)
cd frontend
copy .env.example .env.local        # VITE_API_BASE_URL + VITE_REQUIRED_BACKEND_PROFILE=demo
npm install
npm run dev                         # http://127.0.0.1:5173
```

**Sign-in.** Use `manager@restocker.demo`, `staff@restocker.demo` or
`ngo@restocker.demo`. The email is prefilled on each role's login page. The
passwords are the ones set with `demo/setup_demo_accounts.py`; they are never
stored in this repository.

**Profile check.** The login page refuses to sign in unless
`GET /api/health` reports the profile in `VITE_REQUIRED_BACKEND_PROFILE`
(`demo`), so the website cannot be pointed at the operational database by
mistake.

## Architecture

```
src/
  lib/api.ts            central API client: base URL, Bearer header, {error:{status,message}} parsing, 401 handling
  lib/config.ts         env configuration (VITE_API_BASE_URL, VITE_REQUIRED_BACKEND_PROFILE), demo e-mails
  auth/session.ts       sessionStorage token store (+ UTC expiry parsing)
  auth/AuthProvider.tsx login / logout / restore (GET /api/auth/me) / expiry timer / 401 -> session end
  auth/ProtectedRoute.tsx  role guard: no session -> /login/<role>; wrong role -> /unauthorized
  auth/roles.ts         role <-> slug <-> home route; safe post-login redirect
  theme/                ThemeProvider (localStorage, system default) + ThemeToggle
  navigation.ts         role-specific sidebar items (later phases add routes, drop `planned`)
  components/layout/    AppLayout, Sidebar (collapsible / mobile drawer), Topbar, PageHeader, OnboardingFrame
  components/auth/      RoleCard, LoginForm
  components/feedback/  LoadingState, ErrorState
  components/ui/        Button, Card, Input/Label (shadcn/ui style)
  components/illustrations/  RESTOCKER SVG scenes + browser-window panels
  pages/                Welcome, RoleSelect, Login, RoleHome (staff/NGO overview), Unauthorized, NotFound
  lib/manager-api.ts    typed wrappers for every manager endpoint (inventory, reports, markdowns, donations, NGOs, ML)
  lib/useApi.ts         load-with-cancellation hook ({data, error, loading, reload}); pages reload after mutations
  lib/format.ts         number / INR / date formatting (display only)
  components/data/      KpiCard, DataTable, badges (incl. SyntheticBadge), Segmented, Select, ConfirmDialog, DetailDialog
  components/charts/    Recharts theme tokens + tooltip formatter
  components/manager/   BatchDetailDialog (operational record + separate synthetic ML section), NgoMap (Leaflet)
  components/feedback/ErrorBoundary.tsx  a render failure stays inside one page
  pages/manager/        Dashboard, Inventory, Forecasts, Risk, Markdowns, Donations, NgoNetwork, Analytics
```

### Manager mode (Phase 5.2)

| Route | Module | Backend calls (reused, none added) |
|---|---|---|
| `/manager` | KPI dashboard | products, inventory-summary, expiring-soon, low-stock, prices, reports/donations, forecasts, risk |
| `/manager/inventory` | batches (status/product/expiry filters, server paging), products, expiring, low stock, batch detail | `/api/batches`, `/api/batches/<id>`, products, categories, reports |
| `/manager/forecasts` | per-product demand forecast, baseline comparison | `/api/forecasts/demand` |
| `/manager/risk` | current (v1.0.1) vs historical evaluation set | `/api/risk/batches`, `/api/batches/<id>` |
| `/manager/markdowns` | run `sp_apply_markdowns`, rules, candidates, discounted, price log | `POST /api/markdowns/run`, prices, price-changes |
| `/manager/donations` | run matching, review with reasons, approve / reject (= cancel), expire overdue, confirm pickup, timeline | `/api/donations*`, `/api/batches/<id>/recommendations` |
| `/manager/ngos` | directory, filters, map at stored coordinates only, NGO detail and capacity | `/api/ngos`, `/api/ngos/map`, `/api/ngos/<id>` |
| `/manager/analytics` | sales trend and by category, inventory by category, waste, donation impact | `/api/reports/*` |

### Staff mode (Phase 5.3)

| Route | Module | Backend calls |
|---|---|---|
| `/staff` | KPIs, expiring soon, at-risk, my flags, low stock, recent activity | inventory-summary, prices, expiring-soon, low-stock, flags |
| `/staff/inventory` | batches (status scope, product, category, expiry, search, sort) and products; batch detail without manager-only donations | `/api/batches`, `/api/prices`, products, categories |
| `/staff/at-risk` | sellable batches by operational `risk_score` (0.70 / 0.50 / 0.40 filters) + separate synthetic ML section (no flagging from it) | `/api/prices`, `/api/risk/batches` |
| `/staff/flags` | flags raised (mine / all), status, manager resolution, what happened since | `/api/flags` |
| `/staff/activity` | flags raised/resolved, price changes, sales, receipts | `/api/flags`, `/api/price-changes`, `/api/sales`, `/api/batches` |

Flagging (`POST /api/batches/<id>/flags`, new in this phase) is the only staff
write. Managers see open flags on **Donations → Staff review flags** and resolve
them there. Staff e2e tests need the flag table in the clone:
`demo/apply_review_flags.py --target <clone>`.

### NGO mode (Phase 5.4)

| Route | Module |
|---|---|
| `/ngo` | NGO identity, KPIs (available offers, awaiting response, accepted, completed pickups, units received, rejected), open offers with actions, accepted, recent history |
| `/ngo/offers` | offer cards: product, category, quantity and weight, offer and original price, batch expiry, pickup deadline; accept / reject (confirmation, optional reason) |
| `/ngo/pickups` | accepted donations awaiting pickup and completed pickups |
| `/ngo/history` | every donation offered to the NGO, filtered by status, with rejection reasons |
| `/ngo/impact` | completed pickups, units, kg and retail value received (PICKED_UP only), by month and category |

All data comes from `GET /api/donations` and `GET /api/donations/<id>`, which
the backend scopes to the account's NGO. Accept and reject call the existing
procedures. Pickup completion stays a manager action, and there is no pickup
scheduling in the backend.

### Cross-role workflow (Phase 5.5)

Staff flag → Manager reviews (database eligibility verdict) → single-batch match →
approval (reserves) → NGO accept/reject → Manager pickup (deducts). `/manager/workflow`
is the monitor (stage counts, open flags with eligibility, recent events); flag review
(`FlagReviewDialog`) is reachable from the monitor and from Donations → Staff review flags.
`WorkflowTimeline` shows the recorded audit trail to each role (role labels for staff and
NGOs) and falls back to the timestamp-derived timeline when the migration is absent.
Clones for the e2e suite need `demo/apply_phase5_5.py --target <clone>` after the
flag migration.

Rules are never re-implemented in React: markdown tiers, matching eligibility
and reservation all happen in the database procedures; the UI shows their
inputs and results. Synthetic ML output is always badged and kept apart from
operational fields; nothing in the UI writes `risk_score`.

**Backend contract used** (see `backend/README.md`):

| Call | Purpose |
|---|---|
| `POST /api/auth/login` `{email, password}` | returns `{data: {access_token, token_type, expires_at, user}}`; 401 means invalid credentials |
| `GET /api/auth/me` | revalidates a stored session on page load |
| `POST /api/auth/logout` | revokes the token server-side |
| `GET /api/health` | `{mysql, mongodb, profile}` |

Every other call sends `Authorization: Bearer <token>`. Any 401 on an
authenticated call ends the local session and shows "Your session has ended".

## Security notes (demo)

* **Token storage: `sessionStorage`.**
  * It is per tab, cleared when the tab closes, and never sent automatically
    (so there is no CSRF exposure).
  * Trade-off: any script on the page can read it, so an XSS bug could steal
    it. The backend issues bearer tokens in the response body and has no
    HttpOnly-cookie support, so no cookie session is claimed.
  * Tokens are short-lived (backend TTL) and revocable (logout).
* **Route guards are UX only.** The backend re-authorizes every request; the
  tests confirm a staff token gets 403 from a manager-only endpoint.
* **No secrets in this repository.** `.env.local` is git-ignored and contains
  only public URLs and settings.

## Theme

* **Tokens:** CSS variables in `src/index.css`.
  * Light: background `#F4F6F8`, sidebar `#193B5A`, cards `#FFFFFF`, text
    `#193B5A` / `#64748B`.
  * Dark: background `#111827`, sidebar `#0B1220`, cards `#1F2937`, text
    `#F9FAFB` / `#AAB6C5`.
  * Teal and orange are the same in both modes.
* **No flash:** a pre-paint script in `index.html` applies the saved theme,
  or the system theme on a first visit.
* **Persistence:** the choice is stored in `localStorage` (`restocker-theme`).
  Switching is instant (no transition).

## Tests

```powershell
# backend running with RESTOCKER_PROFILE=demo; demo passwords in the environment (not stored anywhere in the repo)
$env:DEMO_MANAGER_PASSWORD="..."; $env:DEMO_STAFF_PASSWORD="..."; $env:DEMO_NGO_PASSWORD="..."
npm run typecheck
npx playwright test          # auth.spec (17) + manager.spec (12) + staff.spec (8) + ngo.spec (10) + workflow.spec (7) x {desktop 1440x900, mobile 390x844}, installed Edge, real backend
```

`e2e/manager.spec.ts` includes state-changing tests (markdown run, matching,
approve / reject, pickup). They run once, in the desktop project, and expect
the current-date demo scenarios. Run them against a **fresh clone**, never the
presentation database:

```powershell
backend\.venv\Scripts\python.exe -I demo\build_demo_db.py --target restocker_test_demo_ui
backend\.venv\Scripts\python.exe -I demo\seed_demo_scenarios.py --target restocker_test_demo_ui
backend\.venv\Scripts\python.exe -I demo\apply_review_flags.py --target restocker_test_demo_ui
backend\.venv\Scripts\python.exe -I demo\apply_phase5_5.py --target restocker_test_demo_ui
backend\.venv\Scripts\python.exe -I demo\setup_demo_accounts.py --mysql-database restocker_test_demo_ui --auth-db restocker_test_demo_ui_auth
$env:RESTOCKER_PROFILE="demo"; $env:DEMO_MYSQL_DATABASE="restocker_test_demo_ui"; $env:DEMO_MONGO_AUTH_DB_NAME="restocker_test_demo_ui_auth"
backend\.venv\Scripts\python.exe backend\app.py
```

The NGO "accept" step in the pickup test is performed through the API with the
NGO account (the NGO dashboard is a later phase). Set `SCREENSHOT_DIR` to save
screenshots.
