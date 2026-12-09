using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public static class UnityProcessFixture {
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)] struct Startup {
        public int cb; public string reserved,desktop,title; public int x,y,a,b,c,d,fill,flags;
        public short show,bytes; public IntPtr reserved2,stdin,stdout,stderr;
    }
    [StructLayout(LayoutKind.Sequential)] struct Info { public IntPtr process,thread; public uint pid,tid; }
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool CreateProcess(string app,StringBuilder line,IntPtr a,IntPtr b,bool inherit,uint flags,IntPtr env,string cwd,ref Startup startup,out Info info);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")] static extern IntPtr GetStdHandle(int kind);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint thread);
    [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool GetUserObjectInformation(IntPtr handle,int index,StringBuilder name,uint size,out uint needed);
    [DllImport("kernel32.dll")] static extern bool SetHandleInformation(IntPtr handle,uint mask,uint flags);
    [DllImport("kernel32.dll")] static extern bool SetStdHandle(int kind,IntPtr handle);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr CreateFile(string path,uint access,uint share,IntPtr security,uint creation,uint flags,IntPtr template);
    [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr OpenProcess(uint access,bool inherit,uint pid);
    [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr handle,uint milliseconds);
    static void WaitFile(string path) { if(path!=null) while(!File.Exists(path)) Thread.Sleep(10); }
    static string Value(string[] args,string name,string fallback) {
        int index=Array.IndexOf(args,name); return index>=0 && index+1<args.Length?args[index+1]:fallback;
    }
    static IntPtr Child(string name,string arguments,string executable) {
        string exe=executable??Path.Combine(AppDomain.CurrentDomain.BaseDirectory,name+".exe");
        var startup=new Startup {cb=Marshal.SizeOf(typeof(Startup)),flags=0x100,stdout=GetStdHandle(-11),stderr=GetStdHandle(-12)};
        var info=new Info();
        if(!CreateProcess(exe,new StringBuilder("\""+exe+"\" "+arguments),IntPtr.Zero,IntPtr.Zero,true,0x08000000,IntPtr.Zero,null,ref startup,out info)) throw new System.ComponentModel.Win32Exception();
        Console.WriteLine(name+"_PID="+info.pid); Console.Out.Flush();
        CloseHandle(info.thread); return info.process;
    }
    public static int Main(string[] args) {
        try {
            string name=Path.GetFileNameWithoutExtension(Process.GetCurrentProcess().MainModule.FileName);
            if(name!="Unity") {
                Console.WriteLine("CHILD_OUTPUT "+name);
                if(Array.IndexOf(args,"--flood")>=0) {
                    Thread.Sleep(600);
                    for(int i=0;i<64;i++) Console.WriteLine(new String('x',1024));
                    Console.WriteLine("CHILD_OUTPUT_DRAINED"); Console.Out.Flush();
                }
                string parent=Value(args,"--parent",null);
                IntPtr parentHandle=parent==null?IntPtr.Zero:OpenProcess(0x100000,false,uint.Parse(parent));
                if(parent!=null && parentHandle==IntPtr.Zero) throw new System.ComponentModel.Win32Exception();
                try {
                    string ready=Value(args,"--ready",null);
                    if(ready!=null) File.WriteAllText(ready,"ready");
                    WaitFile(Value(args,"--wait-file",null));
                    if(parentHandle!=IntPtr.Zero && WaitForSingleObject(parentHandle,15000)!=0) return 10;
                    Thread.Sleep(int.Parse(Value(args,"--life","20000")));
                } finally { if(parentHandle!=IntPtr.Zero) CloseHandle(parentHandle); }
                string lostParent=Value(args,"--parent-loss-root",null);
                if(lostParent!=null) File.AppendAllText(Value(args,"--upm-log",null),"["+DateTime.UtcNow.ToString("o")+"][INFO] Shutting down UnityPackageManager.exe: parent process ["+lostParent+"] is no longer running.\n");
                return int.Parse(Value(args,"--exit","0"));
            }
            string log=Value(args,"-logFile","-");
            if(log!="-") {
                IntPtr handle=CreateFile(log,0xC0000000,3,IntPtr.Zero,2,0,IntPtr.Zero);
                if(handle==new IntPtr(-1)) return 127;
                SetHandleInformation(handle,1,1); SetStdHandle(-11,handle); SetStdHandle(-12,handle);
                Console.SetOut(new StreamWriter(Console.OpenStandardOutput()){AutoFlush=true});
            }
            if(Array.IndexOf(args,"--print-args")>=0) foreach(string arg in args) Console.WriteLine("FIXTURE_ARG "+arg);
            if(Array.IndexOf(args,"--skip-evidence")>=0) Console.WriteLine("Ignoring assembly Assets/Some Vendor.dll as requested by command line parameter.");
            IntPtr orderedChild=IntPtr.Zero;
            if(Array.IndexOf(args,"--children")>=0) {
                string service=Value(args,"--service-exe",null);
                CloseHandle(Child("Unity.Licensing.Client",service==null?"--life 20000":"--namedPipe "+Value(args,"--pipe","Unity-LicenseClient-fixture"),service));
                string order=Value(args,"--upm-order",null);
                string coordination=order==null?"":" --ready \""+Value(args,"--upm-ready",null)+"\" --wait-file \""+Value(args,"--wait-file",null)+"\"";
                if(order=="late") coordination+=" --parent "+Process.GetCurrentProcess().Id;
                string acknowledgement="";
                string loss=Value(args,"--upm-parent-loss",null);
                if(loss!=null) acknowledgement=" --parent-loss-root "+(Process.GetCurrentProcess().Id+(loss=="wrong"?1:0))+" --upm-log \""+Value(args,"-upmLogFile",null)+"\"";
                IntPtr child=Child("UnityPackageManager", "--life "+Value(args,"--upm-life","20000")+" --exit "+Value(args,"--upm-exit","0")+(Array.IndexOf(args,"--upm-flood")>=0?" --flood":"")+coordination+acknowledgement,null);
                if(Array.IndexOf(args,"--extra-upm")>=0) CloseHandle(Child("UnityPackageManager","--life 0 --exit 0"+coordination,null));
                if(order=="early") orderedChild=child; else CloseHandle(child);
            }
            Console.WriteLine("FIXTURE_UNITY_OUTPUT"); Console.Out.Flush();
            if(Array.IndexOf(args,"--file-error")>=0) Console.WriteLine("Unable to open log file: controlled fixture");
            if(Array.IndexOf(args,"--check-desktop")>=0) {
                var desktop=new StringBuilder(256); uint needed;
                if(!GetUserObjectInformation(GetThreadDesktop(GetCurrentThreadId()),2,desktop,512,out needed)) throw new System.ComponentModel.Win32Exception();
                string expected=Environment.GetEnvironmentVariable("RISEON_UNITY_DESKTOP");
                Console.WriteLine("DESKTOP_EXPECTED="+expected+" ACTUAL="+desktop+" SENTINEL="+Environment.GetEnvironmentVariable("FIXTURE_SENTINEL"));
                if(String.IsNullOrEmpty(expected) || expected!=desktop.ToString()) return 8;
            }
            if(Array.IndexOf(args,"--ipc-error")>=0) Console.WriteLine("IPCStream (Upm-"+Process.GetCurrentProcess().Id+"): IPC stream failed to read (Not connected)");
            if(Array.IndexOf(args,"--server-shutdown")>=0) Console.WriteLine("[Package Manager] Server process was shutdown");
            if(Array.IndexOf(args,"--editor-parent-loss")>=0) Console.WriteLine("[INFO] Shutting down UnityPackageManager.exe: parent process ["+Process.GetCurrentProcess().Id+"] is no longer running.");
            string release=Value(args,"--wait-file",null);
            WaitFile(release);
            if(orderedChild!=IntPtr.Zero) {
                try { if(WaitForSingleObject(orderedChild,15000)!=0) return 10; }
                finally { CloseHandle(orderedChild); }
            }
            Thread.Sleep(int.Parse(Value(args,"--life","500")));
            return int.Parse(Value(args,"--exit","0"));
        } catch(Exception error) { Console.Error.WriteLine(error); return 9; }
    }
}