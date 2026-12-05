"""Windows Job Object ownership of one phase's process tree.

The phase's root process is created suspended, assigned to a fresh job that
kills every member when its last handle closes, and only then resumed, so no
descendant can start outside the job. Membership is read from the kernel's
job process list, never from process names or command lines. This bounds the
lifetime of what a phase starts; it is not a sandbox.
"""
import ctypes
import os
import subprocess
import sys
import time

CREATE_SUSPENDED = 0x00000004
CREATE_NEW_PROCESS_GROUP = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
TH32CS_SNAPTHREAD = 0x00000004
THREAD_SUSPEND_RESUME = 0x0002
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
MAX_LISTED = 4096


class JobError(Exception):
    """A job operation failed; the phase cannot be owned."""


if sys.platform == 'win32':
    from ctypes import wintypes as w

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
            'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [('PerProcessUserTimeLimit', ctypes.c_longlong), ('PerJobUserTimeLimit', ctypes.c_longlong),
                    ('LimitFlags', w.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                    ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', w.DWORD),
                    ('Affinity', ctypes.c_size_t), ('PriorityClass', w.DWORD), ('SchedulingClass', w.DWORD)]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [('BasicLimitInformation', JOBOBJECT_BASIC_LIMIT_INFORMATION), ('IoInfo', IO_COUNTERS),
                    ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                    ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]

    class JOBOBJECT_BASIC_PROCESS_ID_LIST(ctypes.Structure):
        _fields_ = [('NumberOfAssignedProcesses', w.DWORD), ('NumberOfProcessIdsInList', w.DWORD),
                    ('ProcessIdList', ctypes.c_size_t * MAX_LISTED)]

    class THREADENTRY32(ctypes.Structure):
        _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('th32ThreadID', w.DWORD),
                    ('th32OwnerProcessID', w.DWORD), ('tpBasePri', w.LONG), ('tpDeltaPri', w.LONG), ('dwFlags', w.DWORD)]

    _k32 = ctypes.WinDLL('kernel32', use_last_error=True)

    def _bind(name, restype, *argtypes):
        function = getattr(_k32, name)
        function.restype = restype
        function.argtypes = list(argtypes)
        return function

    _CreateJobObjectW = _bind('CreateJobObjectW', w.HANDLE, ctypes.c_void_p, w.LPCWSTR)
    _SetInformationJobObject = _bind('SetInformationJobObject', w.BOOL, w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD)
    _QueryInformationJobObject = _bind('QueryInformationJobObject', w.BOOL, w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD,
                                       ctypes.POINTER(w.DWORD))
    _AssignProcessToJobObject = _bind('AssignProcessToJobObject', w.BOOL, w.HANDLE, w.HANDLE)
    _TerminateJobObject = _bind('TerminateJobObject', w.BOOL, w.HANDLE, w.UINT)
    _OpenProcess = _bind('OpenProcess', w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    _OpenThread = _bind('OpenThread', w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    _ResumeThread = _bind('ResumeThread', w.DWORD, w.HANDLE)
    _CloseHandle = _bind('CloseHandle', w.BOOL, w.HANDLE)
    _CreateToolhelp32Snapshot = _bind('CreateToolhelp32Snapshot', w.HANDLE, w.DWORD, w.DWORD)
    _Thread32First = _bind('Thread32First', w.BOOL, w.HANDLE, ctypes.POINTER(THREADENTRY32))
    _Thread32Next = _bind('Thread32Next', w.BOOL, w.HANDLE, ctypes.POINTER(THREADENTRY32))
    _QueryFullProcessImageNameW = _bind('QueryFullProcessImageNameW', w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))


def _fail(what):
    raise JobError('%s failed (Windows error %d)' % (what, ctypes.get_last_error() if sys.platform == 'win32' else -1))


def _resume_only_thread(pid):
    """Resume the single primary thread of a process created suspended."""
    snapshot = _CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    if snapshot in (None, INVALID_HANDLE_VALUE):
        _fail('CreateToolhelp32Snapshot')
    threads = []
    try:
        entry = THREADENTRY32()
        entry.dwSize = ctypes.sizeof(THREADENTRY32)
        ok = _Thread32First(snapshot, ctypes.byref(entry))
        while ok:
            if entry.th32OwnerProcessID == pid:
                threads.append(entry.th32ThreadID)
            ok = _Thread32Next(snapshot, ctypes.byref(entry))
    finally:
        _CloseHandle(snapshot)
    if len(threads) != 1:
        raise JobError('A suspended new process must have exactly one thread, found %d' % len(threads))
    thread = _OpenThread(THREAD_SUSPEND_RESUME, False, threads[0])
    if not thread:
        _fail('OpenThread')
    try:
        if _ResumeThread(thread) == 0xFFFFFFFF:
            _fail('ResumeThread')
    finally:
        _CloseHandle(thread)


def _image_name(pid):
    handle = _OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        size = w.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not _QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return os.path.basename(buffer.value)
    finally:
        _CloseHandle(handle)


class WindowsJob:
    """One kill-on-close job per phase. Every member is a descendant of the spawned root."""

    def __init__(self):
        if sys.platform != 'win32':
            raise JobError('Windows job objects are only available on Windows')
        self.handle = _CreateJobObjectW(None, None)
        if not self.handle:
            _fail('CreateJobObjectW')
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _SetInformationJobObject(self.handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)):
            _CloseHandle(self.handle)
            _fail('SetInformationJobObject')

    def spawn(self, argv, cwd, env, stdout):
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT,
                                   creationflags=CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP)
        handle = _OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, process.pid)
        try:
            if not handle or not _AssignProcessToJobObject(self.handle, handle):
                error = ctypes.get_last_error()
                # Popen holds its own process handle; the suspended child is outside the job, so kill it here.
                process.kill()
                process.wait(30)
                raise JobError('Assigning the phase root to its job failed (Windows error %d)' % error)
        finally:
            if handle:
                _CloseHandle(handle)
        try:
            _resume_only_thread(process.pid)
        except JobError:
            _TerminateJobObject(self.handle, 1)
            process.wait(30)
            raise
        return process

    def members(self):
        listing = JOBOBJECT_BASIC_PROCESS_ID_LIST()
        if not _QueryInformationJobObject(self.handle, JOB_OBJECT_BASIC_PROCESS_ID_LIST, ctypes.byref(listing),
                                          ctypes.sizeof(listing), None):
            _fail('QueryInformationJobObject')
        if listing.NumberOfAssignedProcesses != listing.NumberOfProcessIdsInList:
            raise JobError('Job holds more processes than can be listed: %d' % listing.NumberOfAssignedProcesses)
        return [{'pid': int(listing.ProcessIdList[i]), 'image': _image_name(int(listing.ProcessIdList[i]))}
                for i in range(listing.NumberOfProcessIdsInList)]

    def terminate(self, code=1):
        if not _TerminateJobObject(self.handle, code):
            _fail('TerminateJobObject')

    def close(self):
        if self.handle:
            _CloseHandle(self.handle)
            self.handle = None

