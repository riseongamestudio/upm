# Analyzer của pack

Tác giả pack dùng trang này để tạo và kiểm DLL analyzer. Reviewer dùng contract để kiểm scope, diagnostic và bằng chứng build. Người bảo trì tooling dùng mục pin để phát hành cùng phiên bản helper và CLI.

## Tạo và build

Tác giả khai package trong `riseon-pack.json`, chọn asmdef façade và chạy scaffold qua launcher đã pin hoặc CLI trong checkout UPM đã duyệt:

```powershell
python <upm>/tools/riseon/cli.py analyzers scaffold --root <repo-pack> --pack com.riseon.scene --scope Runtime/RiseOn.Scene.Core.asmdef --dry-run
python <upm>/tools/riseon/cli.py analyzers scaffold --root <repo-pack> --pack com.riseon.scene --scope Runtime/RiseOn.Scene.Core.asmdef --apply
```

Scaffold tạo project `Generator~/`, project test `Generator~/Tests/`, hai lock NuGet, `global.json`, inventory, declaration và `.meta` có GUID mới. Analyzer scaffold có danh sách diagnostic rỗng; test scaffold chỉ kiểm việc nạp analyzer. Tác giả viết rule và semantic tests của pack trước khi công bố khả năng phát hiện bypass. Repo dùng `Generators~/` khai đường dẫn đó trong manifest và giữ tên thư mục khi tích hợp.

Tác giả dùng .NET SDK **8.0.408**, Python 3.11+ và requirements của tooling. Project import props từ bundle đã pin; props compile helper trực tiếp vào DLL pack, target netstandard2.0, C#9, Roslyn **4.3.0**, deterministic, PathMap ổn định và `DebugType=none` cho DLL analyzer. Tác giả giữ cấu hình này để DLL không chứa ID/checksum Portable PDB phụ thuộc runtime chạy compiler; SDK pin không khóa runtime patch mà host chọn. DLL analyzer không có PDB để debug vào source; diagnostic vẫn trỏ tới source của consumer. Test là executable net8.0 dùng Roslyn 4.3.0. Tác giả không thêm dependency DLL helper/Roslyn/Unity SDK vào package Unity.

Trong repo Git, tác giả chạy `git add` cho file mới do scaffold tạo và các source/input mới trước khi fingerprint hoặc build. Index xác định file thuộc pack; các lệnh worktree đọc bytes hiện tại, gồm thay đổi chưa stage của file đã track. Tác giả cập nhật inventory và danh sách `inputs` sau khi sửa source, rồi review fingerprints trước khi ghi manifest:

```powershell
python <upm>/tools/riseon/cli.py analyzers fingerprint --root <repo-pack> --pack com.riseon.scene --dry-run
python <upm>/tools/riseon/cli.py analyzers fingerprint --root <repo-pack> --pack com.riseon.scene --apply
```

Fingerprint là SHA-256 của từng `path UTF-8 + NUL + bytes + NUL`, nối theo path tăng dần phân biệt hoa thường. `sourceSha256` dùng các path tương đối package trong `inputs`; `helperSha256` dùng hai props, `AssemblyInfo.cs` và source trong `Shared/`, `Harness/` tương đối `tools/analyzers/`. Lệnh fingerprint chỉ cập nhật hai hash của input đã khai; reviewer kiểm diff input trước khi chấp nhận hash mới.

Tác giả build/test vào staging ngoài checkout, xuất DLL tới thư mục ngoài repo rồi chủ động chép đúng DLL vào `output` để review và commit cùng `.meta`:

```powershell
python <upm>/tools/riseon/cli.py analyzers build --root <repo-pack> --pack com.riseon.scene --output-directory <thu-muc-ngoai-repo>
```

Lệnh `build` đọc worktree mặc định, chỉ xuất DLL sau khi test đạt. Lệnh không chép DLL vào pack. Tác giả giữ GUID `.meta` khi build lại. Scaffold từ chối ghi đè file khác nội dung; danh sách assembly ứng viên trong kết quả chỉ thuộc package đã chọn. Tác giả duyệt từng tên, bổ sung adapter được phép từ pack khác một cách tường minh vào từng rule.

## Contract trong riseon-pack.json

Tác giả thêm mảng `analyzers` vào entry của từng package. Validator `config.load` kiểm schema và registry; mọi path dưới đây tương đối package, kể cả monorepo. Package không khai analyzer được bỏ qua bởi gate analyzer.

| Trường bắt buộc của mỗi analyzer | Tác giả khai / reviewer kiểm |
|---|---|
| `project` | csproj dưới `Generator~/` hoặc `Generators~/`, import `$(RiseOnAnalyzerTooling)/Analyzer.props` |
| `testProject` | csproj trong `Tests/` ngay dưới thư mục project, import `Harness.props`, reference đúng project analyzer |
| `output` | DLL đã commit, tên khớp `AssemblyName` |
| `scope` | asmdef façade gần DLL nhất; DLL ở dưới asmdef đó |
| `inputs` | Danh sách path literal duy nhất, gồm mọi source/project/lock/inventory cần build và test; không glob, không DLL output |
| `sourceSha256`, `helperSha256` | Hai fingerprint SHA-256 lowercase như mô tả trên |
| `inventory` | JSON thuộc `inputs`, có `schemaVersion: 1`, `sdk` là mảng và `diagnostics` khớp declaration |
| `diagnostics` | Mảng rule; rỗng chỉ thể hiện scaffold hoặc generator chưa có rule mới |

Tác giả khai mỗi diagnostic bằng `id`, `message`, `severity: "Warning"`, `enabledByDefault: true` và `exemptAssemblies` là danh sách tên assembly chính xác, gồm façade sở hữu rule. Message tiếng Anh có `{0}` cho symbol bypass, API `RiseOn.*` thay thế và `#pragma warning disable <ID>`. Validator không chấp nhận wildcard exemption. Reviewer đối chiếu danh sách với asmdef và adapter thật; tên gần giống hoặc hậu tố `.Editor`/`.Tests` không tự được miễn.

Tác giả chọn ID trong [registry tooling](../tools/analyzers/diagnostic-ids.json): mỗi pack sở hữu prefix riêng, dải **1001–1999**. BOOT001, DBG001, IAP001 và RTR001–004 giữ chỗ riêng; chúng không thuộc dải rule mới. Notifications chưa có allocation. Người bảo trì duyệt thay đổi registry cùng tooling; tác giả không tự dùng prefix của pack khác.

Tác giả Remote Config dùng `com.riseon.remoteconfig` với prefix `RRC`; registry liệt kê `com.riseon.firebase.remoteconfig` trong `retiredPackages` để reviewer nhận diện package ID không được cấp rule mới.

Tác giả ghi SDK version, assembly/type/member/overload thực tế đã đối chiếu vào `sdk` của inventory và có fixture metadata tương ứng trong test pack. Hash inventory chỉ phát hiện input thay đổi; test metadata mới xác nhận symbol tồn tại trong SDK version đó. Tác giả không dùng stub cùng namespace để khẳng định đã đối chiếu SDK thật.

## Hai gate

Tác giả chạy kiểm tĩnh cho worktree và bytes Git như hướng dẫn [đóng góp](../CONTRIBUTING.md). `check` kiểm input/project/lock/DLL/meta, fingerprint, SDK pin, scope, message/ID/exemption và GUID trùng; lệnh không gọi dotnet hay sửa source/settings. Hash source không chứng minh DLL được build từ source.

Tác giả chạy gate riêng sau khi commit DLL:

```powershell
python tools/riseon.py analyzers check --root . --ref HEAD --json-output <report-ngoai-repo.json>
```

`analyzers check` mặc định đọc HEAD. `--worktree` build source worktree nhưng vẫn so với DLL trong HEAD; `--ref <commit>` chọn source và DLL của commit đó. Lệnh snapshot đúng input đã khai vào temp ngoài checkout, locked restore, kiểm SDK chính xác, build Release, so SHA-256 DLL và chạy test executable. Thất bại parity vẫn chạy semantic tests để report đủ lỗi. Lệnh không ghi bin/obj/DLL vào checkout; JSON report phải nằm ngoài checkout. Người chạy có thể chỉ định `--dotnet <exe>` và `--pack <package>`.

Reviewer kiểm kết quả cả hai gate. Reusable lint và release của UPM chạy parity/test trước publish; release gate chặn upload khi parity hoặc test lỗi. Package không khai analyzer không cần SDK tại thời điểm CLI chạy. CI tooling chạy fixture Python cùng build/test Roslyn trên Windows, Linux và macOS, đối chiếu cùng [hash DLL fixture](../tests/fixtures/analyzers/binary-sha256.txt). Người sửa helper chỉ cập nhật hash này khi cách build hoặc source đổi và đã chứng minh DLL giống hệt trên Windows local cùng các runner CI; reviewer giữ kiểm SHA-256 và parity với DLL đã commit. Tác giả pack tích hợp helper pin mới cập nhật fingerprint, build lại DLL qua staging và commit DLL đã kiểm trước phát hành.

## Viết rule và test

Tác giả dùng helper internal `AnalyzerUtils` để duyệt reference graph, lookup type thuộc assembly SDK được tin cậy, so `OriginalDefinition`/`ReducedFrom`/override và nhận semantic accesses. Tác giả bật concurrent execution, dùng `GeneratedCodeAnalysisFlags.None`, xác nhận compilation tham chiếu façade rồi mới áp exemption. Tác giả giữ rule table và message trong source của pack; analyzer không đọc filesystem/config game.

Tác giả kiểm có/không reference façade, reference gián tiếp, từng adapter miễn và assembly tên gần giống; SDK thiếu/type giả từ assembly khác; alias/global/static, overload/generic/inheritance, method group, ctor, property/event, generated code và pragma/ruleset. Tác giả kiểm precedence khi rule giữa các pack chồng nhau. Harness chung báo lỗi compiler, AD0001, ID sai và diagnostic thiếu source location. Rule directives/native bridge cần fixture riêng của pack.

Người tích hợp game kiểm asmdef tham chiếu provider khi dùng SDK provider trực tiếp. Game chỉ reference façade Core không tự nhận analyzer nằm dưới asmdef provider. Người kiểm Unity dùng sandbox 6000.3 để xác nhận importer, Console location, Editor/Android/iOS và warnings-as-errors; gate .NET không xác nhận Unity load hoặc player build. Dev game suppress cục bộ có lý do khi cố ý gọi API nền; warning mới có thể làm strict build lỗi.

## Pin và phát hành tooling

Người bảo trì dùng [launcher chuẩn](../tools/riseon.py) cùng bundle UPM chứa Python, helper/props/templates, registry, harness và publisher. SHA-256 bundle bao gồm toàn bộ các file này; hai workflow reusable giữ digest tương ứng. Launcher `check`/`analyzers check` tải bundle thiếu vào temp ngoài checkout và không tạo cache trong repo; launcher vẫn kiểm pin trước khi gọi CLI.

Người bảo trì sau khi công bố commit UPM cập nhật đồng thời `tools/riseon.py`, `riseon-tooling.json` (SHA và digest), `uses: ...@<SHA>` và `tooling-sha` trong caller; cài requirements tại pin và chạy `check-tooling-pin` trước rollout. Caller dùng launcher có bộ chọn bundle tương ứng với revision đã pin. Người bảo trì không trỏ caller tới commit chỉ tồn tại local.
