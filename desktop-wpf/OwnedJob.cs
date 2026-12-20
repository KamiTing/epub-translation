using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace Workshop.Desktop;

// An unnamed, non-inheritable job for this instance only. Closing our last
// handle also reaps descendants if the desktop itself exits unexpectedly.
internal sealed class OwnedJob : IDisposable
{
    private const uint KillOnJobClose = 0x2000;
    private const int ExtendedLimitInformation = 9;
    private readonly SafeFileHandle handle = CreateJobObjectW(0, 0);

    internal OwnedJob()
    {
        var limits = new ExtendedLimits { Basic = new() { LimitFlags = KillOnJobClose } };
        if (handle.IsInvalid || !SetInformationJobObject(handle, ExtendedLimitInformation,
                ref limits, Marshal.SizeOf<ExtendedLimits>()))
        {
            handle.Dispose();
            throw new CoreHostException("startup_failed");
        }
    }

    internal void Attach(Process child)
    {
        if (!AssignProcessToJobObject(handle, child.SafeHandle))
            throw new CoreHostException("startup_failed");
    }

    public void Dispose() => handle.Dispose();

    [StructLayout(LayoutKind.Sequential)]
    private struct BasicLimits
    {
        public long ProcessTime, JobTime;
        public uint LimitFlags;
        public nuint MinimumWorkingSet, MaximumWorkingSet;
        public uint ActiveProcessLimit;
        public nuint Affinity;
        public uint PriorityClass, SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ExtendedLimits
    {
        public BasicLimits Basic;
        public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes;
        public nuint ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
    }

    [DllImport("kernel32.dll", ExactSpelling = true)]
    private static extern SafeFileHandle CreateJobObjectW(nint attributes, nint name);

    [DllImport("kernel32.dll", ExactSpelling = true)]
    private static extern bool SetInformationJobObject(SafeFileHandle job, int infoClass,
        ref ExtendedLimits limits, int size);

    [DllImport("kernel32.dll", ExactSpelling = true)]
    private static extern bool AssignProcessToJobObject(SafeFileHandle job, SafeProcessHandle process);
}
