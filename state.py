"""Shared state for the Gitdefender graph."""
from __future__ import annotations

from pydantic import BaseModel, Field


class FileChange(BaseModel):
    path: str = ""
    status: str = "modified"
    added_lines: int = 0
    removed_lines: int = 0
    binary: bool = False
    skipped_reason: str = ""


class Finding(BaseModel):
    agent: str = "review"
    file: str = ""
    line: int = 0
    severity: str = "medium"
    message: str = ""
    confidence: float = 1.0
    source: str = ""
    rechecked: bool = False


class TestResult(BaseModel):
    status: str = "not_run"
    returncode: int | None = None
    summary: str = ""
    output_tail: str = ""


class TraceEvent(BaseModel):
    agent: str
    tool: str
    duration: float = 0.0
    summary: str = ""


class RiskBreakdown(BaseModel):
    total: int = 0
    severity_points: int = 0
    sensitive_files_points: int = 0
    no_tests_points: int = 0
    diff_size_points: int = 0
    details: list[str] = Field(default_factory=list)


class GitState(BaseModel):
    source: str = ""
    pr_url: str = ""
    diff_path: str = ""
    diff_text: str = ""
    target_root: str = ""
    # API safety: submitted PRs and uploads set this to False so pytest never runs on untrusted code.
    run_tests: bool = True
    changed_files: list[FileChange] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    # The three parallel branches write to separate fields; the join node merges them.
    review_findings: list[Finding] = Field(default_factory=list)
    security_findings: list[Finding] = Field(default_factory=list)
    review_event: TraceEvent | None = None
    security_event: TraceEvent | None = None
    testing_event: TraceEvent | None = None
    tests: TestResult = Field(default_factory=TestResult)
    risk_score: int = 0
    risk_breakdown: RiskBreakdown = Field(default_factory=RiskBreakdown)
    recheck_count: int = 0
    next_step: str = "report"
    trace: list[TraceEvent] = Field(default_factory=list)
    report: str = ""
    errors: list[str] = Field(default_factory=list)
