# Working on family-dashboard

Notes for agents (and people) changing this repo. The README says what the
project is and how a family runs it. `familydash` is a small Python service:
it pulls chores, stars and the calendar from Skylight (replaying the private
API its web app uses), renders one 1920x1080 HTML page in headless Chromium
every minute, and serves the screenshot to a side-loaded Roku app. Optional
threads drive the TV's power schedule (Roku ECP) and a nightly "star sweep"
that writes reward points back to Skylight.

## Build and test

CI (`.github/workflows/ci.yml`, workflow `ci`) runs three jobs on every PR:
`test`, `roku` and `image` (`image` waits for the other two). A PR merges when
all three are green and the reviewer agent's LGTM is on the head commit; the
`agent-dispatch/merge-gate` status that the `main` ruleset requires is set by
the merge gate at that moment, never by hand.

Reproduce the `test` job locally (Python 3.11+):

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
ruff check .
pytest -m "not browser"              # unit tests, no browser needed
python -m playwright install chromium
pytest -m browser                    # layout tests in headless Chromium
KIDS="Ada:#f472b6,Max:#60a5fa" TZ=America/Los_Angeles STAR_SWEEP=on \
  python -m familydash render-once examples/sample.json sample.png --at 2026-11-09T09:10:00-08:00
```

The `roku` job installs the package with `pip install --no-deps -e .`, builds
the TV app (`PUBLIC_URL=... python -m familydash roku-package app.zip`) and
compiles it with BrighterScript (`npx -p brighterscript@0 bsc`). The `image`
job builds the Dockerfile for amd64 and smoke-tests it. On `main` it pushes
amd64 and arm64 as `sha-…` instead, the `smoke` job tests each on a native
runner, and `publish` then moves
`ghcr.io/rosskukulinski/family-dashboard:latest` (both are skipped on PRs).
`deploy/update.sh` pulls that tag every 15 minutes, so a merged change is on
the TV within the hour. Don't edit `.github/workflows` or `deploy/` unless the
issue asks for it.

## Layout

- `familydash/`: the service. `config.py` (every setting is an env var),
  `skylight.py` (login + API client), `data.py` (Skylight JSON -> the model
  documented in its docstring), `render.py` (model -> HTML, plus `FIT_JS`),
  `server.py` (render loop + HTTP), `tv_schedule.py`, `star_sweep.py`,
  `roku.py` (packages and side-loads `roku/`).
- `roku/`: the BrightScript app. It only displays `dashboard.jpg`.
- `tests/`: pytest. `conftest.py` has `make_cfg()` and `at()` (a fixed
  2026-11-09 in America/Los_Angeles); `fixtures/skylight_api.json` is the one
  recorded Skylight response. `test_layout.py` is the only browser suite.
- `examples/sample.json`: a model file; CI renders it, the image smoke test
  serves it.
- `deploy/`: what users copy (compose file, `.env.example`, `update.sh`).

## Things to get right

- **Browser tests are opt-in by marker.** `pytestmark = pytest.mark.browser`
  makes a module run under `pytest -m browser` only. A test that launches
  Chromium without the marker breaks the unit step, which has no browser.
- **Keep Playwright out of the import path of `roku-package`.** The `roku` CI
  job installs with `--no-deps`, so `familydash/__init__.py`, `config.py`,
  `roku.py` and `__main__.py` must import nothing outside the stdlib at module
  level; `__main__.py` imports Playwright inside the subcommands for this.
- **The Playwright version is pinned in two places** that must match: the
  base image tag in `Dockerfile` and the `pip install playwright==...` line
  under it (browsers are baked into the image). Dependabot bumps only the
  image tag, so a Dependabot docker PR is incomplete until the pip pin follows.
- **The container runs the source tree, not the installed package.**
  `WORKDIR /app` plus `python -m familydash` puts `/app` first on `sys.path`,
  which is why `roku.APP_DIR` (`familydash/../roku`) resolves there. A new
  data file needs a `COPY` in the Dockerfile and, for `pip install`, an entry
  in `[tool.setuptools.package-data]`.
- **Bump `__version__` when you touch `roku/`.** `roku-install` compares the
  version the TV reports with `familydash.__version__`; without a bump every
  TV keeps the old app. The `@DASHBOARD_URL@` / `@VERSION_*@` placeholders are
  replaced only in text files (`manifest`, `.xml`, `.brs`), never in PNGs.
- **Escape everything that came from Skylight.** `render.py` builds HTML with
  f-strings; every title, name and emoji goes through `html.escape`, and
  `place()` reduces meeting links to "Zoom" / "Online" because they can carry
  passwords. Keep both.
- **The star sweep writes to Skylight.** `sweep()` takes the kids' stars first
  and adds the total to the family after, so a failure can never create
  stars; keep that order, the `out` progress dict and the "mark
  `sweep-state.json` first" rule in `run_forever`. Tests use `FakeSky`;
  nothing in `tests/` may reach the real Skylight (the login tests point
  `skylight.BASE` at a local fake server).
- **Times are tz-aware and clocks are injectable.** Every `now` is in
  `cfg.tz`; the routine windows in `render.py` compare Skylight's
  `start_time` strings ("06:00", "14:00", "20:00"). `Loader`, `Scheduler`
  and `sweep` take `clock` / `sleep` callables: tests pass fakes, never sleep.
- **Layout changes need the browser suite.** `style.css` and `FIT_JS` are
  tuned together for 1920x1080; `test_layout.py` catches an overflow,
  `pytest -m "not browser"` can't.

## Definition of done

- `ruff check .`, `pytest -m "not browser"` and `pytest -m browser` pass
  locally; CI's three jobs are green.
- Behaviour changes come with tests in `tests/`, using the fakes above.
- A new or changed setting updates `config.py`, `deploy/.env.example` and the
  README's configuration table together.
- No secrets: `.env` is git-ignored, and nothing from a real Skylight account
  or a real TV goes into fixtures, tests or the PR.
- One focused diff per PR; no drive-by reformatting.
- The PR body says which of the commands above were run, and whether the
  sample render was looked at.
