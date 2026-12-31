import re
from typing import Annotated
from unicodedata import normalize

from pydantic import AfterValidator, Field, field_validator

from .contracts import Contract
from .retrieval import ALIASES, tokens
from .revisions import Document

TECHNOLOGIES = {"postgresql", "kubernetes", "javascript", "typescript", "python"}


def _skill_key(label: str) -> str:
    key = label.casefold()
    canonical = ALIASES.get(key)
    return canonical if canonical in TECHNOLOGIES and canonical is not None else key


def _clean(value: str) -> str:
    text = " ".join(normalize("NFKC", value).split())
    if not text or "\x00" in text:
        raise ValueError("Expected visible text")
    return text


def _skills(values: list[str]) -> dict[str, str]:
    unique: dict[str, str] = {}
    for value in values:
        skill = _clean(value)
        unique.setdefault(_skill_key(skill), skill)
    return unique


class Profile(Contract):
    skills: list[Annotated[str, AfterValidator(_clean), Field(max_length=80)]] = Field(
        min_length=1, max_length=50
    )
    role: Annotated[str, AfterValidator(_clean), Field(max_length=160)] | None = None

    @field_validator("skills")
    @classmethod
    def unique_skills(cls, values: list[str]) -> list[str]:
        return list(_skills(values).values())


def _draft(title: str, company: str, matches: list[str], body: str) -> str:
    skills = ", ".join(matches)
    if re.search("[А-Яа-яЁё]", title + body):
        intro = f"Здравствуйте! Меня интересует вакансия «{title}» в компании «{company}»."
        detail = f" Мои навыки для этой роли — {skills}." if skills else ""
        return f"{intro}{detail} Предлагаю обсудить задачи команды."
    intro = f"Hello! I am interested in the {title} role at {company}."
    detail = f" My relevant skills include {skills}." if skills else ""
    return f"{intro}{detail} I would welcome a conversation about the team's priorities."


def monitor(profile: Profile, hits: list[Document]) -> Document:
    known = set(_skills(profile.skills))
    role = {ALIASES.get(w, w) for w in tokens(profile.role or "")}
    duplicates = 0
    keys: set[str] = set()
    seen: set[tuple[str, str, str, frozenset[str]]] = set()
    vacancies: list[Document] = []
    for hit in hits:
        key = hit["key"]
        title = _clean(hit["title"])
        company = _clean(hit["company"])
        body = _clean(hit["body"])
        required = _skills(hit["skills"])
        if not known.intersection(required) and not (
            role and role.issubset({ALIASES.get(w, w) for w in tokens(title)})
        ):
            continue
        identity = company.casefold(), title.casefold(), body.casefold(), frozenset(required)
        if key in keys or identity in seen:
            duplicates += 1
            continue
        keys.add(key)
        seen.add(identity)
        matches = [skill for name, skill in required.items() if name in known]
        vacancies.append(
            {
                "key": key,
                "title": title,
                "company": company,
                "matches": matches,
                "gaps": [skill for name, skill in required.items() if name not in known],
                "draft": _draft(title, company, matches, body),
                "citation": hit["citation"],
            }
        )
    return {"vacancies": vacancies, "duplicates": duplicates, "sent": False}
