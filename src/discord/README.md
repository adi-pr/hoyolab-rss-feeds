# Discord Integration

Use `push_feed.py` to send only new, already-produced feed items to a Discord webhook.

Preferred secret storage: create a local `src/discord/secrets.toml` file (not committed) based on `src/discord/secrets.example.toml`.

## Usage

```bash
cp src/discord/secrets.example.toml src/discord/secrets.toml
# edit src/discord/secrets.toml with your real webhook URL
python src/discord/push_feed.py --game genshin
```

Webhook resolution order:

1. `--webhook-url`
2. `--secret-file` (default: `src/discord/secrets.toml`)
3. `DISCORD_WEBHOOK_URL` env var

## Options

- `--config`: TOML config path (default: `hoyolab-rss-feeds.toml`)
- `--game`: game section name (`genshin`, `honkai`, `themis`, `starrail`, `zenless`, `nexus`, `planet`)
- `--feed-type`: `json` or `atom` (default: `json`)
- `--state-file`: where sent IDs are stored (default: `src/discord/.sent_ids_<game>.json`)
- `--limit`: max new items per run (default: `5`)
- `--secret-file`: TOML file with webhook URLs (default: `src/discord/secrets.toml`)
- `--webhook-url`: direct Discord webhook URL override
- `--dry-run`: print items without sending

## `secrets.toml` format

Use either a global URL:

```toml
webhook_url = "https://discord.com/api/webhooks/..."
```

Or per-game URLs:

```toml
[webhooks]
genshin = "https://discord.com/api/webhooks/..."
starrail = "https://discord.com/api/webhooks/..."
```

## Typical Flow

1. Generate or refresh feeds with this project.
2. Run `python src/discord/push_feed.py --game <game>`.
3. Schedule the script (cron/systemd) at your desired interval.
