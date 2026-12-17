"""Check startup ordering and one-to-one interval export without a live DUT."""
import csv
from datetime import datetime, timedelta
from pathlib import Path
import queue
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import gui_runner
import mcs


def record(i):
    stamp = datetime(2026, 12, 18, 1, 26, 49) + timedelta(seconds=i)
    return f"""@@SAMPLE {i}
@@TIME {stamp.isoformat()}+0000
@@PEERLIST
1 peer(s) connected:
02:00:00:00:00:01
@@TXPOWER
Current Channel Number: 69
Current Channel Width: 160MHz
Maximal Channel Width: 320MHz
@@STATION 02:00:00:00:00:01
Station 02:00:00:00:00:01 (on wlan4.2)
signal: -58 dBm
signal avg: 0 dBm
@@FLOW 02:00:00:00:00:01
  77 : [0]
     : AverageRSSI - Average RSSI of all antennas [dBm]
 -60 : [0]
 -62 : [1]
@@DONE
"""


class StationSyncTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.config = gui_runner.RunConfig(
            iperf=sys.executable, output=Path(folder),
            ssh=mcs.SshSettings(enabled=True, host='192.0.2.10', vap='wlan4.2'))
        self.stop = threading.Event()
        self.events = queue.Queue()
        self.client = self.enterContext(patch('mcs.open_client')).return_value
        self.enterContext(patch('mcs.deploy_sampler', return_value='/tmp/test'))
        self.collect = self.enterContext(patch('mcs.collect_sampler', return_value=''))
        self.iperf = self.enterContext(patch('monitor.collect', return_value=([], 'COMPLETE', None)))

    def run_worker(self):
        gui_runner.run_test(self.config, self.stop, self.events)
        messages = dict(self.events.queue)
        sampler = messages['sampler']
        self.addCleanup(sampler.close, 3)
        return sampler, messages['finished']

    def test_wait_for_complete_station_and_export_sixty_unique_seconds(self):
        read = self.client.open_sftp.return_value.file.return_value.__enter__.return_value.read
        read.side_effect = [b'@@SAMPLE 0\n@@PEERLIST\n@@DONE\n',
                            record(0).split('@@DONE')[0].encode(), record(0).encode()]
        self.collect.return_value = ''.join(map(record, range(62)))

        def start(*args, **kwargs):
            self.assertEqual(read.call_count, 3)
            return [], 'COMPLETE', None

        self.iperf.side_effect = start
        sampler, outcome = self.run_worker()
        self.assertIsNone(outcome.summary['error'])
        for i in range(60):
            # As in the field log, both final lines arrive at the same time.
            end = 60 if i == 58 else i + 1
            observed = datetime(2026, 12, 18, 1, 26, 49, 490000) + timedelta(seconds=end)
            sampler.submit(i, dict(start=i, end=i + 1 + (i % 2)*.02, mbps=45,
                                   observed_at=observed.isoformat()), scope='sample')
        sampler.finish()
        sampler.sample_thread.join(5)
        with (outcome.output / 'ssh-station.csv').open(encoding='utf-8') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r['event_id'] for r in rows], list(map(str, range(60))))
        self.assertEqual(len({r['started_at'] for r in rows}), 60)
        self.assertTrue(all(r['signal_avg'] == '-60 dBm' and r['status'] == 'OK' for r in rows))

    def test_no_station_blocks_iperf_and_stops_sampler(self):
        with patch('mcs.wait_for_station', side_effect=TimeoutError('No Station')):
            sampler, outcome = self.run_worker()
        sampler.sample_thread.join(3)
        self.collect.assert_called_once()
        self.iperf.assert_not_called()
        self.assertEqual(outcome.summary['verdict'], 'ERROR')

    def test_cancel_before_deployment(self):
        self.stop.set()
        _, outcome = self.run_worker()
        self.iperf.assert_not_called()
        self.assertEqual(outcome.summary['verdict'], 'INTERRUPTED')

    def test_gap_is_not_filled_from_neighbour(self):
        parsed = mcs.parse_dut_log(record(0) + record(2), 'wlan4.2')
        self.assertEqual((parsed[0]['channel'], parsed[0]['channel_bw_mhz']), (69, 160))
        triggers = [dict(interval_end=i, detected_at='2026-12-18T01:26:51') for i in (1, 2)]
        paired, extras = mcs.pair_dut_samples(triggers, parsed)
        self.assertIsNone(paired[0][1])
        self.assertIs(paired[1][1], parsed[1])
        self.assertEqual(extras, parsed[:1])
        self.assertIsNone(mcs.average_rssi(' : AverageRSSI\n : Other\n -80 : [0]'))
