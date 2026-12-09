using System;
using System.Net;

namespace HiddenDesk {
public static class UnityPreflightProbe {
    public static void Verify() {
        int calls=0,writes=0;
        UnityPreflight.Check(host=>{ calls++; return new[]{IPAddress.Parse("34.107.172.168")}; },entry=>writes++);
        if(calls!=1 || writes!=1) throw new Exception("Public DNS did not pass exactly once");
        foreach(string address in new[]{"127.0.0.1","127.2.3.4","0.0.0.0","::1","::","::ffff:127.0.0.1","::ffff:0.0.0.0"}) {
            calls=0; bool rejected=false;
            try { UnityPreflight.Check(host=>{ calls++; return new[]{IPAddress.Parse("34.107.172.168"),IPAddress.Parse(address)}; },entry=>{ throw new Exception("Sinkhole accepted"); }); }
            catch(InvalidOperationException error) { rejected=error.Message.Contains("sinkhole") && error.Message.Contains("Change DNS"); }
            if(!rejected || calls!=1) throw new Exception("Sinkhole rejection/retry mismatch: "+address);
        }
        Console.WriteLine("DNS_PREFLIGHT_PASS");
    }
}
}