"""The agent's service: the backend calls it after a sign-off to pick the claim up.

npm run dev starts it on port 8002, beside the backend and the dashboard.
"""

from fastapi import BackgroundTasks, FastAPI

from agent import main

app = FastAPI(title="UnderCover Agent")


@app.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent's service is running."""
    return {"status": "ok"}


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim")
def resume_claim(claim_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    """Pick a signed-off claim back up, in the background, and pay it."""
    tasks.add_task(work, claim_id)
    return {"status": "resuming"}


def work(claim_id: str) -> None:
    print(main.work_claim(claim_id, None), flush=True)
