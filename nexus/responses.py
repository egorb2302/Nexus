from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel

from .contracts import Event, Graph, Task
from .revisions import ConnectedRef, DemoRef, Document, Position, WeeklyRef


class SourceInfo(BaseModel):
    id: UUID
    kind: str
    revision: int
    freshness: str
    checked_at: AwareDatetime
    access_checked_at: AwareDatetime
    last_success_at: AwareDatetime | None
    error_code: str | None
    revoked_at: AwareDatetime | None


class WorkflowInfo(BaseModel):
    id: UUID
    name: str
    revision: int
    updated_at: AwareDatetime


class Workflow(WorkflowInfo):
    published_id: UUID | None


class Draft(WorkflowInfo):
    graph: Graph
    layout: dict[str, Position]


class Publication(BaseModel):
    id: UUID
    workflow_id: UUID
    number: int
    draft_revision: int
    digest: str
    created_at: AwareDatetime


class Version(Publication):
    graph: Graph
    layout: dict[str, Position]
    contracts: Document


class Comparison(BaseModel):
    from_version: UUID
    to_version: UUID
    execution_changed: bool
    contracts_changed: bool
    nodes_added: list[str]
    nodes_removed: list[str]
    nodes_changed: list[str]
    edges_added: list[tuple[str, str]]
    edges_removed: list[tuple[str, str]]
    layout_changed: bool


class RunReceipt(BaseModel):
    run_id: UUID
    workflow_version_id: UUID
    mode: str
    status: str
    input_digest: str
    created_at: AwareDatetime


class Run(RunReceipt):
    dry_run: bool
    replay_of: UUID | None
    dispatch: str
    input_refs: list[DemoRef | ConnectedRef | WeeklyRef]
    snapshot: Document
    number: int
    digest: str
    graph: Graph
    contracts: Document
    error_code: str | None
    warnings: list[str]


class Progress(BaseModel):
    run_id: UUID
    status: str


class AttemptRecord(BaseModel):
    ordinal: int
    number: int
    node_id: str
    input_digest: str
    status: str
    error_code: str | None
    started_at: AwareDatetime
    heartbeat_at: AwareDatetime
    lease_until: AwareDatetime
    deadline_at: AwareDatetime
    finished_at: AwareDatetime | None


class InboxRecord(BaseModel):
    node_id: str
    item_id: str
    brief: Document
    created_at: AwareDatetime


class BriefHeader(BaseModel):
    run_id: UUID
    node_id: str
    item_id: str
    created_at: AwareDatetime
    dataset: str
    simulated: bool
    status: Literal["succeeded", "partial"]


class BriefListing(BriefHeader):
    url: str
    as_of: AwareDatetime
    tasks: int
    events: int


class BriefSource(BaseModel):
    node_id: str
    kind: Literal["notes", "calendar"]
    source_id: str
    revision: int | None
    checked_at: AwareDatetime | None
    last_success_at: AwareDatetime | None
    error_code: str | None
    status: Literal["ok", "empty", "unavailable"]


class DailyTask(Task, strict=False):
    source_url: str
    waiting_seconds: int | None
    due_state: Literal["overdue", "today", "upcoming"] | None


class DailyEvent(Event, strict=False):
    source_url: str


class DailyFacts(BaseModel):
    as_of: AwareDatetime
    tasks: list[DailyTask]
    events: list[DailyEvent]


class DailyBrief(BriefHeader):
    trigger: Document | None = None
    brief: DailyFacts
    narrative: str | None
    warnings: list[str]
    sources: list[BriefSource]


class EventRecord(BaseModel):
    sequence: int
    kind: str
    status: str
    node_id: str | None
    error_code: str | None
    warnings: list[str]
    created_at: AwareDatetime


class StepRecord(BaseModel):
    ordinal: int
    node_id: str
    status: str
    input_digest: str
    port: str | None
    output_ref: str | None
    output: object
    warnings: list[str]
    error_code: str | None
    created_at: AwareDatetime
    narrative: str | None
    usage: dict[str, int | None]
