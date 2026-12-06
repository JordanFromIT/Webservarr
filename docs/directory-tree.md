# Repository layout

Every folder tracked in git, with what lives in it. Folders that are only
created at runtime or locally (`data/`, `node_modules/`, `__pycache__/`,
`.env`) are ignored and not listed.

```
Webservarr/
├── .githooks/                  Git hooks (pre-push runs the out-of-container CI checks)
├── .github/                    Dependabot config
│   └── workflows/              GitHub Actions: build and publish the Docker image to GHCR
├── app/                        The FastAPI application (Python package)
│   ├── integrations/           Clients for outside services: Plex, Seerr, Sonarr, Radarr,
│   │                           Kavita, Chaptarr, Netdata, Uptime Kuma, NYT, Open Library
│   ├── routers/                HTTP endpoints, one module per feature area
│   ├── services/               Business logic and background workers the routers call
│   ├── static/                 Everything the browser loads, served at /static
│   │   ├── css/                Tailwind source, compiled app.css (committed), theme.css
│   │   ├── fonts/              Trimmed Material Symbols icon font and its icon list
│   │   ├── js/                 Shared front-end scripts (shell, router, UI kit, auth, tour)
│   │   │   ├── pages/          One script per page (home, books, requests, wiki, reader…)
│   │   │   ├── player/         Audiobook player: engine, UI, saves, features, pop-out
│   │   │   └── settings/       The Settings page's tabs (appearance, pages, sign-in…)
│   │   ├── media/              Test audio used by the debug player
│   │   ├── partials/           HTML fragments app/pages.py fills into every page
│   │   │                       (sidebar, header, brand, gauges, event log, book dialog)
│   │   └── vendor/
│   │       └── pdfjs/          Bundled PDF.js for the PDF reader
│   │           ├── cmaps/          Character maps for CJK and other encodings
│   │           ├── standard_fonts/ Built-in fonts for PDFs that do not embed their own
│   │           └── wasm/           JPEG 2000 and JBIG2 image decoders (JS fallbacks)
│   └── tests/                  Python unittest suite
│       └── js/                 Node tests for the front-end scripts
├── docs/                       User docs: setup.md, authentik.md
│   ├── images/                 README screenshot and logo
│   ├── mockups/                Static HTML design mockups
│   └── superpowers/            Design history
│       ├── plans/              Implementation plans
│       └── specs/              Design specs (dated)
├── scripts/                    Build and maintenance scripts: icon font build, CSS stamping,
│   │                           smoke test for a fresh install
│   └── devkit/                 Dev helpers: headless-browser checks against a dev instance
└── uploads/                    User uploads at runtime (only its .gitignore is tracked)
```

## Top-level files

| File | Purpose |
|---|---|
| `Dockerfile`, `docker-entrypoint.sh`, `supervisord.conf` | Container image; supervisord runs Redis and Uvicorn |
| `docker-compose.yml`, `docker-compose.authentik.yml` | Compose setups, plain and with Authentik SSO |
| `.env.example` | Template for the environment variables |
| `requirements.in`, `requirements.txt` | Python dependencies (pinned in `.txt`) |
| `package.json`, `package-lock.json`, `tailwind.config.js` | Node tooling, used only to build the CSS |
| `README.md`, `LICENSE` | Project overview and licence |

## Key files inside `app/`

| File | Purpose |
|---|---|
| `main.py` | Builds the FastAPI app, mounts routers and `/static` |
| `pages.py` | Renders each HTML page: fills the shell partials, branding and nav |
| `models.py`, `database.py`, `seed.py` | SQLAlchemy models, DB session, default data |
| `auth.py`, `dependencies.py`, `limiter.py` | Sessions, request dependencies, rate limiting |
| `config.py`, `settings_registry.py` | App configuration and the Settings registry |
