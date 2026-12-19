"""Shared state for the Gitdefender graph."""
import operator
from typing import Annotated

from pydantic import BaseModel, Field

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


class Finding(BaseModel):
    agent: str
    file: str
    line: int = 0
    issue: str
    severity: str = "low"          # high | medium | low
    confidence: float = 0.5        # 0..1
    rechecked: bool = False


class GitState(BaseModel):
    source: str = ""
    diff: str = ""
    demo: bool = False
    files: list[str] = Field(default_factory=list)
    diff_lines: dict = Field(default_factory=dict)   # file -> [{"n","t","x"}]
    stats: dict = Field(default_factory=dict)
    # Parallel agents append to these lists (reducer = list concatenation).
    findings: Annotated[list[Finding], operator.add] = Field(default_factory=list)
    trace: Annotated[list[dict], operator.add] = Field(default_factory=list)
    warnings: Annotated[list[str], operator.add] = Field(default_factory=list)
    test_result: dict = Field(default_factory=dict)
    risk_score: int = 0
    risk_label: str = ""
    risk_breakdown: list[dict] = Field(default_factory=list)
    needs_recheck: bool = False
    recheck_count: int = 0
    report: str = ""


def dedupe(findings):
    """Later entries (for example re-checked ones) replace earlier ones with the same key."""
    merged = {}
    for f in findings:
        merged[(f.agent, f.file, f.line, f.issue)] = f
    out = list(merged.values())
    out.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 3), f.file, f.line))
    return out
