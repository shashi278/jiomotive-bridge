# Security

## Reporting a vulnerability

Please report security problems privately through [GitHub's private vulnerability reporting](https://github.com/shashi278/jiomotive-bridge/security/advisories/new), not in a public issue.

Include what you found, how to reproduce it, and which version or image tag you used. Leave out real tokens, locations and device ids.

This is a hobby project, so there is no fixed response time, but reports are taken seriously.

## Scope

In scope: the bridge's own code, its Docker image and how it handles your tokens and data.

Out of scope: Jio's cloud, apps and devices. Report those to Jio.

## Keeping your setup safe

- `data/session.json` holds your Jio tokens. Anyone with it can read your car's data. Keep the data folder private and out of backups you share.
- Logs can contain locations and device ids. Redact them before posting.
- Traccar's OsmAnd port has no authentication. Don't expose it to the internet.
