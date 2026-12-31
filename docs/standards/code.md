# Code — revision 2

Tác giả và reviewer áp luật này cho source do RiseOn sở hữu. Người bảo trì mirror giữ nguyên source/bytes của SDK hãng; profile vendor chỉ kiểm contract manifest/archive và không áp format studio lên SDK.

## Bytes và assembly

- Tác giả ghi mọi `.cs` bằng UTF-8 có BOM, CRLF, không newline cuối. Repo giữ `*.cs -text` trong `.gitattributes`; `.editorconfig` dùng `charset=utf-8-bom`, `end_of_line=crlf`, `insert_final_newline=false`. Reviewer kiểm worktree, raw Git blob và tgz; chỉ cấu hình checkout CRLF không bảo đảm blob đúng.
- Tác giả gate mọi asmdef bằng một phần tử AND chính xác `ODIN_INSPECTOR_4_1`. `ODIN_INSPECTOR_4_1 || OTHER` và `!ODIN_INSPECTOR_4_1` không thay thế gate này. Reviewer vẫn kiểm các constraint khác có ý nghĩa và references đúng code.
- Mỗi pack có `Editor/Requirements/RiseOn.<Pack>.Requirements.asmdef`: name/rootNamespace trùng file, chỉ Editor, `noEngineReferences: true`, `autoReferenced: false`, không reference/DLL reference/constraint/versionDefine/overrideReferences. Thư mục chỉ chứa source `OdinInspector.cs`, có ba directive `#if !ODIN_INSPECTOR_4_1`, `#error RiseOn.<Pack> needs Odin Inspector...`, `#endif`; comment ngắn được phép. Không miễn gate chỉ vì tên file kết thúc Requirements.
- Tác giả dùng name/rootNamespace cùng namespace đã cấu hình; runtime/editor/platform assemblies thêm hậu tố trong namespace đó. Feature define tự tạo có dạng `<PACK>_SUPPORT_<DEP>`; giữ symbol do Unity/SDK sở hữu như `ODIN_INSPECTOR_4_1`, `DOTWEEN`.

Tác giả pack có file chữ do pack sinh ra và game commit (`*.g.cs`, `*.additionalfile`, `.asmdef`, `.json`, `.xml`): khi so file với nội dung sẽ ghi, dùng `GeneratedText` của `com.riseon.core`, không so từng byte. Git đổi CRLF/LF mỗi lần checkout tùy `core.autocrlf` và `.gitattributes`; so từng byte sẽ báo file bị sửa tay và chặn build trên máy khác. Mã băm lưu trong settings tính trên một kiểu xuống dòng cố định. File trong `Library` và file nhị phân vẫn so từng byte.

## Bố cục và điểm mở rộng

Tác giả gom mỗi khái niệm vào một thư mục trong `Runtime/`; interface và base abstract nằm ở gốc thư mục khái niệm, các concrete nằm trong `Concretes/`. Hậu tố tên phân loại biến thể, không thêm tiền tố lặp tên pack. Việc chọn đối tượng tác động tách qua provider/selector khi có vai trò riêng; input như drag nằm trong script gọi API component.

Component cung cấp nút `SetupEditor` và tự gọi trong `Reset`. Component/base dành cho kế thừa mở method chính bằng `virtual`, lifecycle Unity bằng `protected virtual` và cấu hình cần cho lớp con bằng `protected`; không chỉ bỏ `sealed` mà thiếu hook thực. Reviewer giữ phạm vi này cho kiểu được thiết kế mở rộng, không bắt data/result/settings/attribute phải có hook.

## Tên và API

Tác giả dùng const PascalCase; private/internal field lowerCamelCase không `_`, kể cả static readonly; public data field PascalCase. DTO JSON, Burst job và serialized field theo schema của chúng. Reviewer kiểm rename đồng bộ cả nhóm tên và consumer.

Tác giả viết tắt hai chữ in hoa (`UI`, `IO`, ngoại lệ `IOS`); ba chữ trở lên như từ (`Json`, `Iap`, `Gui`); đầu camelCase viết thường. Giữ tên AdMob, AppLovin, LevelPlay, AppsFlyer, Unity và SDK. Lớp/namespace là danh từ; method là động từ ngắn. Tiện ích/extension dùng đuôi `Utils`, đặt trong `Utils/`; enum/type chỉ phục vụ một lớp đặt lồng vào lớp đó. Mẫu manager dùng `XManager`. Khi thêm một hướng API, tác giả làm đủ họ đối xứng có cùng vai trò, như đầu/cuối và hoa/thường (`UpcaseFirst`, `DowncaseFirst`, `UpcaseLast`, `DowncaseLast`); reviewer kiểm tên, hành vi và consumer của cả họ. Quy tắc này không yêu cầu nhân bản method cho từng enum variant của cùng thao tác.

Tác giả dùng một hàm nhận enum cho các biến thể cùng thao tác; wrapper của API quen thuộc giữ hình dạng API đó khi hữu ích. Reviewer giữ interface/base/hook có vai trò mở rộng thực; thu public implementation không có consumer về internal/private. Số hit 0 không chứng minh API mở rộng là thừa. Component/base được thiết kế kế thừa không sealed; data/result/settings/attribute có thể sealed.

Tác giả dùng `is`/`is not` khi so enum member hoặc const có tên; null/literal dùng phép so phù hợp, không làm sai Unity-null. Helper chỉ một caller dùng static local function ở cuối hàm, truyền context, tránh closure; helper nhiều caller có thể là private method. Method `=>` đứng lẻ giữa block dùng block; cụm `=>` liên tiếp, property/indexer chỉ đọc được giữ.

Tác giả dùng `nameof` cho member; field Editor cần đọc dùng internal + InternalsVisibleTo. Reviewer loại string tên member, reflection theo type/index để lách accessibility. Comment/XML doc C# dùng tiếng Anh Mỹ, ngắn, giải thích điều không suy từ code. Doc nhiều dòng mỗi câu một dòng, thêm `<br/>` cuối dòng trừ dòng cuối. Giữ spelling của API hãng.

## Nền tảng và thất bại

Tác giả ưu tiên kiểm `Application.platform` tường minh khi API compile được; chỉ `#if` khi API buộc compile guard. Không dùng `#else`; hàm trả giá trị Editor đặt nhánh mặc định sau `#endif` và pragma CS0162 khi cần. Reviewer chạy compile mọi target được hỗ trợ.

Pack nhỏ có native code dùng core API + internal Install; Android và iOS mỗi assembly include cả Editor, tự đăng ký bằng runtime hook, kiểm runtime platform. Bootstrap assembly khai AlwaysLinkAssembly; trì hoãn JNI đến lần dùng. Assembly nối với pack tuỳ chọn hoặc với bảng Debug cũng khai như vậy khi nó tự chạy bằng `RuntimeInitializeOnLoadMethod`: không assembly nào tham chiếu tới nó nên bản build sẽ cắt bỏ. Reviewer kiểm stripped DLL/IL2CPP đầu ra riêng, không suy từ compile. Không xây thêm registry/interface/factory nếu nhu cầu nhỏ không cần.

Tác giả liệt kê từng bước có thể lỗi × mã SDK × xử lý × bên đọc/ghi và kiểm đầu ra cuối. Các pack mobile tùy chọn Consent, Firebase, Analytics (Core và adapter), RemoteConfig, Ads và NativeAdMob cho phép build desktop/WebGL: validator trả trước các kiểm cấu hình chỉ dành mobile; mỗi pack runtime liên quan ghi đúng một log error khi khởi tạo trên target không hỗ trợ, giữ kết quả unsupported và không gọi SDK mobile. API tiếp theo không lặp log lỗi platform. Reviewer vẫn giữ Editor preview hợp lệ và hard failure cho lỗi cấu hình thật trên nền tảng được hỗ trợ, như SDK Android không phù hợp hoặc ID sai khi dịch vụ được bật.

Tác giả phân biệt prerequisite giữa pack với readiness của chính dịch vụ: Consent chỉ chờ lần khởi tạo Firebase đầu tiên kết thúc, kể cả explicit failure hoặc unsupported; consumer Firebase vẫn chờ readiness thành công thật. Lỗi Firebase không biến thành thành công, game vẫn sở hữu kết quả và retry; SDK chưa phản hồi không được thả gate bằng timeout.

Tác giả AppsFlyer dùng khóa trống làm opt-out trên Android/iOS; App Store ID trống làm opt-out riêng iOS. Validator ghi một info có lý do trên target đã tắt và không yêu cầu cấu hình dịch vụ đó; runtime giữ kết quả disabled, không gọi SDK hoặc dispatch. ID không rỗng nhưng sai khi dịch vụ bật vẫn là lỗi cấu hình. Reviewer phân biệt info opt-out trên mobile với error unsupported platform.

Tác giả không catch/timeout/fallback để giấu lỗi khởi động hay trả giá trị mặc định giả thành công. Timeout hữu hạn của CLI phải báo lỗi và dừng process do nó tạo.

Tác giả không giữ Obsolete shim, alias, overload cũ, FormerlySerializedAs hay MovedFrom để giữ tương thích. Đổi API thì đổi thẳng, major và migration trong CHANGELOG; serialized rename được sửa ở consumer bằng type/GUID, YAML key và prefab override propertyPath. Reviewer kiểm giữ giá trị và chạy lại migration không đổi gì.

Tool Editor chỉ làm tác động đã công bố cho nút; thay đổi code/data khác cần hành động riêng. Tính năng yêu cầu luôn có thì không thêm toggle. Settings của SDK đọc/ghi trực tiếp asset SDK; ngoại lệ AdMob App ID tại Consent cần đồng bộ/cảnh báo lệch/chặn build. Tác giả ghi nguồn vendor/community cho default theo use case, ghi rõ điều chưa đo.

## Cài đặt chung của máy và tài khoản

Tooling, test và lệnh kiểm không tự ghi PATH hoặc biến môi trường tài khoản (`HKCU\Environment`), profile shell (`~/.profile`, `~/.zprofile`, `~/.bashrc`…), `/etc/paths.d`, kho chứng chỉ, Unity EditorPrefs/registry hay `git config --global`. Biến môi trường và cấu hình Git chỉ áp dụng cho tiến trình con. Harness Unity và launcher PowerShell/sh cũng tuân thủ luật này. Unity Editor được phép tự ghi đúng tập value project/session liệt kê dưới đây khi mở/đóng project; tooling/test không tự ghi vào các value đó.

Người gọi dotnet dùng `riseon.dotnet_process.dotnet_env`: helper ép `DOTNET_ADD_GLOBAL_TOOLS_TO_PATH=false`, `DOTNET_GENERATE_ASPNET_CERTIFICATE=false`, `DOTNET_NOLOGO=1`, `DOTNET_CLI_TELEMETRY_OPTOUT=1`, cô lập HOME/APPDATA và cấu hình/cache NuGet. Caller không được ghi đè các cờ chặn first-run. Test gọi công cụ thật dùng `guard_user_wide_state` trong `tests/tooling_test_support.py`; fixture registry giả lập và profile tạm phải chứng minh guard đỏ khi state đổi. `test_process_policy.py` kiểm các điểm gọi dotnet và script thuộc tooling.

Lệnh riseon tự sửa một lần trên mỗi máy, ghi dấu trong cache tài khoản của tooling: chỉ xóa mục PATH hoặc dòng `export PATH` hoàn chỉnh trỏ tới `<TEMP>/riseon-analyzers-<8 ký tự ngẫu nhiên>/home/.dotnet/tools` đã mất. Đây là sửa state do bản tooling đã phát hành tạo, không phải quyền sửa cấu hình tùy ý. Người dùng không cần chạy lệnh dọn riêng. Cleanup giữ mục còn tồn tại, mọi mục khác, byte profile không thuộc tooling và kiểu giá trị registry; Windows phát `WM_SETTINGCHANGE`. Dòng báo số mục đã dọn ghi vào stderr để stdout JSON vẫn hợp lệ.

Người viết test thực sự khởi chạy Unity truyền `unity=True` cho guard để so thêm EditorPrefs/registry Unity; chọn môi trường không có Editor khác cùng ghi state. Trên Windows, guard bỏ qua đúng sáu tên value dưới `HKCU\Software\Unity Technologies\Unity Editor 5.x`, đo bằng Unity **6000.3.19f1** với project rỗng, mở lại project và nhiều project compile song song:

- `LastUsedProjectPath_h2772598384`
- `kProjectBasePath_h4113231939`
- `kWorkspacePath_h3086459462`
- `unity.editor_session_count_h4143765000`
- `unity.editor_sessionid_h3190307865`
- `UnityConnectUrlConfiguration_h3045770047`

Ngoại lệ chỉ áp dụng cho các tên đầy đủ tại đúng key trên; mọi value/key khác, gồm license, Hub, preferences người dùng, cùng Environment/profile/cert/NuGet vẫn được so sánh. Registry snapshot chẩn đoán giữ cả sáu value; guard chỉ loại chúng khi so sánh. Suite chỉ chạy dotnet/Git/PowerShell Add-Type giữ guard mặc định, vì Unity bên ngoài vẫn cập nhật session/license/project state khi suite không chạy. Guard báo tên phần thay đổi, không in nội dung registry có thể chứa credential.

## Ranh giới validator

Validator kiểm kiểu các trường asmdef đã hỗ trợ: mảng string, các cờ boolean và name/expression/define string trong mỗi versionDefines ([định dạng Unity](https://docs.unity.com/en-us/engine/6000.3/manual/programming-environment/script-compilation/assembly-definition-files/file-format)). Người chạy nhận E_JSON/E_CONFIG đúng file khi độ lồng JSON vượt khả năng parser Python; validator không tăng recursion limit hay thay dữ liệu bằng object mặc định.

Validator chặn JSON/schema, bytes, gate/Requirements, namespace, identity/URL, changelog, dependency, meta và archive chắc chắn sai. Các phép tìm public/attribute/timeout/#else/define là `review`: comment/string, symbol semantics, call graph và inheritance cần compiler/người duyệt. Reviewer phải kiểm cả phần máy không chứng minh; JSON `ok: true` chỉ xác nhận các kiểm tĩnh đã chạy không có error.

Người bảo trì kiểm `.meta` và GUID của thư mục plugin `.androidlib` như một asset Unity; validator không yêu cầu `.meta` cho nội dung native bên trong. Bộ đọc vẫn kiểm đường dẫn, symlink, giới hạn kích thước và giữ đầy đủ bytes nội dung plugin.

Tác giả pack để thư viện `.androidlib` biên dịch theo SDK của game: `compileSdkVersion rootProject.project(':unityLibrary').android.compileSdkVersion`. Ghi cứng số làm hỏng bản build trên máy không có đúng nền tảng Android đó; validator báo `E_COMPILE_SDK`.

Tác giả pack luôn khai `defaultConfig { minSdkVersion 24; targetSdkVersion 34 }` trong `build.gradle` của `.androidlib`, kể cả khi thư viện chỉ có manifest. Thiếu hai dòng này, bước gộp manifest coi thư viện như bản Android rất cũ và tự thêm quyền `READ_PHONE_STATE`, `READ_EXTERNAL_STORAGE`, `WRITE_EXTERNAL_STORAGE` vào game.

Tác giả pack đặt manifest của `.androidlib` ở `src/main/AndroidManifest.xml`, không đặt ở thư mục gốc của thư viện. Gradle chỉ đọc `src/main`; manifest ở gốc bị bỏ qua mà không báo gì, nên activity, provider hay quyền khai trong đó không có trong game. Khi pack mở một activity của mình, kiểm tên activity đó trong manifest đã gộp của APK.
