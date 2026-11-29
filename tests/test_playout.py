from dataclasses import replace

from radio.media.bundle import AssetBundle
from radio.playout.port import TransportUnavailable
from tests.support import RadioTestCase, make_wave


class PlayoutTests(RadioTestCase):
    def test_old_entry_delivers_exact_revision_after_edit(self):
        _, assets, units, old = self.prepare()
        rundown = self.rundown(old)
        entry = rundown['entries'][0]
        new = self.finalize(list(reversed(units)))
        self.assertNotEqual(old['revision_id'], new['revision_id'])
        receipt = self.dispatch(entry)
        self.assertEqual(receipt['revision_id'], old['revision_id'])
        self.assertEqual(self.call('GET', f"/rundowns/{rundown['rundown_id']}"), rundown)
        self.advance(receipt['airing_id'], 20000)
        log = self.airlog(receipt['airing_id'])
        self.assertEqual([(item['unit_id'], item['revision_id'], item['asset_id']) for item in log['actuals']],
                         [('A', old['revision_id'], assets[0]['asset_id']),
                          ('B', old['revision_id'], assets[1]['asset_id'])])

    def test_frame_budget_carries_across_unit_boundary(self):
        _, _, _, revision = self.prepare()
        airing = self.dispatch(self.rundown(revision)['entries'][0])['airing_id']
        first = self.advance(airing, 9000)
        self.assertEqual((first['state'], first['frame']), ('playing', 9000))
        self.assertEqual([(e['kind'], e['unit_id'], e['frame']) for e in first['events']],
                         [('start', 'A', 0), ('finish', 'A', 8000), ('start', 'B', 8000)])
        second = self.advance(airing, 11000)
        self.assertEqual((second['state'], second['frame']), ('completed', 20000))
        self.assertEqual([(e['kind'], e['unit_id'], e['frame']) for e in second['events']],
                         [('finish', 'B', 20000)])
        self.assertEqual(self.advance(airing, 1)['events'], [])
        self.assertEqual(self.replay(airing, 8000)['asset_frame'], 0)

    def test_empty_revisions_and_zero_frame_units(self):
        self.assertEqual(self.rundown()['entries'], [])
        empty = self.finalize([], program='empty')
        self.assertEqual((empty['units'], empty['total_frames']), ([], 0))
        airing = self.dispatch(self.rundown(empty)['entries'][0], 'empty')['airing_id']
        still = self.advance(airing, 0)
        self.assertEqual((still['state'], still['events']), ('accepted', []))
        end = self.advance(airing, 1)
        self.assertEqual((end['state'], end['frame'], end['events']), ('completed', 0, []))
        self.assertEqual(self.airlog(airing)['closeout']['unplayed_units'], [])
        self.replay(airing, 0, status=404)

        zero = self.upload(make_wave(0))
        positive = self.upload(make_wave(1))
        self.assertEqual(zero['frames'], 0)
        units = [{'unit_id': name, 'asset_id': asset['asset_id']}
                 for name, asset in (('Z1', zero), ('A', positive), ('Z2', zero), ('Z3', zero))]
        revision = self.finalize(units, program='zero')
        airing = self.dispatch(self.rundown(revision)['entries'][0], 'zero')['airing_id']
        result = self.advance(airing, 1)
        self.assertEqual(result['state'], 'completed')
        self.assertEqual([(e['kind'], e['unit_id'], e['frame']) for e in result['events']],
                         [('start', 'Z1', 0), ('finish', 'Z1', 0), ('start', 'A', 0), ('finish', 'A', 1),
                          ('start', 'Z2', 1), ('finish', 'Z2', 1), ('start', 'Z3', 1), ('finish', 'Z3', 1)])
        log = self.airlog(airing)
        self.assertEqual([(u['sequence'], u['start_frame'], u['end_frame']) for u in log['actuals']],
                         [(0, 0, 0), (1, 0, 1), (2, 1, 1), (3, 1, 1)])
        self.assertEqual(self.replay(airing, 0)['unit_id'], 'A')
        self.replay(airing, 1, status=404)

    def test_bad_advance_leaves_accepted_instance_unstarted(self):
        _, _, _, revision = self.prepare()
        airing = self.dispatch(self.rundown(revision)['entries'][0])['airing_id']
        for value in (-1, True, 1.5, '1000', None):
            with self.subTest(value=value):
                self.advance(airing, value, status=400)
        self.call('POST', f'/airings/{airing}/advance', {}, status=400, playout=True)
        self.advance('unknown', 1, status=404)
        self.assertEqual(self.airlog(airing)['actuals'], [])
        self.assertEqual(self.airlog(airing)['state'], 'accepted')

    def test_lost_reply_reopens_director_and_recovers_single_acceptance(self):
        _, assets, _, revision = self.prepare()
        entry = self.rundown(revision)['entries'][0]
        committed = []

        def before_delivery(message):
            pending = self.call('GET', '/dispatches/lost')
            self.assertEqual((pending['status'], pending['entry_id']), ('pending', message.entry_id))
            self.assertEqual(self.counts(self.playout_db, 'airings'), (0,))
            return message

        def lose_after_commit(acceptance):
            committed.append(acceptance)
            self.assertEqual(self.counts(self.playout_db, 'acceptances', 'airing_assets'), (1, 2))
            raise TransportUnavailable('delivery response discarded by the test transport')

        self.port.before_accept = before_delivery
        self.port.after_accept = lose_after_commit
        pending = self.dispatch(entry, 'lost', status=202)
        self.assertEqual((pending['status'], pending['airing_id']), ('pending', None))
        self.assertEqual(len(committed), 1)
        original = committed[0].airing_id
        self.director.close()
        self.assertEqual(self.advance(original, 9000)['frame'], 9000)
        self.start_director()
        self.assertEqual(self.call('GET', '/dispatches/lost'), pending)
        confirmed = self.dispatch(entry, 'lost')
        self.assertEqual((confirmed['airing_id'], confirmed['revision_id']), (original, revision['revision_id']))
        self.assertEqual(self.dispatch(entry, 'lost'), confirmed)
        self.advance(original, 11000)
        self.assertEqual([(u['unit_id'], u['asset_id']) for u in self.airlog(original)['actuals']],
                         [('A', assets[0]['asset_id']), ('B', assets[1]['asset_id'])])
        self.assertEqual(self.counts(self.playout_db, 'acceptances', 'airings', 'actual_units'), (1, 1, 2))

    def test_same_dispatch_id_with_other_entry_conflicts_before_delivery(self):
        _, _, _, revision = self.prepare()
        first, second = self.rundown(revision, revision)['entries']
        original = self.dispatch(first, 'same')
        error = self.dispatch(second, 'same', status=409)
        self.assertEqual(error['error'], 'dispatch_conflict')
        self.assertEqual(self.call('GET', '/dispatches/same'), original)
        self.assertEqual(len(self.port.deliveries), 1)
        self.assertEqual(self.counts(self.playout_db, 'acceptances'), (1,))

    def test_incomplete_payload_has_no_acceptance_and_full_retry_replays(self):
        _, assets, _, revision = self.prepare()
        a, b = assets
        entry = self.rundown(revision)['entries'][0]

        def omit_b(message):
            return replace(message, bundle=AssetBundle({a['asset_id']: message.bundle.assets[a['asset_id']]}))

        self.port.before_accept = omit_b
        self.assertEqual(self.dispatch(entry, 'retry', status=400)['error'], 'asset_bundle_members_mismatch')
        self.assertEqual(self.counts(self.playout_db, 'acceptances', 'airings', 'airing_assets'), (0, 0, 0))
        self.assertEqual(self.call('GET', '/dispatches/retry')['status'], 'pending')
        self.port.before_accept = None
        receipt = self.dispatch(entry, 'retry')
        saved_message = self.port.deliveries[-1]
        self.assertEqual(self.port.accept(saved_message).airing_id, receipt['airing_id'])
        from radio.playout.store import RadioError
        altered = dict(saved_message.bundle.assets)
        altered[b['asset_id']] = make_wave(12000, 420)
        with self.assertRaises(RadioError) as conflict:
            self.port.accept(replace(saved_message, bundle=AssetBundle(altered)))
        self.assertEqual(conflict.exception.status, 409)
        self.advance(receipt['airing_id'], 20000)
        self.assertEqual([item['unit_id'] for item in self.airlog(receipt['airing_id'])['actuals']], ['A', 'B'])
        self.assertEqual(self.counts(self.playout_db, 'acceptances', 'airings', 'actual_units'), (1, 1, 2))

    def test_stop_waits_for_current_unit_and_skips_successor(self):
        _, _, _, revision = self.prepare()
        airing = self.dispatch(self.rundown(revision)['entries'][0])['airing_id']
        self.advance(airing, 1000)
        pending = self.stop(airing)
        self.assertEqual((pending['state'], pending['frame'], pending['stop_requested']), ('playing', 1000, True))
        self.assertEqual(self.stop(airing), pending)
        result = self.advance(airing, 20000)
        self.assertEqual((result['state'], result['frame']), ('stopped', 8000))
        self.assertEqual([(e['kind'], e['unit_id']) for e in result['events']], [('finish', 'A')])
        self.assertEqual(self.advance(airing, 20000)['events'], [])
        self.assertEqual([(item['unit_id'], item['end_frame']) for item in self.airlog(airing)['actuals']],
                         [('A', 8000)])

    def test_stop_before_start_and_after_completion(self):
        _, _, _, revision = self.prepare()
        first, second = self.rundown(revision, revision)['entries']
        airing = self.dispatch(first, 'before')['airing_id']
        stopped = self.stop(airing)
        self.assertEqual((stopped['state'], stopped['frame']), ('stopped', 0))
        self.assertEqual(self.stop(airing), stopped)
        self.assertEqual(self.advance(airing, 20000)['events'], [])
        self.assertEqual(self.airlog(airing)['actuals'], [])
        airing = self.dispatch(second, 'after')['airing_id']
        self.advance(airing, 20000)
        self.assertEqual(self.stop(airing)['state'], 'completed')
        self.stop('unknown', status=404)
