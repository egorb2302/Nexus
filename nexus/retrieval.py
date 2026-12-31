import hashlib
import json
import re
import unicodedata
from collections.abc import Iterator

GROUPS = (
    "postgresql postgres постгрес",
    "database databases db субд базы база",
    "developer engineer programmer разработчик инженер программист",
    "testing tests test qa тестирование тесты тестировщик",
    "analytics analyst аналитика аналитик",
    "kubernetes k8s кубернетес",
    "javascript js джаваскрипт",
    "typescript ts тайпскрипт",
    "python питон пайтон",
    "remote удаленно удаленка удалённо",
    "security безопасность",
    "observability monitoring мониторинг наблюдаемость",
    "documentation docs документация",
    "design designer дизайн дизайнер",
    "release deployment деплой релиз",
    "backup backups бэкап резервирование",
    "containers container контейнеры контейнер",
)
ALIASES = {word: group.split()[0] for group in GROUPS for word in group.split()}


def tokens(value: str) -> list[str]:
    return re.findall(r"\.net\b|\w+(?:\+\+|#)?", unicodedata.normalize("NFKC", value).casefold())


def vector(words: list[str]) -> str:
    values = [0] * 384
    for word in {ALIASES.get(item, item) for item in words}:
        code = hashlib.blake2s(word.encode(), digest_size=8).digest()
        for offset in range(0, 8, 2):
            index = int.from_bytes(code[offset : offset + 2], "big")
            values[index % len(values)] += 1 if index < 32768 else -1
    return json.dumps(values)


def chunks(body: str) -> Iterator[str]:
    start = 0
    while start < len(body):
        end = min(start + 640, len(body))
        if end < len(body):
            space = body.rfind(" ", start + 480, end)
            if space > start:
                end = space
        yield body[start:end]
        if end == len(body):
            break
        start = end - 80
