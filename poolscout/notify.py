"""Alert delivery: Telegram when configured, stdout (dry-run) otherwise.

Telegram uses the Bot API ``sendMessage`` over HTTPS with the token and
chat id taken from the environment (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID).
When either is unset, PoolScout runs in dry-run mode and prints alerts to
stdout — that is the mode the smoke test and CI use.
"""

from __future__ import annotations

import json
import urllib.request

from .config import Config


def _send_telegram(config: Config, text: str) -> None:
    url = f"https://api.telegram.org/bot{config.telegram_bot_token}/sendMessage"
    body = json.dumps(
        {
            "chat_id": config.telegram_chat_id,
            "text": text,
            "disable_web_page_preview": False,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram sendMessage failed: {payload.get('description')}")


def deliver_alerts(messages: list[str], config: Config, force_dry_run: bool = False) -> int:
    """Deliver each alert; returns how many were delivered/printed."""
    use_telegram = config.telegram_enabled and not force_dry_run
    for message in messages:
        if use_telegram:
            _send_telegram(config, message)
        else:
            print("\n----- PoolScout alert (dry-run: printed to stdout) -----")
            print(message)
            print("----- end of alert -----\n")
    return len(messages)
