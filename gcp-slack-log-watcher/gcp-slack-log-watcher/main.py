#!/usr/bin/env python3
"""Unified entrypoint. Defaults to webhook mode."""

from __future__ import annotations

import os


def run_webhook_mode() -> None:
    from webhook_server import (
        PORT,
        SLACK_CHANNEL_NAME,
        TARGET_CHANNEL_ID,
        app,
    )

    print(f"Slack webhook server listening on 0.0.0.0:{PORT}")
    print(f"Target channel: {SLACK_CHANNEL_NAME} ({TARGET_CHANNEL_ID})")
    app.run(host="0.0.0.0", port=PORT)


def run_polling_mode() -> None:
    from watcher import main as watcher_main

    watcher_main()


def main() -> None:
    run_mode = os.getenv("RUN_MODE", "webhook").strip().lower()

    if run_mode == "webhook":
        run_webhook_mode()
        return

    if run_mode == "polling":
        run_polling_mode()
        return

    raise RuntimeError(
        "Unsupported RUN_MODE. Use RUN_MODE=webhook (default) or RUN_MODE=polling."
    )


if __name__ == "__main__":
    main()
