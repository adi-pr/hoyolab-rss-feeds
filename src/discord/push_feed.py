#!/usr/bin/env python3
"""Send newly produced Hoyolab feed items to Discord via webhook."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Iterable
from typing import Optional
from typing import Set

import aiohttp

try:
    import tomllib as toml
except ImportError:
    import tomli as toml  # type: ignore

# Allow direct execution from repository without package installation.
SRC_DIR = Path(__file__).resolve().parents[1]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from hoyolabrssfeeds.configs import FeedConfigLoader
from hoyolabrssfeeds.loaders import FeedFileLoaderFactory
from hoyolabrssfeeds.models import FeedFileConfig
from hoyolabrssfeeds.models import FeedItem
from hoyolabrssfeeds.models import FeedType
from hoyolabrssfeeds.models import Game


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Post new feed items from generated feed files to Discord webhook."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("hoyolab-rss-feeds.toml"),
        help="Path to config TOML used by hoyolab-rss-feeds.",
    )
    parser.add_argument(
        "--game",
        required=True,
        help="Game key, e.g. genshin, honkai, starrail, zenless, nexus, planet, themis.",
    )
    parser.add_argument(
        "--feed-type",
        choices=[FeedType.JSON.value, FeedType.ATOM.value],
        default=FeedType.JSON.value,
        help="Which produced feed file format to load items from.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="Path to JSON file storing sent item IDs (defaults to src/discord/.sent_ids_<game>.json).",
    )
    parser.add_argument(
        "--secret-file",
        type=Path,
        default=Path("src/discord/secrets.toml"),
        help="Path to TOML file containing Discord webhook secrets.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Maximum number of new items to send in one run.",
    )
    parser.add_argument(
        "--webhook-url",
        default=None,
        help="Discord webhook URL. Overrides values from --secret-file and DISCORD_WEBHOOK_URL.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be sent without calling Discord.",
    )

    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be >= 1")
    return args


def _resolve_loader_config(feed_type: FeedType, writer_configs: Iterable[FeedFileConfig]) -> FeedFileConfig:
    for writer_conf in writer_configs:
        if writer_conf.feed_type == feed_type:
            return FeedFileConfig(feed_type=writer_conf.feed_type, path=writer_conf.path)

    raise ValueError(
        f"No writer configured for feed type '{feed_type.value}'. "
        "Check your game section feed settings in the TOML config."
    )


def _load_sent_ids(state_file: Path) -> Set[int]:
    if not state_file.exists():
        return set()

    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        return {int(item_id) for item_id in raw}
    except (OSError, ValueError, TypeError):
        return set()


def _save_sent_ids(state_file: Path, sent_ids: Set[int]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(sorted(sent_ids)), encoding="utf-8")


def _load_webhook_from_secret_file(secret_file: Path, game: Game) -> Optional[str]:
    if not secret_file.exists():
        return None

    try:
        config = toml.loads(secret_file.read_text(encoding="utf-8"))
    except (OSError, toml.TOMLDecodeError):
        return None

    game_key = game.name.lower()

    webhooks = config.get("webhooks")
    if isinstance(webhooks, dict):
        url = webhooks.get(game_key)
        if isinstance(url, str) and url.strip():
            return url.strip()

    discord_section = config.get("discord")
    if isinstance(discord_section, dict):
        nested_webhooks = discord_section.get("webhooks")
        if isinstance(nested_webhooks, dict):
            url = nested_webhooks.get(game_key)
            if isinstance(url, str) and url.strip():
                return url.strip()

        section_url = discord_section.get("webhook_url")
        if isinstance(section_url, str) and section_url.strip():
            return section_url.strip()

    root_url = config.get("webhook_url")
    if isinstance(root_url, str) and root_url.strip():
        return root_url.strip()

    return None


def _resolve_webhook_url(args: argparse.Namespace, game: Game) -> Optional[str]:
    if args.webhook_url:
        return str(args.webhook_url).strip()

    file_url = _load_webhook_from_secret_file(args.secret_file, game)
    if file_url:
        return file_url

    env_url = os.environ.get("DISCORD_WEBHOOK_URL")
    if env_url and env_url.strip():
        return env_url.strip()

    return None


def _to_discord_payload(item: FeedItem) -> dict:
    article_url = f"https://www.hoyolab.com/article/{item.id}"
    description = item.summary or ""
    if len(description) > 400:
        description = description[:397] + "..."

    return {
        "embeds": [
            {
                "title": item.title[:256],
                "url": article_url,
                "description": description,
                "author": {"name": item.author[:256]},
                "footer": {"text": item.category.name.title()},
                "timestamp": item.published.astimezone().isoformat(),
            }
        ]
    }


async def _post_item(session: aiohttp.ClientSession, webhook_url: str, item: FeedItem) -> None:
    payload = _to_discord_payload(item)

    async with session.post(webhook_url, json=payload) as response:
        if response.status not in (200, 204):
            body = await response.text()
            raise RuntimeError(f"Discord webhook failed with HTTP {response.status}: {body}")


async def _run() -> int:
    args = _parse_args()
    feed_type = FeedType(args.feed_type)
    game = Game.from_str(args.game)
    webhook_url = _resolve_webhook_url(args, game)

    if webhook_url is None and not args.dry_run:
        raise ValueError(
            "Discord webhook URL not configured. Use --webhook-url, --secret-file, "
            "or DISCORD_WEBHOOK_URL."
        )

    state_file = args.state_file or (Path("src/discord") / f".sent_ids_{game.name.lower()}.json")

    config_loader = FeedConfigLoader(args.config)
    feed_config = await config_loader.get_feed_config(game)

    loader_config = _resolve_loader_config(feed_type, feed_config.writer_configs)
    feed_loader = FeedFileLoaderFactory().create_loader(loader_config)

    items = await feed_loader.get_feed_items()
    sent_ids = _load_sent_ids(state_file)

    # Take the newest N unseen items, then reverse so oldest is sent first —
    # this way each message lands below the previous one in Discord.
    new_items = list(reversed([item for item in items if item.id not in sent_ids][: args.limit]))

    if not new_items:
        print("No new items to send.")
        return 0

    print(f"Found {len(new_items)} new items.")

    if args.dry_run:
        for item in new_items:
            print(f"[DRY RUN] {item.id}: {item.title}")
        return 0

    assert webhook_url is not None
    async with aiohttp.ClientSession() as session:
        for item in new_items:
            await _post_item(session, webhook_url, item)
            sent_ids.add(item.id)
            print(f"Sent: {item.id} - {item.title}")

    _save_sent_ids(state_file, sent_ids)
    print(f"Updated state file: {state_file}")

    return 0


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
