# SSH Radar

Real-time monitoring and visualization of failed SSH login attempts on a Linux server.

Parses `lastb` output, enriches IPs with geolocation data via MaxMind GeoLite2, stores everything in PostgreSQL, and presents it through a branded React frontend with embedded Grafana dashboards.

**Live instance:** [ssh-radar.antonsatt.com](https://ssh-radar.antonsatt.com)

<p align="center">
  <img src="images-readme/frontpage-1.png" alt="SSH Radar — World map showing attack origins" width="100%">
</p>

--------------------------------------------------------------------------------------

<p align="center">
  <img src="images-readme/frontpage-2.png" alt="SSH Radar — Dashboard with stats, trends, and top attackers" width="100%">
</p>

## Architecture

```
                         ┌──────────────────────────────────┐
                         │        Oracle Cloud ARM          │
                         │      Ubuntu, 12GB RAM, 2 CPU     │
                         │                                  │
Internet ──► 443 ──►     │  ┌────────────────────────┐      │
                         │  │  nginx-proxy (Docker)  │      │
                         │  │  HTTPS + auto SSL certs │      │
                         │  └──────────┬─────────────┘      │
                         │             │                    │
                         │             ▼                    │
                         │  ┌──────────────────┐            │
                         │  │  React Frontend  │            │
                         │  │  (Nginx + SPA)   │            │
                         │  └────┬─────────────┘            │
                         │       │                          │
                         │    /grafana/                     │
                         │       │                          │
                         │       ▼                          │
                         │  ┌────────┐                      │
                         │  │Grafana │                      │
                         │  │ :3000  │                      │
                         │  └───┬────┘                      │
                         │      │                           │
                         │      ▼                           │
                         │  ┌───────────┐                   │
                         │  │PostgreSQL │◄── Ingestion      │
                         │  │  :5432    │    (host cron)    │
                         │  └───────────┘    lastb -F -w    │
                         │                   + GeoLite2     │
                         └──────────────────────────────────┘
```

- **Ingestion** runs on the host (not in Docker) because `lastb` needs root access to `/var/log/btmp`
- **PostgreSQL, Grafana, and the frontend** run as Docker containers
- **SSL/HTTPS** is handled automatically by an [nginx-proxy](https://github.com/nginx-proxy/nginx-proxy) + Let's Encrypt companion container (can be shared with other services on the same server)
- The **frontend container** serves the React SPA and reverse-proxies `/grafana/` to the Grafana container internally

## Features

- Parses `lastb -F -w` output with support for IPv4, IPv6, and edge cases (full usernames, empty usernames, usernames with spaces)
- Deduplicates login attempts using a unique constraint on `(username, source_ip, timestamp)`
- Offline IP geolocation via MaxMind GeoLite2-City database
- Grafana dashboard with 11 panels:
  - Stat cards (total attempts, today's attempts, unique IPs, unique countries)
  - Time series (daily and hourly trends)
  - World geomap with proportional markers
  - Top 10 countries (pie chart), top IPs, top usernames (bar gauges)
  - Detailed table of recent attempts
- React frontend with live stats and embedded Grafana panels
- Automated ingestion via cron (every 5 minutes)

## Prerequisites

- Docker and Docker Compose
- Python 3.8+ (on the host, for ingestion)
- An [nginx-proxy](https://github.com/nginx-proxy/nginx-proxy) + [letsencrypt-companion](https://github.com/nginx-proxy/acme-companion) setup on the Docker host (or any reverse proxy that routes based on `VIRTUAL_HOST`)
- A free [MaxMind GeoLite2 account](https://www.maxmind.com/en/geolite2/signup) (for IP geolocation)

## Setup

### 1. Clone and configure

```bash
git clone https://github.com/antonsatt/ssh-radar.git
cd ssh-radar
cp .env.example .env
```

Edit `.env` and fill in:
- `POSTGRES_PASSWORD` — a strong password for the database
- `DB_PASSWORD` — same password (used by the host ingestion script)
- `GF_SECURITY_ADMIN_PASSWORD` — Grafana admin password
- `MAXMIND_ACCOUNT_ID` — your MaxMind account ID (shown at https://www.maxmind.com/en/accounts/current)
- `MAXMIND_LICENSE_KEY` — your GeoLite2 license key
- `DOMAIN` — your domain (e.g. `ssh-radar.antonsatt.com`)
- `MAXMIND_DB_PATH` — adjust to match your install location (e.g. `/home/ubuntu/apps/ssh-radar/data/GeoLite2-City.mmdb`)

**Important:** If your password contains special characters (like `&`, `!`, `$`), ensure it does not conflict with shell interpretation. The ingestion script loads `.env` line-by-line to handle this safely.

### 2. Download the GeoLite2 database

```bash
bash src/update_geodb.sh
```

The script reads `MAXMIND_ACCOUNT_ID` and `MAXMIND_LICENSE_KEY` from your `.env` file automatically.

### 3. Install Python dependencies (on host)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 4. Start the containers

The `docker-compose.yml` connects the frontend to an external Docker network so that an existing nginx-proxy can discover it. By default it expects a network called `generated_default` — update the `btcpay_network` section in `docker-compose.yml` to match your nginx-proxy's network:

```bash
# Find your nginx-proxy's network name:
docker inspect <your-nginx-proxy-container> --format '{{json .NetworkSettings.Networks}}' | python3 -m json.tool
```

Then update the network name in `docker-compose.yml` under `networks.btcpay_network.name` to match, and start the containers:

```bash
docker compose up -d
```

This starts PostgreSQL (with schema auto-initialized), Grafana (with provisioned datasource and dashboard), and the React frontend.

The frontend container exposes `VIRTUAL_HOST` and `LETSENCRYPT_HOST` environment variables. If you have an nginx-proxy + letsencrypt-companion running on the same Docker host, it will automatically:
- Route traffic for your domain to the frontend container
- Provision and renew SSL certificates via Let's Encrypt

### 5. Set up the cron job

```bash
sudo crontab -e
```

Add (adjust the path to your install location):

```
*/5 * * * * /home/ubuntu/apps/ssh-radar/scripts/run_ingest.sh >> /var/log/ssh-radar-ingest.log 2>&1
```

The `run_ingest.sh` script automatically loads `.env` from the project root, so no extra environment setup is needed.

### 6. Initial data load

Run the ingestion manually once to populate historical data:

```bash
sudo scripts/run_ingest.sh
```

If you have many existing login attempts, geolocation runs automatically for all new IPs. To backfill geolocation for previously ingested records:

```bash
sudo env $(grep -v '^#' .env | xargs) .venv/bin/python3 src/geolocate.py
```

## Statistics

The panels do not count `failed_logins` themselves. Every ingestion ends with `refresh_materialized_views()`, which counts the table into two small materialized views, defined in `sql/003_precomputed_stats.sql`:

| View                     | One row per           | Used for                                      |
|--------------------------|-----------------------|-----------------------------------------------|
| `ip_daily_stats`         | day and source IP     | Totals, daily trend, map, countries, top IPs  |
| `username_country_stats` | username and country  | Top usernames                                 |

- **They cannot drift.** Each refresh counts everything again and adds nothing to an old number, so a correction in `failed_logins` or a new geolocation is included the next time. If a refresh fails, the ingestion exits with an error.
- **Reading is never blocked**, because the refresh is `CONCURRENTLY`.
- "Today" and "last 24 hours" are read directly from `failed_logins`, and so are the first and the last day of the daily trend, since the time range can start or end in the middle of a day.

### Upgrading an existing installation

Do it in this order, and the page works all the time:

1. **The migration.** Run it as the owner of the tables. It only reads `failed_logins` and `ip_geolocations`, and it can be run again without harm. It drops `daily_stats`, `monthly_stats` and `country_stats`, which nothing here read.

   ```bash
   docker exec -i ssh-radar-db psql -U ssh_radar -d ssh_radar -v ON_ERROR_STOP=1 < sql/003_precomputed_stats.sql
   ```

2. **The ingestion script** (`git pull` in the checkout that cron runs). The previous version also keeps the new views up to date, so there is no hurry between the steps.
3. **The dashboard and the frontend**, in any order. They need the views from step 1.

To go back, restore the dashboard and the frontend first. They then read `failed_logins` again, and the new views can stay.

## Project Structure

```
ssh-radar/
├── docker-compose.yml           # PostgreSQL + Grafana + Frontend
├── .env.example                 # Configuration template
├── requirements.txt             # Python dependencies
├── sql/
│   ├── 001_schema.sql           # Tables, indexes, constraints
│   ├── 002_views.sql            # View that joins attempts with geolocation
│   └── 003_precomputed_stats.sql # Statistics for the panels, also the migration
├── src/
│   ├── config.py                # DB connection, env vars, logging
│   ├── parser.py                # lastb -F -w output parser
│   ├── ingest.py                # Ingestion pipeline (CLI entry point)
│   ├── backfill_usernames.py    # Repairs rows stored from truncated lastb output
│   ├── geolocate.py             # MaxMind GeoLite2 IP enrichment
│   └── update_geodb.sh          # Download/update GeoLite2 database
├── scripts/
│   ├── run_ingest.sh            # Host cron runner script
│   └── run_backfill.sh          # Corrects stored rows from btmp (dry run by default)
├── grafana/
│   ├── provisioning/            # Auto-configured datasource + dashboard
│   └── dashboards/
│       └── ssh-radar.json       # Dashboard with 11 panels
├── frontend/
│   ├── src/                     # React + TypeScript + Vite
│   ├── Dockerfile               # Multi-stage build (Node → Nginx)
│   ├── default.conf.template    # nginx: SPA fallback + Grafana reverse proxy
│   └── smoke-test.sh            # Starts the image and checks that it works
├── tests/
│   ├── test_parser.py           # 18 parser tests
│   ├── test_geolocate.py        # 17 geolocation tests (3 skip without DB)
│   ├── test_integration.py      # 10 integration tests (real PostgreSQL)
│   ├── test_precomputed_stats.py # 6 tests that the statistics are right (real PostgreSQL)
│   └── fixtures/
│       └── sample_lastb.txt     # Test data
└── data/                        # GeoLite2-City.mmdb (gitignored)
```

## Testing

```bash
.venv/bin/python3 -m pytest tests/ -v
```

68 tests total (65 pass, 3 skip). The 3 skipped tests require the GeoLite2 `.mmdb` database file in `data/`. Integration tests auto-start a temporary PostgreSQL Docker container.

The frontend is tested as a finished image:

```bash
docker build -t ssh-radar-frontend frontend && frontend/smoke-test.sh ssh-radar-frontend
```

GitHub Actions runs both for every pull request. A push to `main` also publishes an ARM64 image, `ghcr.io/antonsatt/ssh-radar-frontend`, with the commit as its tag. Set `GRAFANA_HOST` if Grafana is not called `grafana` where you run it.

## Tech Stack

| Component     | Technology                          |
|---------------|-------------------------------------|
| Language      | Python 3                            |
| Database      | PostgreSQL 16                       |
| Geolocation   | MaxMind GeoLite2 (offline)          |
| Visualization | Grafana OSS (anonymous viewer)      |
| Frontend      | React 18 + TypeScript + Vite        |
| Reverse Proxy | nginx-proxy + Let's Encrypt         |
| Deployment    | Docker Compose on Oracle Free Tier  |
| Scheduling    | Host cron (every 5 minutes)         |

## Security

- Grafana and PostgreSQL not exposed to the internet (internal Docker network only)
- Grafana anonymous access limited to Viewer role
- HTTPS enforced via Let's Encrypt (auto-provisioned)
- No secrets in the repository (`.env` is gitignored)
- Ingestion runs on the host with controlled DB access

## Future Enhancements

### Capture attempted passwords (Cowrie integration)

OpenSSH deliberately does not log password attempts, so the current pipeline only captures *which user was tried from which IP* — never the actual password an attacker typed. Replacing sshd on the honeypot port with [Cowrie](https://github.com/cowrie/cowrie) — a Python-based SSH/Telnet honeypot — would unlock a much richer data set:

- Attempted username + password combos (Top-10 passwords, top credential-stuffing dictionaries)
- Commands attackers run after "logging in" to Cowrie's fake shell (malware droppers, recon commands, etc.)
- Files attackers try to upload (free threat-intel samples)
- Client banners / SSH implementations used by scanners

**Migration sketch:**
- Admin sshd stays on its non-standard port, untouched
- Cowrie listens on port 22 instead of real sshd — configured with Docker or systemd, running as an unprivileged user with authbind/capabilities for the privileged port
- Extend the ingestion pipeline with a Cowrie JSON-log parser alongside the existing `lastb` parser, writing to a new `password_attempts` table (source_ip, username, password, timestamp) + a `commands` table for session activity
- Add dashboard panels: Top 10 attempted passwords, Top 10 username/password combos, common post-login commands

Tradeoffs: Cowrie is a separate codebase to patch and maintain, and a determined attacker can fingerprint it as a honeypot. For a project whose *purpose* is collecting attack data, those are acceptable costs.

## Author

**Anton Satterkvist** — [antonsatt.com](https://antonsatt.com)

Built as a portfolio project to demonstrate DevOps skills: Linux, Docker, PostgreSQL, Grafana, Python, CI/CD, and infrastructure security.

## License

MIT
