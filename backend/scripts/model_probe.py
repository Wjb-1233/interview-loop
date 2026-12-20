"""Small opt-in provider benchmark. No business database or user data."""

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import httpx

from app.db.models import Message
from app.features.evaluations.schemas import EvaluationPayload
from app.features.evaluations.scoring import validated_evidence
from app.features.evaluations.standards import current_standard
from app.features.training.question_catalog import QUESTIONS
from app.infrastructure.llm import llm_gateway


async def measure(kind, case, standard):
    question, answer = case["question"], case["answers"]["adequate"]
    start = perf_counter()
    result = {"kind": kind, "case": case["id"], "ok": False}
    try:
        async with asyncio.timeout(90):
            if kind == "stream":
                messages = [
                    {"role": "assistant", "content": question},
                    {"role": "user", "content": answer},
                ]
                size = 0
                async for chunk in llm_gateway.stream_text(
                    "你是后端技术面试官。请针对回答只追问一个具体问题，不超过80字。",
                    messages,
                    max_tokens=160,
                    temperature=0.1,
                ):
                    if chunk and not size:
                        result["firstTokenMs"] = round((perf_counter() - start) * 1000, 1)
                    size += len(chunk)
                result.update(ok=bool(size), characters=size)
            else:
                raw = await llm_gateway.complete_json(
                    standard["systemPrompt"],
                    f"第 1 轮对方：{question}\n第 1 轮用户：{answer}",
                    temperature=0.1,
                    max_tokens=3000,
                    retry=False,
                )
                payload = EvaluationPayload.model_validate(raw)
                history = [
                    Message(id="q", speaker="AI", round_no=0, content=question),
                    Message(id="a", speaker="USER", round_no=1, content=answer),
                ]
                rows = validated_evidence(payload.evidence, history, None)
                result.update(
                    ok=True, scores=payload.scores.model_dump(), verifiedDimensions=len(rows)
                )
    except httpx.HTTPStatusError as exc:
        result["httpStatus"] = exc.response.status_code
    except Exception as exc:
        result["error"] = type(exc).__name__
    result["elapsedMs"] = round((perf_counter() - start) * 1000, 1)
    return result


async def run():
    standard = current_standard()
    cases = [case for case in QUESTIONS if case["split"] == "development"]
    async with llm_gateway.connection_pool():
        rows = [await measure("stream", cases[0], standard)]
        for kind, pair in [("stream", cases[1:3]), ("evaluation", [cases[3]] * 2)]:
            if not all(row["ok"] for row in rows):
                break
            rows.extend(await asyncio.gather(*(measure(kind, case, standard) for case in pair)))
    scores = [r["scores"] for r in rows if "scores" in r]
    spread = {k: abs(scores[0][k] - scores[1][k]) for k in scores[0]} if len(scores) == 2 else None
    return {
        "model": llm_gateway.config.llm_model,
        "standardHash": standard["hash"],
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "source": "SYNTHETIC_DEVELOPMENT",
        "maxConcurrency": 2,
        "attempts": rows,
        "scoreSpreads": spread,
        "complete": len(rows) == 5 and all(item["ok"] for item in rows),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Allow up to five billable calls")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if not args.live or not llm_gateway.configured:
        parser.error("需要显式指定 --live 并配置模型。未发出请求。")
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with args.out.open("x", encoding="utf-8") as report:
        result = asyncio.run(run())
        json.dump(result, report, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["complete"] else 1)
