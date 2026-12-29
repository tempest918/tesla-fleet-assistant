# TrueNAS SCALE and Tailscale deployment

This guide runs the Tesla Fleet Assistant MCP server on TrueNAS SCALE and publishes it only on your Tailscale tailnet at:

```text
https://tesla-mcp.<tailnet>.ts.net/mcp
```

The car stays reachable only to clients that can join the tailnet and present `TESLA_MCP_TOKEN`. Unlock stays off unless you explicitly enable it.

## 1. Create datasets

In TrueNAS, create a dataset such as `apps/tesla`, then two child datasets or directories:

```text
/mnt/POOL/apps/tesla/secrets
/mnt/POOL/apps/tesla/tokens
/mnt/POOL/apps/tesla/tailscale
```

Replace `POOL` with your pool name.

## 2. Copy credentials from the Windows machine

On the Windows PC that already completed OAuth:

- Private key: `C:\src\tesla-fleet-assistant\secrets\private-key.pem`
- Token file: `%USERPROFILE%\.config\tesla-fleet-assistant\tokens.json`

Copy them to the NAS:

```text
/mnt/POOL/apps/tesla/secrets/private-key.pem
/mnt/POOL/apps/tesla/tokens/tokens.json
```

The MCP server refreshes tokens in place, so the tokens dataset must be writable by the container user.

## 3. Set ownership and permissions

TrueNAS apps commonly run as `568:568`. The compose file sets `user: "568:568"` so the non-root process can write refreshed tokens.

```bash
chown -R 568:568 /mnt/POOL/apps/tesla/tokens
chmod 700 /mnt/POOL/apps/tesla/tokens
chmod 600 /mnt/POOL/apps/tesla/tokens/tokens.json

chown -R 568:568 /mnt/POOL/apps/tesla/secrets
chmod 700 /mnt/POOL/apps/tesla/secrets
chmod 600 /mnt/POOL/apps/tesla/secrets/private-key.pem
```

The secrets volume is mounted read-only. The tokens volume is read-write.

## 4. Generate the MCP bearer token

```bash
openssl rand -hex 32
```

Save the value as `TESLA_MCP_TOKEN`. Clients must send:

```text
Authorization: Bearer <TESLA_MCP_TOKEN>
```

## 5. Create a Tailscale auth key

In the Tailscale admin console, create a reusable or ephemeral auth key for the NAS node. HTTPS certificates must be enabled for the tailnet so Serve can issue `tesla-mcp.<tailnet>.ts.net`.

## 6. Install the YAML app

1. Copy `deploy/truenas/serve.json` to `/mnt/POOL/apps/tesla/serve.json`.
2. Edit `deploy/truenas/docker-compose.yml` and replace every `POOL` with your pool name.
3. In TrueNAS SCALE open **Apps > Discover Apps > Install via YAML**.
4. Paste the compose file.
5. Set these environment values in the YAML or TrueNAS env editor:

| Variable | Purpose |
| --- | --- |
| `TS_AUTHKEY` | Tailscale auth key |
| `TESLA_CLIENT_ID` | Tesla application client ID |
| `TESLA_CLIENT_SECRET` | Tesla application client secret |
| `TESLA_REDIRECT_URI` | OAuth redirect URI used when tokens were issued |
| `TESLA_DOMAIN` | Domain hosting the Tesla public key |
| `TESLA_VIN` | Vehicle VIN |
| `TESLA_REGION` | `na`, `eu`, or `cn` |
| `TESLA_MCP_TOKEN` | Bearer token from step 4 |
| `TESLA_MCP_ALLOWED_HOSTS` | `tesla-mcp.<tailnet>.ts.net` |

`TESLA_MCP_ALLOW_UNLOCK` stays `false`. `TESLA_MCP_HOST` is `0.0.0.0` inside the container. The MCP path is `/mcp`.

The recommended compose file uses a Tailscale sidecar and `network_mode: service:tailscale`. No host ports are published. Tailscale Serve terminates HTTPS with the tailnet certificate and proxies to `http://127.0.0.1:8765`.

## 7. Verify health and MCP

From a machine on the tailnet:

```bash
curl -fsS https://tesla-mcp.<tailnet>.ts.net/healthz
```

Expected body:

```json
{"status":"ok"}
```

Initialize MCP:

```bash
curl -fsS https://tesla-mcp.<tailnet>.ts.net/mcp \
  -H "Authorization: Bearer $TESLA_MCP_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}'
```

List tools:

```bash
curl -fsS https://tesla-mcp.<tailnet>.ts.net/mcp \
  -H "Authorization: Bearer $TESLA_MCP_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'
```

A request without the bearer token must return HTTP 401. `/healthz` must not require a token and must not include vehicle or credential data.

## 8. Connect clients

### Grok Bot

Add a custom MCP connector:

- URL: `https://tesla-mcp.<tailnet>.ts.net/mcp`
- Header: `Authorization: Bearer <TESLA_MCP_TOKEN>`

The Grok Bot host must be able to reach the tailnet.

### Claude Desktop

Remote HTTP servers are configured with the connector URL and the same bearer header. For a local stdio server instead:

```json
{
  "mcpServers": {
    "tesla": {
      "command": "python",
      "args": ["-m", "tesla_assistant", "mcp", "--transport", "stdio"]
    }
  }
}
```

### Generic Streamable HTTP client

```text
URL: https://tesla-mcp.<tailnet>.ts.net/mcp
Authorization: Bearer <TESLA_MCP_TOKEN>
```

## Alternative: TrueNAS Tailscale app and a published port

If you already run the TrueNAS Tailscale app:

1. Start only the `tesla-mcp` service, without the sidecar and without `network_mode: service:tailscale`.
2. Publish `8765:8765` bound to the NAS Tailscale address, not `0.0.0.0`.
3. Set `TESLA_MCP_ALLOWED_HOSTS` to the hostname or address clients will send.
4. Keep the bearer token required.

This is less isolated than the sidecar plus Serve, because a published port can be reached from any network that can route to that bind address.

## Security notes

- Leave `TESLA_MCP_ALLOW_UNLOCK` unset or `false`.
- Keep the service tailnet-only. Do not enable Tailscale Funnel.
- Rotate `TESLA_MCP_TOKEN` if a client or log may have exposed it, then update every connector.
- Do not commit `tokens.json`, `private-key.pem`, or `TS_AUTHKEY`.
- HTTP mode refuses to start without `TESLA_MCP_TOKEN` unless `TESLA_MCP_INSECURE_NO_AUTH=true`. Use that flag only for local testing.
