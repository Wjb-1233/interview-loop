"""Current API worker resource observations, including Windows (no new dependency)."""
import os
import sys
import time


def current_process_stats() -> dict:
    # 取不到时保持 None，调用方据此判断资源数据是否可用
    rss = None
    try:
        # Windows 走 psapi，避免引入额外第三方依赖
        if sys.platform == 'win32':
            import ctypes
            from ctypes import wintypes

            # 对应 Win32 的 PROCESS_MEMORY_COUNTERS 结构体
            class MemoryCounters(ctypes.Structure):
                _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
                    (name, ctypes.c_size_t) for name in ('PeakWorkingSetSize', 'WorkingSetSize',
                    'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                    'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]

            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            # 取当前进程句柄，并声明 GetProcessMemoryInfo 的参数类型
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            psapi = ctypes.WinDLL('psapi', use_last_error=True)
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
            counters = MemoryCounters()
            # cb 必须先填结构体自身大小，否则调用会被拒绝
            counters.cb = ctypes.sizeof(counters)
            # 调用成功时工作集大小即常驻内存
            if psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
                rss = counters.WorkingSetSize
        # Linux 直接读 /proc/self/statm 的第二列（常驻页数）
        elif sys.platform.startswith('linux'):
            from pathlib import Path
            rss = int(Path('/proc/self/statm').read_text().split()[1]) * os.sysconf('SC_PAGE_SIZE')
    # 资源观测属于旁路信息，任何读取失败都不影响主流程
    except (OSError, ValueError, IndexError):
        pass
    return {'rssBytes': rss, 'cpuSeconds': time.process_time()}
