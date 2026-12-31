from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import text

from .contracts import Contract, Identifier
from .database import StorageError
from .retrieval import ALIASES, chunks, tokens, vector
from .revisions import Command, Document
from .storage import Store

type Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00-\x1f]+$"
    ),
]


class CreateCollection(Command):
    name: Label
    kind: Literal["notes", "vacancies"]


class Record(Contract):
    key: Identifier
    title: Label
    body: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=8192, pattern=r"^[^\x00]+$"
        ),
    ]
    company: Label | None = None
    skills: list[Label] = Field(default_factory=list, max_length=32)


class Change(Command):
    expected_revision: int = Field(ge=0)


class Replace(Change):
    documents: list[Record] = Field(max_length=64)

    @model_validator(mode="after")
    def unique_keys(self) -> Self:
        if len({item.key for item in self.documents}) != len(self.documents):
            raise ValueError("Duplicate document key")
        return self


class Search(Contract):
    query: Label
    mode: Literal["lexical", "hybrid"] = "hybrid"
    limit: int = Field(default=5, ge=1, le=20)


class Knowledge:
    def __init__(self, store: Store):
        self.store = store
        self.conn = store.conn
        self.space = store.workspace

    def create(self, body: CreateCollection) -> Document:
        def insert() -> Document:
            params = dict(space=self.space, id=uuid4(), name=body.name, kind=body.kind)
            self.conn.execute(
                text("""INSERT INTO collections(workspace_id,id,name,kind)
                VALUES (:space,:id,:name,:kind)"""),
                params,
            )
            self.conn.execute(
                text("""INSERT INTO collection_grants(workspace_id,collection_id)
                VALUES (:space,:id)"""),
                params,
            )
            return {"id": params["id"], "revision": 0}

        return self.store.once("collection_create", body, insert)

    def access(self, uid: UUID, *, write: bool = False) -> Document:
        return self.store.one(
            """SELECT c.id,c.name,c.kind,c.revision FROM collections c
            JOIN collection_grants g ON g.workspace_id=c.workspace_id AND g.collection_id=c.id
            WHERE c.workspace_id=:space AND c.id=:uid """
            + ("FOR UPDATE OF c,g" if write else "FOR SHARE OF c,g"),
            uid=uid,
        )

    def listing(self) -> list[Document]:
        rows = self.conn.execute(
            text("""SELECT c.id,c.name,c.kind,c.revision FROM collections c
            JOIN collection_grants g ON g.workspace_id=c.workspace_id AND g.collection_id=c.id
            WHERE c.workspace_id=:space ORDER BY c.id"""),
            {"space": self.space},
        )
        return [dict(row) for row in rows.mappings()]

    def change(self, uid: UUID, body: Change, *, remove: str | None = None) -> Document:
        action = "replace" if isinstance(body, Replace) else "delete" if remove else "revoke"

        def apply() -> Document:
            current = self.access(uid, write=True)
            if current["revision"] != body.expected_revision:
                raise StorageError(409, "revision_conflict", "Reload the collection")
            params = dict(space=self.space, uid=uid, rev=current["revision"] + 1, action=action)
            rows = self.conn.execute(
                text("""SELECT key,title,body,NULLIF(company,'') AS company,skills
                FROM knowledge_documents WHERE workspace_id=:space AND collection_id=:uid"""),
                params,
            ).mappings()
            previous = {row["key"]: Record.model_validate(dict(row)) for row in rows}
            documents: list[Record] = []
            if isinstance(body, Replace):
                documents = body.documents
                if current["kind"] == "vacancies" and any(
                    not doc.company or not doc.skills for doc in documents
                ):
                    raise StorageError(422, "invalid_vacancy", "Specify company and skills")
            elif remove:
                if remove not in previous:
                    raise StorageError(404, "not_found", "Document not found")
                documents = [doc for key, doc in previous.items() if key != remove]
            unchanged = [doc.key for doc in documents if previous.get(doc.key) == doc]
            self.conn.execute(
                text("""DELETE FROM knowledge_documents
                WHERE workspace_id=:space AND collection_id=:uid
                AND NOT (key=ANY(CAST(:keep AS text[])))"""),
                {**params, "keep": unchanged},
            )
            self.conn.execute(
                text("""UPDATE collections SET revision=:rev
                WHERE workspace_id=:space AND id=:uid"""),
                params,
            )
            self.conn.execute(
                text("""INSERT INTO collection_revisions
                (workspace_id,collection_id,revision,action) VALUES (:space,:uid,:rev,:action)"""),
                params,
            )
            if action == "revoke":
                self.conn.execute(
                    text("""DELETE FROM collection_grants
                    WHERE workspace_id=:space AND collection_id=:uid"""),
                    params,
                )
            for doc in documents:
                if doc.key not in unchanged:
                    self.index(params, doc)
            return {"id": uid, "revision": params["rev"], "count": len(documents)}

        return self.store.once(f"kb:{action}:{uid}:{remove or ''}", body, apply)

    def index(self, params: Document, doc: Record) -> None:
        row = {
            **params,
            "key": doc.key,
            "title": doc.title,
            "company": doc.company or "",
            "body": doc.body,
            "skills": Jsonb(doc.skills),
        }
        self.conn.execute(
            text("""INSERT INTO knowledge_documents
            (workspace_id,collection_id,revision,key,title,company,body,skills)
            VALUES (:space,:uid,:rev,:key,:title,:company,:body,:skills)"""),
            row,
        )
        metadata = " ".join([doc.title, doc.company or "", *doc.skills])
        parts = []
        for i, excerpt in enumerate(chunks(doc.body)):
            words = tokens(f"{metadata} {excerpt}")
            parts.append(
                {
                    **params,
                    "key": doc.key,
                    "part": i,
                    "excerpt": excerpt,
                    "terms": " ".join(words),
                    "embedding": vector(words),
                }
            )
        self.conn.execute(
            text("""INSERT INTO knowledge_chunks
            (workspace_id,collection_id,revision,key,part,excerpt,terms,embedding)
            VALUES (:space,:uid,:rev,:key,:part,:excerpt,to_tsvector('simple',:terms),
                    CAST(:embedding AS vector))"""),
            parts,
        )

    def citation(self, uid: UUID, revision: int, key: str, part: int) -> Document:
        self.access(uid)
        return self.store.one(
            """SELECT d.title,d.company,d.skills,k.key,k.part,k.revision,
            k.collection_id,k.excerpt FROM knowledge_chunks k JOIN knowledge_documents d
            USING(workspace_id,collection_id,revision,key)
            WHERE k.workspace_id=:space AND k.collection_id=:uid AND k.revision=:rev
            AND k.key=:key AND k.part=:part""",
            uid=uid,
            rev=revision,
            key=key,
            part=part,
        )

    def search(
        self, uid: UUID, query: str, limit: int, *, hybrid: bool = True, vacancies: bool = False
    ) -> list[Document]:
        current = self.access(uid)
        if vacancies and current["kind"] != "vacancies":
            raise StorageError(422, "wrong_collection", "Select a vacancy collection")
        words = list(dict.fromkeys(tokens(query)))
        if not words:
            raise StorageError(422, "empty_query", "Enter a search term")
        terms = " | ".join(f"'{word}'" for word in words)
        rows = self.conn.execute(
            text("""
            WITH scoped AS MATERIALIZED (
                SELECT k.*,d.title,d.company,d.skills,d.body FROM knowledge_chunks k
                JOIN knowledge_documents d USING(workspace_id,collection_id,revision,key)
                WHERE k.workspace_id=:space AND k.collection_id=:uid
            )
            SELECT key,title,company,skills,body,revision,part,excerpt,
                ts_rank_cd(terms,to_tsquery('simple',:terms),32) AS lexical,
                CASE WHEN :hybrid THEN 1-(embedding <=> CAST(:embedding AS vector))
                    ELSE 0 END AS similarity
            FROM scoped ORDER BY key,part"""),
            dict(
                space=self.space,
                uid=uid,
                terms=terms,
                hybrid=hybrid,
                embedding=vector(words),
            ),
        ).mappings()
        concepts = {ALIASES.get(w, w) for w in words}
        best: dict[str, Document] = {}
        for row in rows:
            evidence = " ".join([row["title"], row["company"], *row["skills"], row["excerpt"]])
            if not any(ALIASES.get(w, w) in concepts for w in tokens(evidence)):
                continue
            similarity = row["similarity"]
            score = row["lexical"] + (0.5 * similarity if 0 < similarity <= 1.00001 else 0)
            key, part, rev = row["key"], row["part"], row["revision"]
            if score <= 0 or (key in best and best[key]["score"] >= score):
                continue
            best[key] = {
                "key": key,
                "title": row["title"],
                "company": row["company"],
                "skills": row["skills"],
                "score": score,
                "citation": {
                    "collection_id": uid,
                    "revision": rev,
                    "key": key,
                    "part": part,
                    "excerpt": row["excerpt"],
                    "url": f"/api/v1/collections/{uid}/citations/{rev}/{key}/{part}",
                },
            }
            if vacancies:
                best[key]["body"] = row["body"]
        return sorted(best.values(), key=lambda hit: -hit["score"])[:limit]
