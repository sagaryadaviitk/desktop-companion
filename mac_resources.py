"""On-demand Mac totals. No sampler thread, subprocesses, or process/file list."""

import ctypes as ct
import os
import shutil
import sys
import time


# mach/host_info.h and mach/vm_statistics.h. Request only HOST_VM_INFO64_REV1
# (38 32-bit words), which includes the physical compressor and internal pages.
class _VMInfo(ct.Structure):
    _fields_ = [
        ("free_active_inactive", ct.c_uint32 * 3),
        ("wire_count", ct.c_uint32),
        ("events", ct.c_uint64 * 9),
        ("purgeable_count", ct.c_uint32),
        ("speculative_count", ct.c_uint32),
        ("compression_events", ct.c_uint64 * 4),
        ("compressor_page_count", ct.c_uint32),
        ("throttled_count", ct.c_uint32),
        ("external_page_count", ct.c_uint32),
        ("internal_page_count", ct.c_uint32),
        ("uncompressed_pages", ct.c_uint64),
    ]


_HOST_CPU_LOAD_INFO = 3
_HOST_VM_INFO64 = 4
_system = ct.CDLL(None)


def _statistics(read, host, flavor, result):
    words = ct.sizeof(result) // 4
    count = ct.c_uint32(words)
    if read(host, flavor, ct.byref(result), ct.byref(count)) or count.value != words:
        raise OSError("Incomplete Mac statistics")
    return result


def _cpu(host):
    def ticks():
        return _statistics(_system.host_statistics, host, _HOST_CPU_LOAD_INFO, (ct.c_uint32 * 4)())

    before = ticks()
    time.sleep(0.25)  # Release the GIL between snapshots, only on a cache miss.
    after = ticks()
    # macOS may briefly serve the same counters to several readers. Give
    # that sample one second to expire instead of reporting a false 0%.
    if tuple(after) == tuple(before):
        time.sleep(0.8)
        after = ticks()
    # System-wide user, system, idle and nice counters wrap at 32 bits.
    delta = [(end - start) & 0xffffffff for start, end in zip(before, after)]
    total = sum(delta)
    return round(100 * (total - delta[2]) / total, 1) if total else None


def _usage(used, total):
    if total > 0 and 0 <= used <= total:
        return {"used": used, "total": total}
    return None


def _memory(host):
    vm = _statistics(_system.host_statistics64, host, _HOST_VM_INFO64, _VMInfo())
    # Estimate non-reclaimable usage. Count physical compressor pages, not
    # their uncompressed contents. Exclude file-backed and purgeable pages.
    used = vm.internal_page_count + vm.wire_count + vm.compressor_page_count - vm.purgeable_count
    page = os.sysconf("SC_PAGE_SIZE")
    return _usage(used * page, os.sysconf("SC_PHYS_PAGES") * page)


def _disk(root):
    volume = shutil.disk_usage(root)
    # APFS may share space with other volumes. Reflect what's unavailable here.
    return _usage(volume.total - volume.free, volume.total)


def _optional(read, arg):
    try:
        return read(arg)
    except (AttributeError, OSError, ValueError):
        return None


def _task_self():
    return ct.c_uint32.in_dll(_system, "mach_task_self_")


def snapshot(root):
    cpu = memory = None
    if sys.platform == "darwin":
        try:
            task = _task_self()
            release = _system.mach_port_deallocate
            host = _system.mach_host_self()
            if host:
                try:
                    cpu = _optional(_cpu, host)
                    memory = _optional(_memory, host)
                finally:
                    release(task, host)
        except (AttributeError, OSError, ValueError):
            pass
    return {"cpu_percent": cpu, "memory": memory, "disk": _optional(_disk, root), "checked_at": time.time()}
