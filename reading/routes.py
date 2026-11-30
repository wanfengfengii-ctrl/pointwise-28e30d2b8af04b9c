from sqlite3 import Connection

from contributions.intervals import Window, overlaps
from publication.assemble import PublishedPassage
from publication.editions import Edition
from reading.cards import EditionContext, build_context_card, load_edition_context
from reading.citations import render_citation
from reading.editions import LoadedEdition, read_current_edition, read_fixed_edition
from reading.windows import parse_read_window

# 统一口径：按时码优先保留较早命中的受限引句。
CARD_POLICY = 'chronological'


def _segment(item: PublishedPassage) -> dict:
    return {
        'position': item.position,
        'passage_id': f'G{item.passage_number}',
        'text_id': f'X{item.text_number}',
        'start_ms': item.window.start_ms,
        'end_ms': item.window.end_ms,
        'text': item.text,
        'citation': render_citation(item.citation),
    }


def _base(edition: Edition) -> dict:
    return {
        'edition_id': edition.edition_id,
        'proof_id': edition.proof_id,
        'manuscript_id': edition.manuscript_id,
        'recording_id': edition.recording_id,
        'start_ms': edition.window.start_ms,
        'end_ms': edition.window.end_ms,
    }


def _render_ordinary(loaded: LoadedEdition, window: Window | None) -> dict:
    items = tuple(item for item in loaded.edition.passages
                  if window is None or overlaps(item.window, window))
    body = _base(loaded.edition)
    body['segments'] = [_segment(item) for item in items]
    body['text'] = '\n'.join(item.text for item in items)
    return body


def _render_context(loaded: LoadedEdition, context: EditionContext,
                    window: Window | None) -> dict:
    card = build_context_card(loaded.edition.passages, context, window, CARD_POLICY)
    body = _base(loaded.edition)
    body['segments'] = [_segment(item) for item in card.passages]
    body['text'] = '\n'.join(item.text for item in card.passages)
    body['policy'] = CARD_POLICY
    body['added'] = card.added
    body['held'] = list(card.held)
    return body


def _render_loaded(db: Connection, loaded: LoadedEdition, query: dict[str, list[str]]) -> dict:
    window = parse_read_window(query)
    context = load_edition_context(db, loaded.proof)
    if context is None:
        return _render_ordinary(loaded, window)
    return _render_context(loaded, context, window)


def get_current_reading(db: Connection, query: dict[str, list[str]]) -> dict:
    return _render_loaded(db, read_current_edition(db), query)


def get_fixed_reading(db: Connection, edition_id: str, query: dict[str, list[str]]) -> dict:
    return _render_loaded(db, read_fixed_edition(db, edition_id), query)
