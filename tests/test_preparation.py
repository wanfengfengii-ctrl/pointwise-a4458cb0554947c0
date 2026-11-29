import struct

from radio.playout.store import RadioError
from tests.support import RadioTestCase, make_wave


class PreparationTests(RadioTestCase):
    def test_rundown_uses_exact_frames(self):
        for first_frames, expected_total in ((8000, 20000), (8001, 20001)):
            with self.subTest(first_frames=first_frames):
                assets = [self.upload(make_wave(count)) for count in (first_frames, 12000)]
                units = [{'unit_id': unit, 'asset_id': asset['asset_id']}
                         for unit, asset in zip(('A', 'B'), assets)]
                original = self.finalize(units, program=f'exact-{first_frames}')
                following = self.finalize(units, program=f'exact-{first_frames}')
                rundown = self.rundown(original, following)
                self.assertEqual([asset['frames'] for asset in assets], [first_frames, 12000])
                self.assertEqual([unit['start_frame'] for unit in original['units']], [0, first_frames])
                self.assertEqual(original['total_frames'], expected_total)
                self.assertEqual([item['start_frame'] for item in rundown['entries']], [0, expected_total])
                self.assertEqual(rundown['total_frames'], expected_total * 2)

    def test_unknown_revision_leaves_no_partial_rundown(self):
        _, _, _, revision = self.prepare()
        existing = self.rundown(revision)
        self.call('POST', '/rundowns', {'revision_ids': [revision['revision_id'], 'unknown']}, status=404)
        self.assertEqual(self.counts(self.director_db, 'rundowns', 'rundown_entries'), (1, 1))
        self.assertEqual(self.call('GET', f"/rundowns/{existing['rundown_id']}"), existing)

    def test_truncated_recording_is_not_catalogued(self):
        a_wav, b_wav = make_wave(8000), make_wave(12000, -240)
        a = self.upload(a_wav)
        truncated = b_wav[:-2]
        self.call('POST', '/assets', truncated, status=400)
        # Even if the outer length is adjusted, the inner chunk still promises the missing frame.
        matching_outer_length = truncated[:4] + struct.pack('<I', len(truncated) - 8) + truncated[8:]
        error = self.call('POST', '/assets', matching_outer_length, status=400)
        self.assertEqual(error['error'], 'truncated_wave_chunk')
        self.assertEqual(self.call('GET', '/assets'), [a])
        self.assertEqual(self.call('GET', a['wave_url']), a_wav)
        b = self.upload(b_wav)
        revision = self.finalize([{'unit_id': unit, 'asset_id': asset['asset_id']}
                                  for unit, asset in (('A', a), ('B', b))])
        self.assertEqual(revision['total_frames'], 20000)
        self.assertEqual(len(self.call('GET', '/assets')), 2)

    def test_rate_and_pcm_alignment_are_validated(self):
        wrong_rate = self.call('POST', '/assets', make_wave(4, rate=16000), status=400)
        self.assertEqual(wrong_rate['error'], 'wrong_sample_rate')
        wav = make_wave(2)
        # Declare three PCM bytes and leave the final byte in place as the required RIFF pad.
        unaligned = wav[:40] + struct.pack('<I', 3) + wav[44:]
        error = self.call('POST', '/assets', unaligned, status=400)
        self.assertEqual(error['error'], 'incomplete_pcm_frame')
        self.assertEqual(self.call('GET', '/assets'), [])

    def test_missing_asset_preserves_draft_bindings_and_old_dispatch(self):
        _, assets, units, old = self.prepare()
        rundown = self.rundown(old)
        url = '/programs/morning/draft'
        saved = self.call('GET', url)
        attempted = [{'unit_id': 'X', 'asset_id': assets[1]['asset_id']},
                     {'unit_id': 'Y', 'asset_id': 'missing'}]
        self.finalize(attempted, status=404)
        self.assertEqual(self.call('GET', url), saved)
        self.assertEqual(self.call('GET', f"/revisions/{old['revision_id']}"), old)
        self.assertEqual(self.counts(self.director_db, 'revisions', 'unit_bindings', 'revision_assets'), (1, 2, 2))
        airing = self.dispatch(rundown['entries'][0])['airing_id']
        self.assertEqual(self.advance(airing, 20000)['state'], 'completed')
        self.assertEqual([item['unit_id'] for item in self.airlog(airing)['actuals']], ['A', 'B'])
        later = self.finalize([{'unit_id': 'X', 'asset_id': units[0]['asset_id']}])
        self.assertEqual(later['units'][0]['asset_id'], assets[0]['asset_id'])

    def test_duplicate_units_conflict_and_legal_reorder_preserves_old_revision(self):
        _, assets, units, old = self.prepare()
        self.assertEqual(self.finalize([units[0], units[0]], status=409)['error'], 'duplicate_unit_id')
        change = dict(units[0], asset_id=assets[1]['asset_id'])
        self.assertEqual(self.finalize([change], status=409)['error'], 'unit_asset_conflict')
        self.call('PUT', '/programs/morning/draft', {'units': [change]}, status=409)
        self.assertEqual(self.call('GET', '/programs/morning/draft')['units'], units)
        reordered = self.finalize(list(reversed(units)))
        self.assertNotEqual(reordered['revision_id'], old['revision_id'])
        self.assertEqual(self.call('GET', f"/revisions/{old['revision_id']}"), old)
        loaded = self.call('GET', f"/revisions/{reordered['revision_id']}")
        self.assertEqual([item['unit_id'] for item in loaded['units']], ['B', 'A'])
        self.assertEqual(self.call('GET', '/programs/morning/draft')['units'], list(reversed(units)))

    def test_retention_keeps_old_revision_material(self):
        _, assets, _, old = self.prepare()
        unused = self.upload(make_wave(8))
        app = self.director.server.app
        with self.assertRaises(RadioError) as pinned:
            with app.transaction(write=True) as db:
                app.catalog.delete_unreferenced(db, assets[0]['asset_id'])
        self.assertEqual((pinned.exception.status, pinned.exception.code), (409, 'asset_pinned'))
        with app.transaction(write=True) as db:
            app.catalog.delete_unreferenced(db, unused['asset_id'])
        self.call('GET', unused['wave_url'], status=404)
        airing = self.dispatch(self.rundown(old)['entries'][0])['airing_id']
        self.advance(airing, 20000)
        self.assertEqual(self.replay(airing, 0)['asset_id'], assets[0]['asset_id'])
