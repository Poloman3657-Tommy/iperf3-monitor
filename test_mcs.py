"""MCS diagnostics: exact parsing, safe commands, and one trigger per LOW episode."""
import csv
import dataclasses
import importlib.util
import unittest
import queue
from pathlib import Path
import tempfile
import threading
import time
from unittest.mock import Mock
from unittest.mock import patch


class McsTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('mcs'), 'MCS module is not implemented')
        import mcs
        self.mcs = mcs

    def test_peerlist_uses_complete_mac_lines_and_deduplicates(self):
        text = '2 peer(s) connected:\n\n EA:8C:B6:92:F0:B2\n aa:bb:cc:dd:ee:ff\nEA:8C:B6:92:F0:B2\n'
        self.assertEqual(self.mcs.parse_peers(text), ['EA:8C:B6:92:F0:B2', 'AA:BB:CC:DD:EE:FF'])
        self.assertEqual(self.mcs.parse_peers('0 peer(s) connected:\n'), [])
        with self.assertRaises(ValueError):
            self.mcs.parse_peers('1 peer(s) connected:\nnot-a-mac\n')

    def test_gate_ignores_warmup_and_retriggers_only_after_recovery(self):
        gate = self.mcs.LowEventGate()
        observed = [gate.observe(s) for s in ['WARMUP', 'LOW', 'LOW', 'OK', 'LOW', 'LOW']]
        self.assertEqual(observed, [None, 0, None, None, 1, None])

    def test_gate_matches_report_event_ids_across_missing_intervals(self):
        import monitor
        samples = [dict(start=a, end=b, status=s, mbps=10) for a, b, s in
                   [(0, 1, 'WARMUP'), (1, 2, 'LOW'), (2, 3, 'LOW'), (5, 6, 'LOW'), (6, 7, 'OK'), (7, 8, 'LOW')]]
        gate = self.mcs.LowEventGate()
        ids = [gate.observe(s['status'], s['start'], s['end']) for s in samples]
        self.assertEqual([v for v in ids if v is not None], list(range(len(monitor.summarize(samples, 'COMPLETE', None)['events']))))

    def test_blank_ip_never_opens_ssh_or_creates_diagnostic_files(self):
        with tempfile.TemporaryDirectory() as folder, patch('paramiko.SSHClient', side_effect=AssertionError('No SSH allowed')):
            settings = self.mcs.SshSettings(enabled=True, host='  ')
            self.assertEqual(self.mcs.capture(settings, '', Path(folder) / 'hosts')['status'], 'DISABLED')
            dispatcher = self.mcs.McsDispatcher(settings, '', folder, queue.Queue(), Path(folder) / 'hosts')
            dispatcher.submit(0, dict(start=20, end=21, mbps=10))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_dispatcher_records_busy_events_and_cancellation(self):
        entered = threading.Event()
        def blocked(settings, password, hosts, cancel):
            entered.set()
            if not cancel.wait(3):
                raise AssertionError('Cancellation was not propagated')
            return dict(status='CANCELLED', peers=[])
        with tempfile.TemporaryDirectory() as folder, patch('mcs.capture', side_effect=blocked):
            events = queue.Queue()
            dispatcher = self.mcs.McsDispatcher(self.mcs.SshSettings(enabled=True, host='192.0.2.10'), 'dummy', folder, events, Path(folder) / 'hosts')
            sample = dict(start=20, end=21, mbps=10)
            dispatcher.submit(0, sample)
            self.assertTrue(entered.wait(2))
            dispatcher.submit(1, sample)
            dispatcher.submit(2, sample, quiet_if_busy=True)
            dispatcher.close(timeout=2)
            self.assertFalse(dispatcher.busy)
            values = [events.get_nowait()[1] for _ in range(events.qsize())]
            self.assertEqual([v['status'] for v in values], ['RUNNING', 'SKIPPED_BUSY', 'CANCELLED'])
            self.assertEqual([v['event_id'] for v in values], [0, 1, 0])
            self.assertNotIn('dummy', (Path(folder) / 'mcs-events.jsonl').read_text(encoding='utf-8'))
            self.assertNotIn('"event_id": 2', (Path(folder) / 'mcs-events.jsonl').read_text(encoding='utf-8'))

    def test_dut_log_parses_one_second_and_is_pulled_after_the_run(self):
        log = '''@@SAMPLE 0
@@PEERLIST
1 peer(s) connected:
8A:7C:10:72:86:A1
@@TXPOWER
Total Tx power Regulatory limit:  24.00 dBm
Total Tx power PSD limit:         22.25 dBm
@@STATION 8A:7C:10:72:86:A1
Station 8A:7C:10:72:86:A1 (on wlan4.7)
inactive time: 10 ms
signal: -70 dBm
signal avg: -71 dBm
tx bitrate: 100 MBit/s
rx bitrate: 90 MBit/s
@@RATES 8A:7C:10:72:86:A1
Data uplink rate info
2 : MCS index
2 : NSS
160 : BW [MHz]
Data downlink rate info
1 : MCS index
1 : NSS
160 : BW [MHz]
11.00 : TX power for current rate [dBm]
'''
        parsed = self.mcs.parse_dut_log(log, 'wlan4.7')
        self.assertEqual(parsed[0]['peers'][0]['mac'], '8A:7C:10:72:86:A1')
        self.assertEqual(parsed[0]['peers'][0]['rates']['uplink']['mcs'], '2')
        self.assertEqual(parsed[0]['regulatory_limit'], '24.00 dBm')
        log = log.replace('@@PEERLIST', '@@TIME 2026-12-17T19:23:47+0000\n@@PEERLIST')
        parsed = self.mcs.parse_dut_log(log, 'wlan4.7')
        self.assertEqual(parsed[0]['dut_time'], '2026-12-17T19:23:47+0000')
        triggers = [
            dict(event_id=0, detected_at='2026-12-17T19:23:40.956+08:00', mbps=56.8),
            dict(event_id=6, detected_at='2026-12-17T19:23:46.945+08:00', mbps=50.9),
        ]
        paired, extras = self.mcs.pair_dut_samples(triggers, parsed)
        self.assertIsNone(paired[0][1])
        self.assertEqual(paired[1][1]['peers'][0]['mac'], '8A:7C:10:72:86:A1')
        self.assertEqual(extras, [])
        calls = []

        def deploy(client, settings, password, cancel):
            calls.append('deploy')
            return '/tmp/iperf-monitor-abc'

        def collect(client, settings, password, cancel, base):
            calls.append(base)
            return log

        class Session:
            def close(self):
                calls.append('close')

        with tempfile.TemporaryDirectory() as folder, patch('mcs.open_client', return_value=Session()), \
                patch('mcs.deploy_sampler', side_effect=deploy), patch('mcs.collect_sampler', side_effect=collect):
            events = queue.Queue()
            dispatcher = self.mcs.McsDispatcher(self.mcs.SshSettings(enabled=True, host='10.10.194.63', vap='wlan4.7'),
                                                'dummy', folder, events, Path(folder) / 'hosts')
            # This test checks export of a matched row, not an unrelated hour.
            sample = dict(start=1, end=2, mbps=80, observed_at='2026-12-17T19:23:47+08:00')
            dispatcher.submit(0, sample, scope='sample')
            deadline = time.monotonic() + 2
            while 'deploy' not in calls and time.monotonic() < deadline:
                time.sleep(0.05)
            dispatcher.finish()
            dispatcher.close(timeout=3)
            text = (Path(folder) / 'ssh-station.csv').read_text(encoding='utf-8')
        self.assertEqual(calls[:2], ['deploy', '/tmp/iperf-monitor-abc'])
        self.assertIn('8A:7C:10:72:86:A1', text)
        self.assertIn('80', text)

    def test_complete_login_captures_every_sample_unless_low_events_are_selected(self):
        self.assertIsNone(self.mcs.capture_event_id(True, None, 4))
        self.assertEqual(self.mcs.capture_event_id(True, 1, 4), 1)
        self.assertEqual(self.mcs.capture_event_id(False, None, 4), 4)
        turned_on = self.mcs.dialog_settings(dict(enabled=False, host=' 10.10.194.63 ', port=22,
                                                   username='technician', vap='wlan2.2', low_events_only=False))
        self.assertTrue(turned_on.active)
        self.assertEqual(turned_on.host, '10.10.194.63')
        self.assertFalse(self.mcs.dialog_settings(dict(enabled=True, host='  ', port=22, username='technician',
                                                       vap='wlan2.2', low_events_only=True)).active)
        self.assertEqual(self.mcs.peers_from_peerlist('', '', 255), [])
        self.assertEqual(self.mcs.peers_from_peerlist('1 peer(s) connected:\nEA:8C:B6:92:F0:B2\n'), ['EA:8C:B6:92:F0:B2'])
        with self.assertRaises(self.mcs.CommandFailed):
            self.mcs.peers_from_peerlist('', 'sudo failed', 1)

    def test_ssh_csv_keeps_one_row_per_station_and_appends(self):
        result = dict(event_id=0, scope='sample', status='OK', host='10.10.194.63', vap='wlan4.7',
                      mbps=12.5, regulatory_limit='24.00 dBm', psd_limit='22.25 dBm',
                      peers=[dict(mac='8A:7C:10:72:86:A1', status='OK', signal='-76 [-72] dBm',
                                  tx_bitrate='137.6 MBit/s', rx_bitrate='144.1 MBit/s',
                                  rates=dict(uplink=dict(mcs='2', nss='2', bw_mhz='160'),
                                             downlink=dict(mcs='1', nss='1', bw_mhz='160'),
                                             tx_power_current='11.00', tx_power_mgmt='11.00'),
                                  power_rows=[dict(direction='uplink', mode='802.11be', power='16.00'),
                                              dict(direction='downlink', mode='11be/bf', power='15.00')])])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'ssh-station.csv'
            self.mcs.append_ssh_csv(path, result)
            self.mcs.append_ssh_csv(path, dict(status='NO_PEERS', event_id=1, peers=[]))
            text = path.read_text(encoding='utf-8')
            self.assertEqual(text.count('event_id'), 1)
            rows = list(csv.DictReader(text.splitlines()))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]['mac'], '8A:7C:10:72:86:A1')
            self.assertEqual(rows[0]['uplink_mcs'], '2')
            self.assertEqual(rows[0]['downlink_bw_mhz'], '160')
            self.assertEqual(rows[0]['tx_power_current_dbm'], '11.00')
            self.assertEqual(rows[0]['power_80211be_uplink'], '16.00')
            self.assertEqual(rows[0]['power_11be_bf_downlink'], '15.00')
            self.assertEqual(rows[1]['status'], 'NO_PEERS')
            self.assertNotIn('raw', text)
        self.assertFalse(self.mcs.SshSettings(enabled=True, host='192.0.2.10').low_events_only)
        self.assertTrue(self.mcs.SshSettings(enabled=True, host='192.0.2.10', low_events_only=True).validated().low_events_only)

    def test_timeout_also_bounds_a_server_that_never_acknowledges_exec(self):
        closed = threading.Event()
        channel = Mock()
        channel.close.side_effect = closed.set
        def no_ack(command):
            if not closed.wait(2):
                raise AssertionError('Command acknowledgement hung')
            raise OSError('channel closed')
        channel.exec_command.side_effect = no_ack
        client = Mock()
        client.get_transport.return_value.open_session.return_value = channel
        with self.assertRaises(TimeoutError):
            self.mcs._sudo(client, 'fixed command', 'dummy', threading.Event(), time.monotonic() + .1)
        channel.sendall.assert_not_called()

    def test_redacts_password_before_truncating_remote_error(self):
        password = 'test-only-sensitive-password'
        channel, client = Mock(), Mock()
        client.get_transport.return_value.open_session.return_value = channel
        channel.recv_ready.return_value = False
        channel.recv_stderr_ready.side_effect = [True, False, False]
        channel.recv_stderr.return_value = ('x' * 490 + password).encode()
        channel.exit_status_ready.return_value = True
        channel.recv_exit_status.return_value = 1
        with self.assertRaises(RuntimeError) as caught:
            self.mcs._sudo(client, 'fixed command', password, threading.Event(), time.monotonic() + 2)
        self.assertNotIn(password[:10], str(caught.exception))
        self.assertIn('[REDACTED]', str(caught.exception))

    def test_settings_reject_command_injection_and_missing_host(self):
        for changed in [dict(host='X.X.X.X'), dict(vap='wlan2.2; reboot'), dict(port=0), dict(username='tech\nroot')]:
            with self.assertRaises(ValueError):
                self.mcs.SshSettings(**(dict(enabled=True, host='192.0.2.10') | changed)).validated()
        self.assertFalse(self.mcs.SshSettings(enabled=True, host='').validated().active)
        valid = self.mcs.SshSettings(enabled=True, host='192.0.2.10', vap='wlan2.2').validated()
        command = self.mcs.sudo_command(valid.vap, 'station', 'EA:8C:B6:92:F0:B2')
        self.assertIn('sudo -S', command)
        self.assertIn('su -c', command)
        self.assertIn('iw dev', command)
        self.assertIn('wlan2.2', command)
        with self.assertRaises(ValueError):
            self.mcs.sudo_command('wlan2.2', 'reboot')

    def test_dut_login_uses_technician_and_keeps_password_out_of_settings(self):
        current = self.mcs.SshSettings(enabled=False, host='', username='root', vap='wlan0')
        settings, password = self.mcs.apply_dut_login(True, ' 10.10.194.63 ', current, '', force_user=True)
        self.assertTrue(settings.enabled)
        self.assertEqual(settings.host, '10.10.194.63')
        self.assertEqual(settings.username, self.mcs.DUT_SSH_USER)
        self.assertEqual(settings.vap, 'wlan0')
        self.assertEqual(password, self.mcs.DUT_SSH_PASSWORD)
        self.assertNotIn('password', dataclasses.asdict(settings))
        kept, custom = self.mcs.apply_dut_login(True, '10.10.194.63', settings, 'other-secret', force_user=True)
        self.assertEqual(custom, 'other-secret')
        self.assertEqual(kept.username, 'technician')
        off, untouched = self.mcs.apply_dut_login(False, '10.10.194.63', kept, '')
        self.assertFalse(off.enabled)
        self.assertEqual(untouched, '')
        self.assertNotIn('password', dataclasses.asdict(off))

    def test_peer_rates_select_11be_power_for_that_mcs_nss_and_bandwidth(self):
        rates = self.mcs.parse_peer_rates('''Data uplink rate info
MCS index: 13
NSS: 4
BW [MHz]: 80
Data downlink rate info
MCS index: 11
NSS: 2
BW [MHz]: 160
TX power for current rate [dBm]: 15.50
TX management power       [dBm]: 16.00
''')
        self.assertEqual(rates['uplink'], {'mcs': '13', 'nss': '4', 'bw_mhz': '80'})
        self.assertEqual(rates['downlink']['mcs'], '11')
        self.assertEqual(rates['tx_power_current'], '15.50')
        self.assertEqual(rates['tx_power_mgmt'], '16.00')
        dut = self.mcs.parse_peer_rates('''  Data uplink rate info
                       3 : BW index
                     160 : BW [MHz]
                       2 : MCS index
                       2 : NSS
  Data downlink rate info
                     160 : BW [MHz]
                       1 : MCS index
                       1 : NSS
                   11.00 : TX power for current rate [dBm]
                   11.00 : TX management power       [dBm]
  Mgmt uplink rate info
                      -1 : MCS index
''')
        self.assertEqual(dut['uplink'], {'bw_mhz': '160', 'mcs': '2', 'nss': '2'})
        self.assertEqual(dut['downlink'], {'bw_mhz': '160', 'mcs': '1', 'nss': '1'})
        self.assertEqual(dut['tx_power_current'], '11.00')
        self.assertEqual(dut['tx_power_mgmt'], '11.00')
        table = self.mcs.parse_tx_power('''Total Tx power Regulatory limit:  24.00 dBm
Total Tx power PSD limit:         23.38 dBm
 PhyMode   MCS NSS  20MHz  40MHz  80MHz 160MHz
802.11ax   13   4   1.00  1.00  1.00  1.00
11be/bf    13   4   10.00  10.50   9.50  10.50
802.11be   13   4   10.00  10.50   9.50  10.50
802.11be   11   2   16.00  16.00  16.00  15.00
11be/bf    11   2   16.00  16.00  16.00  14.00
''')
        self.assertEqual(table['regulatory_limit'], '24.00 dBm')
        self.assertEqual(table['psd_limit'], '23.38 dBm')
        rows = self.mcs.rate_power_rows(table, rates)
        by_key = {(row['direction'], row['mode']): row['power'] for row in rows}
        self.assertEqual(by_key[('uplink', '11be/bf')], '9.50')
        self.assertEqual(by_key[('uplink', '802.11be')], '9.50')
        self.assertEqual(by_key[('downlink', '802.11be')], '15.00')
        self.assertEqual(by_key[('downlink', '11be/bf')], '14.00')
        text = self.mcs.format_capture(dict(status='OK', regulatory_limit='24.00 dBm', psd_limit='23.38 dBm',
                                             peers=[dict(mac='EA:8C:B6:92:F0:B2', status='OK', rates=rates, power_rows=rows)]))
        self.assertIn('uplink MCS index: 13', text)
        self.assertIn('11be/bf power (uplink MCS 13 NSS 4 BW 80): 9.50', text)
        self.assertNotIn('802.11ax', text)


if __name__ == '__main__':
    unittest.main()
