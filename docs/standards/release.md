# Kiểm và phát hành — revision 1

Tác giả chuẩn bị thay đổi; reviewer duyệt API/data/semver và bằng chứng; người giữ quyền phát hành thực hiện remote action. Bộ lệnh `check` chỉ đọc nguồn và HTTP GET khi được yêu cầu. Người vận hành không coi việc chạy validator là quyền push/tag/upload/deploy.

## Contract chung

Một pack ở gốc dùng `v<version>`; monorepo một cấp dùng `<package-name>/<version>`. Asset là `<package-name>-<version>.tgz`, regular files dưới `package/`, manifest name/version trùng tag/asset. `documentationUrl` single là `https://github.com/<owner>/<repo>/blob/v<version>/README.md`; mono là `https://github.com/<owner>/<repo>/blob/<name>/<version>/<folder>/README.md`. Repository metadata là object `type: git`, URL HTTPS `.git`, thêm `directory` đúng folder cho mono. Registry tĩnh không có endpoint publish; không thêm publishConfig trỏ registry này.

Module `tools/riseon/semver.py` là contract parser/comparator cho validator, publisher và index. Nó nhận ba số ASCII không leading zero; prerelease gồm identifier không rỗng, identifier số không leading zero, so theo số; stable lớn hơn prerelease cùng core. `+build` chưa thuộc subset UPM của contract này. Gọi `parse`, `version_order`, `asset_identity`; không giữ regex hoặc comparator thứ hai trong tầng gọi.

Reviewer chọn major khi bỏ/đổi public API hoặc serialized contract không tương thích, kể cả pack 0.x theo luật studio; minor cho API thêm tương thích; patch cho bug/metadata/docs/bytes. Package lấy mức cao nhất của cả nhóm việc. Tooling UPM/template không có UPM package version. Người triển khai ghi đề xuất và `[Unreleased]`, không bump manifest hoặc đổi URL sang tag chưa tồn tại; người phát hành thực hiện cập nhật đồng bộ.

## Lệnh bắt buộc trước upload

Người bảo trì publisher truyền tag bằng argument/environment có quote, không nội suy expression vào shell. Kiểm cả raw tag và archive cuối bằng cùng revision code. Người chạy tạo thư mục báo cáo ngoài repo/package theo ví dụ PowerShell hoặc Bash trong [CONTRIBUTING](../../CONTRIBUTING.md), rồi thay `<absolute-temp-dir>` bằng đường dẫn đó:

```text
python <clone-upm>/tools/riseon/cli.py check --root <repo-pack> --ref <tag> --repository <owner/repo> --pack <id> --tag <tag> --release --json-output "<absolute-temp-dir>/tag.json"
python <clone-upm>/tools/riseon/cli.py check --archive <id>-<version>.tgz --expected-name <id> --expected-version <version> --repository <owner/repo> --package-folder <folder-or-dot> --release --json-output "<absolute-temp-dir>/archive.json"
```

Người bảo trì dừng trước create/upload nếu một trong hai lệnh khác 0. `--release` kiểm exact version của toàn dependency closure bằng registry GET; 403/429/5xx/timeout/schema/mapping lỗi là chưa xác minh, không biến thành version hợp lệ. `com.unity.modules.*@1.0.0` chỉ được miễn HTTP khi tên nằm trong inventory BuiltInPackages đã kiểm của Unity 6000.3.19f1 (`config.UNITY_MODULES`); tên hoặc version không có trong contract bị chặn. Người hỗ trợ Editor khác phải kiểm manifest module và cập nhật contract bằng diff được review. Các package cố định đi kèm Editor (uGUI, URP, Shader Graph...) được đối chiếu version và dependency với `config.UNITY_BUILTIN_PACKAGES`, không yêu cầu version đó có trên registry mạng. Dependency bắc cầu tới builtin được thỏa bởi version builtin của Editor khi nó đạt minimum đã khai; version root khác và dependency ngoài inventory vẫn phải kiểm registry. Feature set có dependency `default` không thuộc inventory exact này. `registries` trong riseon-pack.json có thể cung cấp mapping scope HTTPS cho vendor khác; mapping tùy chỉnh phải bao gồm mọi scope cần dùng. Khi packument RiseOn chưa có package/version, validator và release-status GET lại tối đa ba lần (ngay, sau 2 giây và sau 4 giây) với Cache-Control no-cache và query mới để tránh cache cũ theo vùng của Pages; còn thiếu hoặc schema/API lỗi vẫn dừng. Worktree offline luôn báo `R_DEP_OFFLINE`, release không được chạy worktree thay raw ref/archive.

Người bảo trì xuất loại bỏ `.git`, workflow, launcher và cấu hình tooling khỏi tgz bằng export-ignore; `.meta` phải có cho mọi Unity asset/folder được xuất. Validator nhận `source_kind` tường minh từ CLI, không suy từ tên đường dẫn. Validator miễn theo cặp cho `tools/` và con, CONTRIBUTING.md, riseon-pack.json và riseon-tooling.json: file/thư mục không bắt buộc có meta; sidecar của chính nó cũng được miễn khi nguồn còn tồn tại. Người kiểm giữ sidecar hợp lệ; sidecar mất file/thư mục nguồn vẫn báo `E_META`. Người kiểm áp cùng policy cho worktree, raw ref và archive; người đóng gói loại cả tooling lẫn sidecar khỏi artifact bằng export-ignore hoặc `.npmignore`. SDK vendor được kiểm bằng `--profile vendor`, vẫn kiểm identity/version/dependency/archive safety; tên com.riseon không được miễn luật bằng profile vendor.

## Kết quả và giới hạn

Người chạy `--worktree` trong repo Git kiểm bytes hiện tại của file thuộc Git index (`git ls-files --cached`); tác giả dùng `git add` cho file nguồn mới trước khi kiểm. File đã track vẫn được kiểm dù khớp ignore; file đã xóa vắng khỏi snapshot. Reader không loại thư mục theo tên cache; checkout tooling, cache và file tạm chưa track không thuộc nguồn pack. Thư mục nguồn không có Git được kiểm toàn bộ, không suy diễn `.gitignore`. Raw ref kiểm mọi blob đã commit; archive kiểm đúng mọi member được xuất, không áp ignore hiện tại để che artifact đã có. Cả ba dùng cùng validator/meta policy; export-ignore và `.npmignore` chỉ quyết định nội dung artifact ở bước đóng gói. Sidecar mồ côi đã track hoặc mới stage vẫn là `E_META`; file cache chưa track không thuộc snapshot Git.

Người chạy launcher dùng `python -B <repo>/tools/riseon.py ...`; launcher tắt bytecode trước các import và truyền `-B` cùng môi trường không ghi cache cho CLI con. Người viết probe import launcher bằng Python cũng phải bật `-B` từ đầu tiến trình: Python có thể ghi cache của module trước khi thực thi mã module đó. Unity vẫn có thể tạo `.meta` khi import thư mục cache cũ; người kiểm không xóa sidecar để nhận xanh.

Người đọc `compilerDiagnostics`/`compilerErrors` chỉ nhận dòng đúng dạng `path(line,col): error CSxxxx: ...`. Consumer và sandbox no-Odin so CS1029 với đúng đường dẫn Requirements/namespace và đủ inventory; log ILPP/Kestrel, “Pipe is broken”, stack trace hoặc lời nhắc chứa chữ error không trở thành diagnostic compiler. Exit code Unity và lỗi import asset được kiểm riêng; sandbox còn yêu cầu dòng kết thúc đúng mã 1. Sandbox no-Odin không kiểm compiler summary hoặc LicensingClient recovery; dòng non-compiler ngoài bộ kiểm import asset không tự làm gate thất bại. Kết quả xanh không bảo đảm nhận diện mọi lỗi resolver/license/native trong raw log. Người kiểm upgrade dùng cùng bộ trích C# cùng các gate runtime/structured result riêng.

CLI in JSON schemaVersion/toolingRevision/source/packages/networkChecked/diagnostics/exitCode. `E_*` là lỗi; mỗi diagnostic có path/line và byte_offset khi kiểm bytes. `R_*` là bằng chứng reviewer phải giải quyết, xuất warning annotation khi dùng GitHub. `--json-output`, `--annotations` ghi báo cáo vào đường dẫn người gọi chỉ định; lệnh không tự sửa source. Annotation escape newline/control syntax để dữ liệu PR không chèn workflow command.

Exit 0: kiểm đã chạy đạt; 2: CLI input; 3: validation; 4: precondition (dành cho tầng mutation); 5: network/API; 6: cần resume (mutation); 7: Unity/test; 8: index partial quarantine. Validator hiện dùng 0/2/3/5; source đọc lỗi là 3. Người gọi không được diễn giải exit 0 offline là dependency đã online xác minh.

Reviewer chạy fixture Windows/Linux, Unity no-Odin và có Odin Editor/Android/iOS trên bản copy. Reviewer kiểm lượt chạy Unity/test không mở cửa sổ trên desktop người dùng theo [chuẩn kiểm UI Editor tự động](editor-ui.md#kiểm-ui-editor-tự-động). Người sửa UI cần ảnh/thao tác; người sửa native cần build/thiết bị, stripping/IL2CPP và SDK đúng floor. Static lint không thay các cổng này.

## Bất biến và quyền

Người phát hành không dời tag, ghi đè/xóa asset hoặc sửa metadata của version đã served. Metadata index giữ nguyên không bảo vệ bytes ở URL asset nếu người vận hành thay file. Sửa bằng version mới hoặc phục hồi đúng bytes có digest đã được phê duyệt; không tự retag. Dependency phải served thực trước dependent. Trạng thái hoàn tất là ASSET_PUBLISHED → INDEX_REQUESTED → INDEXED → SERVED_VERIFIED; tag hay HTTP 200 README không đủ.

Người bảo trì pin launcher/tooling/reusable workflow cùng immutable SHA/digest. Lint PR/push chỉ read, không secret; remote release/deploy và secret access thuộc [vai trò được cấp](../access.md). Publisher trong `pack_release.py` gọi validator raw tag và archive trước create/upload, kiểm remote tag đúng SHA và xác minh asset tải lại. Người bảo trì index dùng parser chung và kiểm consumer/deploy riêng; người triển khai mỗi repo cập nhật caller pin bằng diff được review. Người phát hành dùng init/release/status theo [README](../../README.md#phát-hành-pack-của-riseon); journal release trong Git directory chỉ lưu hash metadata và trạng thái, resume dựng lại kế hoạch từ base commit.

Nguồn để reviewer đối chiếu: [SemVer 2.0.0](https://semver.org/), [CompilePlayerScripts](https://docs.unity3d.com/6000.3/Documentation/ScriptReference/Build.Player.PlayerBuildInterface.CompilePlayerScripts.html).

Người bảo trì công cụ dùng Roslyn từ `$(MSBuildSDKsPath)` đặt `global.json` ở gốc repo: SDK cùng netX.Y với TargetFramework, `allowPrerelease: false`, rollForward tối đa latestFeature. Nếu chỉ setup-dotnet cài SDK mà thiếu pin này, `dotnet run` vẫn có thể chọn SDK mới hơn của runner và gây CS1705. Validator nguồn báo E_DOTNET_SDK; archive package không chứa công cụ được miễn kiểm này.

Người phát hành MAX dùng mapping mặc định `com.applovin` → `https://unity.packages.applovin.com`; EDM bắc cầu vẫn lấy từ OpenUPM. Sandbox tạo registry AppLovin riêng. Không gửi scope này tới OpenUPM và không đổi phiên bản dependency để né lỗi mapping.


Người phát hành bắt buộc kiểm consumer mới từ registry bằng `consumer-check` cho cả `--profile odin` và `--profile no-odin`, với manifest exact version, không `file:` hoặc testables. Lưu evidence ngoài project, dùng Unity 6000.3.19f1 batchmode có timeout. Profile Odin phải compile đủ assembly và force-import/load mọi asset Unity của closure RiseOn; profile không Odin chỉ chấp nhận đúng lỗi Requirements. Mọi lỗi parse/import asset chặn nghiệm thu dù Unity exit 0. `SERVED_VERIFIED` về phân phối không thay cổng consumer này.

```text
python <clone-upm>/tools/riseon/cli.py consumer-check --manifest <manifest.json> --project <project-moi> --output <evidence> --profile odin --odin-source <licensed-Sirenix> --unity <Unity.exe> --timeout 900
python <clone-upm>/tools/riseon/cli.py consumer-check --manifest <manifest.json> --project <project-moi-khong-Odin> --output <evidence-khong-Odin> --profile no-odin --unity <Unity.exe> --timeout 900
```

Tác giả chỉ áp BOM/CRLF/không newline cuối cho `.cs`. Asset YAML Unity phải có newline cuối (LF hoặc CRLF); không chuẩn hóa bằng helper C#. Validator raw tag/archive và CI báo `E_UNITY_YAML_EOF` trước upload khi thiếu newline cuối.

Người kiểm tích hợp trên bản chép project có sẵn thêm `--existing-project`; CLI kiểm manifest cung cấp khớp project, giữ manifest/settings/profile Odin đã cài và không tạo lại project. Người có dependency RiseOn `file:` thêm `--allow-local-packages`; evidence ghi `freshProject: false`, `registryOnly: false` và `localPackages` riêng, chỉ đối chiếu artifact đối với dependency registry. Người phát hành vẫn chạy hai consumer mới bên trên; lượt tích hợp có sẵn không thay gate phát hành.

```text
python <clone-upm>/tools/riseon/cli.py consumer-check --existing-project --allow-local-packages --manifest <project-chep>/Packages/manifest.json --project <project-chep> --output <evidence-ngoai-project> --profile odin --unity <Unity.exe> --timeout 900
```

Người bảo trì cập nhật pin bằng `update-tooling --root <repo-pack> --tooling-root <clone-upm> --tooling-sha <40-hex-SHA> --dry-run`, review `changedPaths`, rồi thay `--dry-run` bằng `--apply`. CLI đọc Git blob tại SHA, kiểm fingerprint hai reusable workflow, cập nhật pin/digest, launcher nguyên bytes, hai caller/input, liên kết CONTRIBUTING và quy tắc `-text` của launcher; lỗi ghi sẽ phục hồi các file đã ghi. Người triển khai commit UPM local có thể chuẩn bị caller local; người phát hành phải đưa đúng SHA UPM lên remote rồi chạy `check-tooling-pin --root <repo-pack>` trước rollout/CI. Trường `publicVerified: false` của updater không xác nhận tải từ mạng.

Người bảo trì tooling dùng `riseon.git_process.run_git` cho mọi lệnh Git cục bộ. Helper tắt auto gc/maintenance và optional locks cho từng tiến trình, không ghi cấu hình lâu dài vào checkout. Fixture kiểm checkout không đổi bằng HEAD, refs, các entry/flag của index, `status --porcelain --ignored` và toàn bộ nội dung cây làm việc, kể cả file ignored. Lock, pack và loose object trong `.git` thuộc cách Git lưu trữ nội bộ, không phải nội dung checkout.
