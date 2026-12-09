using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace HiddenDesk {
// Use physical Windows paths for IO, and case-insensitive keys only for identity.
// Resolve the existing ancestor first so logs that do not exist yet keep one owner.
public static class PathIdentity {
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr CreateFileW(string path,uint access,uint share,IntPtr security,uint disposition,uint flags,IntPtr template);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern uint GetFinalPathNameByHandleW(IntPtr handle,StringBuilder path,uint size,uint flags);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern uint GetShortPathNameW(string path,StringBuilder value,uint size);
    static string Extended(string path) {
        if(path.Length<260 || path.StartsWith(@"\\?\",StringComparison.Ordinal)) return path;
        return path.StartsWith(@"\\",StringComparison.Ordinal)?@"\\?\UNC\"+path.Substring(2):@"\\?\"+path;
    }
    internal static string RestartManagerPath(string path) {
        string physical=Resolve(path);
        if(physical.Length>=260) {
            var buffer=new StringBuilder(32768);
            uint size=GetShortPathNameW(Extended(physical),buffer,(uint)buffer.Capacity);
            if(size>0 && size<buffer.Capacity) {
                string value=buffer.ToString();
                if(value.StartsWith(@"\\?\UNC\",StringComparison.OrdinalIgnoreCase)) value=@"\\"+value.Substring(8);
                else if(value.StartsWith(@"\\?\",StringComparison.Ordinal)) value=value.Substring(4);
                if(value.Length<260) return value;
            }
        }
        return physical;
    }
    public static string Resolve(string path) {
        string current=Path.GetFullPath(path.Replace('/', '\\'));
        var tail=new Stack<string>();
        while(true) {
            IntPtr handle=CreateFileW(Extended(current),0,7,IntPtr.Zero,3,0x02000000,IntPtr.Zero);
            if(handle!=new IntPtr(-1)) {
                try {
                    var buffer=new StringBuilder(32768);
                    uint size=GetFinalPathNameByHandleW(handle,buffer,(uint)buffer.Capacity,0);
                    if(size==0 || size>=buffer.Capacity) throw new Win32Exception(Marshal.GetLastWin32Error(),"GetFinalPathNameByHandleW");
                    current=buffer.ToString();
                    if(current.StartsWith(@"\\?\UNC\",StringComparison.OrdinalIgnoreCase)) current=@"\\"+current.Substring(8);
                    else if(current.StartsWith(@"\\?\",StringComparison.Ordinal)) current=current.Substring(4);
                } finally { CloseHandle(handle); }
                while(tail.Count>0) current=Path.Combine(current,tail.Pop());
                return current;
            }
            int error=Marshal.GetLastWin32Error();
            if(error!=2 && error!=3) throw new Win32Exception(error,"Resolve path: "+current);
            string parent=Path.GetDirectoryName(current);
            if(String.IsNullOrEmpty(parent)) throw new Win32Exception(error,"Resolve path: "+current);
            tail.Push(Path.GetFileName(current)); current=parent;
        }
    }
    public static string Key(string path) { return Resolve(path).ToUpperInvariant(); }
}
public static class Runner {
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
    struct StartupInfo {
        public int cb; public string reserved, desktop, title;
        public int x,y,xSize,ySize,xChars,yChars,fill,flags;
        public short show, reservedBytes; public IntPtr reserved2, stdin, stdout, stderr;
    }
    [StructLayout(LayoutKind.Sequential)] struct ProcessInfo { public IntPtr process,thread; public uint pid,tid; }
    [StructLayout(LayoutKind.Sequential)] struct StartupInfoEx { public StartupInfo startup; public IntPtr attributes; }
    [StructLayout(LayoutKind.Sequential)] struct BasicLimits {
        public long processTime,jobTime; public uint flags; public UIntPtr minWorking,maxWorking;
        public uint activeLimit; public UIntPtr affinity; public uint priority,scheduling;
    }
    [StructLayout(LayoutKind.Sequential)] struct IoCounters { public ulong a,b,c,d,e,f; }
    [StructLayout(LayoutKind.Sequential)] struct ExtendedLimits {
        public BasicLimits basic; public IoCounters io;
        public UIntPtr processMemory,jobMemory,peakProcessMemory,peakJobMemory;
    }
    delegate bool EnumProc(IntPtr hwnd,IntPtr data);
    [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr CreateDesktop(string name,IntPtr device,IntPtr devmode,uint flags,uint access,IntPtr security);
    [DllImport("user32.dll",SetLastError=true)] static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll",SetLastError=true)] static extern IntPtr OpenInputDesktop(uint flags,bool inherit,uint access);
    [DllImport("user32.dll")] static extern IntPtr GetProcessWindowStation();
    [DllImport("user32.dll",SetLastError=true)] static extern IntPtr GetThreadDesktop(uint tid);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool GetUserObjectInformation(IntPtr obj,int index,StringBuilder value,int length,out int needed);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool CreateProcess(string app,StringBuilder command,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string cwd,ref StartupInfo startup,out ProcessInfo info);
    [DllImport("kernel32.dll",EntryPoint="CreateProcessW",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool CreateProcessEx(string app,StringBuilder command,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string cwd,ref StartupInfoEx startup,out ProcessInfo info);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool InitializeProcThreadAttributeList(IntPtr list,int count,uint flags,ref IntPtr size);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool UpdateProcThreadAttribute(IntPtr list,uint flags,IntPtr attribute,IntPtr value,IntPtr size,IntPtr previous,IntPtr returned);
    [DllImport("kernel32.dll")] static extern void DeleteProcThreadAttributeList(IntPtr list);
    [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr CreateJobObject(IntPtr security,string name);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetInformationJobObject(IntPtr job,int type,ref ExtendedLimits info,uint size);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr job,int type,IntPtr info,uint length,out uint returned);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool TerminateJobObject(IntPtr job,uint code);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool TerminateProcess(IntPtr process,uint code);
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr handle,uint ms);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetExitCodeProcess(IntPtr process,out uint code);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")] static extern void SetLastError(uint error);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd,out uint pid);
    [DllImport("user32.dll",SetLastError=true)] static extern bool EnumWindows(EnumProc callback,IntPtr data);
    [DllImport("user32.dll",SetLastError=true)] static extern bool EnumDesktopWindows(IntPtr desktop,EnumProc callback,IntPtr data);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd,StringBuilder value,int count);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd,StringBuilder value,int count);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);

    static Exception Error(string action) { return new Win32Exception(Marshal.GetLastWin32Error(),action); }
    static bool CreateUnity(string exe,StringBuilder command,string cwd,StartupInfo startup,out ProcessInfo process) {
        IntPtr size=IntPtr.Zero,list=IntPtr.Zero,handles=IntPtr.Zero; bool initialized=false;
        try {
            InitializeProcThreadAttributeList(IntPtr.Zero,1,0,ref size);
            list=Marshal.AllocHGlobal(size);
            if(!InitializeProcThreadAttributeList(list,1,0,ref size)) throw Error("InitializeProcThreadAttributeList");
            initialized=true;
            handles=Marshal.AllocHGlobal(IntPtr.Size); Marshal.WriteIntPtr(handles,startup.stdout);
            // Restrict inheritance to the output pipe, including when the caller redirected stdout to a file.
            if(!UpdateProcThreadAttribute(list,0,new IntPtr(0x20002),handles,new IntPtr(IntPtr.Size),IntPtr.Zero,IntPtr.Zero)) throw Error("UpdateProcThreadAttribute HANDLE_LIST");
            startup.cb=Marshal.SizeOf(typeof(StartupInfoEx));
            var extended=new StartupInfoEx {startup=startup,attributes=list};
            return CreateProcessEx(exe,command,IntPtr.Zero,IntPtr.Zero,true,0x80004,IntPtr.Zero,cwd,ref extended,out process);
        } finally {
            if(initialized) DeleteProcThreadAttributeList(list);
            if(list!=IntPtr.Zero) Marshal.FreeHGlobal(list);
            if(handles!=IntPtr.Zero) Marshal.FreeHGlobal(handles);
        }
    }
    static string ObjectName(IntPtr handle) {
        if(handle==IntPtr.Zero) return null;
        int needed; var text=new StringBuilder(512);
        return GetUserObjectInformation(handle,2,text,text.Capacity*2,out needed) ? text.ToString() : null;
    }
    static List<uint> Pids(IntPtr job) {
        int capacity=256;
        while(true) {
            int size=8+capacity*IntPtr.Size; IntPtr memory=Marshal.AllocHGlobal(size);
            try {
                uint returned;
                if(!QueryInformationJobObject(job,3,memory,(uint)size,out returned)) {
                    if(Marshal.GetLastWin32Error()==234) { capacity*=2; continue; }
                    throw Error("QueryInformationJobObject");
                }
                int count=Marshal.ReadInt32(memory,4); var ids=new List<uint>();
                for(int i=0;i<count;i++) ids.Add(unchecked((uint)Marshal.ReadIntPtr(memory,8+i*IntPtr.Size).ToInt64()));
                return ids;
            } finally { Marshal.FreeHGlobal(memory); }
        }
    }
    static List<object> Windows(IntPtr desktop,HashSet<uint> ids,bool current) {
        var windows=new List<object>();
        EnumProc callback=delegate(IntPtr hwnd,IntPtr unused) {
            uint pid; uint tid=GetWindowThreadProcessId(hwnd,out pid);
            if(ids.Contains(pid)) {
                var title=new StringBuilder(256); var cls=new StringBuilder(128);
                GetWindowText(hwnd,title,title.Capacity); GetClassName(hwnd,cls,cls.Capacity);
                windows.Add(new { hwnd=hwnd.ToInt64(),pid=pid,tid=tid,title=title.ToString(),windowClass=cls.ToString(),visible=IsWindowVisible(hwnd),desktop=ObjectName(GetThreadDesktop(tid)) });
            }
            return true;
        };
        SetLastError(0);
        bool ok=current ? EnumWindows(callback,IntPtr.Zero) : EnumDesktopWindows(desktop,callback,IntPtr.Zero);
        // On an empty, newly created desktop Windows can return FALSE with ERROR_SUCCESS.
        if(!ok && Marshal.GetLastWin32Error()!=0) throw Error(current ? "EnumWindows" : "EnumDesktopWindows");
        return windows;
    }
    static List<object> Processes(List<uint> ids) {
        var entries=new List<object>();
        foreach(uint id in ids) {
            try { using(var process=Process.GetProcessById((int)id)) {
                entries.Add(new {pid=id,name=process.ProcessName,threadCount=process.Threads.Count});
            }} catch(ArgumentException) {} catch(InvalidOperationException) {} catch(Win32Exception e) { entries.Add(new {pid=id,error=e.Message}); }
        }
        return entries;
    }
    public static int Run(string exe,string args,string desktop,int timeout,string cwd,string logPath,bool waitForTree) {
        exe=PathIdentity.Resolve(exe); cwd=PathIdentity.Resolve(cwd); logPath=PathIdentity.Resolve(logPath);
        IntPtr desk=IntPtr.Zero,job=IntPtr.Zero; ProcessInfo process=new ProcessInfo();
        bool assigned=false,finished=false; var timer=Stopwatch.StartNew();
        bool unity=String.Equals(Path.GetFileName(exe),"Unity.exe",StringComparison.OrdinalIgnoreCase);
        UnityLifetime lifetime=null;
        Thread foregroundThread=null; var stopForeground=new ManualResetEvent(false);
        int foregroundSamples=0,foregroundChanges=0; long foregroundMaxGapMs=0;
        var json=new JavaScriptSerializer();
        using(var log=new StreamWriter(logPath,false,new UTF8Encoding(false))) {
            log.AutoFlush=true;
            Action<object> write=entry=>{ lock(log) { log.WriteLine(json.Serialize(new {utc=DateTime.UtcNow.ToString("o"),elapsedMs=timer.ElapsedMilliseconds,data=entry})); } };
            try {
                if(unity) UnityPreflight.Check(null,write);
                string station=ObjectName(GetProcessWindowStation());
                if(!String.Equals(station,"WinSta0",StringComparison.OrdinalIgnoreCase)) throw new InvalidOperationException("Caller must run in WinSta0; found "+station);
                string callerDesktop=ObjectName(GetThreadDesktop(GetCurrentThreadId()));
                IntPtr input=OpenInputDesktop(0,false,1); string inputName;
                if(input==IntPtr.Zero) throw Error("OpenInputDesktop");
                try { inputName=ObjectName(input); } finally { CloseDesktop(input); }
                if(String.Equals(desktop,callerDesktop,StringComparison.OrdinalIgnoreCase) || String.Equals(desktop,inputName,StringComparison.OrdinalIgnoreCase)) throw new InvalidOperationException("Refusing caller/input desktop");
                IntPtr baseline=GetForegroundWindow();
                write(new {kind="start",exe=exe,args=args,workDir=cwd,desktop=desktop,station=station,callerDesktop=callerDesktop,inputDesktop=inputName,baselineForeground=baseline.ToInt64(),timeoutSec=timeout,waitForTree=waitForTree});
                foregroundThread=new Thread(delegate() {
                    long deadline=timer.ElapsedMilliseconds,previous=deadline;
                    while(!stopForeground.WaitOne(0)) {
                        long at=timer.ElapsedMilliseconds; IntPtr fg=GetForegroundWindow(); uint fgPid; GetWindowThreadProcessId(fg,out fgPid);
                        foregroundMaxGapMs=Math.Max(foregroundMaxGapMs,at-previous); previous=at;
                        foregroundSamples++; if(fg!=baseline) foregroundChanges++;
                        write(new {kind="foreground",hwnd=fg.ToInt64(),pid=fgPid,unchanged=fg==baseline});
                        deadline+=100; stopForeground.WaitOne((int)Math.Max(0,deadline-timer.ElapsedMilliseconds));
                    }
                });
                foregroundThread.IsBackground=true; foregroundThread.Start();
                // CreateDesktop also opens an existing desktop. Never switch the input desktop.
                desk=CreateDesktop(desktop,IntPtr.Zero,IntPtr.Zero,0,0x1FF,IntPtr.Zero);
                if(desk==IntPtr.Zero) throw Error("CreateDesktop");
                job=CreateJobObject(IntPtr.Zero,null); if(job==IntPtr.Zero) throw Error("CreateJobObject");
                // Unity's children include a licensing service shared by other Editors.
                // Only the root belongs to this job; owned children use retained handles.
                var limits=new ExtendedLimits(); limits.basic.flags=unity?0x3000u:0x2000u;
                if(!SetInformationJobObject(job,9,ref limits,(uint)Marshal.SizeOf(limits))) throw Error("SetInformationJobObject");
                var startup=new StartupInfo(); startup.cb=Marshal.SizeOf(startup); startup.desktop="WinSta0\\"+desktop;
                if(unity) {
                    lifetime=new UnityLifetime(args,cwd,logPath,write); args=lifetime.arguments;
                    startup.flags=0x100; startup.stdout=startup.stderr=lifetime.OutputHandle;
                }
                var command=new StringBuilder("\""+exe+"\""+(String.IsNullOrEmpty(args)?"":" "+args));
                bool created=unity?CreateUnity(exe,command,cwd,startup,out process):CreateProcess(exe,command,IntPtr.Zero,IntPtr.Zero,false,4,IntPtr.Zero,cwd,ref startup,out process);
                if(!created) throw Error("CreateProcess");
                // Assign while suspended, before the root can create any descendants.
                if(!AssignProcessToJobObject(job,process.process)) throw Error("AssignProcessToJobObject");
                assigned=true;
                write(new {kind="process",pid=process.pid,tid=process.tid});
                if(lifetime!=null) lifetime.Started(process.pid,process.process);
                if(ResumeThread(process.thread)==UInt32.MaxValue) throw Error("ResumeThread");
                CloseHandle(process.thread); process.thread=IntPtr.Zero;
                long next=0,nextThreads=0; int samples=0,changed=0,leaks=0,hiddenSeen=0; bool timedOut=false;
                var known=new HashSet<uint>(); known.Add(process.pid); bool rootCleanup=false; uint cleanupCode=0;
                while(true) {
                    var ids=Pids(job);
                    if(lifetime!=null) ids.AddRange(lifetime.Sample());
                    foreach(uint id in ids) known.Add(id);
                    if(lifetime!=null) foreach(uint id in lifetime.ObservedPids) known.Add(id);
                    long now=timer.ElapsedMilliseconds;
                    if(now>=next) {
                        IntPtr foreground=GetForegroundWindow(); uint foregroundPid; GetWindowThreadProcessId(foreground,out foregroundPid);
                        var visible=Windows(IntPtr.Zero,known,true); var hidden=Windows(desk,known,false);
                        samples++; if(foreground!=baseline) changed++; leaks+=visible.Count; hiddenSeen+=hidden.Count;
                        write(new {kind="sample",foreground=foreground.ToInt64(),foregroundPid=foregroundPid,foregroundUnchanged=foreground==baseline,jobPids=ids,userWindows=visible,hiddenWindows=hidden});
                        next+=100;
                        if(next<now) next=now+100;
                    }
                    if(now>=nextThreads) { write(new {kind="processes",entries=Processes(ids)}); nextThreads=now+1000; }
                    if(ids.Count==0) break;
                    if((unity || !waitForTree) && !rootCleanup && WaitForSingleObject(process.process,0)==0) {
                        uint code; if(!GetExitCodeProcess(process.process,out code)) throw Error("GetExitCodeProcess");
                        write(new {kind="rootExited",rootExitCode=code,cleanupPids=ids});
                        if(!TerminateJobObject(job,code)) throw Error("TerminateJobObject (root exit cleanup)");
                        rootCleanup=true; cleanupCode=code;
                    }
                    if(rootCleanup && lifetime!=null && !timedOut) lifetime.Cleanup(cleanupCode,"root exited");
                    if(timeout>0 && now>=timeout*1000L && !timedOut) {
                        timedOut=true; write(new {kind="timeout",pids=ids});
                        write(new {kind="terminationRequested",actorPid=Process.GetCurrentProcess().Id,api="TerminateJobObject",pids=Pids(job),exitCode=124,reason="timeout"});
                        if(!TerminateJobObject(job,124)) throw Error("TerminateJobObject");
                        if(lifetime!=null) lifetime.Cleanup(124,"timeout");
                    }
                    if(timedOut && lifetime!=null) lifetime.Cleanup(124,"timeout");
                    if(timedOut && now>=timeout*1000L+30000 && ids.Count!=0) throw new TimeoutException("Owned processes did not exit during the 30-second cleanup budget");
                    Thread.Sleep(5);
                }
                uint rootExit;
                if(!GetExitCodeProcess(process.process,out rootExit)) throw Error("GetExitCodeProcess");
                int result=timedOut ? 124 : unchecked((int)rootExit);
                if(lifetime!=null && lifetime.FileFailure(rootExit) && result==0) result=126;
                if(result==0 && lifetime!=null && lifetime.LogHasUpmFailure(process.process)) result=126;
                stopForeground.Set(); foregroundThread.Join();
                write(new {kind="summary",rootPid=process.pid,rootExitCode=rootExit,exitCode=result,timedOut=timedOut,samples=samples,foregroundChangedSamples=changed,foregroundSamples=foregroundSamples,foregroundChanges=foregroundChanges,foregroundMaxGapMs=foregroundMaxGapMs,userWindowObservations=leaks,hiddenWindowObservations=hiddenSeen,knownPids=known,remainingJobPids=Pids(job),sharedPids=lifetime==null?null:lifetime.SharedPids});
                finished=true;
                return result;
            } catch(Exception e) { write(new {kind="error",error=e.ToString()}); throw; }
            finally {
                stopForeground.Set(); if(foregroundThread!=null) foregroundThread.Join(); stopForeground.Dispose();
                if(!finished && process.process!=IntPtr.Zero) {
                    if(assigned) TerminateJobObject(job,125); else TerminateProcess(process.process,125);
                    if(lifetime!=null) lifetime.Cleanup(125,"launcher error");
                }
                if(assigned && job!=IntPtr.Zero) {
                    // Keep our desktop reference until every process in our job has exited.
                    while(Pids(job).Count!=0) Thread.Sleep(20);
                }
                if(process.thread!=IntPtr.Zero) CloseHandle(process.thread);
                if(process.process!=IntPtr.Zero) CloseHandle(process.process);
                if(job!=IntPtr.Zero) CloseHandle(job);
                if(lifetime!=null) lifetime.Dispose();
                if(desk!=IntPtr.Zero) write(new {kind="desktopClosed",success=CloseDesktop(desk)});
            }
        }
    }
}
}