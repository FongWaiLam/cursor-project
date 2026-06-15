"""
Entry point for the GCP exception dispatcher (Slack Socket Mode only).

    python -m gcp_exception_dispatcher.dispatcher

Equivalent to `python -m gcp_exception_dispatcher.slack_socket`.
"""

from __future__ import annotations

import logging
import sys

from .slack_socket import run_socket_mode


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    run_socket_mode()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
