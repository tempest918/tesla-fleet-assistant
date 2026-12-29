# Tesla Fleet Assistant

CLI and container helpers that connect an AI assistant to a Tesla using Tesla's official [Fleet API](https://developer.tesla.com/docs/fleet-api) and the open-source Vehicle Command SDK (`tesla-control`).

The assistant talks to this repo through a small command-line interface with `--json` output, token-safe error messages, and signed vehicle commands.

## What you get

- Python package and CLI: `tesla-assistant` / `python -m tesla_assistant`
- OAuth token storage with `0600` permissions on Linux/macOS, NTFS ACLs on Windows, and automatic refresh
- Signed commands through `tesla-control` (climate, lock, trunk, horn, lights)
- Fleet REST helpers for status (asleep by default), fleet status, and navigation
- `prime256v1` key generation and a `public/` directory ready for Cloudflare Pages
- Multi-stage Docker image that builds `tesla-control` and runs as a non-root user
- GitHub Actions for pytest, CLI smoke checks, and GHCR image publishing
- MCP server for Grok Bot, Claude, and other clients, with TrueNAS SCALE and Tailscale deployment docs in [`docs/truenas.md`](docs/truenas.md)

## 1. Register an application at developer.tesla.com

1. Create or sign in to a Tesla account with a verified email and multi-factor authentication.
2. Open [developer.tesla.com](https://developer.tesla.com) and request Fleet API access.
3. Create an application and record the **Client ID** and **Client Secret**.
4. Add an **Allowed Origin** that matches the domain you will host the public key on, for example `https://tesla.example.com`.
5. Add an **Allowed Redirect URI**, for example `https://tesla.example.com/callback`. A localhost URI is acceptable for personal use if Tesla accepts it on your application.
6. Request these scopes: `openid`, `offline_access`, `user_data`, `vehicle_device_data`, `vehicle_location`, `vehicle_cmds`, `vehicle_charging_cmds`.

China vehicles require a separate application on [developer.tesla.cn](https://developer.tesla.cn).

## 2. Generate the prime256v1 key pair and deploy `public/` to Cloudflare Pages

Tesla requires a NIST P-256 key pair. The public key must stay hosted at:

```text
https://<TESLA_DOMAIN>/.well-known/appspecific/com.tesla.3p.public-key.pem
```

Generate the keys:

```bash
chmod +x scripts/generate_keys.sh
./scripts/generate_keys.sh
```

This writes:

- Private key: `./secrets/private-key.pem` (mode `0600`, gitignored). Override with `TESLA_PRIVATE_KEY_PATH`.
- Public key: `./public/.well-known/appspecific/com.tesla.3p.public-key.pem`

Deploy the `public/` directory to Cloudflare Pages:

1. Create a Pages project and connect this repository, or upload the `public/` folder.
2. Set the build output directory to `public`. No build command is required.
3. Attach your custom domain so it matches `TESLA_DOMAIN`.
4. Confirm the hosted key:

```bash
curl -i "https://<TESLA_DOMAIN>/.well-known/appspecific/com.tesla.3p.public-key.pem"
```

`public/_headers` sets `Content-Type: application/x-pem-file` for that path.

Keep `secrets/private-key.pem` off the Pages site and out of git.

## 3. Pair the virtual key in the Tesla mobile app

After OAuth (step 4) you can also pair earlier, but Tesla requires the public key to be hosted and the partner account registered first.

1. Register the partner domain (step 4 includes this, or run `tesla-assistant auth register`).
2. On the phone that has the Tesla app, open:

```text
https://tesla.com/_ak/<TESLA_DOMAIN>
```

For a specific vehicle:

```text
https://tesla.com/_ak/<TESLA_DOMAIN>?vin=<TESLA_VIN>
```

3. Approve the key in the Tesla app. Confirm it appears on the vehicle **Locks** screen.

Signed commands such as lock, climate, trunk, horn, and lights fail until this virtual key is paired.

## 4. Run the OAuth flow

Copy the example environment file and fill in your values:

```bash
cp .env.example .env
```

Install the CLI:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

On Windows, activate the virtualenv with `.venv\Scripts\activate`. If `tesla-assistant` is not on `PATH` because the Python `Scripts` directory is missing from `PATH`, run the module instead:

```powershell
python -m tesla_assistant --help
```

Export the variables, or keep them in `.env` (the CLI loads `.env` from the current directory without overriding existing environment variables):

```bash
set -a
source .env
set +a
```

Generate the authorization URL:

```bash
tesla-assistant auth url
```

Open the printed URL, sign in, and approve the requested scopes. Tesla redirects to `TESLA_REDIRECT_URI` with a `code` query parameter.

Exchange the code (the CLI never prints tokens):

```bash
tesla-assistant auth exchange --code 'PASTE_CODE_HERE'
# or
tesla-assistant auth exchange 'PASTE_CODE_HERE'
# or
tesla-assistant auth exchange --callback-url 'https://your-domain.example/callback?code=...&state=...'
```

Tokens are stored at `TESLA_TOKEN_FILE` (default `~/.config/tesla-fleet-assistant/tokens.json`). On Linux, macOS, and Docker the file is mode `0600`. On Windows the CLI applies an NTFS ACL that grants only the current user, because POSIX permission bits are not available. Access tokens refresh automatically against `https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/token`.

Register the partner domain on the configured Fleet API region (repeat per region if you operate in more than one):

```bash
tesla-assistant auth register
```

Check token metadata without revealing secrets:

```bash
tesla-assistant --json auth status
```

## 5. Use tesla-control locally or via Docker

Signed commands shell out to `tesla-control`. The helper writes short-lived `0600` token and key files, invokes `tesla-control` with timeouts, and deletes the temporary files afterwards.

### Local install of tesla-control

Requires Go 1.22+:

```bash
git clone --depth 1 https://github.com/teslamotors/vehicle-command.git
cd vehicle-command
go build -o tesla-control ./cmd/tesla-control
sudo install -m 0755 tesla-control /usr/local/bin/tesla-control
tesla-control help lock
```

`go install github.com/teslamotors/vehicle-command/cmd/tesla-control@latest` currently fails because that module's `go.mod` contains `replace` directives. Building from a clone is the supported path.

### Windows

`tesla-control` is a Unix-oriented Go binary. On Windows 11 you can:

1. Build it with Go, using the clone-and-build steps above (`go build -o tesla-control.exe ./cmd/tesla-control`), and put `tesla-control.exe` on `PATH`.
2. Run the CLI and `tesla-control` inside WSL.
3. Use the published image `ghcr.io/tempest918/tesla-fleet-assistant`, which already contains `tesla-control`.

Generate the key pair with Git Bash, WSL, or OpenSSL for Windows. Keep `secrets/private-key.pem` readable only by your account.

### Docker

```bash
docker build -t tesla-fleet-assistant .
docker run --rm \
  --env-file .env \
  -v "$HOME/.config/tesla-fleet-assistant:/home/assistant/.config/tesla-fleet-assistant" \
  -v "$PWD/secrets:/home/assistant/secrets:ro" \
  tesla-fleet-assistant --json status
```

The image already contains `tesla-control` and runs as a non-root user. Mount the token directory read-write so refreshes can be saved, and mount the private key read-only.

After the first successful publish from `main`, you can also pull:

```bash
docker pull ghcr.io/tempest918/tesla-fleet-assistant:latest
```

## 6. CLI usage examples

Human-readable output is the default. Pass `--json` for AI assistant integration.

```bash
# Status without waking a sleeping car
tesla-assistant --json status
tesla-assistant --json status --wake

# Fleet status / firmware / virtual-key protocol flags
tesla-assistant --json fleet-status

# Signed commands
tesla-assistant --json climate on
tesla-assistant --json climate off
tesla-assistant --json climate temp --temp 72 --unit f
tesla-assistant --json climate temp --temp 21 --unit c --passenger 20
tesla-assistant --json lock
tesla-assistant --json unlock
tesla-assistant --json trunk
tesla-assistant --json frunk
tesla-assistant --json honk
tesla-assistant --json flash

# Navigation
tesla-assistant --json nav --destination "1 Tesla Road, Austin, TX"
tesla-assistant --json nav --lat 30.2672 --lon -97.7431
tesla-assistant --json nav-waypoints --waypoints "refId:ChIJaaa,refId:ChIJbbb"
```

`--vin` overrides `TESLA_VIN`. Exit codes: `0` success, `2` configuration/usage, `3` auth, `4` Fleet API, `5` tesla-control, `6` vehicle asleep.

`status` always checks `GET /api/1/vehicles/{vin}` first. If the car is asleep, cached telemetry is returned unless you pass `--wake`.

## 7. Required environment variables

| Variable | Purpose |
| --- | --- |
| `TESLA_CLIENT_ID` | Application client ID from developer.tesla.com |
| `TESLA_CLIENT_SECRET` | Application client secret |
| `TESLA_REDIRECT_URI` | OAuth redirect URI registered on the application |
| `TESLA_DOMAIN` | Domain hosting the public key, used for partner registration |
| `TESLA_VIN` | Default vehicle VIN |
| `TESLA_REGION` | `na` (default), `eu`, or `cn` |
| `TESLA_PRIVATE_KEY_PATH` | Path to the `prime256v1` private key |
| `TESLA_TOKEN_FILE` | JSON token store (`access_token`, `refresh_token`, `expires_at`) |

Regional Fleet API base URLs:

- NA / APAC except China: `https://fleet-api.prd.na.vn.cloud.tesla.com`
- EU / MEA: `https://fleet-api.prd.eu.vn.cloud.tesla.com`
- China: `https://fleet-api.prd.cn.vn.cloud.tesla.cn`

Optional: `TESLA_CACHE_FILE`, `TESLA_CONTROL_BIN`, `TESLA_COMMAND_TIMEOUT`, `TESLA_CONNECT_TIMEOUT`, `TESLA_SCOPES`.

Never commit `.env`, token files, or `secrets/`.

## 8. CI/CD notes

`.github/workflows/deploy.yml` runs on push to `main`, pull requests targeting `main`, and `workflow_dispatch`.

- Every run installs the package, executes `pytest`, and smoke-checks `python -m tesla_assistant --help` plus the main subcommands.
- Pushes to `main` and manual `workflow_dispatch` runs also build the multi-stage Docker image and push it to `ghcr.io/<owner>/<repo>` using `GITHUB_TOKEN` with `packages: write`.

The first publish may require enabling GitHub Packages for the repository and setting the package visibility. Pull requests run tests only; they do not push images.

## MCP server

Run a local stdio server:

```bash
python -m tesla_assistant mcp --transport stdio
```

Run Streamable HTTP on `/mcp`:

```bash
export TESLA_MCP_TOKEN="$(openssl rand -hex 32)"
python -m tesla_assistant mcp --transport http --host 127.0.0.1 --port 8765
```

HTTP mode requires `Authorization: Bearer $TESLA_MCP_TOKEN`. `/healthz` is unauthenticated and returns only `{"status":"ok"}`. Unlock is omitted unless `TESLA_MCP_ALLOW_UNLOCK=true`.

For TrueNAS SCALE and Tailscale, follow [`docs/truenas.md`](docs/truenas.md).

## Development

```bash
pip install -e ".[dev]"
pytest
python -m tesla_assistant --help
```

## Security notes

- Token files are created with mode `0600` on Linux and macOS. The CLI refuses to load a token file that is group- or world-readable.
- On Windows, token files, temporary `tesla-control` credential files, and the session-cache directory are restricted with an NTFS ACL for the current user. POSIX mode checks are skipped there because Windows reports synthetic modes such as `0o666`.
- Access tokens, refresh tokens, and client secrets are never printed.
- Temporary `tesla-control` credential files are created with private permissions and removed even when a command fails.
- The private key must remain on the machine that runs signed commands.
