from tests.support import RadioTestCase


class PersistenceTests(RadioTestCase):
    def test_reinitialize_preserves_edited_draft_and_old_broadcast_entry(self):
        _, assets, units, old = self.prepare()
        rundown = self.rundown(old)
        reordered = list(reversed(units))
        new = self.finalize(reordered)
        self.call('PUT', '/programs/morning/draft', {'units': reordered[:1]})
        for _ in range(2):
            self.restart_director()
        self.assertEqual(self.call('GET', '/programs/morning/draft')['units'], reordered[:1])
        self.assertEqual(self.call('GET', f"/revisions/{old['revision_id']}"), old)
        self.assertEqual(self.call('GET', f"/revisions/{new['revision_id']}"), new)
        self.assertEqual(self.call('GET', f"/rundowns/{rundown['rundown_id']}"), rundown)
        receipt = self.dispatch(rundown['entries'][0])
        self.assertEqual(receipt['revision_id'], old['revision_id'])
        self.advance(receipt['airing_id'], 20000)
        self.assertEqual([unit['asset_id'] for unit in self.airlog(receipt['airing_id'])['actuals']],
                         [asset['asset_id'] for asset in assets])

    def test_reopen_both_libraries_preserves_index_and_original_wav(self):
        wavs, assets, _, revision = self.prepare()
        entry = self.rundown(revision)['entries'][0]
        receipt = self.dispatch(entry)
        airing = receipt['airing_id']
        self.advance(airing, 20000)
        published = self.airlog(airing)
        old_location = self.replay(airing, 8000)
        self.assertEqual((old_location['asset_id'], old_location['asset_frame']), (assets[1]['asset_id'], 0))
        self.restart_both()
        self.assertEqual(self.call('GET', f"/revisions/{revision['revision_id']}"), revision)
        self.assertEqual(self.dispatch(entry), receipt)
        self.assertEqual(self.airlog(airing), published)
        self.assertEqual(self.replay(airing, 8000), old_location)
        self.assertEqual(self.call('GET', old_location['wave_url']), wavs[1])
        self.assertEqual(self.counts(self.director_db, 'replay_indexes'), (1,))
        self.assertEqual(self.counts(self.playout_db, 'airings', 'airing_assets', 'actual_units'), (1, 2, 2))

    def test_playout_restart_preserves_started_unit_and_stop_intent(self):
        _, _, _, revision = self.prepare()
        airing = self.dispatch(self.rundown(revision)['entries'][0])['airing_id']
        self.advance(airing, 1000)
        self.stop(airing)
        before = self.airlog(airing)
        self.restart_both()
        self.assertEqual(self.airlog(airing), before)
        ended = self.advance(airing, 7000)
        self.assertEqual((ended['state'], ended['frame']), ('stopped', 8000))
        self.assertEqual([(e['kind'], e['unit_id']) for e in ended['events']], [('finish', 'A')])
        self.assertEqual(self.airlog(airing)['closeout']['unplayed_units'], ['B'])
