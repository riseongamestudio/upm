# Sandbox Unity tái tạo được

Tác giả pack dùng recipe này khi chỉ có clone GitHub và Unity Hub; không cần project PackageSandbox của máy khác. Recipe pin Unity **6000.3.19f1**. Người kiểm cài Editor, module Android/iOS và license hợp lệ; CLI không cài module/license hoặc đưa SDK có điều kiện phân phối lên GitHub.

## Tạo và kiểm

Người dùng Windows chọn thư mục mới trong D:/Temp. CLI từ chối output đã tồn tại, nằm trong source package hoặc thiếu Odin source khi profile yêu cầu. CLI gọi Unity batchmode tạo project trống, giữ các dependency mặc định của Editor, thêm local package đã chép vào LocalPackages và scoped registries. Dependency gián tiếp được Unity cài theo package.json từ registry. Pack chưa clone cần được clone rõ ràng trước hoặc dùng dependency version đã served; không tự chọn latest.

```text
python <clone-upm>/tools/riseon/cli.py sandbox create --output D:/Temp/PackCheck/no-odin --source D:/clones/Pack/Core --profile no-odin --unity "C:/Program Files/Unity/Hub/Editor/6000.3.19f1/Editor/Unity.exe" --timeout 900
python <clone-upm>/tools/riseon/cli.py sandbox check --project D:/Temp/PackCheck/no-odin --timeout 900
python <clone-upm>/tools/riseon/cli.py sandbox create --output D:/Temp/PackCheck/odin --source D:/clones/Pack/Core --profile odin --odin-source D:/licensed/Sirenix --unity "C:/Program Files/Unity/Hub/Editor/6000.3.19f1/Editor/Unity.exe" --timeout 900
python <clone-upm>/tools/riseon/cli.py sandbox check --project D:/Temp/PackCheck/odin --targets Editor,Android,iOS --timeout 900
```

Người kiểm thêm nhiều `--source` cho dependency chưa phát hành; mỗi source phải là root package có package.json. CLI đọc source và chép file bằng bytes vào project mới, không ghi ngược vào clone. Unity sinh meta trong **bản copy**: tác giả pack mới so diff rồi chép đúng meta về source bằng thao tác riêng đã review, giữ mọi GUID đang có. Không dùng copy này để ghi đè code hay meta của người khác.

Người kiểm nhiều clone có thể tạo recipe riêng theo `sandbox/sandbox.json`, thêm `packages: [{"source": "Repo/Core"}]`, rồi dùng `--recipe <recipe.json> --local-root D:/clones` thay `--source`. Recipe công khai không chứa path máy cụ thể hoặc vendor SDK. Render pipeline mặc định của project trống được giữ; pack cần URP/HDRP phải thêm dependency/profile tương ứng và ghi riêng kết quả, không suy từ profile mặc định.

Người kiểm SDK có module bổ sung khai dependency bằng `--dependency <package-id>=<exact-version>`. Ví dụ module Odin Unity.Mathematics cần `--dependency com.unity.mathematics=1.3.2`; recipe không tự chọn version cho SDK của người dùng.

Odin source là thư mục Sirenix hợp lệ chứa Attributes và Editor DLL, do người dùng có license cung cấp. CLI chỉ chép SDK vào project tạm; không đưa vào repo/tooling cache/report upload. Profile odin import SDK và dependency bổ sung trước local pack, xác nhận DLL Attributes thật chứa ShowInInspectorAttribute rồi đặt ODIN_INSPECTOR cho Standalone/Android/iOS qua API Unity. No-Odin profile không nhận Odin source hoặc define giả. Người kiểm đóng gói báo cáo chỉ lấy log/JSON cần thiết đã kiểm credential; không upload cả sandbox/vendor folder.

## Đọc kết quả

Profile no-Odin mở project batchmode để import/compile; kết quả đạt khi Unity thoát lỗi và **mọi compiler error CS*** đều là CS1029 từ Editor/Requirements/OdinInspector.cs, thông báo đúng namespace mỗi local pack. Không có lỗi khác như CS0246; không có error nào cũng không đạt. Harness không cần executeMethod khi source cố ý có #error.

Profile odin dùng harness `sandbox/Editor/RiseOnPackChecks.cs`, kiểm Editor compilation và define Odin trước CompilePlayerScripts cho Android/iOS. CLI chạy từng target với buildTarget rõ, timeout riêng; module/license/SDK/compile lỗi trả 7 hoặc input 2 kèm log, không ghi ok giả. `checks.json` liệt kê từng target; `compile-<target>.json` ghi assemblies/error khi harness chạy được. Unity compiler failure trước executeMethod có log và thiếu result, được coi fail. CLI xóa result cũ trước mỗi target để tránh dùng bằng chứng stale.

Timeout chỉ kết thúc cây tiến trình Unity do CLI tạo. Project/log còn nguyên để chẩn đoán; CLI không attach/đóng Editor của người khác, không dùng GUI, emulator hoặc máy Mac. Người kiểm Linux dùng đường Unity executable và output tạm tương ứng; fixture bytes/source không phụ thuộc shell Windows.

Reviewer phân biệt CompilePlayerScripts với build player/native/linker/thiết bị và ảnh UI: kết quả compile không xác nhận SDK native, runtime callback, stripping hay UX. Thiếu kiểm nào thì ghi rõ trong báo cáo.
