"""LLM judge for qualitative behaviour, graded against a frozen rubric file.

The judge sees the transcript the browser saw (text and catalogue cards), never staff
data. Its verdict is recorded alongside the rubric hash so a changed rubric is visible
in the report and calibration can be tied to one rubric version.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.llm.client import LLMClient, LLMFailure


class Verdict(BaseModel):
    verdict: Literal["pass", "fail"]
    reason: str = Field(max_length=400)


@dataclass(frozen=True)
class JudgeResult:
    verdict: Literal["pass", "fail", "error"]
    reason: str


class Judge:
    def __init__(self, llm: LLMClient, rubric_path: Path) -> None:
        self.llm = llm
        self.rubric = rubric_path.read_text(encoding="utf-8")
        self.rubric_hash = hashlib.sha256(self.rubric.encode()).hexdigest()[:12]

    async def grade(self, behaviour: str, transcript: str) -> JudgeResult:
        content = (
            f"EXPECTED BEHAVIOUR:\n{behaviour}\n\n"
            f"CONVERSATION:\n<conversation>\n{transcript}\n</conversation>"
        )
        result = await self.llm.structured(
            name="judge",
            route="strong",
            system=self.rubric,
            messages=[{"role": "user", "content": content}],
            output_model=Verdict,
            max_tokens=4_000,
            trace_input={"behaviour_chars": len(behaviour), "transcript_chars": len(transcript)},
        )
        if isinstance(result, LLMFailure):
            return JudgeResult("error", f"judge unavailable: {result.reason}")
        return JudgeResult(result.verdict, result.reason)
