using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

namespace HiddenDesk {
internal static class UnityPreflight {
    internal static void Check(Func<string,System.Net.IPAddress[]> resolver,Action<object> write) {
        const string host="cdp.cloud.unity3d.com";
        System.Net.IPAddress[] addresses;
        if(resolver!=null) addresses=resolver(host);
        else {
            try {
                var pending=System.Net.Dns.GetHostAddressesAsync(host);
                if(!pending.Wait(10000)) throw new TimeoutException("resolver exceeded 10 seconds");
                addresses=pending.Result;
            } catch(Exception error) {
                throw new InvalidOperationException("Unity DNS preflight failed: "+host+" could not resolve. Change DNS to a resolver that serves Unity hosts, then run again.",error);
            }
        }
        if(addresses.Length==0) throw new InvalidOperationException("Unity DNS preflight failed: "+host+" resolved to no addresses. Change DNS, then run again.");
        var values=new List<string>();
        foreach(var original in addresses) {
            var address=original.IsIPv4MappedToIPv6?original.MapToIPv4():original;
            values.Add(original.ToString());
            if(System.Net.IPAddress.IsLoopback(address) || address.Equals(System.Net.IPAddress.Any) || address.Equals(System.Net.IPAddress.IPv6Any))
                throw new InvalidOperationException("Unity DNS preflight failed: "+host+" resolves to sinkhole "+original+". Change DNS to a resolver that serves Unity hosts, then run again. No retry or network setting change was performed.");
        }
        write(new {kind="unityDnsPreflight",host=host,addresses=values});
    }
}
// Unity's licensing service is shared across Editors. A process tree is not an ownership boundary.
internal sealed class UnityLifetime : IDisposable {
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct ProcessEntry {
        public uint size,usage,pid; public UIntPtr heap; public uint module,threads,parent;
        public int priority; public uint flags;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=260)] public string name;
    }
    [StructLayout(LayoutKind.Sequential)] struct Security { public int length; public IntPtr descriptor; public int inherit; }
    [StructLayout(LayoutKind.Sequential)] struct UniqueProcess { public uint pid; public System.Runtime.InteropServices.ComTypes.FILETIME started; }
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)] struct LockInfo {
        public UniqueProcess process;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=256)] public string app;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=64)] public string service;
        public int type; public uint status,session; [MarshalAs(UnmanagedType.Bool)] public bool restartable;
    }
    [DllImport("rstrtmgr.dll",CharSet=CharSet.Unicode)] static extern uint RmStartSession(out uint session,uint flags,StringBuilder key);
    [DllImport("rstrtmgr.dll",CharSet=CharSet.Unicode)] static extern uint RmRegisterResources(uint session,uint count,string[] paths,uint applications,IntPtr processes,uint services,IntPtr serviceNames);
    [DllImport("rstrtmgr.dll")] static extern uint RmGetList(uint session,out uint needed,ref uint count,[In,Out] LockInfo[] entries,ref uint reasons);
    [DllImport("rstrtmgr.dll")] static extern uint RmEndSession(uint session);
    [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr CreateToolhelp32Snapshot(uint flags,uint pid);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool Process32First(IntPtr snapshot,ref ProcessEntry entry);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool Process32Next(IntPtr snapshot,ref ProcessEntry entry);
    [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr OpenProcess(uint access,bool inherit,uint pid);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetProcessTimes(IntPtr handle,out long created,out long exited,out long kernel,out long user);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetExitCodeProcess(IntPtr handle,out uint code);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool TerminateProcess(IntPtr handle,uint code);
    [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr handle,uint milliseconds);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool CreatePipe(out IntPtr read,out IntPtr write,ref Security security,uint size);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetHandleInformation(IntPtr handle,uint mask,uint flags);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool PeekNamedPipe(IntPtr pipe,IntPtr buffer,uint size,IntPtr read,out uint available,IntPtr left);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool ReadFile(IntPtr handle,byte[] buffer,uint size,out uint read,IntPtr overlapped);
    [DllImport("shell32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr CommandLineToArgvW(string command,out int count);
    [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr memory);

    sealed class Child { internal uint pid,parent,exitCode; internal IntPtr handle; internal long created,exitedFileTime; internal bool shared,exited,terminated,terminationAttempted; internal string name; }
    readonly Dictionary<uint,Child> children=new Dictionary<uint,Child>();
    readonly Action<object> write;
    readonly FileStream output,aliasLock;
    readonly string alias;
    IntPtr pipeRead,pipeWrite;
    uint root;
    long rootCreated;
    bool disposed,publish;
    Stopwatch cleanupTimer;
    long nextDiscovery, snapshotFailedSince;
    internal readonly string arguments;
    readonly string logPath,upmLogPath;
    internal IntPtr OutputHandle { get { return pipeWrite; } }
    internal List<uint> ObservedPids { get { return new List<uint>(children.Keys); } }
    internal List<uint> SharedPids { get {
        var result=new List<uint>();
        foreach(var child in children.Values) if(child.shared && !child.exited) result.Add(child.pid);
        return result;
    } }

    static Exception Error(string action) { return new Win32Exception(Marshal.GetLastWin32Error(),action); }
    static object Lockers(string path) {
        if(path==null) return null;
        uint session; uint error=RmStartSession(out session,0,new StringBuilder(33));
        if(error!=0) return new {error=error};
        try {
            error=RmRegisterResources(session,1,new[]{PathIdentity.RestartManagerPath(path)},0,IntPtr.Zero,0,IntPtr.Zero);
            if(error!=0) return new {error=error};
            uint needed,count=0,reasons=0;
            error=RmGetList(session,out needed,ref count,null,ref reasons);
            LockInfo[] entries=null;
            for(int attempt=0;error==234 && attempt<4;attempt++) {
                count=needed; entries=new LockInfo[count];
                error=RmGetList(session,out needed,ref count,entries,ref reasons);
            }
            var lockers=new List<object>();
            if(error==0 && entries!=null) for(int i=0;i<count;i++) lockers.Add(new {pid=entries[i].process.pid,app=entries[i].app,createdFileTime=((long)(uint)entries[i].process.started.dwHighDateTime<<32)|(uint)entries[i].process.started.dwLowDateTime});
            return new {error=error,lockers=lockers};
        } finally { RmEndSession(session); }
    }
    void LogFileError(Exception error) {
        write(new {kind="unityLogError",capturedUtc=DateTime.UtcNow.ToString("o"),error=error.ToString(),requestedLog=alias,
            lockers=Lockers(alias),ownerLockers=Lockers(alias==null?null:alias+".owner"),
            directories=DirectoryEvidence(new[]{alias,logPath,upmLogPath})});
    }
    static List<object> DirectoryEvidence(string[] files) {
        var result=new List<object>();
        var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach(string file in files) {
            if(String.IsNullOrEmpty(file)) continue;
            string path=Path.GetDirectoryName(file);
            if(!seen.Add(path)) continue;
            try { result.Add(new {path=path,acl=Directory.GetAccessControl(path).GetSecurityDescriptorSddlForm(System.Security.AccessControl.AccessControlSections.All)}); }
            catch(Exception error) { result.Add(new {path=path,error=error.GetType().Name+": "+error.Message}); }
        }
        return result;
    }
    internal bool FileFailure(uint exitCode) {
        Drain();
        string failure=null;
        if(logPath!=null && File.Exists(logPath)) {
            using(var stream=new FileStream(logPath,FileMode.Open,FileAccess.Read,FileShare.ReadWrite))
            using(var reader=new StreamReader(stream,Encoding.UTF8,true)) {
                string line;
                while((line=reader.ReadLine())!=null) {
                    if(line.IndexOf("Unable to open log file",StringComparison.OrdinalIgnoreCase)>=0 ||
                       line.IndexOf("Failed to open file",StringComparison.OrdinalIgnoreCase)>=0 ||
                       line.IndexOf("Could not open file",StringComparison.OrdinalIgnoreCase)>=0) { failure=line; break; }
                }
            }
        }
        if(exitCode!=127 && failure==null) return false;
        LogFileError(new IOException(failure??"Unity exited 127; capture file ownership and directory ACLs before cleanup."));
        return true;
    }
    static string Quote(string value) {
        var text=new StringBuilder("\""); int slashes=0;
        foreach(char c in value) {
            if(c=='\\') { slashes++; continue; }
            if(c=='"') text.Append('\\',slashes*2+1); else text.Append('\\',slashes);
            text.Append(c); slashes=0;
        }
        text.Append('\\',slashes*2); return text.Append('"').ToString();
    }
    internal UnityLifetime(string arguments,string cwd,string launcherLog,Action<object> writer) {
        write=writer;
        try {
            int count; IntPtr argv=CommandLineToArgvW("Unity.exe "+arguments,out count);
            if(argv==IntPtr.Zero) throw Error("CommandLineToArgvW");
            var values=new List<string>();
            try { for(int i=1;i<count;i++) values.Add(Marshal.PtrToStringUni(Marshal.ReadIntPtr(argv,i*IntPtr.Size))); }
            finally { LocalFree(argv); }
            string requested=null;
            var filtered=new List<string>();
            for(int i=0;i<values.Count;i++) {
                if(String.Equals(values[i],"-logFile",StringComparison.OrdinalIgnoreCase) || String.Equals(values[i],"-upmLogFile",StringComparison.OrdinalIgnoreCase)) {
                    string flag=values[i];
                    if(++i>=values.Count) throw new ArgumentException(flag+" requires a value");
                    if(String.Equals(flag,"-logFile",StringComparison.OrdinalIgnoreCase)) {
                        if(requested!=null) throw new ArgumentException("Duplicate -logFile");
                        requested=values[i];
                    }
                } else filtered.Add(values[i]);
            }
            if(requested!=null && requested!="-") alias=PathIdentity.Resolve(Path.IsPathRooted(requested)?requested:Path.Combine(cwd,requested));
            string directory=Path.Combine(Path.GetDirectoryName(alias??launcherLog),"unity-runs",Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(directory);
            logPath=Path.Combine(directory,"unity.log"); upmLogPath=Path.Combine(directory,"upm.log");
            // Physical log handles stay in this launcher; Unity and Licensing inherit only a pipe.
            output=new FileStream(logPath,FileMode.CreateNew,FileAccess.Write,FileShare.Read);
            if(alias!=null) {
                Directory.CreateDirectory(Path.GetDirectoryName(alias));
                aliasLock=new FileStream(alias+".owner",FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None);
            }
            filtered.AddRange(new[]{"-logFile","-","-upmLogFile",upmLogPath});
            this.arguments=String.Join(" ",filtered.ConvertAll(Quote).ToArray());
            var security=new Security {length=Marshal.SizeOf(typeof(Security)),inherit=1};
            if(!CreatePipe(out pipeRead,out pipeWrite,ref security,0)) throw Error("CreatePipe");
            if(!SetHandleInformation(pipeRead,1,0)) throw Error("SetHandleInformation");
            write(new {kind="unityLogs",log=logPath,upmLog=upmLogPath,requestedLog=alias,arguments=this.arguments,
                policy="pipe output; root-only job; licensing excluded from explicit child cleanup"});
            publish=true;
        } catch(Exception error) { LogFileError(error); Dispose(); throw; }
    }
    internal void Started(uint pid,IntPtr handle) {
        root=pid; long exited,kernel,user;
        if(!GetProcessTimes(handle,out rootCreated,out exited,out kernel,out user)) throw Error("GetProcessTimes root");
        CloseHandle(pipeWrite); pipeWrite=IntPtr.Zero;
        write(new {kind="unityRoot",pid=pid,createdFileTime=rootCreated});
    }
    void Drain() {
        if(pipeRead==IntPtr.Zero || output==null) return;
        uint available;
        if(!PeekNamedPipe(pipeRead,IntPtr.Zero,0,IntPtr.Zero,out available,IntPtr.Zero)) {
            int error=Marshal.GetLastWin32Error(); if(error==109) return; throw Error("PeekNamedPipe");
        }
        // Do not wait for EOF: the shared service can retain a pipe writer after Editor exit.
        uint budget=Math.Min(available,1048576);
        while(budget>0) {
            var buffer=new byte[Math.Min(budget,65536)]; uint read;
            if(!ReadFile(pipeRead,buffer,(uint)buffer.Length,out read,IntPtr.Zero)) throw Error("ReadFile Unity output");
            if(read==0) break;
            output.Write(buffer,0,(int)read); budget-=read;
        }
        output.Flush();
    }
    internal bool LogHasUpmFailure(IntPtr rootHandle) {
        Drain();
        long created,rootExited,kernel,user;
        if(!GetProcessTimes(rootHandle,out created,out rootExited,out kernel,out user) || rootExited==0) throw Error("Read root exit time");
        write(new {kind="unityRootStopped",pid=root,createdFileTime=created,exitedFileTime=rootExited});
        bool shutdown=false,ipcFailure=false;
        using(var stream=new FileStream(logPath,FileMode.Open,FileAccess.Read,FileShare.ReadWrite))
        using(var reader=new StreamReader(stream,Encoding.UTF8,true)) {
            string line;
            while((line=reader.ReadLine())!=null) {
                if(line.Contains("[Package Manager] Server process was shutdown")) shutdown=true;
                if(line.Contains("IPCStream (Upm-") && line.Contains("failed to read (Not connected)")) ipcFailure=true;
            }
        }
        int upmChildren=0;
        foreach(var child in children.Values) if(String.Equals(child.name,"UnityPackageManager.exe",StringComparison.OrdinalIgnoreCase)) upmChildren++;
        string parentLoss=null;
        if(upmChildren==1 && upmLogPath!=null && File.Exists(upmLogPath)) {
            string expected="Shutting down UnityPackageManager.exe: parent process ["+root.ToString(System.Globalization.CultureInfo.InvariantCulture)+"] is no longer running.";
            using(var stream=new FileStream(upmLogPath,FileMode.Open,FileAccess.Read,FileShare.ReadWrite))
            using(var reader=new StreamReader(stream,Encoding.UTF8,true)) {
                string line;
                while((line=reader.ReadLine())!=null) if(line.Contains("][INFO] ") && line.EndsWith(expected,StringComparison.Ordinal)) { parentLoss=line; break; }
            }
        }
        bool failed=ipcFailure;
        if(ipcFailure) {
            write(new {kind="processHealthFailure",source="Unity log",log=logPath,
                reason="UPM IPC disconnected"});
        }
        foreach(var child in children.Values) {
            if(!String.Equals(child.name,"UnityPackageManager.exe",StringComparison.OrdinalIgnoreCase) || !child.exited || child.terminated || child.exitCode==0) continue;
            // UPM can acknowledge parent loss before the Editor's final native exit timestamp.
            if(child.exitCode==100 && parentLoss!=null) {
                write(new {kind="upmParentLossAcknowledged",pid=child.pid,rootPid=root,exitCode=child.exitCode,
                    log=upmLogPath,line=parentLoss,createdFileTime=child.created,exitedFileTime=child.exitedFileTime,rootExitedFileTime=rootExited});
                continue;
            }
            if(child.exitCode==100 && child.exitedFileTime>rootExited) continue;
            if((child.exitCode==1 || child.exitCode==100) && shutdown) continue;
            failed=true;
            write(new {kind="processHealthFailure",pid=child.pid,name=child.name,exitCode=child.exitCode,
                createdFileTime=child.created,exitedFileTime=child.exitedFileTime,rootExitedFileTime=rootExited,
                reason=(child.exitCode==1 || child.exitCode==100)?"UPM exited without a shutdown acknowledgement or proven parent loss":"Abnormal UPM exit"});
        }
        return failed;
    }
    internal List<uint> Sample() {
        Drain();
        if(Stopwatch.GetTimestamp()>=nextDiscovery) {
            nextDiscovery=Stopwatch.GetTimestamp()+Stopwatch.Frequency/20;
            IntPtr snapshot=CreateToolhelp32Snapshot(2,0);
            if(snapshot==new IntPtr(-1)) {
                // A busy PC can refuse one snapshot. Keep Unity running and try again; stop only when it keeps failing.
                var failure=Error("CreateToolhelp32Snapshot");
                if(snapshotFailedSince==0) { snapshotFailedSince=nextDiscovery; write(new {kind="snapshotFailed",error=failure.ToString()}); }
                else if(nextDiscovery-snapshotFailedSince>Stopwatch.Frequency*10) throw failure;
            } else try {
                snapshotFailedSince=0;
                var entry=new ProcessEntry {size=(uint)Marshal.SizeOf(typeof(ProcessEntry))};
                var pending=new List<ProcessEntry>();
                bool more=Process32First(snapshot,ref entry);
                while(more) { pending.Add(entry); more=Process32Next(snapshot,ref entry); }
                if(Marshal.GetLastWin32Error()!=18) throw Error("Process32Next");
                bool added;
                do {
                    added=false;
                    foreach(var item in pending) {
                        if(item.pid==root || children.ContainsKey(item.pid)) continue;
                        Child parent; bool direct=item.parent==root;
                        if(!direct && !children.TryGetValue(item.parent,out parent)) continue;
                        if(!direct && children[item.parent].exited) continue;
                        IntPtr handle=OpenProcess(0x101001,false,item.pid);
                        if(handle==IntPtr.Zero) { write(new {kind="childOpenFailed",pid=item.pid,parentPid=item.parent,error=Marshal.GetLastWin32Error()}); continue; }
                        long created,exited,kernel,user;
                        if(!GetProcessTimes(handle,out created,out exited,out kernel,out user)) { CloseHandle(handle); throw Error("GetProcessTimes child"); }
                        long parentCreated=direct?rootCreated:children[item.parent].created;
                        if(created<parentCreated) { CloseHandle(handle); continue; }
                        bool shared=String.Equals(item.name,"Unity.Licensing.Client.exe",StringComparison.OrdinalIgnoreCase) || (!direct && children[item.parent].shared);
                        children.Add(item.pid,new Child{pid=item.pid,parent=item.parent,handle=handle,created=created,shared=shared,name=item.name});
                        write(new {kind="childStarted",pid=item.pid,parentPid=item.parent,name=item.name,createdFileTime=created,shared=shared});
                        added=true;
                    }
                } while(added);
            } finally { CloseHandle(snapshot); }
        }
        var active=new List<uint>();
        foreach(var child in children.Values) {
            if(child.exited) continue;
            if(WaitForSingleObject(child.handle,0)==0) {
                uint code; long created,exited,kernel,user;
                if(!GetExitCodeProcess(child.handle,out code) || !GetProcessTimes(child.handle,out created,out exited,out kernel,out user)) throw Error("Read child exit");
                child.exited=true;
                child.exitCode=code; child.exitedFileTime=exited;
                write(new {kind="childStopped",pid=child.pid,parentPid=child.parent,name=child.name,exitCode=code,createdFileTime=created,exitedFileTime=exited,shared=child.shared});
            } else if(!child.shared) active.Add(child.pid);
        }
        return active;
    }
    internal void Cleanup(uint code,string reason) {
        Drain();
        if(reason=="root exited") {
            if(cleanupTimer==null) cleanupTimer=Stopwatch.StartNew();
            if(cleanupTimer.ElapsedMilliseconds<2000) return;
        }
        foreach(var child in children.Values) {
            if(child.shared || child.exited || child.terminationAttempted) continue;
            uint state=WaitForSingleObject(child.handle,0);
            if(state==0) continue;
            if(state!=258) throw Error("WaitForSingleObject owned child");
            write(new {kind="terminationRequested",actorPid=Process.GetCurrentProcess().Id,pid=child.pid,name=child.name,
                createdFileTime=child.created,api="TerminateProcess(retained handle)",exitCode=code,reason=reason});
            bool ok=TerminateProcess(child.handle,code);
            int error=ok?0:Marshal.GetLastWin32Error();
            child.terminationAttempted=true;
            if(ok) child.terminated=true;
            uint exitStatus; bool exitKnown=GetExitCodeProcess(child.handle,out exitStatus);
            write(new {kind="terminationResult",pid=child.pid,success=ok,error=error,exitKnown=exitKnown,exitCode=exitStatus});
            // ACCESS_DENIED is also returned during exit. Reap on the normal polling
            // loop, keeping stdout drained and the original invocation deadline.
            if(!ok && error!=5) throw new Win32Exception(error,"Terminate owned child");
        }
    }
    public void Dispose() {
        if(disposed) return; disposed=true;
        try { Drain(); }
        finally {
            if(pipeWrite!=IntPtr.Zero) CloseHandle(pipeWrite);
            if(pipeRead!=IntPtr.Zero) CloseHandle(pipeRead);
            foreach(var child in children.Values) CloseHandle(child.handle);
            if(output!=null) output.Dispose();
            try {
                if(publish && alias!=null && output!=null) {
                    try { File.Copy(logPath,alias,true); }
                    catch(Exception error) { LogFileError(error); throw; }
                    write(new {kind="unityLogPublished",log=logPath,requestedLog=alias});
                }
            } finally { if(aliasLock!=null) aliasLock.Dispose(); }
        }
    }
}
}