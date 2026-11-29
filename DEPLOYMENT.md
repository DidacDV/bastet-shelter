# Deployment Guide — Bastet Shelter

This document covers how to run the backend locally with Docker, deploy it to Render, link it to the PostgreSQL database, and build the Flutter APK for testing.

> Render runs the same Docker image as local and CI since `release/#07`. How the switch was done, and how to roll it back, is in [RENDER_DOCKER_DEPLOY.md](RENDER_DOCKER_DEPLOY.md).

---

## 0. Local Development with Docker

Runs the backend against PostgreSQL 16, the same engine as production, so Postgres-only issues show up locally instead of after a release.

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) running
- `backend/.env` with your secrets. Start from the template:
  ```bash
  cp backend/.env.example backend/.env
  ```
  `DATABASE_URL` and `TEST_DATABASE_URL` in that file are ignored by Docker: `docker-compose.yml` points them at the `db` container.

### Quick start (Windows PowerShell)

```powershell
./scripts/dev.ps1          # database + backend + local Grafana, waits until healthy
./scripts/dev.ps1 -Seed    # same, then loads the demo data
./scripts/dev.ps1 down     # stop (keeps data)
```

Also `./scripts/dev.ps1 logs`, `./scripts/dev.ps1 ps` and `-NoTelemetry`. It works from any folder.

### Commands (from the repo root)

| Task | Command |
|---|---|
| Start database + backend | `docker compose up -d --build` |
| Seed demo data (login `d@gmail.com` / `d`) | `docker compose run --rm seed` |
| Run the backend test suite against Postgres | `docker compose run --rm test` |
| Follow backend logs | `docker compose logs -f backend` |
| Open a SQL shell | `docker compose exec db psql -U bastet -d bastet` |
| Stop (keeps data) | `docker compose down` |
| Stop and wipe the database | `docker compose down -v` |
| Start with local telemetry (Grafana at `http://localhost:3000`) | `docker compose -f docker-compose.yml -f docker-compose.telemetry.yml up -d --build` — see [TELEMETRY.md](TELEMETRY.md) |

The API is at `http://localhost:8000` (Swagger at `/docs`), and Postgres is exposed on `localhost:5432` (user/password/db `bastet`). If those ports are taken, set `BACKEND_PORT` or `DB_PORT` before `docker compose up`.

On startup the container runs `scripts/render_start.sh`, the same script Render uses: it applies `alembic upgrade head` and then starts Uvicorn.

The seed empties every table and inserts demo data, so it can be re-run at any time. Provinces are fetched from the geo API, so `GEOAPI_KEY` must be valid.

### Without Docker

Still possible with SQLite (`DATABASE_URL=sqlite:///./bastet.db` in `backend/.env`):

```bash
cd backend
alembic upgrade head
python seed.py
uvicorn app.main:app --reload
```

---

## Database Migrations

The schema is owned by **Alembic only**. The app no longer calls `Base.metadata.create_all` on startup.

- After changing a model, generate a migration:
  ```bash
  docker compose exec backend alembic revision --autogenerate -m "describe the change"
  docker compose cp backend:/app/alembic/versions/<new_file>.py backend/alembic/versions/
  ```
  Review the generated file before committing.
- Migrations are applied automatically on every deploy and container start (`alembic upgrade head` in `scripts/render_start.sh`).
- CI runs `alembic check` against Postgres and fails if a model changed without a migration.
- Tests build their own schema in a separate database (`TEST_DATABASE_URL`, SQLite by default) and drop every table after each test. Never point `TEST_DATABASE_URL` at a database you care about.

---

## Branching Strategy

- All development happens on `dev`. Feature, cleanup and infra pull requests target `dev`.
- When ready to release, create a new branch: `release/#01`, `release/#02`, etc.
- Each new release branch merges the previous one first, then `dev` on top
- Render is pointed at the current release branch
- Hotfixes go on the current release branch (so Render picks them up), and the release reaches `main` through a pull request
- **After every merge into `main`, merge `main` back into `dev`** with a "Merge branch 'main' into dev" pull request. Otherwise release hotfixes never reach `dev` and the branches drift apart.
  - Release branches point the apps at production (`mobile/lib/core/config.dart`, `web/src/core/config.ts`). Keep `dev`'s local URLs (`http://10.0.2.2:8000`, `http://localhost:8000`) when merging back:
    ```bash
    git switch -c chore/syncMainIntoDev origin/dev
    git merge --no-ff --no-commit origin/main
    git checkout origin/dev -- mobile/lib/core/config.dart web/src/core/config.ts
    git commit -m "Merge branch 'main' into dev"
    ```

---

## 1. Backend — Render Web Service

### Prerequisites

- A [Render](https://render.com) account
- The repo connected to Render via GitHub

### First-time setup

1. Go to Render dashboard → **New + → Web Service**
2. Connect your GitHub repo
3. Fill in:
   - **Name**: `bastet-backend`
   - **Region**: same region as your database (important)
   - **Root Directory**: `backend`
   - **Runtime**: Docker
   - **Dockerfile Path**: `./Dockerfile`
   - **Docker Command**: leave empty. The image runs `scripts/render_start.sh`, which applies migrations and then starts Uvicorn on Render's `PORT`.
   - **Health Check Path**: `/`
   - **Branch**: your current release branch (e.g. `release/#07`)
4. Click **Create Web Service**

### On every new release

1. Merge the previous release branch into the new one
2. Merge `dev` into the new release branch
3. Push to GitHub
4. On Render → your web service → **Settings → Branch** → update to the new release branch
5. Click **Manual Deploy** or let it auto-deploy on push

---

## 2. Database — Render PostgreSQL

### First-time setup

1. Render dashboard → **New + → PostgreSQL**
2. Fill in:
   - **Name**: `bastet-db`
   - **Region**: same as the web service
   - **Plan**: Free
3. Click **Create Database**
4. Once provisioned, go to the database page and copy the **Internal Database URL**

### Wiping and recreating (fresh deploy)

If you need to start from a clean database:

1. Connect using the **External Database URL** from the Render dashboard:
   ```bash
   psql "your_external_database_url"
   ```
2. Drop and recreate the schema:
   ```sql
   DROP SCHEMA public CASCADE;
   CREATE SCHEMA public;
   \q
   ```
3. Redeploy the backend — `alembic upgrade head` in the start script recreates all tables

> If you create a new database instead, update `DATABASE_URL` on the web service with its **Internal Database URL** (see section 4).

---

## 3. Environment Variables

The backend reads all secrets from environment variables. The Render service is not managed by a Blueprint, so Render does not apply `backend/render.yaml`: every variable below has to be set by hand in the dashboard, including the ones `render.yaml` gives a value. Keep `render.yaml` updated anyway as the record of what the service needs.

Go to Render → your web service → **Environment** tab and add:

| Variable | Description |
|---|---|
| `DATABASE_URL` | **Internal Database URL** of `bastet-db`, copied from the database page |
| `GEOAPI_KEY` | API key for the geo service |
| `ADMIN_AUTH_SECRET` | Secret for SQLAdmin authentication |
| `ADMIN_USERNAME` | SQLAdmin login username |
| `ADMIN_PASSWORD` | SQLAdmin login password |
| `AUTH_SECRET` | JWT signing secret for shelter staff |
| `ADOPTANT_SECRET` | JWT signing secret for adoptants |
| `CLOUDINARY_CLOUD_NAME` | Cloudinary cloud name |
| `CLOUDINARY_API_KEY` | Cloudinary API key |
| `CLOUDINARY_API_SECRET` | Cloudinary API secret |
| `MAIL_USERNAME` | SMTP username |
| `MAIL_PASSWORD` | SMTP password |
| `MAIL_FROM` | Sender email address |
| `MAIL_PORT` | SMTP port (e.g. 587) |
| `MAIL_SERVER` | SMTP server (e.g. smtp.gmail.com) |
| `FRONTEND_URL` | Public URL of the adoptant web app (e.g. `https://your-site.netlify.app`). Used in email links. Defaults to `http://localhost:5173` locally. |
| `PORTAL_BASE_URL` | Base URL of the adoption portal. Defaults to `http://localhost:5173`. |
| `ENVIRONMENT` | Set to `production` on Render; defaults to `local`. Tags telemetry, so without it production data shows up in Grafana as `local`. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Optional. Grafana Cloud OTLP endpoint; telemetry is off when empty. See [TELEMETRY.md](TELEMETRY.md). |
| `OTEL_EXPORTER_OTLP_HEADERS` | Optional. Grafana Cloud auth header (`Authorization=Basic%20...`). |

`backend/.env.example` lists every variable with placeholder values.

> Never commit `.env` to the repository. Make sure it is in `.gitignore`.

---

## 4. Linking the Web Service to the Database

1. Open `bastet-db` in the Render dashboard and copy the **Internal Database URL**
2. Web service → **Environment** → set `DATABASE_URL` to that value
3. Redeploy. The start script runs `alembic upgrade head`, which creates every table on an empty database

The internal URL only works when the database and the web service are in the same region. `render.yaml` describes the same link with `fromDatabase`, but it only takes effect if the service is ever moved to a Blueprint.

---

## 5. Verifying the Deploy

Once deployed, Render gives you a URL like:

```
https://bastet-backend.onrender.com
```

Check these endpoints:

- `GET /` → should return `{"message": "bastet is running"}`
- `GET /docs` → FastAPI Swagger UI with all routes

> The free tier spins down after 15 minutes of inactivity. The first request after that will take 30–60 seconds to respond. Use [UptimeRobot](https://uptimerobot.com) with a 10-minute ping on `/` to keep it awake if needed.

---

## 6. Flutter — Building the APK

### Prerequisites

- Flutter SDK installed
- `baseUrl` in your app config pointing to the Render backend URL:
  ```dart
  static const String baseUrl = 'https://bastet-backend.onrender.com';
  ```

### Build

```bash
flutter build apk --split-per-abi
```

Output files:

```
build/app/outputs/flutter-apk/
  app-armeabi-v7a-release.apk    # older devices
  app-arm64-v8a-release.apk      # most modern phones
  app-x86_64-release.apk         # emulators
```

For testing on a real device, use `app-arm64-v8a-release.apk`.

### Install directly to a connected device

```bash
flutter install
```

Or with ADB:

```bash
adb install build/app/outputs/flutter-apk/app-arm64-v8a-release.apk
```

---

## Quick Reference — Release Checklist

- [ ] Merge previous release branch into the new release branch
- [ ] Merge `dev` into the new release branch
- [ ] Push to GitHub
- [ ] Update Render web service branch to the new release branch
- [ ] Add any new environment variables in Render dashboard
- [ ] If models changed: make sure an Alembic migration is included (CI's `alembic check` enforces this); it is applied automatically on deploy
- [ ] Verify `/` and `/docs` are responding after deploy
- [ ] Build new APK with `flutter build apk --split-per-abi`
- [ ] After the release pull request is merged into `main`, merge `main` back into `dev` (see Branching Strategy)
