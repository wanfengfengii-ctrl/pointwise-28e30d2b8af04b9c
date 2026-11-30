from dataclasses import dataclass
from sqlite3 import Connection

from editing.submission import set_submission_status
from review.context_links import (
    ABSENT,
    ContextConflict,
    ContextLink,
    load_context_links,
    parse_context_links,
    store_context_links,
)
from review.coverage import CoverageError, check_coverage
from review.proofs import freeze_proof
from review.provenance import ProvenanceError, verify_provenance
from review.queue import load_review_packet


@dataclass(frozen=True)
class ReviewDecision:
    submission_id: str
    status: str
    reason: str | None
    code: str | None
    proof_id: str | None
    context_links: tuple[ContextLink, ...] | None = None

    @property
    def http_status(self) -> int:
        return 422 if self.code is not None else 200


def create_review_decision_schema(db: Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS review_decisions (
        submission_number INTEGER PRIMARY KEY REFERENCES submissions(number),
        reason TEXT,
        code TEXT,
        proof_number INTEGER REFERENCES proofs(number)
    )''')


def decision_to_dict(decision: ReviewDecision) -> dict:
    body = {
        'submission_id': decision.submission_id,
        'status': decision.status,
        'reason': decision.reason,
        'code': decision.code,
        'proof_id': decision.proof_id,
    }
    if decision.context_links is not None:
        body['context_links'] = [
            {'quote': link.quote, 'any_of': list(link.any_of)}
            for link in decision.context_links
        ]
    return body


def review_submission(db: Connection, submission_id: str, action: str,
                      reason: str | None = None,
                      raw_context_links: object = ABSENT) -> ReviewDecision:
    if action not in ('approve', 'return'):
        raise ValueError('decision must be approve or return')
    if action == 'return' and not isinstance(reason, str):
        raise ValueError('a return decision requires a reason')
    packet = load_review_packet(db, submission_id)
    submission = packet.submission
    requested_links = parse_context_links(raw_context_links, len(packet.texts))
    if action == 'return' and requested_links is not None:
        raise ValueError('context_links only apply to an approve decision')
    recorded = db.execute('''SELECT reason, code, 'P' || proof_number FROM review_decisions
        WHERE submission_number = ?''', (submission.number,)).fetchone()
    if recorded is not None:
        stored_links = load_context_links(db, submission.number)
        if (stored_links is None) != (requested_links is None) or (
                stored_links is not None and not _same_links(stored_links, requested_links)):
            raise ContextConflict('the terminal review already has different context relationships')
        return ReviewDecision(submission_id, submission.status, *recorded, stored_links)

    proof_number = None
    code = None
    approved_links: tuple[ContextLink, ...] | None = None
    if action == 'approve':
        reason = None
        try:
            check_coverage(packet.manuscript.window, (item.window for item in packet.texts))
            citations = verify_provenance(db, packet)
        except CoverageError as error:
            code, reason = 'coverage', str(error)
        except ProvenanceError as error:
            code, reason = 'provenance', str(error)
        else:
            proof_number = freeze_proof(db, packet, citations)
            if requested_links is not None:
                store_context_links(db, submission.number, requested_links)
                approved_links = requested_links

    status = 'returned' if proof_number is None else 'approved'
    db.execute('INSERT INTO review_decisions VALUES (?, ?, ?, ?)',
               (submission.number, reason, code, proof_number))
    set_submission_status(db, submission.number, status)
    proof_id = None if proof_number is None else f'P{proof_number}'
    return ReviewDecision(submission_id, status, reason, code, proof_id, approved_links)


def _same_links(left: tuple[ContextLink, ...], right: tuple[ContextLink, ...] | None) -> bool:
    if right is None:
        return False
    return ({link.quote: set(link.any_of) for link in left}
            == {link.quote: set(link.any_of) for link in right})
