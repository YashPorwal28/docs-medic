import logging

import docker
import uvicorn

from medic_runner.api import create_app
from medic_runner.config import Settings
from medic_runner.sandboxes import Sandboxes


def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    app = create_app(Sandboxes(docker.from_env(timeout=60), settings))
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
