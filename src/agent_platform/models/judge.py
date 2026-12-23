"""The judge of the live evaluation (ADR-0023): one pinned model, asked through the gateway like every
other model call, at temperature 0 where the model accepts one. It runs inside the service's container,
where the gateway and its key are:

    python -m agent_platform.models.judge < {"items": [{"id", "question", "answer", "passages"}]}

and prints {"model", "version", "cost", "scores": {id: {metric: score or null}}}. What it reads is not
stored anywhere; only the scores leave. It is not a run and has no budget of its own: what it cost is
priced with the same price file and reported.
"""

import asyncio
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from agent_platform.cost import Usage, load_prices
from agent_platform.evaluation import JUDGE, judge_prompts, read_score
from agent_platform.models.catalogue import capabilities
from agent_platform.settings import Settings


def pinned(settings: Settings) -> str:
    """The judge named in the models file. Changing it starts a new series of scores."""
    model = yaml.safe_load(Path(settings.models).read_text()).get("judge")
    if not isinstance(model, str):
        raise SystemExit(f"{settings.models} names no judge")
    return model


async def score(settings: Settings, items: list[dict[str, Any]]) -> dict[str, Any]:
    if not settings.model_gateway_url or settings.model_gateway_key is None:
        raise SystemExit("no model gateway: the judge is a real model or nothing")
    model, prices = pinned(settings), load_prices(settings.prices)
    # Temperature 0 where the model takes one: a model declared not to (agents/models.yaml) refuses the call
    refuses = capabilities(settings).get(model, {}).get("temperature") is False
    judge = ChatOpenAI(
        model=model,
        base_url=f"{settings.model_gateway_url}/v1",
        api_key=settings.model_gateway_key,
        temperature=None if refuses else 0,
        max_retries=2,
        timeout=60,
    )
    cost, scores = Decimal(0), {}
    for item in items:
        mine: dict[str, float | None] = {}
        asked = judge_prompts(item["question"], item["answer"], item["passages"])
        for metric, (told, shown) in asked.items():
            try:
                reply = await judge.ainvoke(
                    [SystemMessage(content=told), HumanMessage(content=shown)], max_tokens=400
                )
            except Exception as error:
                print(f"{item['id']} {metric}: {type(error).__name__}", file=sys.stderr)
                mine[metric] = None
                continue
            used: Any = reply.usage_metadata or {}
            spent = Usage(input=used.get("input_tokens", 0), output=used.get("output_tokens", 0))
            cost += prices.cost(model, spent)  # a judge without a price is not asked twice: it raises
            mine[metric] = read_score(metric, reply.text)
        scores[item["id"]] = mine
    return {"model": model, "version": JUDGE, "cost": str(cost), "scores": scores}


if __name__ == "__main__":
    given = json.load(sys.stdin)
    print(json.dumps(asyncio.run(score(Settings(), given["items"]))))  # type: ignore[call-arg]
