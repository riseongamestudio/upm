using System;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

// Copy this file into Assets/Editor of a disposable project outside the checkout.
public sealed class HiddenDesktopProbe : EditorWindow {
    internal static string LogDirectory {
        get {
            string path = Path.Combine(Path.GetDirectoryName(Application.dataPath), "Temp", "hiddendesk");
            Directory.CreateDirectory(path);
            return path;
        }
    }
    const string ExpectedText = "HiddenDesk42";
    static HiddenDesktopProbe window;
    static double started, next;
    static int step;
    static string phase = "startup";
    static bool textOk, pickerOk, pickerStayedOpen, renderOk;
    string value = "";
    Color color = new Color(0.25f, 0.5f, 0.75f, 1);
    int guiCount;
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint id);
    [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool GetUserObjectInformation(IntPtr obj,int index,StringBuilder value,int size,out int needed);

    static void Log(string text) {
        File.AppendAllText(LogDirectory+"/unity-probe-results.log",DateTime.UtcNow.ToString("o")+" "+text+Environment.NewLine);
        Debug.Log("HIDDENDESK_PROBE "+text);
    }
    public static void Run() {
        started=EditorApplication.timeSinceStartup;
        try {
            Log("START unity="+Application.unityVersion+" batchmode="+Application.isBatchMode);
            int needed; var name=new StringBuilder(256);
            bool got=GetUserObjectInformation(GetThreadDesktop(GetCurrentThreadId()),2,name,512,out needed);
            Log("MAIN_THREAD_DESKTOP success="+got+" name="+name);
            Log("GRAPHICS type="+SystemInfo.graphicsDeviceType+" name="+SystemInfo.graphicsDeviceName+" version="+SystemInfo.graphicsDeviceVersion);
            phase="render";
            TestRender();
            phase="window-setup";
            window=CreateInstance<HiddenDesktopProbe>();
            window.titleContent=new GUIContent("HiddenDesk IMGUI Probe");
            window.position=new Rect(80,80,500,220);
            window.ShowUtility(); window.Focus(); window.Repaint();
            step=0; next=EditorApplication.timeSinceStartup+2;
            EditorApplication.update+=Tick;
        } catch(Exception e) { Log("EXCEPTION "+e); Finish("exception"); }
    }
    void OnGUI() {
        guiCount++;
        if(Event.current.isMouse) Log("GUI_MOUSE raw="+Event.current.rawType+" pos="+Event.current.mousePosition+" hot="+GUIUtility.hotControl+" windowRect="+position);
        GUI.SetNextControlName("ProbeText");
        value=EditorGUI.TextField(new Rect(20,20,450,24),value);
        if(Event.current.isMouse) Log("BEFORE_COLOR event="+Event.current.type+" hot="+GUIUtility.hotControl+" enabled="+GUI.enabled);
        GUI.SetNextControlName("ProbeColor");
        color=EditorGUI.ColorField(new Rect(20,70,450,24),color);
        EditorGUI.LabelField(new Rect(20,120,450,24),"Text: "+value);
    }
    static void TestRender() {
        var rt=new RenderTexture(16,16,0,RenderTextureFormat.ARGB32,RenderTextureReadWrite.Linear);
        var old=RenderTexture.active;
        var texture=new Texture2D(16,16,TextureFormat.RGBA32,false,true);
        try {
            bool created=rt.Create(); RenderTexture.active=rt;
            var expected=new Color(0.25f,0.5f,0.75f,1);
            GL.Clear(true,true,expected);
            texture.ReadPixels(new Rect(0,0,16,16),0,0); texture.Apply();
            Color32 pixel=texture.GetPixels32()[8*16+8];
            renderOk=created && SystemInfo.graphicsDeviceType==GraphicsDeviceType.Direct3D11 && Math.Abs(pixel.r-64)<=1 && Math.Abs(pixel.g-128)<=1 && Math.Abs(pixel.b-191)<=1 && pixel.a==255;
            File.WriteAllBytes(LogDirectory+"/unity-render.png",texture.EncodeToPNG());
            Log("RENDER pass="+renderOk+" created="+created+" expectedRGBA=64,128,191,255 actualRGBA="+pixel.r+","+pixel.g+","+pixel.b+","+pixel.a);
        } finally { RenderTexture.active=old; rt.Release(); DestroyImmediate(rt); DestroyImmediate(texture); }
    }
    static void Mouse(EventType type,Vector2 point) {
        bool used=window.SendEvent(new Event {type=type,button=0,clickCount=1,mousePosition=point});
        Log("SEND_MOUSE type="+type+" at="+point+" handled="+used);
    }
    static void Tick() {
        try {
            if(EditorApplication.timeSinceStartup-started>45) { Finish("internal-timeout"); return; }
            if(EditorApplication.timeSinceStartup<next) return;
            next=EditorApplication.timeSinceStartup+1;
            switch(step++) {
                case 0:
                    phase="text-input";
                    Log("WINDOW guiCalls="+window.guiCount+" focused="+(focusedWindow==window));
                    window.Focus();
                    Mouse(EventType.MouseDown,new Vector2(70,32)); Mouse(EventType.MouseUp,new Vector2(70,32));
                    foreach(char character in ExpectedText) {
                        bool handled=window.SendEvent(new Event {type=EventType.KeyDown,character=character,keyCode=KeyCode.None});
                        window.SendEvent(new Event {type=EventType.KeyUp,character=character,keyCode=KeyCode.None});
                        Log("SEND_KEY char="+character+" handled="+handled);
                    }
                    window.Repaint(); break;
                case 1:
                    phase="text-and-picker-check";
                    textOk=window.value==ExpectedText;
                    Log("TEXT pass="+textOk+" expected="+ExpectedText+" actual="+window.value+" guiCalls="+window.guiCount+" focused="+(focusedWindow==window));
                    Mouse(EventType.MouseDown,new Vector2(300,82));
                    var immediate=Resources.FindObjectsOfTypeAll<EditorWindow>().Where(w=>w.GetType().FullName=="UnityEditor.ColorPicker").ToArray();
                    pickerOk=immediate.Length>0;
                    Log("PICKER_IMMEDIATE pass="+pickerOk+" count="+immediate.Length);
                    next=EditorApplication.timeSinceStartup+5;
                    break;
                case 2:
                    phase="picker-observation";
                    var pickers=Resources.FindObjectsOfTypeAll<EditorWindow>().Where(w=>w.GetType().FullName=="UnityEditor.ColorPicker").ToArray();
                    pickerOk|=pickers.Length>0;
                    pickerStayedOpen=pickers.Length>0;
                    Log("PICKER_STATE observedOpen="+pickerOk+" stillOpenAfter5Sec="+pickerStayedOpen+" count="+pickers.Length+" windows="+string.Join(" | ",Resources.FindObjectsOfTypeAll<EditorWindow>().Select(w=>w.GetType().FullName+":"+w.titleContent.text)));
                    // Leave the picker open for external EnumDesktopWindows sampling.
                    next=EditorApplication.timeSinceStartup+6; break;
                case 3:
                    phase="texture-import";
                    foreach(var picker in Resources.FindObjectsOfTypeAll<EditorWindow>().Where(w=>w.GetType().FullName=="UnityEditor.ColorPicker")) picker.Close();
                    // Trigger imports while the Editor remains alive, so real child workers are observable.
                    string importId=Guid.NewGuid().ToString("N");
                    for(int i=0;i<8;i++) {
                        var texture=new Texture2D(64,64); texture.SetPixel(i,i,Color.magenta); texture.Apply();
                        File.WriteAllBytes(Application.dataPath+"/WorkerProbe"+importId+i+".png",texture.EncodeToPNG()); DestroyImmediate(texture);
                    }
                    AssetDatabase.Refresh(ImportAssetOptions.ForceUpdate);
                    Log("IMPORT requested=8-textures");
                    next=EditorApplication.timeSinceStartup+18; break;
                case 4: phase="complete"; Finish("complete"); break;
            }
        } catch(Exception e) { Log("EXCEPTION "+e); Finish("exception"); }
    }
    static void Finish(string reason) {
        EditorApplication.update-=Tick;
        bool completed=reason=="complete";
        bool pass=completed && textOk && pickerOk && renderOk;
        Log("RESULT smokePass="+pass+" text="+textOk+" pickerOpened="+pickerOk+" pickerStayedOpen="+pickerStayedOpen+" extendedPickerInteractionVerified=False render="+renderOk+" reason="+reason+" sequenceCompleted="+completed+" phase="+phase);
        if(window!=null) window.Close();
        EditorApplication.Exit(pass ? 0 : 3);
    }
}

public sealed class HiddenDesktopWorkerProbe : AssetPostprocessor {
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("kernel32.dll")] static extern uint GetCurrentProcessId();
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint id);
    [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool GetUserObjectInformation(IntPtr obj,int index,StringBuilder value,int size,out int needed);
    void OnPreprocessTexture() {
        if(!assetPath.Contains("WorkerProbe")) return;
        int needed; var name=new StringBuilder(256);
        bool got=GetUserObjectInformation(GetThreadDesktop(GetCurrentThreadId()),2,name,512,out needed);
        // One file per worker avoids interprocess log contention.
        File.AppendAllText(Path.Combine(HiddenDesktopProbe.LogDirectory,"unity-worker-"+GetCurrentProcessId()+".log"),DateTime.UtcNow.ToString("o")+" pid="+GetCurrentProcessId()+" tid="+GetCurrentThreadId()+" isImportWorker="+AssetDatabase.IsAssetImportWorkerProcess()+" desktopSuccess="+got+" desktop="+name+" asset="+assetPath+Environment.NewLine);
    }
}