"""Exercise the monitor against disposable Linux counter trees."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dorado import monitor
from dorado.target import wwpn


A, B = '21000024ff010001', '21000024ff010002'
LUN = '60014050000000000000000000000001'


def counters(path, **values):
    path.mkdir(exist_ok=True, parents=True)
    for name, value in values.items():
        (path / name).write_text(str(value) + '\n')


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sys = self.root / 'sys'
        self.target = self.sys / 'kernel/config/target'
        self.core = self.target / 'core/fileio_10001' / ('dl_' + LUN) / 'statistics/scsi_lu'
        self.hba = self.sys / 'class/fc_host/host3/statistics'
        device = self.root.stat().st_dev
        self.disk = self.sys / 'dev/block' / f'{os.major(device)}:{os.minor(device)}'
        self.disk.mkdir(parents=True)
        self.state = dict(device='0000011234567890abcd', mode='lio',
                          ports=[dict(protocol='FC', address=p, enabled=True) for p in (A, B)],
                          network=dict(fc={A: dict(host='host3')}),
                          volumes=[dict(wwn=LUN, slot=1, paths=[
                              dict(protocol='FC', target_wwn=p) for p in (A, A, B)
                          ] + [dict(protocol='iSCSI')])])
        self.perf = monitor.Performance(sys=self.sys)

    def port(self, port):
        return self.target / 'qla2xxx' / wwpn(port) / 'tpgt_1/lun/lun_1/statistics/scsi_tgt_port'

    def sample(self, now):
        return self.perf.sample(self.state, self.root, now)

    def test_lun_is_counted_once_despite_multiple_paths_and_ports_split_traffic(self):
        counters(self.core, num_cmds=1000, read_mbytes=15, write_mbytes=50)
        for port in A, B:
            counters(self.port(port), in_cmds=10, read_mbytes=3, write_mbytes=7)
        self.assertEqual('warming', self.sample(10)['array']['status'])
        counters(self.core, num_cmds=1200, read_mbytes=21, write_mbytes=60)
        counters(self.port(A), in_cmds=90, read_mbytes=7, write_mbytes=9)
        counters(self.port(B), in_cmds=30, read_mbytes=3, write_mbytes=13)
        data = self.sample(12)
        for scope in ('array', 'lun:' + LUN):
            self.assertEqual(100, data[scope]['scsi_ops_s'])
            self.assertEqual(3, data[scope]['read_mib_s'])
            self.assertEqual(5, data[scope]['write_mib_s'])
            self.assertEqual(8, data[scope]['mib_s'])
        self.assertIn('fc', data)
        self.assertEqual(50, data['fc']['scsi_ops_s'])
        self.assertEqual(6, data['fc']['mib_s'])
        self.assertEqual(3, data['fc']['ports'][B]['mib_s'])
        self.assertEqual(40, data['fc:' + A]['scsi_ops_s'])
        self.assertEqual(10, data['fc:' + B]['scsi_ops_s'])
        self.assertEqual(2, data['fc:' + A]['read_mib_s'])
        self.assertEqual(3, data['fc:' + B]['write_mib_s'])
        self.assertEqual(40, data['lun:' + LUN]['fc'][A]['scsi_ops_s'])
        self.assertEqual(0, self.sample(16)['array']['scsi_ops_s'])

    def test_fc_frames_and_error_increments_survive_absent_lio_and_unsupported_fields(self):
        counters(self.hba, tx_frames='0x100', rx_frames=100, invalid_crc_count=7,
                 loss_of_sync_count='0xffffffffffffffff', loss_of_signal_count='-1',
                 link_failure_count='broken')
        self.sample(2)
        counters(self.hba, tx_frames='0x140', rx_frames=132, invalid_crc_count=10)
        row = self.sample(6)['fc:' + A]
        self.assertEqual('unavailable', row['status'])
        self.assertEqual((16, 8), (row['tx_fps'], row['rx_fps']))
        self.assertEqual(10, row['errors']['invalid_crc_count']['total'])
        self.assertEqual(3, row['errors']['invalid_crc_count']['delta'])
        for field in ('loss_of_sync_count', 'loss_of_signal_count', 'link_failure_count'):
            self.assertIsNone(row['errors'][field]['total'])
        counters(self.hba, tx_frames=1, invalid_crc_count=0)
        row = self.sample(9)['fc:' + A]
        self.assertIsNone(row['tx_fps'])
        self.assertIsNone(row['errors']['invalid_crc_count']['delta'])
        self.state['network']['fc'][A]['host'] = 'host8'
        counters(self.hba.parents[1] / 'host8/statistics', tx_frames=1000)
        self.assertIsNone(self.sample(12)['fc:' + A]['tx_fps'])

    def test_backend_uses_only_device_of_data_dir_and_separates_read_write(self):
        stat = self.disk / 'stat'
        stat.write_text('10 0 128 11 20 0 64 30 7 100 200 0 0 0 0 0 0')
        self.sample(3)
        stat.write_text('14 0 4224 19 22 0 2112 40 1 600 3200')
        row = self.sample(5)['disk']
        for field, value in dict(iops=3, read_iops=2, write_iops=1, read_mib_s=1,
                                 write_mib_s=.5, await_ms=3, read_await_ms=2,
                                 write_await_ms=5, io_kib=512, queue_depth=1.5,
                                 in_flight=1, util_pct=25).items():
            self.assertEqual(value, row[field], field)
        idle = self.sample(6)['disk']
        self.assertEqual(0, idle['iops'])
        self.assertIsNone(idle['await_ms'])
        self.assertIsNone(idle['io_kib'])
        stat.write_text('123 invalid')
        self.assertEqual('unavailable', self.sample(7)['disk']['status'])

    def test_reset_missing_new_and_detached_lun_never_create_spikes(self):
        counters(self.core, num_cmds=40, read_mbytes=10, write_mbytes=12)
        self.sample(1)
        counters(self.core, num_cmds=1)
        self.assertEqual('reset', self.sample(4)['array']['status'])
        counters(self.core, read_mbytes='bad')
        self.assertEqual('unavailable', self.sample(6)['array']['status'])
        counters(self.core, read_mbytes=30)
        self.assertEqual('warming', self.sample(7)['array']['status'])
        self.state['volumes'].append(dict(wwn='6' * 32, slot=2, paths=[dict(protocol='iSCSI')]))
        data = self.sample(9)
        self.assertEqual('unavailable', data['array']['status'])
        self.assertIsNone(data['array']['mib_s'])
        self.assertEqual('ok', data['lun:' + LUN]['status'])
        self.state['volumes'].pop()
        paths = self.state['volumes'][0].pop('paths')
        self.state['volumes'][0]['paths'] = []
        self.assertEqual('unmapped', self.sample(10)['array']['status'])
        self.state['volumes'][0]['paths'] = paths
        self.assertEqual('warming', self.sample(11)['array']['status'])
        self.assertEqual('warming', self.sample(11)['array']['status'])
        self.assertEqual('warming', self.sample(50)['array']['status'])

    def test_missing_port_does_not_hide_other_port_or_claim_partial_fc_total(self):
        counters(self.port(A), in_cmds=10, read_mbytes=1, write_mbytes=0)
        self.sample(1)
        counters(self.port(A), in_cmds=16, read_mbytes=7)
        data = self.sample(4)
        self.assertIn('fc', data)
        self.assertEqual('unavailable', data['fc']['status'])
        self.assertIsNone(data['fc']['mib_s'])
        self.assertEqual(2, data['fc']['ports'][A]['mib_s'])

    def test_shared_fc_port_has_per_pool_io_and_one_set_of_hba_counters(self):
        other = '60014050000000000000000000000002'
        other_core = self.core.parents[2] / ('dl_' + other) / 'statistics/scsi_lu'
        other_path = self.port(A).parents[2] / 'lun_2/statistics/scsi_tgt_port'
        self.state['pools'] = [dict(id='0'), dict(id='7')]
        self.state['volumes'] = [dict(wwn=wwn, slot=slot, pool_id=pool,
                                      paths=[dict(protocol='FC', target_wwn=A)] * 2)
                                 for slot, wwn, pool in [(1, LUN, '0'), (2, other, '7')]]
        for i in (0, 1):
            for core, path, rate in [(self.core, self.port(A), 3), (other_core, other_path, 7)]:
                counters(core, num_cmds=i*rate, read_mbytes=i*rate, write_mbytes=0)
                counters(path, in_cmds=i*rate, read_mbytes=i*rate, write_mbytes=0)
            counters(self.hba, invalid_crc_count=i*2)
            data = self.sample(i+1)
        self.assertEqual(10, data['array']['mib_s'])
        self.assertEqual(10, data['fc:'+A]['mib_s'])
        self.assertEqual(3, data['pool:0']['fc'][A]['mib_s'])
        self.assertEqual(7, data['pool:7']['mib_s'])
        self.assertEqual(2, data['fc:'+A]['errors']['invalid_crc_count']['delta'])
        self.assertNotIn("errors", data['pool:7']['fc'][A])
        self.assertIs(data["disk:0"], data["disk:7"])
        other_core.joinpath("num_cmds").unlink()
        data = self.sample(3)
        self.assertEqual('unavailable', data['array']['status'])
        self.assertEqual('unavailable', data['pool:7']['status'])
        self.assertEqual('ok', data['pool:0']['status'])
        self.state["volumes"][1]["slot"] = None
        data = self.sample(4)
        self.assertEqual("unavailable", data["fc:" + A]["status"])
        self.assertEqual("unavailable", data["pool:7"]["fc"][A]["status"])
        self.assertEqual("ok", data["pool:0"]["fc"][A]["status"])

    def test_sim_does_not_read_host_counters(self):
        self.state['mode'] = 'sim'
        with patch.object(Path, 'read_text', side_effect=AssertionError('reading host')):
            data = self.sample(3)
        self.assertEqual('sim', data['array']['status'])
        self.assertIsNone(data['array']['mib_s'])
        self.assertEqual('sim', data['disk']['status'])
