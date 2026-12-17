"""Bounded, read-only SSH station capture; passwords are never part of saved settings."""
from __future__ import annotations

import base64
import csv
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shlex
import tempfile
import threading
import time

MAC = r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}'
DUT_SSH_USER = 'technician'
DUT_SSH_PASSWORD = ''


@dataclass(frozen=True)
class SshSettings:
    enabled: bool = False
    host: str = ''
    port: int = 22
    username: str = 'technician'
    vap: str = 'wlan2.2'
    low_events_only: bool = False

    @property
    def active(self):
        return self.enabled and bool(self.host)

    def validated(self):
        if type(self.enabled) is not bool or type(self.low_events_only) is not bool or type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError('SSH enabled、low_events_only 必須是布林值，port 必須是 1–65535。')
        if not all(isinstance(v, str) for v in (self.host, self.username, self.vap)):
            raise ValueError('SSH IP、帳號與 VAP 必須是文字。')
        host, username, vap = self.host.strip(), self.username.strip(), self.vap.strip()
        if host:
            try:
                ipaddress.ip_address(host)
            except ValueError as exc:
                raise ValueError('SSH IP 不合法；留空表示不連線。') from exc
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', username):
            raise ValueError('SSH 帳號格式不合法。')
        if not re.fullmatch(r'wlan\d+(?:\.\d+)?', vap):
            raise ValueError('VAP 格式應為 wlan2.2 或 wlan2。')
        return replace(self, host=host, username=username, vap=vap)


def apply_dut_login(enabled, host, current, password, *, force_user=False):
    """Option: ssh technician@host. sudo su uses the same password, which is never saved."""
    if not isinstance(current, SshSettings):
        current = coerce_settings(current)
    host = '' if host is None else str(host).strip()
    password = '' if password is None else str(password)
    enabled = bool(enabled)
    username = DUT_SSH_USER if enabled and (force_user or not current.enabled) else current.username
    if enabled and not password:
        password = DUT_SSH_PASSWORD
    return replace(current, enabled=enabled, host=host, username=username), password


def dialog_settings(values):
    """A filled SSH IP enables the connection. The low-event checkbox does not."""
    values = dict(values)
    values['enabled'] = bool(str(values.get('host', '')).strip())
    return SshSettings(**values).validated()


def capture_event_id(low_events_only, low_event_id, sample_id):
    """Checked: record only a new low-speed event. Otherwise capture every filled-in sample."""
    if low_events_only:
        return low_event_id
    return sample_id


def coerce_settings(value):
    if isinstance(value, SshSettings):
        return value.validated()
    if isinstance(value, dict):
        unknown = value.keys() - SshSettings.__dataclass_fields__.keys()
        if unknown:
            raise ValueError('未知 SSH 設定欄位：' + ', '.join(sorted(unknown)))
        return SshSettings(**value).validated()
    raise ValueError('ssh 設定必須是 JSON object。')


def parse_peers(text):
    peers = list(dict.fromkeys(m.upper() for m in re.findall(r'^\s*(' + MAC + r')\s*$', text, re.MULTILINE)))
    count = re.search(r'(\d+)\s+peer\(s\)\s+connected', text)
    if count is None or int(count[1]) != len(peers):
        raise ValueError('peerlist 的 peer 數量與 MAC 列表不一致。')
    return peers


STATION_FIELDS = {'inactive time': 'inactive_time', 'signal': 'signal', 'signal avg': 'signal_avg',
                  'tx bitrate': 'tx_bitrate', 'rx bitrate': 'rx_bitrate'}


def average_rssi(text):
    """Read the signed dBm value for index zero only inside AverageRSSI."""
    header = re.search(r'(?m)^[ \t]*:[ \t]*AverageRSSI\b[^\n]*\n', text)
    if header:
        row = re.match(r'\s*(-?\d+)\s*:\s*\[0\]', text[header.end():])
        if row:
            return f'{row[1]} dBm'
    return None


def apply_flow_rssi(peer, text):
    value = average_rssi(text)
    if value:
        peer['signal_avg'] = value
        if 'signal_avg' in peer.get('missing_fields', []):
            peer['missing_fields'].remove('signal_avg')
    else:
        peer['flow_error'] = 'PeerFlowStatus 缺少 AverageRSSI [0]'
        if peer.get('signal_avg') == '0 dBm':
            peer['signal_avg'] = None


def parse_station(text, mac, vap):
    """Preserve iw's units and PHY details; unavailable driver fields remain explicit."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    headers = [re.fullmatch(r'Station (' + MAC + r') \(on ([^)]+)\)', line) for line in lines]
    headers = [header for header in headers if header]
    if len(headers) != 1 or headers[0][1].upper() != mac.upper() or headers[0][2] != vap:
        raise ValueError('iw station 回傳的 Station MAC／VAP 不符或缺少標頭。')
    station = dict(mac=mac.upper(), vap=vap, **dict.fromkeys(STATION_FIELDS.values()))
    for index, line in enumerate(lines):
        label, separator, value = line.partition(':')
        if not separator or label not in STATION_FIELDS:
            continue
        value = value.strip()
        # Also tolerate copied output with the value on the following line.
        if not value and index + 1 < len(lines):
            candidate = lines[index + 1]
            if ':' not in candidate and not candidate.startswith('Station '):
                value = candidate
        key = STATION_FIELDS[label]
        if station[key] is not None:
            raise ValueError(f'iw station 欄位重複：{label}')
        station[key] = value or None
    station['missing_fields'] = [key for key in STATION_FIELDS.values() if station[key] is None]
    if len(station['missing_fields']) == len(STATION_FIELDS):
        raise ValueError('iw station 未回傳 signal／bitrate 等指定欄位。')
    return station


def radio_name(vap):
    match = re.fullmatch(r'(wlan\d+)(?:\.\d+)?', vap)
    if not match:
        raise ValueError('Invalid VAP')
    return match.group(1)


def sudo_command(vap, operation, mac=None):
    if not re.fullmatch(r'wlan\d+(?:\.\d+)?', vap):
        raise ValueError('Invalid VAP')
    if operation == 'station' and mac and re.fullmatch(MAC, mac):
        args = ['iw', 'dev', vap, 'station', 'get', mac]
    elif operation == 'peerlist' and mac is None:
        args = ['dwpal_cli', vap, 'PeerList']
    elif operation == 'peerflowstatus' and mac and re.fullmatch(MAC, mac):
        args = ['dwpal_cli', vap, 'PeerFlowStatus', mac]
    elif operation == 'peerratesinfo' and mac and re.fullmatch(MAC, mac):
        # DUT help spells this PeerRatesInfo. The MAC is already constrained to hex pairs.
        args = ['dwpal_cli', vap, 'PeerRatesInfo', mac]
    elif operation == 'tx_power' and mac is None:
        args = ['cat', '/proc/net/mtlk/' + radio_name(vap) + '/tx_power']
    else:
        raise ValueError('Only dwpal peerlist, PeerFlowStatus, PeerRatesInfo, tx_power and iw station get commands are allowed')
    # Non-interactive `sudo su`: one technician password on stdin, then this allowlisted command as root.
    remote = 'PATH=/sbin:/usr/sbin:/bin:/usr/bin ' + shlex.join(args)
    return "sudo -S -p '' -- su -c " + shlex.quote(remote)


_RATE_LABELS = {
    'mcs': re.compile(r'MCS index'),
    'nss': re.compile(r'NSS'),
    'bw_mhz': re.compile(r'BW \[MHz\]'),
    'tx_power_current': re.compile(r'TX power for current rate \[dBm\]'),
    'tx_power_mgmt': re.compile(r'TX management power\s+\[dBm\]'),
}


def _rate_pair(line):
    """DUT prints '160 : BW [MHz]'. Older notes use 'BW [MHz]: 160'."""
    if ':' not in line:
        return None
    left, right = (part.strip() for part in line.split(':', 1))
    for key, label in _RATE_LABELS.items():
        if label.fullmatch(right):
            return key, left
        if label.fullmatch(left):
            return key, right.split()[0] if right else right
    return None


def parse_peer_rates(text):
    """Uplink/downlink MCS from PeerRatesInfo, plus the two current TX power fields."""
    current = None
    sections = {'uplink': {}, 'downlink': {}}
    powers = {}
    for line in text.splitlines():
        stripped = line.strip()
        if re.match(r'(?i)Data uplink rate info$', stripped):
            current = 'uplink'
            continue
        if re.match(r'(?i)Data downlink rate info$', stripped):
            current = 'downlink'
            continue
        if re.match(r'(?i)Mgmt uplink rate info$', stripped):
            current = None
            continue
        pair = _rate_pair(stripped)
        if pair is None:
            continue
        key, value = pair
        if key in ('tx_power_current', 'tx_power_mgmt'):
            powers[key] = value
        elif current in sections and key in ('mcs', 'nss', 'bw_mhz'):
            sections[current][key] = value
    if not sections['uplink'] and not sections['downlink']:
        single = {}
        for line in text.splitlines():
            pair = _rate_pair(line.strip())
            if pair and pair[0] in ('mcs', 'nss', 'bw_mhz'):
                single[pair[0]] = pair[1]
        if single:
            sections['uplink'] = sections['downlink'] = single
    return {'uplink': sections['uplink'], 'downlink': sections['downlink'], **powers}


def _bw_number(value):
    match = re.search(r'(\d+)', value or '')
    return match.group(1) if match else None


def parse_tx_power(text):
    """Regulatory/PSD limits and the 802.11be / 11be/bf rows keyed by MCS, NSS and bandwidth."""
    regulatory = re.search(r'(?im)^Total Tx power Regulatory limit:\s*(.+?)\s*$', text)
    psd = re.search(r'(?im)^Total Tx power PSD limit:\s*(.+?)\s*$', text)
    header = re.search(r'PhyMode\s+MCS\s+NSS\s+((?:\d+\s*MHz\s*)+)', text)
    bandwidths = re.findall(r'(\d+)\s*MHz', header.group(1)) if header else ['20', '40', '80', '160']
    rows = []
    for line in text.splitlines():
        match = re.match(r'(802\.11be|11be/bf)\s+(\d+)\s+(\d+)\s+(.+)$', line.strip())
        if not match:
            continue
        powers = re.findall(r'-?\d+(?:\.\d+)?', match.group(4))
        rows.append({'mode': match.group(1), 'mcs': int(match.group(2)), 'nss': int(match.group(3)),
                     'powers': dict(zip(bandwidths, powers))})
    return {'regulatory_limit': regulatory.group(1) if regulatory else None,
            'psd_limit': psd.group(1) if psd else None, 'rows': rows}


def rate_power_rows(table, rates):
    """Power of this peer's MCS/NSS/BW in both 802.11be and 11be/bf."""
    found = []
    for direction in ('uplink', 'downlink'):
        info = rates.get(direction) or {}
        try:
            mcs, nss = int(info.get('mcs')), int(info.get('nss'))
        except (TypeError, ValueError):
            continue
        bw = _bw_number(info.get('bw_mhz'))
        if not bw:
            continue
        for mode in ('802.11be', '11be/bf'):
            power = None
            for row in table['rows']:
                if row['mode'] == mode and row['mcs'] == mcs and row['nss'] == nss:
                    power = row['powers'].get(bw)
                    break
            found.append({'direction': direction, 'mode': mode, 'mcs': mcs, 'nss': nss,
                          'bw_mhz': bw, 'power': power})
    return found


class LowEventGate:
    def __init__(self):
        self.low = False
        self.next_id = 0
        self.previous_end = None

    def observe(self, status, start=None, end=None):
        # Match monitor.summarize: a gap also begins a separate low event.
        contiguous = start is None or self.previous_end is None or abs(self.previous_end - start) < .011
        first = status == 'LOW' and (not self.low or not contiguous)
        self.low = status == 'LOW'
        self.previous_end = end
        if first:
            event_id = self.next_id
            self.next_id += 1
            return event_id
        return None


def _timestamp():
    return datetime.now().astimezone().isoformat()


def _redact(text, password):
    return text.replace(password, '[REDACTED]') if password else text


class CommandFailed(RuntimeError):
    def __init__(self, code, stdout, stderr, password):
        self.code, self.stdout, self.stderr = code, stdout, stderr
        detail = _redact((stderr or stdout).strip(), password)[:500]
        super().__init__(f'sudo/command exit {code}: {detail}')


def peers_from_peerlist(stdout, stderr='', code=0):
    """An empty PeerList exit 255 means this VAP has no station, not a broken SSH session."""
    if code == 255 and not stdout.strip() and not stderr.strip():
        return []
    if code != 0 and not stdout.strip():
        raise CommandFailed(code, stdout, stderr, '')
    if not stdout.strip():
        return []
    return parse_peers(stdout)


def _sudo(client, command, password, cancel, deadline):
    if cancel.is_set():
        raise InterruptedError('SSH capture cancelled')
    if time.monotonic() >= deadline:
        raise TimeoutError('SSH command timed out')
    channel = client.get_transport().open_session(timeout=5)
    done = threading.Event()
    def watch_channel():
        # Paramiko exec_request acknowledgements do not use the socket read timeout.
        while not done.wait(.05):
            if cancel.is_set() or time.monotonic() >= deadline:
                channel.close()
                return
    threading.Thread(target=watch_channel, daemon=True).start()
    try:
        channel.settimeout(1)
        channel.exec_command(command)
        # No PTY: the password sent on stdin cannot be echoed as terminal input.
        channel.sendall((password + '\n').encode('utf-8'))
        channel.shutdown_write()
        out, err, size = [], [], 0
        while True:
            if cancel.is_set():
                raise InterruptedError('SSH capture cancelled')
            if time.monotonic() >= deadline:
                raise TimeoutError('SSH command timed out')
            for ready, receive, chunks in [(channel.recv_ready, channel.recv, out),
                                            (channel.recv_stderr_ready, channel.recv_stderr, err)]:
                while ready():
                    data = receive(32768)
                    if not data:
                        break
                    size += len(data)
                    if size > 2 * 1024 * 1024:
                        raise ValueError('SSH command output exceeded 2 MiB')
                    if cancel.is_set() or time.monotonic() >= deadline:
                        raise TimeoutError('SSH command interrupted or timed out')
                    chunks.append(data)
            if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                code = channel.recv_exit_status()
                break
            time.sleep(.02)
        stdout, stderr = (b''.join(parts).decode('utf-8', errors='replace') for parts in (out, err))
        if code != 0:
            raise CommandFailed(code, stdout, stderr, password)
        return stdout
    except Exception as exc:
        if cancel.is_set():
            raise InterruptedError('SSH capture cancelled') from exc
        if time.monotonic() >= deadline:
            raise TimeoutError('SSH command timed out') from exc
        raise
    finally:
        done.set()
        channel.close()


def _save_host_keys(client, path):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.ssh-hosts-', delete=False) as handle:
            temporary = Path(handle.name)
        client.save_host_keys(str(temporary))
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def query_station(client, settings, password, cancel, deadline):
    """Read peer rates on an already open SSH session."""
    result = {'source': 'iw_station', 'host': settings.host, 'port': settings.port,
              'vap': settings.vap, 'started_at': _timestamp(), 'peers': []}
    try:
        raw = _sudo(client, sudo_command(settings.vap, 'peerlist'), password, cancel, deadline)
        peers = peers_from_peerlist(raw)
    except CommandFailed as exc:
        raw = exc.stdout
        peers = peers_from_peerlist(exc.stdout, exc.stderr, exc.code)
        if not peers:
            result['peerlist_note'] = '這個 VAP 目前沒有 station（PeerList exit 255）。'
    result['peerlist'] = _redact(raw, password)
    power_table = None
    try:
        raw = _sudo(client, sudo_command(settings.vap, 'tx_power'), password, cancel, deadline)
        power_table = parse_tx_power(raw)
        result['regulatory_limit'] = power_table['regulatory_limit']
        result['psd_limit'] = power_table['psd_limit']
    except Exception as exc:
        result['tx_power_error'] = _redact(str(exc), password)
        if cancel.is_set() or time.monotonic() >= deadline:
            raise
    for mac in peers:
        if cancel.is_set():
            raise InterruptedError('SSH capture cancelled')
        peer = {'mac': mac}
        result['peers'].append(peer)
        try:
            raw = _sudo(client, sudo_command(settings.vap, 'station', mac), password, cancel, deadline)
            peer['raw'] = _redact(raw, password)
            peer.update(parse_station(peer['raw'], mac, settings.vap), status='OK')
        except Exception as exc:
            peer.update(status='ERROR', error=_redact(str(exc), password))
            if cancel.is_set() or time.monotonic() >= deadline:
                raise
        try:
            raw = _sudo(client, sudo_command(settings.vap, 'peerratesinfo', mac), password, cancel, deadline)
            peer['rates_raw'] = _redact(raw, password)
            peer['rates'] = parse_peer_rates(raw)
            if power_table:
                peer['power_rows'] = rate_power_rows(power_table, peer['rates'])
        except Exception as exc:
            peer['rates_error'] = _redact(str(exc), password)
            if cancel.is_set() or time.monotonic() >= deadline:
                raise
        try:
            raw = _sudo(client, sudo_command(settings.vap, 'peerflowstatus', mac), password, cancel, deadline)
            apply_flow_rssi(peer, raw)
        except Exception as exc:
            apply_flow_rssi(peer, '')
            peer['flow_error'] = _redact(str(exc), password)
            if cancel.is_set() or time.monotonic() >= deadline:
                raise
    result['status'] = 'OK' if peers else 'NO_PEERS'
    failed = sum(p['status'] == 'ERROR' for p in result['peers'])
    if failed:
        result.update(status='ERROR', error=f'{failed}/{len(peers)} 個 peer 查詢失敗，請查看 peers 錯誤明細。')
    result['finished_at'] = _timestamp()
    return result


def open_client(settings, password, known_hosts, cancel, approve_host=None):
    """Open one technician session. Caller closes it."""
    if not password or any(c in password for c in ('\r', '\n', '\0')):
        raise ValueError('請輸入本次 SSH/sudo su 密碼，密碼不可包含換行。')
    import paramiko
    known_hosts = Path(known_hosts)
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    if known_hosts.exists():
        client.load_host_keys(str(known_hosts))

    class ConfirmNewHost(paramiko.MissingHostKeyPolicy):
        def missing_host_key(self, ssh, hostname, key):
            fingerprint = 'SHA256:' + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')
            info = {'host': hostname, 'type': key.get_name(), 'fingerprint': fingerprint}
            if cancel.is_set() or approve_host is None or not approve_host(info):
                raise paramiko.SSHException(f'主機指紋尚未確認：{hostname} {fingerprint}；請先使用「測試 SSH/Station」。')
            ssh.get_host_keys().add(hostname, key.get_name(), key)
            _save_host_keys(ssh, known_hosts)

    client.set_missing_host_key_policy(ConfirmNewHost())
    if cancel.is_set():
        raise InterruptedError('SSH capture cancelled')
    client.connect(settings.host, port=settings.port, username=settings.username, password=password,
                   timeout=7, banner_timeout=7, auth_timeout=7, channel_timeout=7,
                   allow_agent=False, look_for_keys=False)
    return client


def _client_alive(client):
    get_transport = getattr(client, 'get_transport', None)
    if get_transport is None:
        return False
    try:
        transport = get_transport()
    except Exception:
        return False
    return transport is not None and transport.is_active()


DUT_SAMPLER = r'''#!/bin/sh
PATH=/sbin:/usr/sbin:/bin:/usr/bin
OUT=$1
STOP=$2
VAP=$3
RADIO=$4
n=0
while [ ! -f "$STOP" ]; do
  tick=$(date +%s)
  {
    echo "@@SAMPLE $n"
    echo "@@TIME $(date +%Y-%m-%dT%H:%M:%S%z)"
    echo "@@PEERLIST"
    peers=$(dwpal_cli "$VAP" PeerList 2>/dev/null || true)
    printf '%s\n' "$peers"
    echo "@@TXPOWER"
    cat "/proc/net/mtlk/$RADIO/tx_power" 2>/dev/null || true
    printf '%s\n' "$peers" | tr -d '\r' | while read -r mac; do
      mac=$(printf '%s' "$mac" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
      case "$mac" in
        [0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f]:[0-9A-Fa-f][0-9A-Fa-f])
          echo "@@STATION $mac"
          iw dev "$VAP" station get "$mac" 2>/dev/null || true
          echo "@@RATES $mac"
          dwpal_cli "$VAP" PeerRatesInfo "$mac" 2>/dev/null || true
          echo "@@FLOW $mac"
          dwpal_cli "$VAP" PeerFlowStatus "$mac" 2>&1 || true
          ;;
      esac
    done
    echo "@@DONE"
  } >> "$OUT"
  n=$((n + 1))
  now=$(date +%s)
  waits=0
  while [ "$now" = "$tick" ] && [ "$waits" -lt 20 ]; do
    sleep 0.05
    now=$(date +%s)
    waits=$((waits + 1))
  done
done
echo "@@END" >> "$OUT"
'''


def _root_shell(command):
    return "sudo -S -p '' -- su -c " + shlex.quote('PATH=/sbin:/usr/sbin:/bin:/usr/bin; ' + command)


def _dut_sections(chunk):
    parts = re.split(r'(?m)^@@([A-Z]+)(?: ([^\n]+))?\s*$', chunk)
    sections = {}
    index = 1
    while index + 2 < len(parts):
        kind, arg, body = parts[index], parts[index + 1], parts[index + 2]
        sections.setdefault(kind, []).append((arg, body))
        index += 3
    return sections


def parse_dut_log(text, vap):
    """Turn one DUT sampler log into per-second station results."""
    results = []
    for chunk in re.split(r'(?m)^@@SAMPLE \d+\s*$', text)[1:]:
        sections = _dut_sections(chunk)
        result = {'source': 'dut_script', 'vap': vap, 'peers': [], 'status': 'NO_PEERS'}
        peer_body = sections.get('PEERLIST', [(None, '')])[0][1]
        try:
            macs = peers_from_peerlist(peer_body) if 'peer(s) connected' in peer_body else [
                mac.upper() for mac in re.findall(r'(?m)^\s*(' + MAC + r')\s*$', peer_body)]
        except CommandFailed:
            macs = []
        if not macs and peer_body.strip() and 'peer(s) connected' not in peer_body:
            result['peerlist_note'] = 'PeerList 沒有 station。'
        power_body = sections.get('TXPOWER', [(None, '')])[0][1]
        if power_body.strip():
            # Radio configuration differs from the bandwidth of a peer's current rate.
            channel = re.search(r'(?m)^\s*Current Channel Number:\s*(\d+)', power_body)
            width = re.search(r'(?im)^\s*Current Channel Width:\s*(\d+)\s*MHz', power_body)
            if channel:
                result['channel'] = int(channel[1])
            if width:
                result['channel_bw_mhz'] = int(width[1])
            table = parse_tx_power(power_body)
            result['regulatory_limit'] = table['regulatory_limit']
            result['psd_limit'] = table['psd_limit']
        else:
            table = None
        stations = {mac.upper(): body for mac, body in sections.get('STATION', [])}
        rates = {mac.upper(): body for mac, body in sections.get('RATES', [])}
        flows = {mac.upper(): body for mac, body in sections.get('FLOW', [])}
        for mac in macs:
            peer = {'mac': mac}
            try:
                peer['raw'] = stations.get(mac, '')
                peer.update(parse_station(peer['raw'], mac, vap), status='OK')
            except Exception as exc:
                peer.update(status='ERROR', error=str(exc))
            try:
                peer['rates'] = parse_peer_rates(rates.get(mac, ''))
                if table:
                    peer['power_rows'] = rate_power_rows(table, peer['rates'])
            except Exception as exc:
                peer['rates_error'] = str(exc)
            if mac in flows:
                apply_flow_rssi(peer, flows[mac])
            result['peers'].append(peer)
        if result['peers']:
            failed = sum(peer.get('status') == 'ERROR' for peer in result['peers'])
            result['status'] = 'ERROR' if failed else 'OK'
            if failed:
                result['error'] = f'{failed}/{len(result["peers"])} 個 peer 解析失敗。'
        stamp = sections.get('TIME', [(None, None)])[0][0]
        if stamp:
            result['dut_time'] = stamp
        results.append(result)
    return results


def _clock(text):
    """Wall time without the zone. The DUT often labels local time as +0000."""
    match = re.match(r'(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})', text or '')
    if not match:
        return None
    return datetime.fromisoformat(match.group(1) + 'T' + match.group(2))


def pair_dut_samples(triggers, parsed):
    """Use the iperf interval clock even when stdout delivers multiple rows at once."""
    if triggers and all(t.get('interval_end') is not None for t in triggers):
        # The earliest inferred start minimizes buffering delay. DUT clocks have
        # whole-second precision and may label local wall time as UTC.
        starts = [datetime.fromisoformat(t['detected_at']).replace(tzinfo=None)
                  - timedelta(seconds=t['interval_end']) for t in triggers if t.get('detected_at')]
        if starts:
            # Round the anchor once. Sub-second iperf jitter must not move two
            # adjacent one-second intervals into the same DUT slot.
            start = (min(starts) + timedelta(milliseconds=500)).replace(microsecond=0)
            by_second = {_clock(s.get('dut_time')): s for s in parsed}
            paired = []
            for trigger in triggers:
                second = start + timedelta(seconds=round(trigger['interval_end']))
                paired.append((trigger, by_second.pop(second, None)))
            return paired, list(by_second.values())
    # Older callers only recorded the time the line was received.
    used = set()
    paired = []
    for trigger in triggers:
        moment = _clock(trigger.get('detected_at', ''))
        best = None
        best_gap = None
        for index, sample in enumerate(parsed):
            if index in used:
                continue
            sample_time = _clock(sample.get('dut_time', ''))
            if moment is None or sample_time is None:
                continue
            gap = abs((moment - sample_time).total_seconds())
            if best is None or gap < best_gap:
                best, best_gap = index, gap
        if best is not None and best_gap <= 1.5:
            used.add(best)
            paired.append((trigger, parsed[best]))
        else:
            paired.append((trigger, None))
    extras = [sample for index, sample in enumerate(parsed) if index not in used]
    return paired, extras


def deploy_sampler(client, settings, password, cancel):
    """Install a root script that samples into /tmp once a second."""
    token = secrets.token_hex(8)
    base = f'/tmp/iperf-monitor-{token}'
    sftp = client.open_sftp()
    try:
        with sftp.file(base + '.sh', 'w') as handle:
            handle.write(DUT_SAMPLER)
        sftp.chmod(base + '.sh', 0o755)
    finally:
        sftp.close()
    radio = radio_name(settings.vap)
    launch = ' '.join(shlex.quote(part) for part in (
        'sh', base + '.sh', base + '.out', base + '.stop', settings.vap, radio))
    launch += ' >/dev/null 2>&1 &'
    _sudo(client, _root_shell(launch), password, cancel, time.monotonic() + 15)
    return base


def wait_for_station(client, base, vap, cancel, timeout=15):
    """Only complete records can unlock iperf. The sampler may still be writing."""
    deadline = time.monotonic() + timeout
    sftp = client.open_sftp()
    try:
        sftp.get_channel().settimeout(5)
        while time.monotonic() < deadline and not cancel.is_set():
            try:
                with sftp.file(base + '.out', 'r') as handle:
                    data = handle.read().decode('utf-8', 'replace')
            except FileNotFoundError:
                data = ''
            complete, marker, _ = data.rpartition('@@DONE\n')
            if marker and any(s['status'] == 'OK' for s in parse_dut_log(complete, vap)):
                return
            cancel.wait(.25)
        if cancel.is_set():
            raise InterruptedError('已停止 SSH 採樣。')
        raise TimeoutError(f'{vap} 未取得有效 Station 樣本，請確認介面與連線。')
    finally:
        sftp.close()


def collect_sampler(client, settings, password, cancel, base):
    """Ask the DUT script to stop, then read its /tmp log back over SFTP."""
    sftp = client.open_sftp()
    try:
        with sftp.file(base + '.stop', 'w') as handle:
            handle.write('1\n')
        token = base.rsplit('-', 1)[-1]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not cancel.is_set():
            listing = _sudo(client, _root_shell(f'ps | grep {token} | grep -v grep || true'),
                            password, cancel, time.monotonic() + 8)
            if token not in listing:
                break
            time.sleep(0.25)
        with sftp.file(base + '.out', 'r') as handle:
            text = handle.read().decode('utf-8', 'replace')
        for suffix in ('.sh', '.stop', '.out'):
            try:
                sftp.remove(base + suffix)
            except IOError:
                pass
        return text
    finally:
        sftp.close()


def capture(settings, password, known_hosts, cancel=None, approve_host=None):
    """Return iw station details for all peers, with bounded execution time."""
    settings = coerce_settings(settings)
    result = {'status': 'DISABLED', 'source': 'iw_station', 'host': settings.host, 'port': settings.port,
              'vap': settings.vap, 'started_at': _timestamp(), 'peers': []}
    if not settings.active:
        return result  # Blank IP never opens a socket or requires Paramiko/password.
    cancel = cancel or threading.Event()
    client = None
    done = threading.Event()
    try:
        client = open_client(settings, password, known_hosts, cancel, approve_host)

        def watch_cancel():
            while not done.wait(.1):
                if cancel.is_set():
                    client.close()

        threading.Thread(target=watch_cancel, daemon=True).start()
        result = query_station(client, settings, password, cancel, time.monotonic() + 45)
    except Exception as exc:
        result['status'] = 'CANCELLED' if cancel.is_set() else 'ERROR'
        result['error'] = _redact(str(exc), password)
        result['finished_at'] = _timestamp()
    finally:
        done.set()
        if client is not None:
            client.close()
    return result


class McsDispatcher:
    """Low events run one capture at a time. Per-second samples share one SSH session and are not dropped."""
    def __init__(self, settings, password, output, events, known_hosts):
        self.settings, self.password = coerce_settings(settings), password
        self.output, self.events, self.known_hosts = Path(output), events, known_hosts
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.thread = None
        self.sample_thread = None
        self.pending = queue.Queue()
        self.sampling = False
        self.closed = False
        self.ready = threading.Event()
        self.start_error = None
        self.preflight = False

    @property
    def busy(self):
        one_shot = self.thread is not None and self.thread.is_alive()
        return one_shot or self.sampling

    def _emit(self, result):
        with self.lock:
            try:
                with (self.output / 'mcs-events.jsonl').open('a', encoding='utf-8') as handle:
                    handle.write(json.dumps(result, ensure_ascii=False) + '\n')
                append_ssh_csv(self.output / 'ssh-station.csv', result)
            except OSError as exc:
                result = {**result, 'status': 'ERROR', 'error': f'Station 紀錄儲存失敗：{exc}'}
        self.events.put(('mcs', result))

    def submit(self, event_id, sample, *, quiet_if_busy=False, scope='low'):
        if not self.settings.active:
            return
        trigger = {'event_id': event_id, 'scope': scope, 'triggered_at': _timestamp(),
                   'detected_at': sample.get('observed_at', ''),
                   'interval_start': sample['start'], 'interval_end': sample['end'], 'mbps': sample['mbps']}
        if self.closed:
            self._emit({**trigger, 'status': 'CANCELLED', 'error': '測試已停止。'})
            return
        if scope == 'sample':
            self.pending.put(trigger)
            if not self.preflight:
                self._ensure_sampler()
            return
        if self.busy:
            if quiet_if_busy:
                return
            self._emit({**trigger, 'status': 'SKIPPED_BUSY', 'error': '前一個 Station 查詢尚未結束。'})
            return
        self._emit({**trigger, 'status': 'RUNNING'})
        def work():
            try:
                result = capture(self.settings, self.password, self.known_hosts, self.cancel)
            except Exception as exc:
                result = {'status': 'ERROR', 'error': _redact(str(exc), self.password)}
            self._emit({**trigger, **result})
        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def prepare(self, stop, stop_at=None):
        """Block the measurement worker, never Tk, until a Station is readable."""
        self.preflight = True
        deadline = time.monotonic() + 60
        while True:
            now = time.monotonic()
            if stop.is_set() or self.cancel.is_set() or (stop_at is not None and now >= stop_at):
                self.close()
                raise InterruptedError('測試已停止或已達排程時間。')
            if now >= deadline:
                self.close()
                raise TimeoutError('SSH Station 啟動逾時。')
            if self.sample_thread is None:
                self._ensure_sampler()
            if self.ready.wait(.1):
                if self.cancel.is_set() or stop.is_set():
                    self.close()
                    raise InterruptedError('已停止 SSH 採樣。')
                if self.start_error is not None:
                    raise RuntimeError(self.start_error)
                return

    def _ensure_sampler(self):
        if self.sample_thread is None or not self.sample_thread.is_alive():
            self.sampling = True
            self.sample_thread = threading.Thread(target=self._sample_loop, daemon=True)
            self.sample_thread.start()

    def _sample_loop(self):
        """DUT script samples every second into /tmp. Pull the log once the run ends."""
        client = None
        triggers = []
        self.sampling = True
        try:
            client = open_client(self.settings, self.password, self.known_hosts, self.cancel)
            base = deploy_sampler(client, self.settings, self.password, self.cancel)
            if self.preflight:
                try:
                    wait_for_station(client, base, self.settings.vap, self.cancel)
                except Exception as exc:
                    self.closed = True
                    self.start_error = _redact(str(exc), self.password)
            self.ready.set()
            while not self.closed and not self.cancel.is_set():
                try:
                    triggers.append(self.pending.get(timeout=0.2))
                except queue.Empty:
                    continue
            while True:
                try:
                    triggers.append(self.pending.get_nowait())
                except queue.Empty:
                    break
            if self.preflight and triggers:
                self.cancel.wait(1.1)  # Cover the final rounded interval boundary.
            text = collect_sampler(client, self.settings, self.password, self.cancel, base)
            (self.output / 'ssh-dut.log').write_text(text, encoding='utf-8')
            if self.start_error is not None:
                return
            parsed = parse_dut_log(text, self.settings.vap)
            paired, _ = pair_dut_samples(triggers, parsed)
            for trigger, sample in paired:
                if sample is None:
                    self._emit({**trigger, 'status': 'ERROR', 'error': '這一秒沒有對到 DUT 樣本。',
                                'finished_at': _timestamp()})
                else:
                    self._emit({**trigger, **sample, 'host': self.settings.host,
                                'started_at': sample.get('dut_time'), 'finished_at': _timestamp()})
        except Exception as exc:
            if not self.ready.is_set():
                self.start_error = _redact(str(exc), self.password)
                self.ready.set()
            self._emit({'status': 'CANCELLED' if self.cancel.is_set() else 'ERROR', 'scope': 'sample',
                        'error': _redact(str(exc), self.password), 'finished_at': _timestamp()})
        finally:
            close = getattr(client, 'close', None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass
            self.sampling = False

    def finish(self):
        """Iperf has stopped. Keep the session until every queued second is read."""
        self.closed = True

    def close(self, timeout=0):
        self.closed = True
        self.cancel.set()
        if self.thread is not None:
            self.thread.join(timeout=timeout)
        if self.sample_thread is not None:
            self.sample_thread.join(timeout=timeout)


SSH_CSV_FIELDS = [
    'event_id', 'scope', 'status', 'detected_at', 'triggered_at', 'started_at', 'finished_at',
    'host', 'vap', 'mbps', 'interval_start', 'interval_end',
    'regulatory_limit', 'psd_limit', 'error', 'peerlist_note',
    'mac', 'peer_status', 'peer_error',
    'inactive_time', 'signal', 'signal_avg', 'tx_bitrate', 'rx_bitrate',
    'uplink_mcs', 'uplink_nss', 'uplink_bw_mhz',
    'downlink_mcs', 'downlink_nss', 'downlink_bw_mhz',
    'tx_power_current_dbm', 'tx_power_mgmt_dbm',
    'power_80211be_uplink', 'power_11be_bf_uplink',
    'power_80211be_downlink', 'power_11be_bf_downlink',
    'rates_error', 'flow_error',
]
_POWER_COLUMNS = {'802.11be': 'power_80211be', '11be/bf': 'power_11be_bf'}


def ssh_csv_rows(result):
    """One flat row per station. A capture with no station still keeps one row."""
    peers = result.get('peers') or [None]
    rows = []
    for peer in peers:
        peer = peer or {}
        rates = peer.get('rates') or {}
        uplink, downlink = rates.get('uplink') or {}, rates.get('downlink') or {}
        row = {name: '' for name in SSH_CSV_FIELDS}
        for key in ('event_id', 'scope', 'status', 'detected_at', 'triggered_at', 'started_at',
                    'finished_at', 'host', 'vap', 'mbps', 'interval_start', 'interval_end',
                    'regulatory_limit', 'psd_limit', 'error', 'peerlist_note'):
            value = result.get(key)
            row[key] = '' if value is None else value
        row.update({
            'mac': peer.get('mac') or '',
            'peer_status': peer.get('status') or '',
            'peer_error': peer.get('error') or '',
            'inactive_time': peer.get('inactive_time') or '',
            'signal': peer.get('signal') or '',
            'signal_avg': peer.get('signal_avg') or '',
            'tx_bitrate': peer.get('tx_bitrate') or '',
            'rx_bitrate': peer.get('rx_bitrate') or '',
            'uplink_mcs': uplink.get('mcs') or '',
            'uplink_nss': uplink.get('nss') or '',
            'uplink_bw_mhz': uplink.get('bw_mhz') or '',
            'downlink_mcs': downlink.get('mcs') or '',
            'downlink_nss': downlink.get('nss') or '',
            'downlink_bw_mhz': downlink.get('bw_mhz') or '',
            'tx_power_current_dbm': rates.get('tx_power_current') or '',
            'tx_power_mgmt_dbm': rates.get('tx_power_mgmt') or '',
            'rates_error': peer.get('rates_error') or '',
            'flow_error': peer.get('flow_error') or '',
        })
        for item in peer.get('power_rows') or []:
            prefix = _POWER_COLUMNS.get(item.get('mode'))
            if prefix and item.get('direction') in ('uplink', 'downlink') and item.get('power') is not None:
                row[f"{prefix}_{item['direction']}"] = item['power']
        rows.append(row)
    return rows


def append_ssh_csv(path, result):
    path = Path(path)
    new = not path.exists() or path.stat().st_size == 0
    with path.open('a', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=SSH_CSV_FIELDS, extrasaction='ignore')
        if new:
            writer.writeheader()
        writer.writerows(ssh_csv_rows(result))
        handle.flush()


def result_label(result):
    """Compact table text; the detail panel and JSONL retain full evidence."""
    if not result:
        return '未啟用'
    if result['status'] == 'OK':
        return '; '.join(f"{p['mac']}: TX {(p.get('tx_bitrate') or '未提供').split(' MBit/s')[0]} / RX {(p.get('rx_bitrate') or '未提供').split(' MBit/s')[0]}" for p in result['peers'])
    return {'RUNNING': '查詢中', 'NO_PEERS': '無連線 peer', 'ERROR': '查詢錯誤',
            'CANCELLED': '已取消', 'SKIPPED_BUSY': '略過：前次查詢中',
            'DISABLED': '未啟用'}.get(result['status'], result['status'])


def format_capture(result):
    """Readable station fields, plus capture context and explicit per-peer failures."""
    lines = [f"狀態：{result['status']}"]
    labels = {'event_id': '事件編號（從 1 起）', 'detected_at': 'Fail 偵測日期時間（本機）',
              'host': 'SSH IP', 'vap': 'VAP', 'triggered_at': 'SSH 觸發時間',
              'started_at': 'SSH 查詢開始', 'finished_at': 'SSH 查詢結束', 'error': '錯誤',
              'regulatory_limit': 'Total Tx power Regulatory limit',
              'psd_limit': 'Total Tx power PSD limit', 'tx_power_error': 'tx_power 錯誤',
              'peerlist_note': 'PeerList'}
    for key, label in labels.items():
        if key in result:
            value = result[key] + 1 if key == 'event_id' else str(result[key]).replace('T', ' ') if key.endswith('_at') else result[key]
            lines.append(f'{label}: {value or "未提供"}')
    for peer in result.get('peers', []):
        lines.extend(['', f"Station {peer['mac']} (on {peer.get('vap', result.get('vap', '—'))})"])
        if peer.get('error'):
            lines.append(f"錯誤：{peer['error']}")
        for label, key in STATION_FIELDS.items():
            lines.append(f"{label}: {peer.get(key) or '未提供'}")
        rates = peer.get('rates') or {}
        for direction, title in (('uplink', 'uplink'), ('downlink', 'downlink')):
            info = rates.get(direction) or {}
            lines.append(f"{title} MCS index: {info.get('mcs') or '未提供'}")
            lines.append(f"{title} NSS: {info.get('nss') or '未提供'}")
            lines.append(f"{title} BW [MHz]: {info.get('bw_mhz') or '未提供'}")
        lines.append(f"TX power for current rate [dBm]: {rates.get('tx_power_current') or '未提供'}")
        lines.append(f"TX management power [dBm]: {rates.get('tx_power_mgmt') or '未提供'}")
        for row in peer.get('power_rows') or []:
            value = row['power'] if row.get('power') is not None else '未提供'
            lines.append(f"{row['mode']} power ({row['direction']} MCS {row['mcs']} NSS {row['nss']} BW {row['bw_mhz']}): {value}")
        if peer.get('rates_error'):
            lines.append(f"peerratesinfo：{peer['rates_error']}")
        if peer.get('flow_error'):
            lines.append(f"PeerFlowStatus：{peer['flow_error']}")
    return '\n'.join(lines)
