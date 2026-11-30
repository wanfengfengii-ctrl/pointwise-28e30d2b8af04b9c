from dataclasses import dataclass
from sqlite3 import Connection
from typing import Any


@dataclass(frozen=True)
class ContextLink:
    """A restricted quote (submission index) and its approved companion indices."""

    quote: int
    any_of: tuple[int, ...]


class ContextConflict(Exception):
    """A terminal context review is replayed with different relationships."""


class _Absent:
    """Sentinel distinguishing an omitted field from an explicit JSON null."""


ABSENT = _Absent()


def create_context_link_schema(db: Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS context_links (
        submission_number INTEGER NOT NULL REFERENCES submissions(number),
        link_order INTEGER NOT NULL,
        quote_position INTEGER NOT NULL,
        candidate_order INTEGER NOT NULL,
        candidate_position INTEGER NOT NULL,
        PRIMARY KEY (submission_number, link_order, candidate_order)
    )''')


def _is_index(value: object) -> bool:
    return type(value) is int and not isinstance(value, bool)


def validate_context_links(raw: list, segment_count: int) -> tuple[ContextLink, ...]:
    """Validate a context_links array against this submission's segments."""
    links: list[ContextLink] = []
    quotes: set[int] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError('each context link must be an object')
        quote = entry.get('quote')
        candidates = entry.get('any_of')
        if not _is_index(quote) or not 0 <= quote < segment_count:
            raise ValueError('context link quote must be a valid submission segment index')
        if quote in quotes:
            raise ValueError('each restricted quote may only be registered once')
        if not isinstance(candidates, list) or not candidates:
            raise ValueError('each context link needs a non-empty any_of candidate list')
        any_of: list[int] = []
        for candidate in candidates:
            if not _is_index(candidate) or not 0 <= candidate < segment_count:
                raise ValueError('context link candidates must be valid submission segment indices')
            if candidate not in any_of:
                any_of.append(candidate)
        quotes.add(quote)
        links.append(ContextLink(quote, tuple(any_of)))
    for link in links:
        forbidden = [candidate for candidate in link.any_of if candidate in quotes]
        if forbidden:
            raise ValueError('a companion passage cannot itself be registered as a restricted quote')
    return tuple(links)


def parse_context_links(raw: Any, segment_count: int) -> tuple[ContextLink, ...] | None:
    """Normalize a request: an omitted field or an empty list means ordinary.

    An explicit JSON null (or any non-array value) is a malformed field and is
    rejected rather than silently treated as an ordinary review.
    """
    if isinstance(raw, _Absent):
        return None
    if not isinstance(raw, list):
        raise ValueError('context_links must be an array')
    links = validate_context_links(raw, segment_count)
    return links or None


def store_context_links(db: Connection, submission_number: int,
                        links: tuple[ContextLink, ...]) -> None:
    rows = [
        (submission_number, link_order, link.quote, candidate_order, candidate)
        for link_order, link in enumerate(links)
        for candidate_order, candidate in enumerate(link.any_of)
    ]
    db.executemany('INSERT INTO context_links VALUES (?, ?, ?, ?, ?)', rows)


def load_context_links(db: Connection, submission_number: int) -> tuple[ContextLink, ...] | None:
    rows = db.execute('''SELECT link_order, quote_position, candidate_order, candidate_position
        FROM context_links WHERE submission_number = ?
        ORDER BY link_order, candidate_order''', (submission_number,)).fetchall()
    if not rows:
        return None
    links: dict[int, list[int]] = {}
    order: list[int] = []
    for _link_order, quote, _candidate_order, candidate in rows:
        if quote not in links:
            links[quote] = []
            order.append(quote)
        links[quote].append(candidate)
    return tuple(ContextLink(quote, tuple(links[quote])) for quote in order)
