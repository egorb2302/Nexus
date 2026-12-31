from copy import deepcopy

import pytest
from pydantic import ValidationError

from nexus.career import Profile, monitor
from nexus.revisions import Document


def vacancy() -> Document:
    return {
        "key": "developer",
        "title": " Backend  Engineer ",
        "company": "Example",
        "body": "Build APIs. No Java experience needed.",
        "skills": [" Python ", "PYTHON", "JavaScript", "C++", "SQL"],
        "citation": {"collection": "jobs", "revision": 3, "chunk": 2},
    }


@pytest.mark.parametrize(
    "values",
    [
        {"skills": []},
        {"skills": ["Python", "  \t"]},
        {"skills": ["x" * 81]},
        {"skills": ["x"] * 51},
        {"skills": ["x"], "role": "\n"},
        {"skills": ["x"], "role": "x" * 161},
        {"skills": ["x"], "send": True},
        {"skills": [1]},
    ],
)
def test_invalid_profile(values: Document) -> None:
    with pytest.raises(ValidationError):
        Profile.model_validate(values)


def test_draft_only_claims_explicit_matches() -> None:
    profile = Profile(skills=[" python", "Python", "C", "Java", "ＳＱＬ"], role=" Back\tend ")
    assert profile.skills == ["python", "C", "Java", "SQL"]
    assert profile.role == "Back end"
    hits = [vacancy()]
    original = deepcopy(hits)
    result = monitor(profile, hits)
    assert result == monitor(profile, hits)
    assert hits == original
    assert result["sent"] is False
    (job,) = result["vacancies"]
    assert job["matches"] == ["Python", "SQL"]
    assert job["gaps"] == ["JavaScript", "C++"]
    assert job["citation"] == hits[0]["citation"]
    assert "Backend Engineer role at Example" in job["draft"]
    assert "Python, SQL" in job["draft"]
    assert "Java" not in job["draft"] and "C++" not in job["draft"]


def test_keep_top_citation_and_distinct_openings_in_search_order() -> None:
    first = vacancy()
    duplicate = {
        **first,
        "key": "mirror",
        "company": " EXAMPLE ",
        "title": "backend engineer",
        "body": "build APIs.\nNo Java experience needed.",
        "skills": ["SQL", "python", "c++", "javascript"],
        "citation": {"collection": "jobs", "revision": 1},
    }
    other = {**first, "key": "another", "body": "Design payment systems."}
    hits = [first, duplicate, other, {**first, "citation": {"chunk": 3}}]
    result = monitor(Profile(skills=["Python"]), hits)
    assert result["duplicates"] == 2
    assert [job["key"] for job in result["vacancies"]] == ["developer", "another"]
    assert result["vacancies"][0]["citation"] == first["citation"]


def test_russian_skills_and_no_inferred_claims() -> None:
    hit = {
        **vacancy(),
        "title": "Аналитик",
        "body": "Отчёты и визуализация",
        "skills": ["Анализ данных", "SQL"],
    }
    profile = Profile(skills=["АНАЛИЗ   ДАННЫХ"])
    (job,) = monitor(profile, [hit])["vacancies"]
    assert job["matches"] == ["Анализ данных"]
    assert job["gaps"] == ["SQL"]
    assert "Здравствуйте" in job["draft"] and "Анализ данных" in job["draft"]
    role = Profile(skills=["Python"], role="Аналитик")
    (empty,) = monitor(role, [hit])["vacancies"]
    assert empty["matches"] == [] and empty["gaps"] == hit["skills"]
    assert "навыки" not in empty["draft"]
    assert monitor(profile, []) == {"vacancies": [], "duplicates": 0, "sent": False}


def test_technical_aliases_and_structured_skill_evidence() -> None:
    job = {**vacancy(), "skills": ["PostgreSQL", "Kubernetes", "C++"]}
    (result,) = monitor(Profile(skills=["Postgres", "K8s", "C"]), [job])["vacancies"]
    assert result["matches"] == ["PostgreSQL", "Kubernetes"]
    assert result["gaps"] == ["C++"]
    unrelated = {**vacancy(), "title": "Net Revenue Analyst", "skills": ["Excel"]}
    assert monitor(Profile(skills=[".NET"]), [unrelated])["vacancies"] == []
    assert monitor(Profile(skills=["Java"]), [vacancy()])["vacancies"] == []
