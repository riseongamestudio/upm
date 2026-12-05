param([Parameter(Mandatory=$true)][string]$RunLog)
$ErrorActionPreference='Stop'
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class DesktopHandles {
    [StructLayout(LayoutKind.Sequential)] struct Entry {
        public IntPtr handle; public UIntPtr handleCount,pointerCount;
        public uint access,type,attributes,reserved;
    }
    [DllImport("ntdll.dll")] static extern int NtQueryInformationProcess(IntPtr process,int type,IntPtr buffer,int size,out int needed);
    [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr OpenProcess(uint access,bool inherit,uint pid);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool DuplicateHandle(IntPtr sourceProcess,IntPtr source,IntPtr targetProcess,out IntPtr target,uint access,bool inherit,uint options);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr handle);
    [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool GetUserObjectInformation(IntPtr obj,int index,StringBuilder value,int size,out int needed);
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint tid);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    static List<Entry> Snapshot(IntPtr process) {
        int size=65536;
        while(true) {
            IntPtr buf=Marshal.AllocHGlobal(size);
            try {
                int needed; int status=NtQueryInformationProcess(process,51,buf,size,out needed);
                if(status==unchecked((int)0xc0000004) || status==unchecked((int)0xc0000023)) { size=Math.Max(size*2,needed); continue; }
                if(status!=0) throw new Exception("ProcessHandleInformation NTSTATUS="+status.ToString("X8"));
                long count=Marshal.ReadIntPtr(buf).ToInt64(); int entrySize=Marshal.SizeOf(typeof(Entry));
                if(count<0 || count>(size-2*IntPtr.Size)/entrySize) throw new Exception("Invalid handle snapshot length");
                var list=new List<Entry>();
                for(int i=0;i<count;i++) list.Add((Entry)Marshal.PtrToStructure(IntPtr.Add(buf,2*IntPtr.Size+i*entrySize),typeof(Entry)));
                return list;
            } finally { Marshal.FreeHGlobal(buf); }
        }
    }
    public static string[] Inspect(uint pid) {
        IntPtr self=new IntPtr(-1),ourDesktop=GetThreadDesktop(GetCurrentThreadId());
        uint desktopType=0; foreach(var entry in Snapshot(self)) if(entry.handle==ourDesktop) desktopType=entry.type;
        if(desktopType==0) throw new Exception("Cannot identify own Desktop object type");
        IntPtr process=OpenProcess(0x440,false,pid);
        if(process==IntPtr.Zero) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        var result=new List<string>();
        try {
            foreach(var entry in Snapshot(process)) if(entry.type==desktopType) {
                IntPtr copy;
                if(!DuplicateHandle(process,entry.handle,self,out copy,0,false,2)) continue;
                try {
                    int needed; var text=new StringBuilder(512);
                    if(GetUserObjectInformation(copy,2,text,1024,out needed)) result.Add("handle="+entry.handle.ToInt64()+" desktop="+text);
                } finally { CloseDesktop(copy); }
            }
        } finally { CloseHandle(process); }
        return result.ToArray();
    }
}
'@
$sample = Get-Content -LiteralPath $RunLog -Tail 50 | ForEach-Object { $_ | ConvertFrom-Json } | Where-Object {$_.data.kind -eq 'sample' -and $_.data.jobPids.Count -gt 0} | Select-Object -Last 1
if (-not $sample) { throw 'No active process sample found' }
$records = foreach ($procId in $sample.data.jobPids) {
    $record = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" | Select-Object ProcessId,ParentProcessId,Name,CommandLine
    if (-not $record) { continue }
    try { $desktops = [DesktopHandles]::Inspect([uint32]$procId); $failure=$null } catch { $desktops=@(); $failure=$_.Exception.Message }
    [pscustomobject]@{Utc=[DateTime]::UtcNow.ToString('o');ProcessId=$record.ProcessId;ParentProcessId=$record.ParentProcessId;Name=$record.Name;CommandLine=$record.CommandLine;DesktopHandles=$desktops;Error=$failure}
}
$out = Join-Path (Split-Path -Parent (Resolve-Path -LiteralPath $RunLog).ProviderPath) ('desktop-handles-{0}.json' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
$records | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $out -Encoding UTF8
Write-Output "Desktop handle evidence: $out"
$records | Select-Object ProcessId,Name,DesktopHandles,Error | Format-Table -AutoSize
