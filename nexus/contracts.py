from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, RootModel

type Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")]
type Endpoint = Annotated[str, Field(pattern=r"^[a-zA-Z][\w-]{0,63}\.[a-zA-Z][\w-]{0,63}$")]
type Text = Annotated[str, Field(min_length=1)]
type Positive = Annotated[int, Field(gt=0)]


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class SourceRef(Contract):
    source_id: Text
    item_id: Text
    revision: Positive


class TriggerEvent(Contract):
    occurred_at: AwareDatetime


class Note(Contract):
    source_ref: SourceRef
    text: Text
    status: Literal["waiting", "done"]
    waiting_since: AwareDatetime


class Task(Contract):
    source_ref: SourceRef
    title: Text
    status: Literal["waiting", "open", "done"]
    confidence_basis: Text
    waiting_since: AwareDatetime | None = None
    due_at: AwareDatetime | None = None
    owner_hint: Text | None = None


class Event(Contract):
    source_ref: SourceRef
    title: Text
    starts_at: AwareDatetime


class NoteList(RootModel[list[Note]]):
    pass


class DatedNote(Note):
    due_at: AwareDatetime | None = None


class DatedNoteList(RootModel[list[DatedNote]]):
    pass


class TaskList(RootModel[list[Task]]):
    pass


class EventList(RootModel[list[Event]]):
    pass


class BriefInput(Contract):
    tasks: TaskList
    events: EventList


class Brief(BriefInput):
    as_of: AwareDatetime


class SavedBrief(Contract):
    item_id: Text


class EmptyConfig(Contract):
    pass


class ManualConfig(Contract):
    output: Literal["NoteList"]


class ReadNotesConfig(Contract):
    sourceRef: Literal["demo-notes"]


class ReadCalendarConfig(Contract):
    sourceRef: Literal["demo-calendar"]


class ConnectedConfig(Contract):
    sourceRef: str = Field(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")


class ExtractConfig(Contract):
    maxItems: Positive


class FilterConfig(Contract):
    hours: Positive


class ComposeConfig(Contract):
    limit: Positive


class ConditionConfig(Contract):
    operator: Literal["at_least"]
    count: Positive


class PartialMergeConfig(Contract):
    onCalendarError: Literal["partial"]


class Node(Contract):
    id: Identifier
    type: Identifier
    version: Positive
    config: dict[str, JsonValue]


class Edge(Contract):
    source: Endpoint = Field(alias="from")
    target: Endpoint = Field(alias="to")


MAX_NODES = 25
MAX_BRANCHES = 2


class Graph(Contract):
    schemaVersion: int = Field(ge=1, le=1)
    nodes: list[Node] = Field(min_length=1, max_length=MAX_NODES)
    edges: list[Edge] = Field(max_length=MAX_NODES * 2)
