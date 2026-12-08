# Security policy

## Deployment boundary

Kimsufi Stock Commander is designed to run inside a trusted management boundary.

The default server bind address is `127.0.0.1`. If you bind to `0.0.0.0` or another LAN/VPN address:

- restrict reachability with the network boundary (VPN, firewall, private VLAN, WireGuard/Tailscale, etc.);
- do not expose the Commander HTTP port directly to the public Internet;
- remember that a client with API access can change monitoring and unattended-order settings.

HTTP does not encrypt Bearer Tokens. Across an untrusted network, use HTTPS or an encrypted tunnel.

## Web/API authentication (v0.25.8+)

Authentication has one optional boundary only:

- `authEnabled=false`: no application-layer Token is required; all reachable clients have full Commander API access.
- `authEnabled=true`: one valid API Token is required; every accepted Token has the same full-control permissions.

New configurations use only:

```text
KSC_API_TOKEN
```

`KSC_READ_TOKEN` and `KSC_ADMIN_TOKEN` are legacy compatibility names. They are **not read automatically by new configurations**. They are accepted only when an older `KimsufiServer.json` explicitly names them through `readTokenEnv` / `adminTokenEnv`.

There is no Read/Admin privilege ladder, one-shot Admin authorization, session elevation, or downgrade state.

The default token helper:

```powershell
powershell -File .\generate-api-token.ps1
```

generates a Token but **does not modify persistent User environment variables**. Persistent storage is opt-in:

```powershell
powershell -File .\generate-api-token.ps1 -SetUserEnvironment
```

To clear historical KSC API variables from the current User environment and the current PowerShell process:

```powershell
powershell -File .\generate-api-token.ps1 -ClearUserEnvironment
```

At startup Commander prints only safe authentication diagnostics: whether auth was requested, which environment-variable **names** are present, and the effective auth mode. It never prints Token values. The same safe source names are exposed by `/api/health`.

If `authEnabled=true` but none of the explicitly configured credential sources contains a valid Token, Commander **refuses to start**. It never silently falls back to unauthenticated access. Stale legacy `KSC_READ_TOKEN` / `KSC_ADMIN_TOKEN` variables do not satisfy a new configuration unless that configuration explicitly names them.

## Credentials

OVH credentials are read only from process environment variables:

- `OVH_APP_KEY`
- `OVH_APP_SECRET`
- `OVH_CONSUMER_KEY`

Telegram bot tokens are read from an environment variable (default `KSC_TELEGRAM_BOT_TOKEN`).

Do not commit credentials, populated `data/` directories, diagnostic bundles, logs, screenshots, or browser storage containing secrets.

## Auto-ordering risk

Auto-ordering can create real paid orders. Use DEMO mode first. Keep the global auto-order switch disarmed until targets, quantity, datacenter policy, payment duration/mode and finite budget limits have been reviewed.

Ambiguous checkout results intentionally enter persistent REVIEW rather than retrying automatically. Entering or recovering REVIEW disarms the **global** AutoOrder switch because the uncertainty is account-level financial state, even though monitoring continues.

REVIEW removal requires an explicit operator conclusion:

- `no_order`: the ambiguous attempt did not create a new paid order;
- `order_confirmed`: it did create an order/payment, and Commander must durably reconcile receipt, budget ledger and completed quantity before removing safety markers.

Historical success receipts are validated before they count toward quota or budget. A truncated/malformed legacy receipt is treated as ambiguity, not success: it forces REVIEW and global AutoOrder disarm until explicitly resolved. Safety markers and success receipts are atomically published; financial ledger updates are copy-on-write.

## Reporting a vulnerability

Please open a GitHub issue for non-sensitive defects. For vulnerabilities involving credentials or a practical unintended-purchase path, avoid posting live secrets, order IDs or API credentials in public issue content.
