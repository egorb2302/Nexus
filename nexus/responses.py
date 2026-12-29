from uuid import UUID

from pydantic import AwareDatetime, BaseModel

from .contracts import Graph
from .revisions import DemoRef, Document, Position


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
    input_refs: list[DemoRef]
    snapshot: Document
    number: int
    digest: str
    graph: Graph
    contracts: Document
