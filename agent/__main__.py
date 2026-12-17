"""Run the agent.

uv run -m agent             work the whole queue
uv run -m agent --cap 5     work at most five claims
uv run -m agent CLM-1001    work one claim
"""

import sys
import uuid

from dotenv import load_dotenv

from agent.main import work_claim
from agent.queue import run_queue, waiting


def main(args: list[str]) -> None:
    if args and args[0] != "--cap":
        print(work_claim(args[0], None))
        return
    cap = int(args[1]) if args else max(len(waiting()), 1)
    print(run_queue(cap, f"queue-{uuid.uuid4().hex[:8]}"))


if __name__ == "__main__":
    load_dotenv(override=True)
    main(sys.argv[1:])
