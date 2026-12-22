"""Deterministic macOS fixtures. No access to the running machine is needed."""

import ctypes as ct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import mac_resources as resources


class BindingTests(unittest.TestCase):
    def test_missing_darwin_symbol_is_a_partial_read(self):
        volume = SimpleNamespace(total=100, free=60)
        with patch.object(resources.sys, 'platform', 'darwin'), patch.object(resources, 'ct') as binding, \
             patch.object(resources.shutil, 'disk_usage', return_value=volume):
            binding.c_uint32.in_dll.side_effect = ValueError("not exported")
            result = resources.snapshot('/fixture')
        self.assertIsNone(result['memory'])
        self.assertIsNone(result['cpu_percent'])
        self.assertEqual(result['disk'], {'used': 40, 'total': 100})


class MacResourcesTests(unittest.TestCase):
    def setUp(self):
        self.lib = Mock()
        self.lib.mach_host_self.return_value = 43
        self.lib.host_statistics.side_effect = self.cpu
        self.lib.host_statistics64.side_effect = self.memory
        self.ticks = iter([(30, 50, 60, 10), (37, 55, 145, 13)])
        self.pages = {'SC_PAGE_SIZE': 16384, 'SC_PHYS_PAGES': 1000}
        self.volume = SimpleNamespace(total=500, used=180, free=300)
        self.start(patch.object(resources, '_system', self.lib))
        self.start(patch.object(resources, '_task_self', return_value=17))
        self.start(patch.object(resources.sys, 'platform', 'darwin'))
        self.start(patch.object(resources.os, 'sysconf', side_effect=self.pages.__getitem__))
        self.disk = self.start(patch.object(resources.shutil, 'disk_usage', return_value=self.volume))
        self.sleep = self.start(patch.object(resources.time, 'sleep'))
        self.start(patch.object(resources.time, 'time', return_value=101.25))

    def start(self, context):
        self.addCleanup(context.stop)
        return context.start()

    def cpu(self, host, flavor, output, length):
        self.assertEqual((host, flavor, length._obj.value), (43, 3, 4))
        output._obj[:] = next(self.ticks)
        return 0

    def memory(self, host, flavor, output, length):
        self.assertEqual((host, flavor, length._obj.value), (43, 4, 38))
        # Darwin vm_statistics64 REV1 word offsets, independent of the binding.
        words = ct.cast(output, ct.POINTER(ct.c_uint32))
        words[3], words[22], words[32], words[35] = 80, 10, 120, 500
        words[34], words[36] = 200, 900
        return 0

    def test_only_totals_with_compressed_pages_and_shared_volume_capacity(self):
        self.assertEqual(resources.snapshot('/fixture'), {
            'cpu_percent': 15.0,
            'memory': {'used': 690 * 16384, 'total': 1000 * 16384},
            'disk': {'used': 200, 'total': 500}, 'checked_at': 101.25})
        self.disk.assert_called_once_with('/fixture')
        self.sleep.assert_called_once_with(.25)
        self.lib.mach_port_deallocate.assert_called_once_with(17, 43)

    def test_cpu_idle_busy_wraparound_and_no_elapsed_ticks(self):
        for start, end, expected in [
            ((1, 1, 1, 1), (1, 1, 5, 1), 0),
            ((1, 1, 1, 1), (1, 1, 1, 15), 100),
            ((0xfffffffe, 1, 1, 1), (1, 1, 10, 1), 25),
            ((4, 3, 1, 2), (4, 3, 1, 2), None),
        ]:
            self.ticks = iter((start, end, end))
            self.assertEqual(resources.snapshot('.')['cpu_percent'], expected)
        self.assertEqual(self.lib.mach_port_deallocate.call_count, 4)

    def test_unchanged_ticks_get_one_bounded_retry_on_demand(self):
        self.ticks = iter([(2, 3, 4, 5), (2, 3, 4, 5), (12, 13, 64, 5)])
        self.assertEqual(resources.snapshot('.')['cpu_percent'], 25)
        self.assertEqual(self.lib.host_statistics.call_count, 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [.25, .8])

    def test_short_or_failed_counter_read_is_unavailable_not_zero(self):
        def short(host, flavor, output, length):
            length._obj.value -= 1
            return 0
        self.lib.host_statistics.side_effect = short
        value = resources.snapshot('.')
        self.assertIsNone(value['cpu_percent'])
        self.assertIsNotNone(value['memory'])
        self.sleep.assert_not_called()
        self.lib.host_statistics.side_effect = [1]
        self.lib.host_statistics64.side_effect = short
        self.disk.side_effect = OSError('sensitive OS detail')
        self.assertEqual(resources.snapshot('.'), {
            'cpu_percent': None, 'memory': None, 'disk': None, 'checked_at': 101.25})
        self.assertEqual(self.lib.mach_port_deallocate.call_count, 2)

    def test_invalid_memory_or_storage_cannot_make_a_misleading_meter(self):
        self.pages['SC_PHYS_PAGES'] = 600
        self.volume.free = 501
        value = resources.snapshot('.')
        self.assertEqual(value['cpu_percent'], 15)
        self.assertIsNone(value['memory'])
        self.assertIsNone(value['disk'])
        self.assertIsNone(resources._usage(0, 0))
        self.assertEqual(resources._usage(0, 100)['used'], 0)
        self.assertEqual(resources._usage(100, 100)['used'], 100)

    def test_unavailable_host_or_unsupported_system_preserves_disk_only(self):
        self.lib.mach_host_self.side_effect = [0, AttributeError('missing')]
        for platform in ('darwin', 'darwin', 'other'):
            with patch.object(resources.sys, 'platform', platform):
                self.assertEqual(resources.snapshot('.'), {
                    'cpu_percent': None, 'memory': None,
                    'disk': {'used': 200, 'total': 500}, 'checked_at': 101.25})
        self.assertEqual(self.lib.mach_host_self.call_count, 2)
        self.lib.mach_port_deallocate.assert_not_called()
        self.sleep.assert_not_called()

    def test_port_released_on_unexpected_error(self):
        self.lib.host_statistics.side_effect = RuntimeError('interrupted')
        with self.assertRaises(RuntimeError):
            resources.snapshot('.')
        self.lib.mach_port_deallocate.assert_called_once_with(17, 43)
