# RiseOn UPM

Registry UPM tĩnh của RiseOn. Repo này chỉ dựng chỉ mục, không chứa gói nào: mỗi gói nằm trong Release của repo phát hành ra nó.

| Nguồn | Gói | Release |
|---|---|---|
| Repo của từng pack RiseOn | `com.riseon.*` | Một Release cho mỗi tag, chứa `<tên gói>-<version>.tgz` |
| [FirebaseMirror](https://github.com/riseongamestudio/FirebaseMirror) | 13 gói `com.google.firebase.*`, mọi version Google còn cho tải | Một Release cho mỗi version Firebase |
| [AppsFlyerMirror](https://github.com/riseongamestudio/AppsFlyerMirror) | `appsflyer-unity-plugin` | Một Release cho mỗi version |

Workflow `Index` chạy ngay khi một repo pack hay repo mirror tạo Release, và theo lịch 5 phút một lần để chạy bù (GitHub thường chỉ chạy lịch này vài giờ một lần). Nó đọc Release của các repo trong `SOURCES` ở `index.py`, thêm version mới vào packument ở nhánh `registry`, rồi deploy GitHub Pages. Muốn có ngay thì chạy tay bằng Actions > Index > Run workflow.

## Dùng trong project

Thêm hai registry vào `Packages/manifest.json`, rồi khai báo gói theo version như gói Unity thường:

```json
"scopedRegistries": [
  {
    "name": "RiseOn",
    "url": "https://upm.riseongamestudio.com",
    "scopes": [ "com.riseon", "com.google.firebase", "appsflyer-unity-plugin" ]
  },
  {
    "name": "OpenUPM",
    "url": "https://package.openupm.com",
    "scopes": [ "com.cysharp", "com.annulusgames", "com.google" ]
  }
]
```

```json
"com.riseon.utils": "1.0.13",
"com.google.firebase.analytics": "13.17.0",
"appsflyer-unity-plugin": "7.0.41"
```

Mục OpenUPM là cho các gói mà pack RiseOn và Firebase phụ thuộc: UniTask, LitMotion, Google Mobile Ads, External Dependency Manager. Không khai `com.riseon` cho OpenUPM: mọi gói `com.riseon.*` lấy từ registry này. Unity chọn registry theo scope khớp dài nhất, nên `com.google.firebase` vẫn lấy từ đây dù OpenUPM khai `com.google`.

## Phát hành pack của RiseOn

| Repo | Tag |
|---|---|
| Một pack, ở gốc repo | `v<version>`, ví dụ `v1.0.2` |
| Nhiều pack, mỗi pack một thư mục | `<tên gói>/<version>`, ví dụ `com.riseon.utils/1.0.13` |

Người phát hành dùng Python 3.11+, Git, GitHub CLI đã đăng nhập và tooling UPM ở SHA đã duyệt; cài requirements theo [CONTRIBUTING](CONTRIBUTING.md). Người bảo trì pin `uses: riseongamestudio/upm/.github/workflows/pack-release.yml@<SHA>` và input `tooling-sha: <SHA>` cùng một revision. Workflow kiểm fingerprint, raw tag và tgz trước tạo Release hoặc upload. Repo caller cấp `contents: write`; secret tổ chức `UPM_INDEX_TOKEN` cho quyền Actions ghi trên UPM được truyền bằng `secrets: inherit` khi cần yêu cầu Index.

Người phát hành commit thay đổi code trước, viết ghi chú `[Unreleased]` và đặt đúng một cặp marker `<!-- riseon:self-install -->` / `<!-- /riseon:self-install -->` quanh đoạn cài registry trong README. CLI chuẩn bị đúng `package.json`, `CHANGELOG.md`, version của package trong marker; kiểm dependency đang served, commit allowlist, tạo một tag và push branch rồi một tag:

```text
python <clone-upm>/tools/riseon/cli.py release com.riseon.widget 1.0.1 --root <repo-pack> --dry-run
python <clone-upm>/tools/riseon/cli.py release com.riseon.widget 1.0.1 --root <repo-pack>
python <clone-upm>/tools/riseon/cli.py release-status com.riseon.widget 1.0.1 --root <repo-pack>
```

Người chạy xem `effects` và ba hash metadata trong dry-run trước khi chạy thật. CLI dừng nếu worktree/index có thay đổi chưa commit, kể cả untracked; người chạy tự xử lý thay đổi rồi thử lại. Branch bảo vệ dùng `--prepare-pr` để tạo commit local cho PR; sau khi reviewer duyệt và merge, người phát hành chạy từ HEAD sạch trùng remote branch bằng `--merge-sha <full-SHA>`. CLI không tạo PR hay bypass branch protection.

Người phục hồi kiểm journal trong Git directory `riseon/releases/`, chạy `release-status`, rồi dùng cùng lệnh release với `--resume`. CLI giữ commit/tag đúng SHA và chỉ push ref còn thiếu; conflict SHA dừng để người bảo trì kiểm. Exit 6 báo cần tiếp tục kiểm hoặc resume, không phải lý do tăng version hay thay asset. Publisher tải asset để kiểm state uploaded, size, manifest, toàn bộ nội dung và digest; asset starter/hỏng cần người bảo trì xử lý đúng ID, không bị tự ghi đè.

Người vận hành phân biệt `ASSET_PUBLISHED`, `INDEX_REQUESTED`, `INDEXED`, `SERVED_VERIFIED`. Workflow lưu receipt ngay khi asset đã xác minh; thiếu token hoặc dispatch lỗi vẫn giữ receipt và báo lỗi. Người phát hành chỉ nhận hoàn tất khi status đối chiếu packument, metadata, URL tải và SHA-1/SHA-512 của dist. Lệnh status đọc một lần; khi workflow/Index/Pages đang chờ, người chạy kiểm lại bằng status hoặc resume. [Chuẩn phát hành](docs/standards/release.md) mô tả cổng kiểm và quyền.

Mọi pack RiseOn đều cần Odin: mọi asmdef có `ODIN_INSPECTOR` trong `defineConstraints`, trừ assembly `*.Requirements` báo thiếu Odin. Trước khi push tag:

1. Tác giả clone UPM ở revision đã pin và chạy validator Python 3.11+ trên cả worktree và raw Git tree. Người bảo trì khai `riseon-pack.json` theo [hướng dẫn đóng góp](CONTRIBUTING.md); validator kiểm cấu trúc gate/Requirements, bytes, docs, meta và metadata, trả lỗi khác 0 khi vi phạm:

   ```text
   python <clone-upm>/tools/riseon/cli.py check --root <repo-pack> --all --worktree
   python <clone-upm>/tools/riseon/cli.py check --root <repo-pack> --all --ref HEAD
   ```

   Reviewer xử lý bằng chứng `R_*` theo [luật code](docs/standards/code.md), [UI](docs/standards/editor-ui.md), [tài liệu](docs/standards/documentation.md) và [phát hành](docs/standards/release.md); lint không thay compile/native/UI.

2. Thử pack trong một project mới không có Odin, cài pack đó bằng `file:` và các gói RiseOn khác từ registry (gói chưa phát hành thì cũng bằng `file:`). Console chỉ được có các lỗi `... needs Odin Inspector` từ những assembly `*.Requirements`. Còn lỗi khác, thường là CS0246 không tìm thấy kiểu của Sirenix hay của một assembly RiseOn, nghĩa là còn asmdef thiếu `ODIN_INSPECTOR`.

- Version gồm ba số, có thể kèm hậu tố pre-release, ví dụ `1.0.2` hoặc `1.1.0-preview.1`.
- Workflow `Release` chỉ phát hành tag có `package.json` trùng tên gói và version, và version đúng dạng trên. Tag sai thì lượt chạy đó báo lỗi trong tab Actions của repo pack và không tạo Release.
- Version đã lên registry thì không bao giờ bị ghi lại, kể cả khi tag bị dời hay file trong Release bị thay: sửa bản đã phát hành thì tăng version rồi đặt tag mới.

## Tạo pack mới

Tác giả tạo repo public trống trên GitHub rồi clone về máy; init chỉ ghi file local vào đích được chỉ định. Tác giả clone `riseongamestudio/PackageTemplate` riêng làm nguồn skeleton, chọn SHA đầy đủ của skeleton và SHA tooling đã duyệt. Init đọc Git blob tại SHA, dùng whitelist, giữ BOM/EOL/EOF của source và không sao chép `.meta`. Nguồn skeleton sai bytes bị chặn; tác giả chỉ dùng `--normalize-template` sau khi xem danh sách file cần chuẩn hóa trong dry-run.

Tác giả repo một pack truyền riêng từng tên; tên repo có thể khác package/namespace:

```text
python <clone-upm>/tools/riseon/cli.py init --root <repo-dich> --repo riseongamestudio/WidgetTools --package com.riseon.widget --namespace RiseOn.Widget --path . --version 1.0.0 --description "Công cụ widget cho dev Unity" --template-root <clone-template> --template-sha <40-hex-SHA> --tooling-sha <40-hex-SHA> --dry-run
```

Tác giả đọc danh sách file/hash và checklist, rồi thay `--dry-run` bằng `--apply` để ghi. Init tạo metadata, README, CHANGELOG, hai asmdef, Requirements, config repo, quy tắc bytes và workflow lint/release pin cùng tooling SHA. Init từ chối đè file có nội dung khác; journal `.riseon-state/init.json` cho biết COMPLETE hoặc ROLLED_BACK. Nếu có lỗi quyền giữa lượt ghi, tác giả kiểm journal và file còn lại trước khi chạy lại. Repo đã có nội dung tùy chỉnh cần tác giả tự gộp file theo diff, không dùng init để ghi đè.

Tác giả hoàn thiện mô tả/hướng dẫn trong README và `[Unreleased]`, dùng [sandbox mới](docs/sandbox.md) để Unity sinh `.meta` cho pack, rồi chép đúng meta từ bản copy và kiểm diff trước commit. Người kiểm chạy profile không Odin và có Odin; hai pack mới nhận GUID độc lập từ Unity. Init không tạo GitHub repo, commit, push, mở Unity hay tự đăng ký nguồn. Tác giả gửi thay đổi danh sách nguồn `SOURCES` ở `index.py` cho người bảo trì registry duyệt và cập nhật bảng nguồn README này trước khi phát hành.

### Repo nhiều pack

Tác giả monorepo tạo mỗi package trong một thư mục ngay dưới gốc. Ví dụ repo `FirebaseTools` có `Core` và `RemoteConfig`; mỗi dòng lệnh là một kế hoạch riêng, tác giả xem dry-run rồi thay bằng apply:

```text
python <clone-upm>/tools/riseon/cli.py init --root <repo-dich> --repo riseongamestudio/FirebaseTools --package com.riseon.firebase --namespace RiseOn.Firebase --path Core --version 1.0.0 --description "Khởi tạo Firebase cho dev Unity" --template-root <clone-template> --template-sha <40-hex-SHA> --tooling-sha <40-hex-SHA> --dry-run
python <clone-upm>/tools/riseon/cli.py init --root <repo-dich> --repo riseongamestudio/FirebaseTools --package com.riseon.firebase.remoteconfig --namespace RiseOn.Firebase.RemoteConfig --path RemoteConfig --version 1.0.0 --description "Remote Config cho dev Unity" --template-root <clone-template> --template-sha <40-hex-SHA> --tooling-sha <40-hex-SHA> --add-package --dry-run
```

Tác giả chạy lệnh thứ hai sau khi apply Core. Init tạo README gốc liệt kê package, license gốc/từng pack và một workflow release cho cả repo. README cài Git dùng `https://github.com/riseongamestudio/FirebaseTools.git?path=/Core` hoặc `?path=/RemoteConfig`; metadata repository giữ đúng repo và directory. Tag từng pack là `com.riseon.firebase/<version>` hoặc `com.riseon.firebase.remoteconfig/<version>`. Tác giả truyền từng thư mục package bằng `--source` cho recipe sandbox; thư mục sâu hơn một cấp bị chặn.

## Thêm repo mirror mới

Mirror là repo đưa gói của hãng khác lên registry này, như FirebaseMirror. Tạo repo từ template [`riseongamestudio/MirrorTemplate`](https://github.com/riseongamestudio/MirrorTemplate) rồi làm theo README của template: workflow, bước gọi `Index` và phần tạo Release có sẵn, chỉ còn viết phần lấy danh sách version của hãng, rồi thêm repo vào `SOURCES` trong `index.py`.

Thêm repo vào bảng nguồn ở đầu README này. Gói của hãng mới có scope mới (như `appsflyer-unity-plugin`) thì thêm scope đó vào `scopes` của registry RiseOn ở mục [Dùng trong project](#dùng-trong-project), và vào `Packages/manifest.json` của mọi game dùng gói; thiếu scope thì Unity không tìm gói ở registry này.
