# Sandbox Unity tái tạo được

Tác giả pack dùng recipe này khi chỉ có clone GitHub và Unity Hub; không cần project PackageSandbox của máy khác. Recipe pin Unity **6000.7.0f1**. Người kiểm cài Editor, module Android/iOS và license hợp lệ; CLI không cài module/license hoặc đưa SDK có điều kiện phân phối lên GitHub.

## Tạo và kiểm

Người dùng Windows chọn thư mục mới trong D:/Temp. CLI từ chối output đã tồn tại, nằm trong source package hoặc thiếu Odin source khi profile yêu cầu. CLI gọi Unity batchmode tạo project trống, giữ các dependency mặc định của Editor, thêm local package đã chép vào LocalPackages và scoped registries. Dependency gián tiếp được Unity cài theo package.json từ registry. Pack chưa clone cần được clone rõ ràng trước hoặc dùng dependency version đã served; không tự chọn latest. Profile odin chép `Tests/Fixtures~` của mỗi pack vào `Assets/TestFixtures/<tên package>` để test biên dịch được. Nếu thư mục Sirenix đã bung module Addressables, Localization hoặc Mathematics thì truyền thêm `--dependency <package>=<version>` cho từng module.

```text
python <clone-upm>/tools/riseon/cli.py sandbox create --output D:/Temp/PackCheck/no-odin --source D:/clones/Pack/Core --profile no-odin --unity "C:/Program Files/Unity/Hub/Editor/6000.7.0f1/Editor/Unity.exe" --timeout 900
python <clone-upm>/tools/riseon/cli.py sandbox check --project D:/Temp/PackCheck/no-odin --timeout 900
python <clone-upm>/tools/riseon/cli.py sandbox create --output D:/Temp/PackCheck/odin --source D:/clones/Pack/Core --profile odin --odin-source D:/licensed/Sirenix --unity "C:/Program Files/Unity/Hub/Editor/6000.7.0f1/Editor/Unity.exe" --timeout 900
python <clone-upm>/tools/riseon/cli.py sandbox check --project D:/Temp/PackCheck/odin --targets Editor,Android,iOS --timeout 900
```

Người kiểm thêm nhiều `--source` cho dependency chưa phát hành; mỗi source phải là root package có package.json. CLI đọc source và chép file bằng bytes vào project mới, không ghi ngược vào clone. Unity sinh meta trong **bản copy**: tác giả pack mới so diff rồi chép đúng meta về source bằng thao tác riêng đã review, giữ mọi GUID đang có. Không dùng copy này để ghi đè code hay meta của người khác.

Người kiểm nhiều clone có thể tạo recipe riêng theo `sandbox/sandbox.json`, thêm `packages: [{"source": "Repo/Core"}]`, rồi dùng `--recipe <recipe.json> --local-root D:/clones` thay `--source`. Recipe công khai không chứa path máy cụ thể hoặc vendor SDK. Render pipeline mặc định của project trống được giữ; pack cần URP/HDRP phải thêm dependency/profile tương ứng và ghi riêng kết quả, không suy từ profile mặc định.

Người kiểm SDK có module bổ sung khai dependency bằng `--dependency <package-id>=<exact-version>`. Ví dụ module Odin Unity.Mathematics cần `--dependency com.unity.mathematics=1.3.2`; recipe không tự chọn version cho SDK của người dùng.

Odin source là thư mục Sirenix hợp lệ chứa Attributes và Editor DLL, do người dùng có license cung cấp. CLI đọc toàn bộ file vật lý trong `--odin-source`, kể cả SDK hoặc DLL bị Git ignore; người kiểm không cần track SDK có license trong Git. Bộ đọc vẫn chặn path không an toàn, symlink, file không thường, credential và nguồn vượt budget. Source package trong Git dùng các file thuộc index và đọc bytes hiện tại; tác giả dùng `git add` cho source mới trước khi gọi sandbox. Source package ngoài Git được đọc toàn bộ. CLI chỉ chép SDK vào project tạm; không đưa vào repo/tooling cache/report upload. Profile odin import SDK và dependency bổ sung trước local pack, xác nhận DLL Attributes thật chứa ShowInInspectorAttribute rồi đặt ODIN_INSPECTOR_4_1 cho Standalone/Android/iOS qua API Unity. No-Odin profile không nhận Odin source hoặc define giả. Người kiểm đóng gói báo cáo chỉ lấy log/JSON cần thiết đã kiểm credential; không upload cả sandbox/vendor folder.

## Đọc kết quả

Profile no-Odin mở project batchmode để import/compile. CLI đọc `Packages/packages-lock.json` và manifest thực trong LocalPackages/Library/PackageCache để lập inventory toàn bộ pack RiseOn đã resolve, gồm dependency registry bắc cầu. Mỗi lỗi CS1029 phải trỏ đúng đường dẫn Requirements trong inventory và namespace tương ứng; thiếu một pack hoặc lỗi ngoài inventory đều không đạt.

Người kiểm chỉ nhận kết quả no-Odin đạt khi có diagnostic C# đúng dạng `path(line,col): error CSxxxx: ...`, tất cả đều là CS1029 đúng Requirements/namespace và đủ inventory không rỗng, Unity trả mã 1, log có dòng `Exiting without the bug reporter. Application will terminate with return code 1` và bộ kiểm import asset không báo lỗi. CLI kiểm inventory từ lock/manifest đã resolve; không lập diagnostic compiler từ từ khóa error/fatal/exception, stack trace, log ILPP hoặc “Pipe is broken”. Bộ phân loại không kiểm compiler summary hoặc yêu cầu advisory LicensingClient phải có dòng xác nhận phục hồi. Một dòng non-compiler không thuộc bộ kiểm import asset không tự làm gate thất bại; no-Odin đạt chỉ xác nhận các điều kiện trên, không bảo đảm mọi lỗi resolver/license/native trong log đều được nhận diện. `checks.json` giữ `unityExitCode`, `compilerErrors`, `assetImportErrors`, inventory và đường dẫn raw log để reviewer đối chiếu. Người kiểm đọc giới hạn chung tại [chuẩn phát hành](standards/release.md#kết-quả-và-giới-hạn).

Profile odin dùng harness `sandbox/Editor/RiseOnPackChecks.cs`, kiểm Editor compilation và define Odin trước CompilePlayerScripts cho Android/iOS. CLI import/resolve trước, lấy danh sách asmdef RiseOn từ inventory, áp includePlatforms/excludePlatforms và constraint symbol nền tảng cho từng target rồi yêu cầu **mọi assembly còn lại** xuất hiện.

CLI xét AND giữa các clause, OR giữa các term và phủ định đúng identifier; UNITY_EDITOR chỉ bật trong context Editor, UNITY_ANDROID chỉ bật cho player Android và UNITY_IOS/UNITY_IPHONE chỉ bật cho player iOS. CLI cũng xét UNITY_EDITOR_WIN/OSX/LINUX theo host và UNITY_STANDALONE[_WIN/_OSX/_LINUX] theo target Standalone. UNITY_WEBGL/UNITY_WSA/UNITY_TVOS/UNITY_VISIONOS đều tắt trong ba context này. Lượt resolve và lượt kiểm Editor chọn Standalone Player của host bằng `-buildTarget win64/osxuniversal/linux64` và `-standaloneBuildSubtarget Player`, không phụ thuộc target còn lưu từ lần chạy trước ([tham số Unity](https://docs.unity.com/en-us/engine/6000.3/manual/unity-editor/command-line-arguments/editor)). CLI không đặt giả symbol nền tảng.

Assembly có feature constraint vẫn bắt buộc nếu constraint nền tảng chưa loại nó: người kiểm phải cung cấp dependency/define của profile để assembly đó thật sự được compile; CLI không coi việc bị constraint loại bỏ là bằng chứng compile. Assembly khai `optionalUnityReferences: ["TestAssemblies"]` chỉ thuộc lượt chạy test, nên không nằm trong danh sách bắt buộc của lượt compile sản phẩm; `autoReferenced: false` riêng lẻ không được miễn. Mỗi target phải có ít nhất một assembly pack cần kiểm; Unity/Odin/harness DLL không thay thế được pack DLL.

Harness kiểm DLL Editor trên đĩa và define Odin của từng assembly bắt buộc; player phải trả tên DLL và file tương ứng trong output CompilePlayerScripts. `compile-<target>.json` ghi danh sách assembly cả Editor lẫn player; CLI đối chiếu lại target và danh sách với inventory độc lập. `checks.json` ghi requiredAssemblies cho từng target. Unity lỗi trước executeMethod, thiếu DLL, sai target, result cũ hoặc module/license/SDK lỗi đều không đạt. CLI chép harness revision đang chạy vào bản copy và xóa result cũ trước mỗi target.

Timeout chỉ kết thúc cây tiến trình Unity do CLI tạo. Project/log còn nguyên để chẩn đoán; CLI không attach/đóng Editor của người khác, không dùng GUI, emulator hoặc máy Mac. Người kiểm Linux dùng đường Unity executable và output tạm tương ứng; fixture bytes/source không phụ thuộc shell Windows.

Reviewer phân biệt CompilePlayerScripts với build player/native/linker/thiết bị và ảnh UI: kết quả compile không xác nhận SDK native, runtime callback, stripping hay UX. Thiếu kiểm nào thì ghi rõ trong báo cáo.
