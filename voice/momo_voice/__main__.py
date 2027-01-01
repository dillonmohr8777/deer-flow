"""``python -m momo_voice start`` (production) or ``python -m momo_voice dev`` (local)."""

from livekit.agents import cli

from .config import VoiceWorkerConfig
from .worker import create_server


def main() -> None:
    cli.run_app(create_server(VoiceWorkerConfig.from_env()))


if __name__ == "__main__":
    main()
