"""Create a Foundry prompt agent with the File Search tool over the markdown files in
./assets, ask it some questions, print answers with citations, then clean up.

Prereqs: infra deployed (scripts/deploy.sh), `az login` done, and agent/.env with
PROJECT_ENDPOINT and MODEL_DEPLOYMENT_NAME (deploy.sh writes it).

Run:  cd agent && pip install -r requirements.txt && python file_search_agent.py
      python file_search_agent.py --keep      # leave the agent and vector store in place
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import FileSearchTool, PromptAgentDefinition
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv

ASSETS = Path(__file__).parent / "assets"
AGENT_NAME = "renting-guidance-agent"
INSTRUCTIONS = (
    "You answer questions about private renting in England using only the uploaded guidance "
    "files. Cite the file you used. If the files do not cover the question, say so plainly. "
    "British English, no more than 120 words, no legal advice."
)
QUESTIONS = [
    "How long does a landlord have to protect my deposit, and what happens if they don't?",
    "Who has to fix a broken boiler, and how much notice must they give before coming in?",
    "What is the capital gains tax rate on selling a buy-to-let?",  # out of scope: should abstain
]


def main() -> int:
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="do not delete the agent afterwards")
    args = ap.parse_args()

    endpoint = os.getenv("PROJECT_ENDPOINT")
    model = os.getenv("MODEL_DEPLOYMENT_NAME", "gpt-4.1-mini")
    if not endpoint:
        print("PROJECT_ENDPOINT is not set. Run scripts/deploy.sh or copy it from the portal.", file=sys.stderr)
        return 1

    project = AIProjectClient(endpoint=endpoint, credential=DefaultAzureCredential())
    openai = project.get_openai_client()

    print(f"==> Creating vector store and uploading {len(list(ASSETS.glob('*.md')))} files")
    store = openai.vector_stores.create(name="renting-guidance")
    for path in sorted(ASSETS.glob("*.md")):
        with path.open("rb") as fh:
            openai.vector_stores.files.upload_and_poll(vector_store_id=store.id, file=fh)
        print(f"    uploaded {path.name}")

    print(f"==> Creating agent '{AGENT_NAME}' on deployment '{model}'")
    agent = project.agents.create_version(
        agent_name=AGENT_NAME,
        definition=PromptAgentDefinition(
            model=model,
            instructions=INSTRUCTIONS,
            tools=[FileSearchTool(vector_store_ids=[store.id])],
        ),
        description="File-search agent over UK private renting guidance (portfolio starter).",
    )
    print(f"    agent {agent.name} version {agent.version}")

    conversation = openai.conversations.create()
    for q in QUESTIONS:
        print(f"\nQ: {q}")
        resp = openai.responses.create(
            conversation=conversation.id,
            input=q,
            extra_body={"agent_reference": {"name": agent.name, "type": "agent_reference"}},
        )
        print(f"A: {resp.output_text}")
        usage = getattr(resp, "usage", None)
        if usage:
            print(f"   ({usage.input_tokens} in / {usage.output_tokens} out)")

    if args.keep:
        print(f"\n==> Kept agent {agent.name} v{agent.version} and vector store {store.id}")
    else:
        print("\n==> Cleaning up")
        project.agents.delete_version(agent_name=agent.name, agent_version=agent.version)
        openai.vector_stores.delete(store.id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
