from unittest import TestCase

from contributions.intervals import Window
from contributions.lookup import SourceCitation
from publication.assemble import PublishedPassage
from reading.cards import EditionContext, build_context_card


def passage(position, start, text):
    citation = SourceCitation(f'T{position}', 'R', f'src{position}', Window(start, start + 1000))
    return PublishedPassage(position, 100 + position, 200 + position,
                            Window(start, start + 1000), text, citation)


def five_passages():
    # Edition order by time: A(0), B(1), D(2), C(3), F(4).
    labels = 'ABDCF'
    return tuple(passage(index, 1000 * index, label)
                 for index, label in enumerate(labels))


class CountPolicyTests(TestCase):
    def setUp(self):
        self.passages = five_passages()
        # A->C(3), B->F(4), D->F(4), mirroring the five-segment trial.
        self.context = EditionContext({0: (3,), 1: (4,), 2: (4,)})
        self.window = Window(0, 3000)  # hits A(0), B(1), D(2)

    def test_chronological_keeps_earliest_quote(self):
        card = build_context_card(self.passages, self.context, self.window,
                                  'chronological')
        self.assertEqual(card.added, 3)
        self.assertEqual(tuple(card.held), (1, 2))
        self.assertEqual([item.position for item in card.passages], [0, 3])

    def test_count_maximizes_visible_restricted_quotes(self):
        card = build_context_card(self.passages, self.context, self.window, 'count')
        # F unlocks both B and D (two quotes) versus C unlocking only A (one).
        self.assertEqual(card.added, 4)
        self.assertEqual(tuple(card.held), (0,))
        self.assertEqual([item.position for item in card.passages], [1, 2, 4])

    def test_no_supplement_when_window_is_self_sufficient(self):
        # Every restricted quote has an in-window companion: B->A style links.
        context = EditionContext({1: (0,), 2: (3,)})
        window = Window(0, 4000)  # A(0),B(1),D(2),C(3) in; F(4) out
        card = build_context_card(self.passages, context, window, 'chronological')
        self.assertIsNone(card.added)
        self.assertEqual(tuple(card.held), ())
        self.assertEqual([item.position for item in card.passages], [0, 1, 2, 3])

    def test_tie_on_supplement_chooses_earliest_time_code(self):
        # Two outside companions unlock the same single quote; earliest wins.
        context = EditionContext({0: (3, 4)})  # A may read with C(3) or F(4)
        card = build_context_card(self.passages, context, Window(0, 1000),
                                  'chronological')
        self.assertEqual(card.added, 3)
        self.assertEqual(tuple(card.held), ())

    def test_redundant_supplement_leaves_slot_empty(self):
        # A already unlocks through in-window C; adding F changes nothing visible,
        # so the supplement slot must stay empty under both policies. B and D are
        # ordinary (unrestricted) in-window passages here, hence always shown.
        context = EditionContext({0: (3, 4)})  # A may read with C(3) or F(4)
        window = Window(0, 4000)  # C(3) is in-window, F(4) outside
        for policy in ('chronological', 'count'):
            with self.subTest(policy=policy):
                card = build_context_card(self.passages, context, window, policy)
                self.assertIsNone(card.added)
                self.assertEqual(tuple(card.held), ())
                self.assertEqual([item.position for item in card.passages],
                                 [0, 1, 2, 3])


class FullAndEmptyCardTests(TestCase):
    def setUp(self):
        self.passages = five_passages()
        self.context = EditionContext({0: (3,), 1: (4,), 2: (4,)})

    def test_full_window_returns_everything_no_supplement(self):
        card = build_context_card(self.passages, self.context, None, 'chronological')
        self.assertIsNone(card.added)
        self.assertEqual(card.held, ())
        self.assertEqual(len(card.passages), 5)

    def test_no_hits_returns_empty_card(self):
        card = build_context_card(self.passages, self.context,
                                  Window(5000, 5001), 'chronological')
        self.assertEqual(card.passages, ())
        self.assertEqual(card.held, ())
        self.assertIsNone(card.added)

    def test_no_restricted_hits_keeps_plain_passages(self):
        # Window only covers C (position 3), a non-restricted companion.
        card = build_context_card(self.passages, self.context,
                                  Window(3000, 3500), 'chronological')
        self.assertIsNone(card.added)
        self.assertEqual(card.held, ())
        self.assertEqual([item.position for item in card.passages], [3])
