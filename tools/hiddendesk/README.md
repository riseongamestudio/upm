# HiddenDesk cho người chạy test Editor trên Windows

Tác giả test và reviewer dùng công cụ này khi test/tool nền bắt buộc có cửa sổ thật, theo [chuẩn Editor UI](../../docs/standards/editor-ui.md#kiểm-ui-editor-tự-động). Các trường hợp khác dùng Unity `-batchmode -nographics`, hoặc `-batchmode -force-d3d11` khi cần GPU và không mở EditorWindow. Xem [README repo](../../README.md) để dùng tooling RiseOn.

## Chạy launcher

Người chạy cần Windows PowerShell 5.1 và .NET Framework có sẵn trên Windows; giữ `hiddendesk.ps1`, `hiddendesk.cs` và `UnityLifetime.cs` cùng thư mục. Chạy mỗi ví dụ từ gốc repo trong một process PowerShell riêng vì launcher dùng `exit`. Khi tự động tạo process launcher, dùng `CREATE_NO_WINDOW` hoặc `Start-Process -WindowStyle Hidden` để cả console công cụ không xuất hiện trên desktop người dùng.

Người kiểm đường dẫn launcher chạy Notepad với giới hạn 5 giây:

```powershell
& .\tools\hiddendesk\hiddendesk.ps1 `
  -Exe (Join-Path $env:SystemRoot 'System32\notepad.exe') `
  -Desktop riseon-notepad -TimeoutSec 5 -RootOnly
```

Người chạy Unity thay `<unity-editor>` và `<project-test>` bằng thư mục Editor và project test ngoài checkout:

```powershell
$unity = (Resolve-Path '<unity-editor>\Unity.exe').ProviderPath
$project = (Resolve-Path '<project-test>').ProviderPath
$reports = Join-Path ([IO.Path]::GetTempPath()) ('riseon-ui-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $reports | Out-Null
$unityArgs = '-batchmode -force-d3d11 -projectPath "{0}" -executeMethod HiddenDesktopProbe.Run -logFile "{1}"' -f $project, (Join-Path $reports 'unity.log')
& .\tools\hiddendesk\hiddendesk.ps1 -Exe $unity -Args $unityArgs `
  -WorkDir $project -LogDir $reports -Desktop riseon-ui -TimeoutSec 120 -RootOnly
```

Người chạy probe chép [UnityProbe.cs](UnityProbe.cs) vào `Assets/Editor/` của project dùng một lần trước khi gọi lệnh Unity trên. Probe tạo cửa sổ IMGUI, gửi event nhập chữ, mở ColorField, clear/readback RenderTexture và tạo texture để kích hoạt import worker; kết quả nằm trong `Temp/hiddendesk/` của project. Không thêm `-nographics` khi đo GPU/cửa sổ; không thêm `-quit` khi test chờ `EditorApplication.update`, mà gọi `EditorApplication.Exit(code)` khi xong.

Reviewer chỉ nhận exit 0 khi probe kết thúc với `reason=complete` và mọi phép smoke đạt. Exception hoặc timeout nội bộ trả mã 3; dòng `RESULT` ghi `sequenceCompleted=False` và `phase` để xác định bước chưa hoàn tất.

| Tham số launcher | Cách dùng |
|---|---|
| `-Exe` | Đường dẫn executable thật, bắt buộc. |
| `-Args` | Chuỗi command line; giữ dấu nháy kép quanh đường dẫn có khoảng trắng trong chuỗi. |
| `-Desktop` | Mặc định `riseon-hidden`; dùng tên riêng cho mỗi job song song để tránh ảnh hưởng focus nội bộ. Tên nhận chữ ASCII, số, `_`, `-`, dài 1–80 ký tự. |
| `-TimeoutSec` | Mặc định 0, không giới hạn; người chạy test nền đặt số dương. Thời gian tính từ khi runner bắt đầu. |
| `-WorkDir` | Mặc định thư mục chứa executable. |
| `-LogDir` | Mặc định `riseon-hiddendesk` dưới thư mục tạm hệ thống; giữ báo cáo ngoài checkout. Launcher in đường dẫn JSONL của lượt chạy. |
| `-RootOnly` | Khi process gốc thoát, dọn process con còn sống và trả mã process gốc; dùng khi process gốc quản lý vòng đời test Unity. |

Người gọi xử lý mã process gốc khi hoàn tất, **124** khi timeout, **125** khi launcher lỗi và **126** khi Editor trả 0 nhưng UPM có mã thoát bất thường; tham số không hợp lệ trả mã khác 0 từ PowerShell. Ứng dụng khác Unity mặc định chờ cả cây process. `-RootOnly` có thể kết thúc sớm ứng dụng chuyển việc sang process con, kể cả Notepad Windows 11. Với Unity, runner luôn kết thúc theo Editor và các process con thuộc invocation, không chờ licensing service dùng chung.

## Cách ly và kiểm kết quả

Người tích hợp giữ cơ chế `CreateDesktop` và `STARTUPINFO.lpDesktop=WinSta0\<tên>`, không gọi `SwitchDesktop`. Runner từ chối desktop gọi/input, tạo process suspended và gán Job Object trước resume. Với Unity, job bật `KILL_ON_JOB_CLOSE | SILENT_BREAKAWAY_OK`: job chỉ chứa root. Runner khám phá descendants bằng snapshot khoảng 50 ms và giữ handle cùng creation FILETIME; cleanup dùng đúng handle, loại `Unity.Licensing.Client.exe` và descendants của service đó. Normal shutdown có một khoảng hai giây chung để child kết thúc tự nhiên, trong lúc runner vẫn đọc stdout và quan sát exit. Cleanup không chờ chặn theo từng child. `TerminateProcess` trả access denied trong teardown được ghi nguyên cùng exit status; runner chỉ kết thúc sau khi handle báo process đã thoát, vẫn trong deadline gốc. Timeout kết thúc root job và các child thuộc lượt chạy; quá ngân sách cleanup 30 giây vẫn là lỗi. Ứng dụng khác giữ job chứa cả cây, không cho breakaway. Lỗi gán job kết thúc process suspended, không chạy lại trên desktop người dùng.

Người đọc log dùng `unityLogs` để tìm Editor/UPM log duy nhất dưới `unity-runs/<guid>/`. Runner thay `-logFile` bằng stdout qua pipe, chỉ cho Unity kế thừa pipe writer bằng `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`; các file vật lý do launcher giữ. Runner không đợi EOF từ licensing service khi Editor đã thoát. Đường `-logFile` người gọi yêu cầu nhận bản sao khi hoàn tất, được bảo vệ bằng sidecar `.owner`; lỗi xuất bản log vẫn làm launcher thất bại, canonical log được giữ. Không dùng alias này để phân biệt nhiều invocation. UPM log được chuyển tới cùng thư mục invocation. `unityLogError` ghi Restart Manager lockers cho alias và sidecar khi lỗi file.

Trước khi mở Editor, launcher phân giải `cdp.cloud.unity3d.com` trong tối đa 10 giây. Nếu bất kỳ địa chỉ nào là loopback hoặc unspecified (kể cả IPv4-mapped IPv6), launcher dừng trước khi tạo Editor và báo host/địa chỉ sinkhole cùng hướng dẫn đổi DNS. Không retry, không đọc hay ghi cấu hình mạng. Windows chạy kiểm tra tại launcher native dùng chung cho cả `tools/unity.py` và gọi hiddendesk trực tiếp; POSIX kiểm trước `Popen`. Hai nhánh public/sinkhole có fixture độc lập với DNS máy.

Lỗi mở file và exit 127 giữ `unityLogError` với `capturedUtc`, danh sách process giữ alias/sidecar qua Restart Manager và SDDL ACL các thư mục log. Thông báo mở file dù Editor exit 0 cũng làm invocation thất bại; timestamp giúp đối chiếu khóa thoáng qua với ledger. Harness của pack phải gọi `riseon.unity_process.run_unity` để giữ cùng preflight, lifetime và bằng chứng.

Tác giả harness Python gọi `riseon.unity_process.run_unity(unity, arguments, log, timeout, env=..., cwd=...)` từ tooling đã pin, bỏ `-logFile`/`-upmLogFile` khỏi `arguments`. Windows dùng cùng HiddenDesk ngay cả khi headless. Launcher PowerShell đặt biến process `RISEON_UNITY_DESKTOP` bằng đúng `-Desktop`, ghi đè marker cũ của caller; không sửa biến tài khoản. Capture consumer kiểm tên desktop thread thực bằng Win32 khớp marker và khác input desktop trước khi tạo cửa sổ. CLI tương đương: `python -I <tooling>/tools/unity.py --unity <Unity.exe> --log <log> --timeout 600 -- -batchmode -nographics -projectPath <copy> -quit`. Wrapper giữ receipt, stdout launcher và trace toàn máy trong `unity-invocations/<guid>/`, kể cả khi không tạo được Editor log. `.log.process.json` cạnh alias chỉ trỏ tới lượt ghi gần nhất. POSIX dùng pipe và chỉ kết thúc root khi timeout; chưa thu process health của UPM trên POSIX.

Người điều tra đọc `childStarted`, `childStopped`, `unityRootStopped`, creation/exit FILETIME và `terminationRequested`/`terminationResult` để nối cleanup của chính harness với PID. UPM exit 0 được chấp nhận; exit 100 chỉ được nhận khi native exit FILETIME của UPM sau root, hoặc Editor log xác nhận server shutdown. Exit 1 luôn cần xác nhận server shutdown. Mọi nhánh đều từ chối IPC loss. Runner giữ exit code/time của từng UPM đến cuối invocation để xét chronology, kể cả khi polling quan sát hai exit trong cùng sample. Mã khác không do cleanup yêu cầu sẽ chặn exit 0. Dòng IPC UPM mất kết nối trong Editor log cũng trả 126 dù Editor trả 0; cổng compile/test vẫn phải kiểm các lỗi khác và report của nó. Trace snapshot có thể bỏ sót process ngắn hơn chu kỳ lấy mẫu và không biết caller của một lệnh dừng từ process bên ngoài. Không dùng thiếu Event 1000/1001 để khẳng định có người kill process. Muốn biết caller ngoài harness phải có audit/ETW phù hợp hoặc bằng chứng lệnh điều khiển độc lập; không tự bật audit toàn máy.

Reviewer đọc `summary` trong JSONL: `userWindowObservations` đếm cửa sổ thuộc PID job trên desktop gọi; `hiddenWindowObservations` đếm cửa sổ trên desktop riêng; `remainingJobPids` phải rỗng. Foreground được lấy mẫu khoảng 100 ms trên thread ở desktop gọi, có `foregroundMaxGapMs`; số mẫu không đổi không chứng minh mọi thay đổi ngắn hơn chu kỳ đều được phát hiện. Thay đổi foreground do người dùng hoặc process ngoài job cần được phân biệt với cửa sổ của test.

Người chẩn đoán desktop handle của process con chạy lệnh sau khi launcher còn hoạt động, thay `<run-log>` bằng JSONL mà launcher in ra:

```powershell
& .\tools\hiddendesk\inspect-desktops.ps1 -RunLog '<run-log>'
```

Công cụ phụ ghi `desktop-handles-*.json` cạnh run log và dùng NT API nội bộ có thể thay đổi theo Windows. Kết quả là tên desktop handle của process, không chứng minh desktop gán cho từng thread. Launcher chính chỉ dùng Win32; lỗi chẩn đoán không cho phép mở cửa sổ trên desktop người dùng.

## Giới hạn bằng chứng

Đường dẫn executable, working directory và log được chuẩn hóa bằng handle Windows tới phần đã tồn tại: tên TEMP 8.3, junction và dấu phân cách đều dẫn về cùng đường dẫn vật lý, kể cả log chưa tạo. `PathIdentity.Key` thêm chuẩn hóa hoa/thường cho phép so sánh; không dùng chuỗi đường dẫn thô làm identity của process. Python dùng cùng chính sách qua `physical_path` và `file_identity`. PID chỉ có ý nghĩa cùng retained handle và creation time; chuẩn hóa đường dẫn không thay thế kiểm identity đó.

Reviewer chỉ coi probe là kiểm mở cửa sổ, nhập chữ IMGUI và clear/readback GPU. Color picker trong probe tự đóng rất nhanh; `pickerOpened=True` hoặc exit 0 của probe không chứng minh tương tác kéo dài đạt. Tương tác picker kéo dài, Gradient/Curve picker và Prefab Stage **chưa được xác minh**. Người chạy báo từng mục chưa thực hiện được là “chưa đo được”.

Test cần focus dùng `EditorWindow.Focus()`/`SendEvent`, không dựa vào focus hệ điều hành hay gửi phím/chuột vào desktop người dùng. Test cần bàn phím vật lý, global shortcut hoặc pixel ngoài Unity cần phương pháp đo riêng tuân thủ cùng chuẩn.

Người vận hành dùng desktop riêng để cách ly cửa sổ trong cùng session/tài khoản, không coi đây là sandbox bảo mật. Ứng dụng có thể chỉ định desktop khác hoặc gọi broker ngoài cây process được quan sát. Unity licensing service được giữ sống có thể còn giữ desktop của nó. Khi launcher bị kết thúc cưỡng bức, root job đóng nhưng explicit child cleanup không thể chạy; UPM cần tự kết thúc khi mất root. Không có bảo đảm thu hồi mọi child trong tình huống này. Nếu chưa xác minh được cách ly cho ứng dụng đích, báo “chưa đo được” và không chạy cửa sổ đó trên desktop người dùng.
