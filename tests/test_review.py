from tests.support import RadioTestCase


class ReviewTests(RadioTestCase):
    def test_replay_resolves_half_open_frames_to_actual_originals(self):
        wavs, assets, _, revision = self.prepare()
        airing = self.dispatch(self.rundown(revision)['entries'][0])['airing_id']
        completed = self.advance(airing, 20000)
        self.assertEqual(completed['state'], 'completed')
        log = self.airlog(airing)
        self.assertEqual([(u['sequence'], u['start_frame'], u['end_frame']) for u in log['actuals']],
                         [(0, 0, 8000), (1, 8000, 20000)])
        self.assertEqual(log['closeout']['final_frame'], 20000)
        self.assertEqual(log['closeout']['unplayed_units'], [])
        for frame, source, unit, offset in ((7999, 0, 'A', 7999), (8000, 1, 'B', 0), (19999, 1, 'B', 11999)):
            with self.subTest(frame=frame):
                resolved = self.replay(airing, frame)
                self.assertEqual((resolved['unit_id'], resolved['asset_frame']), (unit, offset))
                self.assertEqual(resolved['revision_id'], revision['revision_id'])
                self.assertEqual(resolved['asset_id'], assets[source]['asset_id'])
                self.assertEqual(self.call('GET', resolved['wave_url']), wavs[source])
        self.replay(airing, 20000, status=404)
        self.replay(airing, -1, status=404)
        self.replay(airing, '1.1', status=400)
        self.replay('unknown', 0, status=404)
        self.call('GET', '/airings/unknown/airlog', status=404)
        self.assertEqual(self.counts(self.director_db, 'replay_indexes'), (1,))

    def test_live_airlog_shows_started_event_but_cannot_publish_replay(self):
        _, _, _, revision = self.prepare()
        airing = self.dispatch(self.rundown(revision)['entries'][0])['airing_id']
        self.advance(airing, 1000)
        log = self.airlog(airing)
        self.assertEqual((log['state'], log['closeout']), ('playing', None))
        self.assertEqual([(u['unit_id'], u['start_frame'], u['end_frame']) for u in log['actuals']],
                         [('A', 0, None)])
        self.assertEqual(self.replay(airing, 0, status=409)['error'], 'airing_in_progress')
        self.assertEqual(self.counts(self.director_db, 'replay_indexes'), (0,))

    def test_stop_leaves_planned_tail_outside_replay_index(self):
        wavs, assets, _, revision = self.prepare()
        airing = self.dispatch(self.rundown(revision)['entries'][0])['airing_id']
        self.advance(airing, 1000)
        self.stop(airing)
        self.advance(airing, 20000)
        log = self.airlog(airing)
        self.assertEqual(log['state'], 'stopped')
        self.assertEqual(log['closeout']['final_frame'], 8000)
        self.assertEqual(log['closeout']['unplayed_units'], ['B'])
        self.assertEqual([(u['unit_id'], u['revision_id'], u['start_frame'], u['end_frame'])
                          for u in log['actuals']], [('A', revision['revision_id'], 0, 8000)])
        last = self.replay(airing, 7999)
        self.assertEqual((last['unit_id'], last['asset_id'], last['asset_frame']), ('A', assets[0]['asset_id'], 7999))
        self.assertEqual(self.call('GET', last['wave_url']), wavs[0])
        for frame in (8000, 9000, 19999):
            self.assertEqual(self.replay(airing, frame, status=404)['error'], 'replay_frame_not_found')
