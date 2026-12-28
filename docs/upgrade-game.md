# Nâng dependency trong game

Tài liệu dành cho dev nâng pack trong project Unity dùng Git. Dùng Python 3.11+, cài [requirements](../tools/riseon/requirements.txt) và pin tooling/harness/tài liệu cùng SHA theo [CONTRIBUTING](../CONTRIBUTING.md).

## Lập plan chỉ đọc

```text
python <upm>/tools/riseon/cli.py upgrade-game --project <game> --pack com.riseon.widget --plan --json-output <ngoai-game>/plan.json
python <upm>/tools/riseon/cli.py upgrade-game --project <game> --pack com.riseon.widget --version 2.0.0 --json-output <ngoai-game>/plan.json
python <upm>/tools/riseon/cli.py upgrade-game --project <game> --all-riseon --plan --json-output <ngoai-game>/all.json
```

Mặc định là plan: không sửa game, index Git hoặc chạy Unity. HTTP chỉ đọc packument từ scoped registry của manifest, chọn scope dài nhất và gộp mapping trùng nhau; một scope có hai URL khác nhau làm plan thất bại. Root RiseOn phải trỏ registry RiseOn. CLI chỉ nhận project ở gốc Git và có manifest, lock, ProjectVersion. Report phải nằm ngoài game.

`--pack` chọn một dependency trực tiếp. CLI giữ nguyên nguồn git, file và embedded, báo `E_SOURCE_KIND` thay vì đổi nguồn. Không chỉ định `--version` thì lấy `dist-tags.latest` ổn định; nếu latest là prerelease thì yêu cầu chọn version rõ. CLI không downgrade root hoặc dependency đang khóa, kiểm Unity minimum và availability của closure. Với Unity 6000.7.0f1, builtin lấy inventory Editor đã kiểm trong tooling; version Editor khác không có inventory này và có thể cần xử lý riêng trước khi apply.

Plan giữ nguyên yêu cầu manifest và version đã resolve của các direct root khác, kiểm cả minimum từ dependency còn được dùng. `requested` là version yêu cầu trong manifest; `current` và `changedPackages.from` là version thực tế trong lock. CLI chấp nhận version override hợp lệ của Unity và so no-downgrade với version thực tế này. Dependency mới chưa có mapping phải bổ sung scope bằng một thay đổi được review riêng rồi lập lại plan. Không tự sửa scopes hoặc lấy mọi latest để ép graph thành công. Nếu Firebase family buộc đổi nhiều root atomically, `E_GROUP_POLICY` dừng trước khi ghi; cần case thực và policy ngoại lệ được duyệt riêng.

`--all-riseon` chỉ lập plan độc lập cho từng root `com.riseon.*`, không hợp thành một transaction và không dùng với `--apply` hoặc `--version`. `ok` của package xác nhận plan metadata hợp lệ, không xác nhận game đã compile hoặc migration đã đúng. `blockers` ghi dirty tree/open Editor; có thể đọc plan khi đang làm việc nhưng phải đóng Editor và làm sạch Git trước apply.

## Review API và dữ liệu

Đọc toàn bộ CHANGELOG của đoạn version thực tế cũ → mới cho từng `changedPackages`, kể cả dependency bắc cầu. `removedPackages` liệt kê dependency thuộc closure cũ không còn reachable từ bất kỳ direct root nào; các mục này có `to: null` trong `changedPackages`. Với mỗi removal, reviewer xác nhận ảnh hưởng API/dữ liệu và việc không còn consumer. Dependency còn được root khác dùng phải giữ identity/version/source/dependencies; Unity có thể cập nhật depth trong closure bị ảnh hưởng. Kiểm lời gọi API, type/assembly/GUID, serialized field và prefab override. Không thêm shim, `FormerlySerializedAs` hoặc `MovedFrom` vào pack. Chuẩn bị bản nội dung file sau sửa ngoài game; CLI kiểm hash trước/sau thay vì thay text toàn project.

Người nâng pack chịu trách nhiệm gán lại những gì CHANGELOG ghi là đã đổi tên hoặc phải gán lại. Unity bỏ giá trị của trường không còn tồn tại mà không báo lỗi, pack chạy bằng mặc định. Sau khi import, xem `git diff` của các asset cấu hình RiseOn: dòng asset đã gán mà biến mất là phải gán lại.

Tạo `review.json` ngoài game, gắn `planSha256` của plan chính xác:

```json
{
  "schemaVersion": 1,
  "planSha256": "<SHA-256 trong plan>",
  "execution": {
    "targets": ["StandaloneWindows64"],
    "smokeMethod": "UpgradeChecks.Smoke.Run"
  },
  "packages": {
    "com.riseon.widget": {
      "changelog": "Đã đọc mọi mục từ 1.0.0 đến 2.0.0.",
      "apiAndData": "Đã đối chiếu type/GUID và chuẩn bị sửa lời gọi, key và overrides bên dưới."
    }
  },
  "files": [
    {
      "path": "Assets/Gameplay/WidgetUser.cs",
      "beforeSha256": "<hash bytes hiện tại>",
      "afterSha256": "<hash bytes đã duyệt>",
      "contentFile": "reviewed/WidgetUser.cs"
    }
  ],
  "migrations": [
    {
      "type": "Example.WidgetSettings",
      "scriptGuid": "11111111111111111111111111111111",
      "old": "config.items.Array.data[].oldField",
      "new": "config.items.Array.data[].value",
      "expectedKeys": 2,
      "expectedOverrides": 1
    }
  ],
  "generated": ["Assets/Gameplay/WidgetUser.cs.meta"]
}
```

Ví dụ là schema hướng dẫn; thay identity/hash/nội dung bằng dữ liệu đã kiểm của project. `packages` phải khớp chính xác mọi package đổi version hoặc bị gỡ. `files`, `migrations`, `generated` có thể bỏ hoặc để rỗng khi không cần. File mới dùng `beforeSha256: null`; `contentFile` tính tương đối từ review JSON, phải nằm ngoài game. `generated` chỉ cho phép đường dẫn cụ thể, không wildcard. Nội dung sinh được kiểm bằng diff trước commit; file ngoài allowlist chặn commit. File thay thế và file sinh chỉ được ở Assets hoặc đúng `ProjectSettings/PackageManagerSettings.asset`. CLI không nhận ProjectSettings version/build number hoặc credential trong review.

Migration YAML hỗ trợ đổi tên field cùng parent, nhận diện MonoBehaviour qua script GUID và prefab source object; `type` là tên type reviewer đã đối chiếu với GUID, không phải tìm tên field toàn cục. `[]` khớp index mảng trong cả key và `propertyPath`, giữ nguyên value/objectReference và bytes ngoài tên cần đổi. `expectedKeys`/`expectedOverrides` phải khớp; khi chạy lại, toàn bộ tên mới đúng số lượng được coi đã migrate và không sửa tiếp. Dữ liệu trộn tên cũ/mới hoặc target không phân giải được làm migration dừng.

CLI quét scene/prefab/asset dưới Assets khi có rule. Binary/non-YAML, SerializeReference và cấu trúc YAML chưa hỗ trợ làm migration dừng trước khi ghi. Type/assembly move, GUID ngoài Assets hoặc migration phức tạp cần công cụ Unity migration được versioned/review riêng, hoặc bản file đã chuyển đổi bằng `files`; không nhận một phần kết quả “best effort”. Bộ đổi key không chứng minh semantics của API mới; reviewer và smoke test kiểm phần đó.

## Apply một root và commit local

Đóng Unity của project, kiểm Git sạch, chuẩn bị đúng Editor trong ProjectVersion và module của mọi target. Smoke method phải có trong game (hoặc nằm trong file thêm đã duyệt), là static bool không tham số, trả true khi kiểm đạt; exception/false làm bước kiểm thất bại. Smoke cần kiểm tình huống game phụ thuộc pack đã đổi, không chỉ trả true vô điều kiện.

```text
python <upm>/tools/riseon/cli.py upgrade-game --project <game> --pack com.riseon.widget --version 2.0.0 --apply --review <ngoai-game>/review.json --unity <Unity.exe> --target StandaloneWindows64 --smoke-method UpgradeChecks.Smoke.Run --timeout 900 --report-dir <ngoai-game>/run-moi
```

Lặp `--target Android --target iOS` khi cần. Danh sách target đúng thứ tự đã duyệt và smoke method phải trùng review JSON. Mỗi tiến trình Unity có timeout; chỉ cây tiến trình CLI tạo bị kết thúc khi hết hạn. CLI không điều khiển Editor khác.

Apply lập lại plan và kiểm hash review, HEAD và input bytes trước lần ghi đầu. CLI lưu `review.diff` ngoài game, sửa một root trong manifest và file đã duyệt, cài harness tạm `Assets/RiseOnUpgrade/Editor/ResolveAndCheck.cs`, rồi chạy Unity batchmode resolve thực sự. Harness chờ Package Manager và compile Editor; lock do Unity tạo, không tự dựng hoặc xóa toàn lock. Lượt target tiếp theo dùng CompilePlayerScripts, yêu cầu DLL player và chạy smoke method cho từng target. CLI kiểm lock/version/source/dependency graph, kiểm cả closure cũ/mới và removal đã duyệt, từ chối thay lock ngoài phạm vi này, downgrade, đổi game version/build number hoặc file ngoài allowlist.

Khi kiểm đạt, CLI stage đúng file thay đổi trong allowlist, kiểm bytes qua Git filter và tạo một commit `~Update RiseOn <package> <version>`. Mỗi lần chỉ một root cùng file tự sinh cần thiết; không push. `--apply` bao gồm quyền sửa, chạy kiểm và commit local. Plan không có thay đổi trả `NO_CHANGE`.

Harness tạm và meta của nó được gỡ sau kiểm; Assets/RiseOnUpgrade đã tồn tại sẽ làm CLI dừng để tránh va chạm. Reports và Unity logs nằm ngoài game trong thư mục mới. `journal.json` chỉ lưu trạng thái, identity và hash, không lưu nội dung file hoặc credential; diff có thể chứa code/dữ liệu của project nên giữ local. CompilePlayerScripts không phải build native, IL2CPP/linker hoặc test thiết bị; bổ sung kiểm tương ứng trước phát hành game.

## Khi một bước lỗi

| Mã | Kiểm và cách tiếp tục |
|---|---|
| `E_DIRTY`, `E_PROJECT_OPEN` | Kiểm git status hoặc đóng Editor của game; tự hoàn thiện công việc đang có rồi lập plan mới. |
| `E_SCOPE`, `E_SCOPE_CONFLICT`, `E_SOURCE_KIND` | Review manifest/source và sửa mapping bằng tác vụ riêng; CLI không tự chuyển nguồn. |
| `E_DOWNGRADE`, `E_DEP_MISSING`, `E_DEP_CONFLICT`, `E_NO_COMPATIBLE_VERSION`, `E_GROUP_POLICY` | Chọn version/Unity tương thích, đợi dependency đã served hoặc duyệt case group riêng. |
| `E_NETWORK`, `E_PACKUMENT` | Kiểm registry/HTTP; lỗi hạ tầng không được coi là gói rỗng. |
| `E_MIGRATION_REQUIRED`, `E_MIGRATION_PRECONDITION`, `E_REVIEW` | Đối chiếu plan hash, toàn đoạn CHANGELOG, GUID, số lượng và bytes review trước khi thử lại. |
| `E_UNITY_VERSION`, `E_UNITY_RESOLVE`, `E_COMPILE` | Đọc log/result của đúng phase; kiểm Editor/module/license, compile và smoke. |
| `E_STALE_PLAN`, `E_UNEXPECTED_DIFF` | Kiểm HEAD, index, diff và lock; review file sinh mới, không tự bỏ hoặc stage toàn repo. |
| `E_COMMIT` | Kiểm index và commit hook; stage được giữ khi commit thất bại. |

Lỗi sau lần ghi đầu giữ thay đổi để kiểm, không tự rollback/reset/stash. Journal có các bước PREPARED, WRITTEN, CHECKED, READY_TO_COMMIT, COMMIT_FAILED hoặc COMMITTED; lỗi resolve/compile ghi CHECK_FAILED. Journal không phải cơ chế resume tự động. Sau lỗi, kiểm cả journal, log và git status; hoàn thiện/revert thủ công theo quyết định của người sở hữu project, rồi lập plan/review mới từ trạng thái sạch. Không xóa lock để che lỗi resolver.
