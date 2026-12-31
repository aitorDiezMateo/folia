from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

PaperStatus = Literal["unread", "reading", "read", "cited"]
LanguageCode = Literal["en", "es"]


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: str = ""
    bib_export_path: str = ""


class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    bib_export_path: str | None = None


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str = ""
    bib_export_path: str = ""
    created_at: str = ""
    paper_count: int = 0


class TopicGroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    color: str = "#0A84FF"
    is_ai_generated: bool = False


class TopicGroupUpdate(BaseModel):
    name: str | None = None
    color: str | None = None


class TopicGroupOut(BaseModel):
    id: str
    project_id: str
    name: str
    color: str = "#0A84FF"
    is_ai_generated: bool = False
    paper_count: int = 0


class PaperUpdate(BaseModel):
    title: str | None = None
    authors: list[str] | None = None
    year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    venue: str | None = None
    abstract: str | None = None
    status: PaperStatus | None = None
    short_summary: str | None = None
    quick_notes: str | None = None
    tags: list[str] | None = None
    ai_language_override: str | None = None
    group_ids: list[str] | None = None


class PaperOut(BaseModel):
    id: str
    project_id: str
    title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    doi: str = ""
    arxiv_id: str = ""
    venue: str = ""
    abstract: str = ""
    csl_json: dict[str, Any] = Field(default_factory=dict)
    file_path: str
    status: PaperStatus = "unread"
    short_summary: str = ""
    quick_notes: str = ""
    tags: list[str] = Field(default_factory=list)
    page_count: int = 0
    ai_language_override: str = ""
    is_indexed: bool = False
    created_at: str = ""
    group_ids: list[str] = Field(default_factory=list)
    created_by: str = "human"
    run_id: str = ""


class PaperSectionOut(BaseModel):
    id: str
    paper_id: str
    section_key: str
    title: str
    level: int
    page_start: int
    page_end: int
    content: str
    order_index: int


class LivingBlockCreate(BaseModel):
    section_id: str = ""
    order_index: int | None = None
    block_type: str
    language: str = "en"
    content: dict[str, Any]
    created_by: str = "human"
    run_id: str = ""
    review_status: str = "accepted"


class LivingBlockUpdate(BaseModel):
    section_id: str | None = None
    order_index: int | None = None
    content: dict[str, Any] | None = None
    review_status: str | None = None


class LivingBlockOut(BaseModel):
    id: str
    paper_id: str
    section_id: str = ""
    order_index: int
    block_type: str
    language: str = "en"
    content: dict[str, Any]
    updated_at: str = ""
    created_by: str = "human"
    run_id: str = ""
    review_status: str = "accepted"


class HighlightCreate(BaseModel):
    page_number: int
    color: str = "#FACC15"
    text: str
    note: str = ""
    rects: list[dict[str, float]] = Field(default_factory=list)
    category: str = "user"


class HighlightUpdate(BaseModel):
    color: str | None = None
    note: str | None = None


class HighlightOut(BaseModel):
    id: str
    paper_id: str
    page_number: int
    color: str
    text: str
    note: str = ""
    rects: list[dict[str, float]] = Field(default_factory=list)
    category: str = "user"
    created_at: str = ""


class CitationChip(BaseModel):
    paper_id: str
    paper_title: str = ""
    page_number: int
    section_title: str = ""
    chunk_id: str = ""
    snippet: str = ""


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1)
    paper_id: str | None = None
    project_id: str | None = None
    scope: Literal["full_paper", "current_section", "visual_crop", "topic_group"] = "full_paper"
    scope_ref: str = ""
    crop_image_base64: str | None = None
    crop_text: str | None = None
    language: str | None = None


class ChatMessageOut(BaseModel):
    id: str
    paper_id: str | None = None
    project_id: str | None = None
    scope: str
    scope_ref: str = ""
    role: str
    content: str
    citations: list[CitationChip] = Field(default_factory=list)
    visual: dict[str, Any] | None = None
    created_at: str = ""


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    project_id: str | None = None
    paper_id: str | None = None
    group_id: str | None = None
    top_k: int = 8
    expand_window: bool = True


class SearchHit(BaseModel):
    chunk_id: str
    paper_id: str
    paper_title: str
    page_number: int
    section_title: str
    chunk_type: str
    content: str
    #: 0..1; orders the results of one search. Use ``relevance`` to judge a single passage.
    score: float
    window_context: str = ""
    page_end: int = 0
    relevance: Literal["high", "medium", "low"] = "medium"
    semantic_score: float | None = None
    lexical_score: float = 0.0


class StudioArtifactVersion(BaseModel):
    version: int
    instruction: str = ""
    data: dict[str, Any]
    created_at: str


class StudioArtifactOut(BaseModel):
    id: str
    paper_id: str | None = None
    project_id: str | None = None
    group_id: str = ""
    kind: str
    title: str
    prompt: str = ""
    scope_type: str = "paper"
    scope_ref: str = ""
    language: str = "en"
    current_version: int = 1
    versions: list[StudioArtifactVersion]
    pinned_block_id: str = ""
    created_at: str
    updated_at: str
    created_by: str = "human"
    run_id: str = ""
    review_status: str = "accepted"

    def current_data(self) -> dict[str, Any]:
        """The payload of the active version (the latest one if the pointer is stale)."""
        for item in self.versions:
            if item.version == self.current_version:
                return item.data
        return self.versions[-1].data if self.versions else {}


# ---------- Agent Infrastructure Models ----------
AgentRunStatus = Literal[
    "queued", "running", "paused_for_approval", "completed", "failed", "cancelled"
]
AgentRunKind = Literal[
    "literature_survey",
    "batch_ingest",
    "paper_deep_analysis",
    "sota_synthesis",
    "claim_verification",
    "watcher_sweep",
    "algorithm_spec",
]


class AgentTokenCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    scopes: list[Literal["read", "discover", "write", "spend_llm"]] = Field(
        default_factory=lambda: ["read", "discover"]
    )
    daily_budget_usd: float = Field(2.0, ge=0.0, le=1000.0)


class AgentTokenOut(BaseModel):
    id: str
    name: str
    token_prefix: str
    scopes: list[str] = Field(default_factory=list)
    daily_budget_usd: float = 2.0
    created_at: str = ""
    last_used_at: str = ""
    revoked_at: str = ""


class AgentAuditOut(BaseModel):
    id: str
    actor_type: str
    actor_name: str
    run_id: str = ""
    action: str
    target_type: str
    target_id: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""


class AgentRunCreate(BaseModel):
    kind: AgentRunKind
    goal: str = Field(..., min_length=1, max_length=2000)
    project_id: str = ""
    paper_id: str = ""
    actor_name: str = "folia-agent"
    requires_approval: bool = False
    budget_usd_limit: float = Field(1.0, ge=0.0, le=100.0)
    params: dict[str, Any] = Field(default_factory=dict)


class AgentRunOut(BaseModel):
    id: str
    kind: str
    goal: str
    project_id: str = ""
    paper_id: str = ""
    actor_name: str = "folia-agent"
    status: str = "queued"
    requires_approval: bool = False
    approval_prompt: str = ""
    budget_usd_limit: float = 1.0
    budget_usd_spent: float = 0.0
    params: dict[str, Any] = Field(default_factory=dict)
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    error_message: str = ""
    #: What the agent that started the run may do; None for runs the user started.
    scopes: list[str] | None = None
    created_at: str = ""
    started_at: str = ""
    finished_at: str = ""
    updated_at: str = ""


class AgentEventOut(BaseModel):
    id: str
    run_id: str
    seq: int
    event_type: str
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""


class LiteratureWatcherCreate(BaseModel):
    project_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1, max_length=160)
    query: str = Field(..., min_length=1, max_length=500)
    sources: list[str] = Field(
        default_factory=lambda: ["openalex", "semantic_scholar", "arxiv"]
    )
    seed_paper_id: str = ""
    interval_hours: int = Field(168, ge=1, le=720)
    enabled: bool = True
    auto_import: bool = False


class LiteratureWatcherUpdate(BaseModel):
    name: str | None = None
    query: str | None = None
    sources: list[str] | None = None
    seed_paper_id: str | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=720)
    enabled: bool | None = None
    auto_import: bool | None = None


class LiteratureWatcherOut(BaseModel):
    id: str
    project_id: str
    name: str
    query: str
    sources: list[str] = Field(default_factory=list)
    seed_paper_id: str = ""
    interval_hours: int = 168
    enabled: bool = True
    auto_import: bool = False
    last_run_at: str = ""
    last_result: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
