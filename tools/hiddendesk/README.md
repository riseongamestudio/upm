# HiddenDesk cho người chạy test Editor trên Windows

Tác giả test và reviewer dùng công cụ này khi test/tool nền bắt buộc có cửa sổ thật, theo [chuẩn Editor UI](../../docs/standards/editor-ui.md#kiểm-ui-editor-tự-động). Các trường hợp khác dùng Unity `-batchmode -nographics`, hoặc `-batchmode -force-d3d11` khi cần GPU và không mở EditorWindow. Xem [README repo](../../README.md) để dùng tooling RiseOn.

## Chạy launcher

Người chạy cần Windows PowerShell 5.1 và .NET Framework có sẵn trên Windows; giữ `hiddendesk.ps1` cùng `hiddendesk.cs`. Chạy mỗi ví dụ từ gốc repo trong một process PowerShell riêng vì launcher dùng `exit`. Khi tự động tạo process launcher, dùng `CREATE_NO_WINDOW` hoặc `Start-Process -WindowStyle Hidden` để cả console công cụ không xuất hiện trên desktop người dùng.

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

Người gọi xử lý mã process gốc khi hoàn tất, **124** khi timeout, **125** khi launcher lỗi; tham số không hợp lệ trả mã khác 0 từ PowerShell. Mặc định launcher chờ cả cây process. `-RootOnly` có thể kết thúc sớm ứng dụng chuyển việc sang process con, kể cả Notepad Windows 11; tham số 5 giây là giới hạn, không bảo đảm cửa sổ sống đủ 5 giây. Unity có licensing daemon có thể cần `-RootOnly` để kết thúc lượt chạy sau khi Editor thoát.

## Cách ly và kiểm kết quả

Người tích hợp giữ cơ chế `CreateDesktop` và `STARTUPINFO.lpDesktop=WinSta0\<tên>`, không gọi `SwitchDesktop`. Runner từ chối desktop gọi/input, tạo process suspended, gán Job Object với `KILL_ON_JOB_CLOSE` rồi resume; không cho breakaway. Timeout kết thúc cả job; runner chờ job rỗng rồi đóng handle. Lỗi gán job kết thúc process suspended, không chạy lại trên desktop người dùng. Desktop trùng tên có thể được dùng chung; runner chỉ đóng handle mình sở hữu.

Reviewer đọc `summary` trong JSONL: `userWindowObservations` đếm cửa sổ thuộc PID job trên desktop gọi; `hiddenWindowObservations` đếm cửa sổ trên desktop riêng; `remainingJobPids` phải rỗng. Foreground được lấy mẫu khoảng 100 ms trên thread ở desktop gọi, có `foregroundMaxGapMs`; số mẫu không đổi không chứng minh mọi thay đổi ngắn hơn chu kỳ đều được phát hiện. Thay đổi foreground do người dùng hoặc process ngoài job cần được phân biệt với cửa sổ của test.

Người chẩn đoán desktop handle của process con chạy lệnh sau khi launcher còn hoạt động, thay `<run-log>` bằng JSONL mà launcher in ra:

```powershell
& .\tools\hiddendesk\inspect-desktops.ps1 -RunLog '<run-log>'
```

Công cụ phụ ghi `desktop-handles-*.json` cạnh run log và dùng NT API nội bộ có thể thay đổi theo Windows. Kết quả là tên desktop handle của process, không chứng minh desktop gán cho từng thread. Launcher chính chỉ dùng Win32; lỗi chẩn đoán không cho phép mở cửa sổ trên desktop người dùng.

## Giới hạn bằng chứng

Reviewer chỉ coi probe là kiểm mở cửa sổ, nhập chữ IMGUI và clear/readback GPU. Color picker trong probe tự đóng rất nhanh; `pickerOpened=True` hoặc exit 0 của probe không chứng minh tương tác kéo dài đạt. Tương tác picker kéo dài, Gradient/Curve picker và Prefab Stage **chưa được xác minh**. Người chạy báo từng mục chưa thực hiện được là “chưa đo được”.

Test cần focus dùng `EditorWindow.Focus()`/`SendEvent`, không dựa vào focus hệ điều hành hay gửi phím/chuột vào desktop người dùng. Test cần bàn phím vật lý, global shortcut hoặc pixel ngoài Unity cần phương pháp đo riêng tuân thủ cùng chuẩn.

Người vận hành dùng desktop riêng để cách ly cửa sổ trong cùng session/tài khoản, không coi đây là sandbox bảo mật. Ứng dụng có thể chỉ định desktop khác hoặc gọi broker ngoài job; log chỉ quan sát PID job đã biết. Nếu chưa xác minh được cách ly cho ứng dụng đích, báo “chưa đo được” và không chạy cửa sổ đó trên desktop người dùng.
