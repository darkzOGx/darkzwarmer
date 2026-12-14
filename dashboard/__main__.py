"""Start the local dashboard without starting the scheduler."""

import argparse
from pathlib import Path

from .server import DashboardServer


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--port", type=int, default=8765, help="local port (default 8765)"
    )
    parser.add_argument(
        "--demo", action="store_true", help="serve only in-memory example data"
    )
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    try:
        server = DashboardServer(
            Path(__file__).resolve().parents[1], args.port, args.demo
        )
    except OSError as error:
        parser.error(f"{error}. Try a different --port.")
    with server:
        print(
            f"darkzwarmer  http://127.0.0.1:{server.server_port}  (Ctrl+C to stop)",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
