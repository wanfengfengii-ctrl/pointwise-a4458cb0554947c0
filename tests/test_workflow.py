import json
import unittest
from pathlib import Path

from tests.support import RadioTestCase, make_wave, request


class WorkdayTests(RadioTestCase):
    def test_workday_from_edit_through_complete_and_stopped_replay(self):
        sample = Path(__file__).resolve().parents[1] / 'samples' / 'workday.json'
        data = json.loads(sample.read_text(encoding='utf-8'))
        records = data['recordings']
        wavs = [make_wave(row['frames'], row['sample']) for row in records]
        assets = [self.upload(wav) for wav in wavs]
        self.assertEqual([item['frames'] for item in assets], [8000, 12000])
        units = [{'unit_id': row['unit_id'], 'asset_id': asset['asset_id']}
                 for row, asset in zip(records, assets, strict=True)]
        program = data['program_id']
        original = self.finalize(units, program=program)
        following = self.finalize(units, program=f'{program}-repeat')
        rundown = self.rundown(original, following)
        starts = [unit['start_frame'] for unit in original['units']]
        cues = [entry['start_frame'] for entry in rundown['entries']]
        self.assertEqual(starts, [0, 8000])
        self.assertEqual(original['total_frames'], 20000)
        self.assertEqual(cues, [0, 20000])
        self.assertEqual(rundown['total_frames'], 40000)
        self.finalize(list(reversed(units)), program=program)

        first_entry, second_entry = rundown['entries']
        receipt = self.dispatch(first_entry, 'complete-workday')
        self.assertEqual(receipt['revision_id'], original['revision_id'])
        complete_id = receipt['airing_id']
        first, second = (self.advance(complete_id, budget) for budget in data['advance_frames'])
        self.assertEqual((first['frame'], first['state']), (9000, 'playing'))
        self.assertEqual((second['frame'], second['state']), (20000, 'completed'))
        self.assertEqual([(e['kind'], e['unit_id'], e['frame']) for e in first['events'] + second['events']],
                         [('start', 'A', 0), ('finish', 'A', 8000), ('start', 'B', 8000), ('finish', 'B', 20000)])
        log = self.airlog(complete_id)
        observed = [[u['unit_id'], u['start_frame'], u['end_frame']] for u in log['actuals']]
        self.assertEqual(observed, [['A', 0, 8000], ['B', 8000, 20000]])
        self.assertEqual([u['revision_id'] for u in log['actuals']], [original['revision_id']] * 2)

        frames = data['replay_frames']
        expected_replay = [[200, 'A', 7999], [200, 'B', 0], [200, 'B', 11999], [404, None, None]]
        observed_replay = []
        for frame, (expected_status, expected_unit, _) in zip(frames, expected_replay, strict=True):
            status, location = request(self.director.port, 'GET', f'/airings/{complete_id}/replay?frame={frame}')
            self.assertEqual(status, expected_status)
            observed_replay.append([status, location.get('unit_id'), location.get('asset_frame')])
            if expected_unit is not None:
                source = 0 if expected_unit == 'A' else 1
                self.assertEqual(location['asset_id'], assets[source]['asset_id'])
                self.assertEqual(self.call('GET', location['wave_url']), wavs[source])
        self.assertEqual(observed_replay, expected_replay)

        stopped_receipt = self.dispatch(second_entry, 'stop-workday')
        self.assertEqual(stopped_receipt['revision_id'], following['revision_id'])
        stopped_id = stopped_receipt['airing_id']
        self.advance(stopped_id, data['stop_after_frames'])
        self.stop(stopped_id)
        self.assertEqual(self.advance(stopped_id, 20000)['state'], 'stopped')
        stopped = self.airlog(stopped_id)
        self.assertEqual(stopped['closeout']['final_frame'], 8000)
        self.assertEqual(stopped['closeout']['unplayed_units'], ['B'])
        stopped_actual = [[u['unit_id'], u['start_frame'], u['end_frame']] for u in stopped['actuals']]
        self.assertEqual(stopped_actual, [['A', 0, 8000]])
        last = self.replay(stopped_id, 7999)
        self.assertEqual((last['asset_id'], last['asset_frame']), (assets[0]['asset_id'], 7999))
        self.assertEqual(self.call('GET', last['wave_url']), wavs[0])
        missed, _ = request(self.director.port, 'GET', f'/airings/{stopped_id}/replay?frame=8000')
        self.assertEqual(missed, 404)

        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 'V7.frame_boundary',
            'input': {'recording_frames': [row['frames'] for row in records],
                      'budgets': data['advance_frames'], 'replay_frames': frames},
            'expected': [['A', 0, 8000], ['B', 8000, 20000]],
            'actual': observed,
            'downstream_expected': expected_replay,
            'downstream_actual': observed_replay,
            'code_paths': ['radio/playout/clock.py', 'radio/playout/actuals.py',
                           'radio/review/ranges.py', 'radio/review/replay.py'],
            'oracle': 'A covers frames 0–7999 and B covers 8000–19999. The fixture compares the downloaded WAV with the original input.',
        }, ensure_ascii=False, sort_keys=True), flush=True)
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 'V8.no_planned_tail',
            'input': {'stop_after': data['stop_after_frames'], 'extra_budget': 20000, 'replay_frames': [7999, 8000]},
            'expected': [['A', 0, 8000]],
            'actual': stopped_actual,
            'downstream_expected': {'unplayed': ['B'], 'asset_frame': 7999, 'next_status': 404},
            'downstream_actual': {'unplayed': stopped['closeout']['unplayed_units'],
                                  'asset_frame': last['asset_frame'], 'next_status': missed},
            'code_paths': ['radio/playout/clock.py', 'radio/review/closeout.py',
                           'radio/review/index.py', 'radio/review/ranges.py', 'radio/review/replay.py'],
            'oracle': 'Stopping during A consumes its remaining 7000 frames and leaves B without a start event or a replay range.',
        }, ensure_ascii=False, sort_keys=True), flush=True)


if __name__ == '__main__':
    unittest.main()
