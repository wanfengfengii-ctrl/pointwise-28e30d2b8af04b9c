from tests.support import ArchiveTestCase, segment


def five_segment_setup(archive_test):
    archive_test.post('/recordings', {'recording_id': 'R', 'duration_ms': 5000})
    archive_test.post('/manuscripts', {'manuscript_id': 'M', 'recording_id': 'R',
                                       'start_ms': 0, 'end_ms': 5000})
    labels = 'ABDCF'
    segments = {}
    for index, label in enumerate(labels):
        seg = segment(1000 * index, 1000 * (index + 1), f'T{label}', label)
        archive_test.post('/transcripts', dict(seg, recording_id='R',
                                               contribution_id=f'source-{label}'))
        segments[label] = seg
    return segments


def submit_fdcba(test_case, segments):
    return test_case.submit(*(segments[label] for label in 'FDCBA'))


FIRST_LINKS = [{'quote': 4, 'any_of': [2]},
               {'quote': 3, 'any_of': [0]},
               {'quote': 1, 'any_of': [0]}]


class ContextLinkValidationTests(ArchiveTestCase):
    def setUp(self):
        super().setUp()
        self.segments = five_segment_setup(self)
        self.submission = submit_fdcba(self, self.segments)
        self.path = f'/submissions/{self.submission}/review'

    def review_links(self, links, status=200, **extra):
        body = {'decision': 'approve', 'context_links': links, **extra}
        return self.post(self.path, body, status)

    def test_companion_cannot_be_a_restricted_quote(self):
        invalid = [{'quote': 4, 'any_of': [1]}, FIRST_LINKS[2]]
        result = self.review_links(invalid, 422)
        self.assertIn('companion', result['error'])
        self.assertEqual(self.sql('SELECT status FROM submissions'), [('pending',)])
        self.assertEqual(self.sql('SELECT count(*) FROM context_links'), [(0,)])
        self.assertEqual(self.sql('SELECT count(*) FROM proofs'), [(0,)])

    def test_quote_out_of_range(self):
        self.review_links([{'quote': 5, 'any_of': [0]}], 422)
        self.review_links([{'quote': -1, 'any_of': [0]}], 422)
        self.review_links([{'quote': 0, 'any_of': [99]}], 422)
        self.review_links([{'quote': '0', 'any_of': [0]}], 422)
        self.review_links([{'quote': 0, 'any_of': [True]}], 422)
        self.assertEqual(self.sql('SELECT status FROM submissions'), [('pending',)])

    def test_duplicate_quote_and_empty_candidates(self):
        self.review_links([{'quote': 1, 'any_of': [0]},
                           {'quote': 1, 'any_of': [2]}], 422)
        self.review_links([{'quote': 1, 'any_of': []}], 422)
        self.review_links('not-a-list', 422)
        self.review_links([{'quote': 1}], 422)

    def test_empty_list_is_ordinary_review(self):
        result = self.review_links([])
        self.assertEqual(result['status'], 'approved')
        self.assertNotIn('context_links', result)
        self.assertEqual(self.sql('SELECT count(*) FROM context_links'), [(0,)])

    def test_explicit_null_and_wrong_type_are_rejected(self):
        self.post(self.path, {'decision': 'approve', 'context_links': None}, 422)
        self.post(self.path, {'decision': 'approve', 'context_links': 42}, 422)
        self.post(self.path, {'decision': 'approve', 'context_links': 'x'}, 422)
        self.assertEqual(self.sql('SELECT status FROM submissions'), [('pending',)])
        self.assertEqual(self.sql('SELECT count(*) FROM proofs'), [(0,)])

    def test_omitted_field_is_ordinary_review(self):
        result = self.post(self.path, {'decision': 'approve'})
        self.assertEqual(result['status'], 'approved')
        self.assertNotIn('context_links', result)

    def test_return_rejects_context_links(self):
        result = self.post(self.path, {'decision': 'return', 'reason': '退回',
                                       'context_links': FIRST_LINKS}, 422)
        self.assertEqual(self.sql('SELECT status FROM submissions'), [('pending',)])

    def test_valid_approval_stores_and_returns_links(self):
        result = self.review_links(FIRST_LINKS)
        self.assertEqual(result['status'], 'approved')
        self.assertEqual(result['context_links'], FIRST_LINKS)
        rows = self.sql('''SELECT quote_position, candidate_position FROM context_links
            ORDER BY link_order, candidate_order''')
        self.assertEqual(rows, [(4, 2), (3, 0), (1, 0)])


class ContextLinkReplayTests(ArchiveTestCase):
    def setUp(self):
        super().setUp()
        self.segments = five_segment_setup(self)
        self.submission = submit_fdcba(self, self.segments)
        self.path = f'/submissions/{self.submission}/review'

    def test_same_params_replay(self):
        first = self.post(self.path, {'decision': 'approve', 'context_links': FIRST_LINKS})
        replay = self.post(self.path, {'decision': 'approve', 'context_links': FIRST_LINKS})
        self.assertEqual(replay, first)

    def test_changed_links_conflict(self):
        self.post(self.path, {'decision': 'approve', 'context_links': FIRST_LINKS})
        next_links = [{'quote': 4, 'any_of': [2, 0]}, *FIRST_LINKS[1:]]
        self.post(self.path, {'decision': 'approve', 'context_links': next_links}, 409)

    def test_dropping_links_on_context_review_conflicts(self):
        self.post(self.path, {'decision': 'approve', 'context_links': FIRST_LINKS})
        self.post(self.path, {'decision': 'approve'}, 409)

    def test_adding_links_to_ordinary_terminal_conflicts(self):
        self.post(self.path, {'decision': 'approve'})
        self.post(self.path, {'decision': 'approve', 'context_links': FIRST_LINKS}, 409)

    def test_ordinary_replay_unchanged(self):
        first = self.post(self.path, {'decision': 'approve'})
        replay = self.post(self.path, {'decision': 'approve'})
        self.assertEqual(replay, first)
        self.assertNotIn('context_links', replay)


class ContextCardReadingTests(ArchiveTestCase):
    def setUp(self):
        super().setUp()
        self.segments = five_segment_setup(self)
        self.submission = submit_fdcba(self, self.segments)
        review = self.post(f'/submissions/{self.submission}/review',
                           {'decision': 'approve', 'context_links': FIRST_LINKS})
        self.proof = review['proof_id']
        self.edition = self.publish('L1', self.proof)['edition_id']

    def card(self, window=None):
        path = f'/editions/{self.edition}'
        if window is not None:
            path += f'?start_ms={window[0]}&end_ms={window[1]}'
        return self.get(path)

    def test_policy_is_chronological_and_fields_present(self):
        card = self.card((0, 3000))
        self.assertEqual(card['policy'], 'chronological')
        self.assertEqual(card['added'], 3)
        self.assertEqual(card['held'], [1, 2])
        positions = [(p['position'], p['text']) for p in card['segments']]
        self.assertEqual(positions, [(0, 'A'), (3, 'C')])
        self.assertEqual(card['text'], 'A\nC')

    def test_full_read_keeps_everything_without_supplement(self):
        card = self.card()
        self.assertIsNone(card['added'])
        self.assertEqual(card['held'], [])
        self.assertEqual([p['position'] for p in card['segments']], [0, 1, 2, 3, 4])
        self.assertEqual(card['text'], 'A\nB\nD\nC\nF')

    def test_no_restricted_hits_is_plain_window_card(self):
        # Only C (position 3), a non-restricted companion, is in this window.
        card = self.card((3000, 3500))
        self.assertIsNone(card['added'])
        self.assertEqual(card['held'], [])
        self.assertEqual([p['position'] for p in card['segments']], [3])

    def test_empty_hit_returns_empty_card_but_reports_policy(self):
        card = self.card((5000, 5001))
        self.assertEqual(card['segments'], [])
        self.assertEqual(card['held'], [])
        self.assertIsNone(card['added'])
        self.assertEqual(card['text'], '')
        self.assertEqual(card['policy'], 'chronological')

    def test_held_text_never_enters_segments_or_text(self):
        card = self.card((0, 3000))
        self.assertNotIn('B', card['text'])
        self.assertNotIn('D', card['text'])
        for part in card['segments']:
            self.assertNotIn(part['position'], card['held'])

    def test_in_window_companion_unlocks_without_supplement(self):
        # Submission order is F,D,C,B,A (indices 0..4). In edition positions the
        # restricted quotes D(2) and B(1) take in-window companions A(0) and C(3).
        submission = submit_fdcba(self, self.segments)
        in_window_links = [
            {'quote': 1, 'any_of': [4]},  # sub D -> sub A  (edition 2 -> 0)
            {'quote': 3, 'any_of': [2]},  # sub B -> sub C  (edition 1 -> 3)
        ]
        review = self.post(f'/submissions/{submission}/review',
                           {'decision': 'approve', 'context_links': in_window_links})
        edition = self.publish('L2', review['proof_id'])['edition_id']
        card = self.get(f'/editions/{edition}?start_ms=0&end_ms=4000')
        self.assertIsNone(card['added'])
        self.assertEqual(card['held'], [])
        self.assertEqual([p['position'] for p in card['segments']], [0, 1, 2, 3])

    def test_supplement_unlocks_two_quotes_chronological(self):
        # FIRST_LINKS in edition positions: A(0)->C(3), B(1)->F(4), D(2)->F(4).
        # Window [0,4000): C is in-window so A shows for free; B and D need F.
        # Adding F reveals B and D too, and beats holding them under both policies;
        # F (position 4) is the single outside supplement.
        card = self.card((0, 4000))
        self.assertEqual(card['added'], 4)
        self.assertEqual(card['held'], [])
        self.assertEqual([p['position'] for p in card['segments']], [0, 1, 2, 3, 4])
        self.assertEqual(card['text'], 'A\nB\nD\nC\nF')

    def test_held_quote_when_companion_is_outside_and_not_chosen(self):
        # B (edition 1) may only read with F (edition 4). In a narrow window that
        # also contains A's companion C, the chronological card keeps the earlier
        # quote A and holds B rather than spending the single supplement on F.
        submission = submit_fdcba(self, self.segments)
        links = [
            {'quote': 4, 'any_of': [2]},  # sub A -> sub C (edition 0 -> 3)
            {'quote': 3, 'any_of': [0]},  # sub B -> sub F (edition 1 -> 4)
        ]
        review = self.post(f'/submissions/{submission}/review',
                           {'decision': 'approve', 'context_links': links})
        edition = self.publish('L2', review['proof_id'])['edition_id']
        # Window [0,2000): hits A(0),B(1); both companions C(3),F(4) outside.
        card = self.get(f'/editions/{edition}?start_ms=0&end_ms=2000')
        # Chronological keeps the earliest differing quote A via C; B is held.
        self.assertEqual(card['added'], 3)
        self.assertEqual(card['held'], [1])
        self.assertEqual([p['position'] for p in card['segments']], [0, 3])
        self.assertEqual(card['text'], 'A\nC')

    def test_quote_with_any_companion_in_window_shows(self):
        # [0,1000): only A hits; its companion C (edition 3) is outside and is
        # added as the single supplement, so A is never held.
        card = self.card((0, 1000))
        self.assertEqual(card['added'], 3)
        self.assertEqual(card['held'], [])
        self.assertEqual([p['position'] for p in card['segments']], [0, 3])

    def test_fixed_edition_replay_keeps_card_basis(self):
        first = self.card((0, 3000))
        again = self.get(f'/editions/{self.edition}?start_ms=0&end_ms=3000')
        self.assertEqual(again, first)


class OrdinaryEditionContractTests(ArchiveTestCase):
    def test_ordinary_edition_has_no_context_fields(self):
        self.prepare()
        proof = self.approve(self.submit_full())
        self.publish('L1', proof)
        card = self.get('/editions/current')
        self.assertNotIn('policy', card)
        self.assertNotIn('added', card)
        self.assertNotIn('held', card)
