from dataclasses import dataclass
from sqlite3 import Connection

from publication.current import get_current_edition_id
from publication.editions import Edition, get_edition
from review.proofs import Proof, get_proof_by_number


@dataclass(frozen=True)
class LoadedEdition:
    edition: Edition
    proof: Proof


def read_current_edition(db: Connection) -> LoadedEdition:
    edition_id = get_current_edition_id(db)
    if edition_id is None:
        raise KeyError('no edition has been published')
    return read_fixed_edition(db, edition_id)


def read_fixed_edition(db: Connection, edition_id: str) -> LoadedEdition:
    edition = get_edition(db, edition_id)
    if edition is None:
        raise KeyError(f'unknown edition {edition_id}')
    proof = get_proof_by_number(db, edition.proof_number)
    return LoadedEdition(edition, proof)
