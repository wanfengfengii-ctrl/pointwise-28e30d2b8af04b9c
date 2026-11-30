from dataclasses import dataclass
from sqlite3 import Connection

from contributions.intervals import Window, overlaps
from publication.assemble import PublishedPassage
from review.context_links import load_context_links
from review.proofs import Proof


@dataclass(frozen=True)
class ContextCard:
    passages: tuple[PublishedPassage, ...]
    added: int | None
    held: tuple[int, ...]


@dataclass(frozen=True)
class EditionContext:
    restricted: dict[int, tuple[int, ...]]


def load_edition_context(db: Connection, proof: Proof) -> EditionContext | None:
    """Load approved links, translating submission indices into edition positions."""
    links = load_context_links(db, proof.submission_number)
    if links is None:
        return None
    # Context link indices address the submission segment order. Map each index
    # to its frozen text number, then to the edition position (re-sorted by time).
    rows = db.execute('''SELECT position, number FROM submitted_texts
        WHERE submission_number = ? ORDER BY position''',
                      (proof.submission_number,)).fetchall()
    submission_to_text = {position: text_number for position, text_number in rows}
    text_to_edition = {passage.text_number: passage.position
                       for passage in _edition_passages(proof)}

    def to_edition(index: int) -> int:
        return text_to_edition[submission_to_text[index]]

    mapped = {
        to_edition(link.quote): tuple(to_edition(index) for index in link.any_of)
        for link in links
    }
    return EditionContext(mapped)


def _edition_passages(proof: Proof) -> tuple[PublishedPassage, ...]:
    # Mirror publication.assemble.assemble_passages without importing the write-side module.
    ordered = sorted(proof.passages, key=lambda item: item.window.start_ms)
    return tuple(
        PublishedPassage(position, item.text_number, item.passage_number,
                         item.window, item.text, item.citation)
        for position, item in enumerate(ordered)
    )


def _chronological_key(hit_quotes: tuple[PublishedPassage, ...],
                       visible: set[int], added: int | None) -> tuple:
    # Compare the earliest differing restricted quote, preferring the card that
    # keeps it visible; among equal cards one without a supplement wins, and the
    # remaining ties take the supplement with the earliest time code (position).
    visibility = tuple(1 if item.position in visible else 0 for item in hit_quotes)
    no_supplement = 1 if added is None else 0
    return (visibility, no_supplement, -(added if added is not None else 0))


def _count_key(hit_quotes: tuple[PublishedPassage, ...],
               visible: set[int], added: int | None) -> tuple:
    return (sum(1 for item in hit_quotes if item.position in visible),
            _chronological_key(hit_quotes, visible, added))


def build_context_card(passages: tuple[PublishedPassage, ...],
                       context: EditionContext,
                       window: Window | None,
                       policy: str) -> ContextCard:
    """Pick the passages to display for a context-card edition."""
    if window is None:
        return ContextCard(passages, None, ())

    hits = tuple(item for item in passages if overlaps(item.window, window))
    restricted_positions = set(context.restricted)
    hit_quotes = tuple(item for item in hits if item.position in restricted_positions)
    if not hit_quotes:
        return ContextCard(hits, None, ())

    by_position = {item.position: item for item in passages}
    outside = {item.position: item for item in passages
               if item.position not in restricted_positions and not overlaps(item.window, window)}

    def visible_with(added: int | None) -> set[int]:
        # In-window passages that are not restricted quotes are always shown and
        # can act as companions; a restricted quote only joins via this closure.
        shown = {item.position for item in hits
                 if item.position not in restricted_positions}
        if added is not None:
            shown.add(added)
        changed = True
        while changed:
            changed = False
            for quote in hit_quotes:
                if quote.position in shown:
                    continue
                if any(candidate in shown for candidate in context.restricted[quote.position]):
                    shown.add(quote.position)
                    changed = True
        return shown

    options: list[tuple[int | None, set[int]]] = [(None, visible_with(None))]
    candidate_positions = sorted(
        candidate
        for quote in hit_quotes
        for candidate in context.restricted[quote.position]
        if candidate in outside
    )
    for added in candidate_positions:
        options.append((added, visible_with(added)))

    key = _chronological_key if policy == 'chronological' else _count_key
    best_added, best_visible = max(
        options, key=lambda option: key(hit_quotes, option[1], option[0])
    )
    visible_in_window = tuple(
        item for item in hits
        if item.position not in restricted_positions or item.position in best_visible
    )
    held = tuple(
        item.position for item in hit_quotes if item.position not in best_visible
    )
    displayed = list(visible_in_window)
    if best_added is not None:
        displayed.append(by_position[best_added])
    return ContextCard(tuple(displayed), best_added, held)
