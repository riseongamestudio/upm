# RiseOn UPM

Registry UPM tĩnh của RiseOn. Repo này chỉ dựng chỉ mục, không chứa gói nào: mỗi gói nằm trong Release của repo phát hành ra nó.

| Nguồn | Gói | Release |
|---|---|---|
| Repo của từng pack RiseOn | `com.riseon.*` | Một Release cho mỗi tag, chứa `<tên gói>-<version>.tgz` |
| [GooglePlayGamesMirror](https://github.com/riseongamestudio/GooglePlayGamesMirror) | `com.google.play.games` | Một Release cho mỗi version đã duyệt |
| [Achievement](https://github.com/riseongamestudio/Achievement/tree/main/Core) | `com.riseon.achievement` | `com.riseon.achievement/<version>` |
| [Achievement.Cloud](https://github.com/riseongamestudio/Achievement/tree/main/Cloud) | `com.riseon.achievement.cloud` | `com.riseon.achievement.cloud/<version>` |
| [Auth](https://github.com/riseongamestudio/Auth) | `com.riseon.auth` | `v<version>` |
| [Audio](https://github.com/riseongamestudio/Audio/tree/main/Core) | `com.riseon.audio` | `com.riseon.audio/<version>` |
| [Audio Scene](https://github.com/riseongamestudio/Audio/tree/main/Core) | `com.riseon.audio.scene` (đã ngừng phát hành riêng; dùng `com.riseon.audio`) | Tag lịch sử bất biến |
| [Bootstrapper](https://github.com/riseongamestudio/Bootstrap) | `com.riseon.bootstrap` | `v<version>` |
| [Scene](https://github.com/riseongamestudio/Scene) | `com.riseon.scene` | `v<version>` |
| [Friends](https://github.com/riseongamestudio/Friend) | `com.riseon.friend` | `v<version>` |
| [Leaderboard](https://github.com/riseongamestudio/Leaderboard) | `com.riseon.leaderboard` | `v<version>` |
| [Localization](https://github.com/riseongamestudio/Localization) | `com.riseon.localization` | `v<version>` |
| [RemoteConfig](https://github.com/riseongamestudio/RemoteConfig) | `com.riseon.remoteconfig` | `v<version>` |
| [Outline](https://github.com/riseongamestudio/Outline) | `com.riseon.outline` | `v<version>` |
| [Notifications](https://github.com/riseongamestudio/Notification) | `com.riseon.notification` | `v<version>` |
| [Data](https://github.com/riseongamestudio/Data/tree/main/Core) | `com.riseon.data` | `com.riseon.data/<version>` |
| [Data.Cloud](https://github.com/riseongamestudio/Data/tree/main/Cloud) | `com.riseon.data.cloud` | `com.riseon.data.cloud/<version>` |
| [Debug](https://github.com/riseongamestudio/Debug) | `com.riseon.debug` | `v<version>` |
| [Utils Pause](https://github.com/riseongamestudio/Utility/tree/main/Pause) | `com.riseon.utility.pause` | `com.riseon.utility.pause/<version>` |
| [FirebaseMirror](https://github.com/riseongamestudio/FirebaseMirror) | 15 module ứng viên `com.google.firebase.*`, gồm Dynamic Links và Instance ID lịch sử; chỉ mirror version Google còn cho tải | Một Release cho mỗi version Firebase |
| [AppsFlyerMirror](https://github.com/riseongamestudio/AppsFlyerMirror) | `appsflyer-unity-plugin` | Một Release cho mỗi version |

Người vận hành dùng Actions > Index > Run workflow hoặc chờ lịch Index khai mỗi 5 phút; GitHub có thể trì hoãn lịch. Workflow Release/Mirror yêu cầu Index sau khi phát hành khi repo được cấp `UPM_INDEX_TOKEN`; thiếu secret thì publisher ghi `INDEX_NOT_REQUESTED`. Người tạo Release ngoài workflow chạy Index tay hoặc chờ lịch, vì việc tạo Release không tự kích hoạt Index. Registry maintainer duyệt owner và từng package trong [sources.json](sources.json); Index chỉ nhận các nguồn được duyệt.

## Vòng đời package

Dev cài tập hiện hành lấy danh sách active từ `-/all` hoặc `-/v1/search`. Package `com.riseon.firebase.remoteconfig` có trạng thái retired; dev dùng `com.riseon.remoteconfig` cho tích hợp hiện hành và không cài đồng thời hai ID vì asset có GUID trùng.

Dev nâng project gỡ ID retired, thêm `com.riseon.remoteconfig` từ 1.0.1, đổi using sang `RiseOn.RemoteConfig` và dùng Ads Core từ 6.0.0 khi cần tích hợp quảng cáo. Dev giữ numeric key ID và asset hiện tại theo CHANGELOG của pack; không đổi GUID để giữ hai ID cùng tồn tại. Người phát hành kiểm các version đích đã served trước khi hướng project dùng registry thật.

Registry maintainer khai `retiredPackages` trong [sources.json](sources.json) bằng mapping ID retired → ID thay thế active, đồng thời giữ owner của cả hai trong `sources`. Index loại đúng các ID retired khỏi discovery; packument lịch sử, latest và dist của version đã served vẫn phục vụ project cũ. Maintainer giữ ledger, tag và tgz bất biến, kiểm replacement đã có packument trước khi nhận snapshot retirement. Doctor vẫn kiểm exact version của ID retired và trả thêm lifecycle/replacement để người kiểm biết hướng nâng cấp.

## Dùng trong project

Thêm hai registry vào `Packages/manifest.json`, rồi khai báo gói theo version như gói Unity thường:

```json
"scopedRegistries": [
  {
    "name": "RiseOn",
    "url": "https://upm.riseongamestudio.com",
    "scopes": [ "com.riseon", "com.google.play.games", "com.google.firebase", "appsflyer-unity-plugin" ]
  },
  {
    "name": "OpenUPM",
    "url": "https://package.openupm.com",
    "scopes": [ "com.cysharp", "com.annulusgames", "com.google" ]
  }
]
```

```json
"com.riseon.utility": "1.0.13",
"com.google.firebase.analytics": "13.17.0",
"appsflyer-unity-plugin": "7.0.41"
```

Mục OpenUPM là cho các gói mà pack RiseOn và Firebase phụ thuộc: UniTask, LitMotion, Google Mobile Ads, External Dependency Manager. Không khai `com.riseon` cho OpenUPM: mọi gói `com.riseon.*` lấy từ registry này. Unity chọn registry theo scope khớp dài nhất, nên `com.google.firebase` vẫn lấy từ đây dù OpenUPM khai `com.google`.

## Nâng dependency của game

Chạy `upgrade-game` để lập plan chỉ đọc từ manifest, lock và đúng scoped registry của game. Plan liệt kê version, dependency closure và các điểm cần review; `--all-riseon` chỉ lập các plan độc lập. Sau khi duyệt CHANGELOG/API/dữ liệu, chế độ `--apply` nâng đúng một root, migrate file đã duyệt, để Unity resolve lock, compile và chạy smoke test rồi commit local. Xem [quy trình và review JSON](docs/upgrade-game.md) trước khi apply.

```text
python <clone-upm>/tools/riseon/cli.py upgrade-game --project <game> --all-riseon --plan --json-output <ngoai-game>/plan.json
```

Người rollout caller/template chạy `python <clone-upm>/tools/riseon/cli.py check-tooling-pin --root <repo-caller>` trước khi push. Lệnh tải archive public theo đúng immutable SHA, kiểm bundle digest và fingerprint của reusable workflow cùng input caller; pin chỉ tồn tại local bị chặn. Người phát hành công khai revision tooling đã làm sạch lịch sử trước caller, rồi chạy bootstrap bằng mạng/cache trống. Khi bundle công khai có launcher, caller phải dùng đúng bytes `tools/riseon.py` tại SHA đã pin; cập nhật launcher và digest cùng nhau để không giữ contract cache cũ. Không pin commit rỗng chỉ để ghi nhận review.

## Phát hành pack của RiseOn

Tác giả chạy console contract bằng `dotnet run --project <literal.csproj>` để thực thi assertion trong `Main`. `dotnet test <literal.csproj>` chỉ cấp coverage cho project VSTest không khai OutputType hoặc khai Library, có `Sdk="Microsoft.NET.Sdk"`, `Microsoft.NET.Test.Sdk` và cặp framework/adapter NUnit + NUnit3TestAdapter, xunit + xunit.runner.visualstudio hoặc MSTest.TestFramework + MSTest.TestAdapter khai trực tiếp, vô điều kiện. `IsTestProject=true` riêng lẻ hay exit 0 không chứng minh test đã chạy. Project dùng imported props/targets, custom SDK, điều kiện MSBuild, asset exclusion hay cấu hình MTP chưa có adapter bị từ chối coverage; tác giả dùng command thực thi được hỗ trợ thay vì suy từ tên thư mục. Cùng quy tắc áp dụng cho command trực tiếp, script shell và subprocess Python.

Người chạy prepush giữ `transport.json` của cả lượt xanh và đỏ: mã phiên, checksum payload, dấu mốc job/command/cleanup và native exit/stdout/stderr đã che credential. Cổng đối chiếu từng command đúng thứ tự cùng job/ref/OS; report thiếu hoặc hỏng chặn phát hành và chỉ rõ đường dẫn diagnostics.

Người bảo trì chạy mọi tiến trình .NET qua `dotnet_env`, kể cả worker prepush và analyzer: home/config/cache thuộc từng job, không thêm tools vào PATH tài khoản và không tạo development certificate. Worker áp lại bảo vệ sau env của host/workflow; các giá trị CI khác vẫn giữ nguyên. Test chạy công cụ thật dùng `guard_user_wide_state` để so PATH, profile, cấu hình NuGet và kho chứng chỉ trước/sau; chỉ kiểm Unity EditorPrefs khi test thực sự mở Unity.

Người chạy chỉ nhận `PREPUSH_VERIFIED` sau ba lượt đầy đủ trên mỗi OS tại cùng SHA; từng lượt dùng checkout, venv, thư mục tạm và bản chép cache riêng cho từng job/matrix/ref. Các step trong cùng job dùng chung output. Cổng giữ env analyzer của CI, gồm `RISEON_ANALYZER_DOTNET`; một lượt đỏ hoặc thiếu job đều chặn. Điều kiện `steps.if` được đánh giá theo OS/matrix/ref như lúc lập inventory; step false không chạy và không tính coverage, điều kiện chưa có adapter làm lint dừng.

Người phát hành bắt buộc chạy `python <clone-upm>/tools/riseon/cli.py prepush --root <repo-pack> --tag <tag-du-kien>` cho SHA đã commit trước mỗi push. Lệnh bung mọi workflow/job/matrix và reusable theo pin, chạy Windows local và macOS/Linux qua host riêng khai trong `~/.riseon/prepush.json` hoặc `RISEON_PREPUSH_CONFIG` ngoài repo. Thiếu host, thiếu lệnh local tương đương hoặc bất kỳ OS đỏ đều chặn; không commit địa chỉ máy. `release`/`--resume` gọi cùng cổng trước tag/push. Xem [cấu hình host và hợp đồng prepush](docs/standards/release.md#prepush-bắt-buộc).

Người phát hành chỉ nhận hoàn tất `SERVED_VERIFIED` khi checksum/metadata/URL served đúng và mọi push workflow của repo pack tại SHA tag trên tag lẫn `main` đã completed + success (skipped hợp lệ). Run đang chờ trả exit 6 kèm danh sách để `--resume`; run đỏ trả exit 4 với tên, ID và link; lỗi API không thành pass. Commit `main` mới xanh không thay kết quả của SHA tag cũ.

| Repo | Tag |
|---|---|
| Một pack, ở gốc repo | `v<version>`, ví dụ `v1.0.2` |
| Nhiều pack, mỗi pack một thư mục | `<tên gói>/<version>`, ví dụ `com.riseon.utility/1.0.13` |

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
- Người bảo trì giữ nguyên tag SHA, URL và bytes của asset đã phục vụ. Index giữ nguyên metadata của version đã có; thay hoặc xóa asset vẫn làm người cài gặp checksum sai hoặc 404. Người sửa lỗi phát hành version mới; việc khôi phục đúng bytes theo checksum cần maintainer duyệt riêng.

Người phát hành có thể giữ origin HTTPS, SSH chuẩn hoặc alias SSH chọn account. CLI đọc fetch/push URL hiệu lực của Git (gồm `pushurl`, `insteadOf` và `pushInsteadOf`), đối chiếu đúng owner/repo trong `riseon-pack.json`; SSH được giải cấu hình bằng `ssh -G` với timeout 10 giây và phải dùng user `git` tại `github.com:22` hoặc `ssh.github.com:443`. Nếu thiếu SSH, alias không giải được hoặc một URL trỏ sai endpoint/repo, CLI dừng với `E_REPOSITORY` trước khi ghi metadata/journal; người phát hành kiểm cấu hình Git/SSH rồi chạy lại. CLI giữ nguyên remote và transport đã chọn. Nếu Git dùng `core.sshCommand`, `GIT_SSH_COMMAND` hoặc `GIT_SSH` riêng, CLI dừng vì cấu hình `ssh -G` mặc định không xác minh được transport đó; người phát hành dùng alias trong cấu hình OpenSSH để chọn account.

## Tạo pack mới

Tác giả tạo repo public trống trên GitHub rồi clone về máy; init chỉ ghi file local vào đích được chỉ định. Tác giả clone `riseongamestudio/PackageTemplate` riêng làm nguồn skeleton, chọn SHA đầy đủ của skeleton và SHA tooling đã duyệt. Init đọc Git blob tại SHA, dùng whitelist, giữ BOM/EOL/EOF của source và không sao chép `.meta`. Nguồn skeleton sai bytes bị chặn; tác giả chỉ dùng `--normalize-template` sau khi xem danh sách file cần chuẩn hóa trong dry-run.

Tác giả viết README/CHANGELOG tiếng Việt; code, comment và `package.json.description` dùng tiếng Anh Mỹ. Init giữ nguyên `--description`, không tự dịch hay đoán ngôn ngữ.

Init chép nguyên bytes `.gitignore` từ skeleton đã pin vào gốc repo, kể cả monorepo; thiếu file thì báo `E_INIT_TEMPLATE` trước khi ghi. Khi nâng tooling cho pack đã có, người bảo trì tự gộp quy tắc theo diff; launcher chỉ tải và kiểm bundle, không đồng bộ file template.

Tác giả repo một pack truyền riêng từng tên; tên repo có thể khác package/namespace:

```text
python <clone-upm>/tools/riseon/cli.py init --root <repo-dich> --repo riseongamestudio/WidgetTools --package com.riseon.widget --namespace RiseOn.Widget --path . --version 1.0.0 --description "Widget tools for Unity developers" --template-root <clone-template> --template-sha <40-hex-SHA> --tooling-sha <40-hex-SHA> --dry-run
```

Tác giả đọc danh sách file/hash và checklist, rồi thay `--dry-run` bằng `--apply` để ghi. Init tạo metadata, README, CHANGELOG, hai asmdef, Requirements, config repo, quy tắc bytes và workflow lint/release pin cùng tooling SHA. Init từ chối đè file có nội dung khác; journal `.riseon-state/init.json` cho biết COMPLETE hoặc ROLLED_BACK. Nếu có lỗi quyền giữa lượt ghi, tác giả kiểm journal và file còn lại trước khi chạy lại. Repo đã có nội dung tùy chỉnh cần tác giả tự gộp file theo diff, không dùng init để ghi đè.

Tác giả hoàn thiện mô tả/hướng dẫn trong README và `[Unreleased]`, dùng [sandbox mới](docs/sandbox.md) để Unity sinh `.meta` cho pack, rồi chép đúng meta từ bản copy và kiểm diff trước commit. Người kiểm chạy profile không Odin và có Odin; hai pack mới nhận GUID độc lập từ Unity. Init không tạo GitHub repo, commit, push, mở Unity hay tự đăng ký nguồn. Tác giả gửi thay đổi owner/package trong `sources.json` cho người bảo trì registry duyệt và cập nhật bảng nguồn README này trước khi phát hành.

### Repo nhiều pack

Tác giả monorepo tạo mỗi package trong một thư mục ngay dưới gốc. Ví dụ repo `ExampleTools` có `Core` và `Network`; mỗi dòng lệnh là một kế hoạch riêng, tác giả xem dry-run rồi thay bằng apply:

```text
python <clone-upm>/tools/riseon/cli.py init --root <repo-dich> --repo riseongamestudio/ExampleTools --package com.riseon.example --namespace RiseOn.Example --path Core --version 1.0.0 --description "Example initialization for Unity developers" --template-root <clone-template> --template-sha <40-hex-SHA> --tooling-sha <40-hex-SHA> --dry-run
python <clone-upm>/tools/riseon/cli.py init --root <repo-dich> --repo riseongamestudio/ExampleTools --package com.riseon.example.network --namespace RiseOn.Example.Network --path Network --version 1.0.0 --description "Example network utilities for Unity developers" --template-root <clone-template> --template-sha <40-hex-SHA> --tooling-sha <40-hex-SHA> --add-package --dry-run
```

Tác giả chạy lệnh thứ hai sau khi apply Core. Init tạo README gốc liệt kê package, license gốc/từng pack và một workflow release cho cả repo. README cài Git dùng `https://github.com/riseongamestudio/ExampleTools.git?path=/Core` hoặc `?path=/Network`; metadata repository giữ đúng repo và directory. Tag từng pack là `com.riseon.example/<version>` hoặc `com.riseon.example.network/<version>`. Tác giả truyền từng thư mục package bằng `--source` cho recipe sandbox; thư mục sâu hơn một cấp bị chặn.

## Kiểm Index và phục hồi

Người vận hành lưu ý danh sách Releases của GitHub có thể chưa thấy release đã công khai ở endpoint theo tag. Index đối chiếu thêm Git tags đúng quy ước của nguồn RiseOn và đọc release theo tag cho version chưa served; nguồn mirror vẫn dùng danh sách Releases. Index chỉ nhận asset qua kiểm owner, collision, archive và digest hiện hành. Release công khai thiếu asset mong đợi được đọc lại tối đa hai lần sau 2 và 4 giây, rồi báo `ASSET_PENDING` nếu vẫn thiếu; tag chưa có release và draft không được phát hành. Version đã served không bị tải hoặc kiểm lại qua đường discovery này.

Người vận hành xem artifact `index-report` và [runbook](docs/troubleshooting.md) khi Index đỏ. Lỗi dữ liệu được cách ly theo asset ID trong `-/quarantine.json`; snapshot hợp lệ vẫn được lưu/deploy rồi job báo partial với exit 8. Lỗi quyền, mạng hoặc owner collision dừng trước khi có staging. Registry maintainer xem revision bao phủ toàn snapshot và receipt `-/deployed.json`; receipt chỉ được ghi sau Pages thành công, nên lần chạy sau thử lại revision chưa được xác nhận dù không có version mới.

Người chẩn đoán dùng Python 3.11+ và requirements đã pin, chạy doctor chỉ đọc từ clone UPM ở SHA đã duyệt; `--release-receipt` là receipt tải từ workflow, không phải credential:

```text
python <clone-upm>/tools/riseon/doctor.py com.riseon.utility 2.1.0 --client-manifest <project>/Packages/manifest.json --release-receipt <report>/release-receipt.json
```

Người kiểm có thể bỏ hai tùy chọn khi chưa có project/receipt. Doctor kiểm remote tag SHA/run, asset, packument và SHA-1/SHA-512 của dist; `--expected-sha` đối chiếu SHA đã duyệt và `--snapshot` đối chiếu toàn snapshot local với revision đang served. Doctor không ghi Git, asset, registry hoặc project; `--output` chỉ ghi report local theo đường dẫn người chạy chọn. Người vận hành dùng [bảng vai trò/quyền](docs/access.md) để chuyển lỗi đúng người.

## Thêm repo mirror mới

Mirror là repo đưa gói của hãng khác lên registry này, như FirebaseMirror. Tạo repo từ template [`riseongamestudio/MirrorTemplate`](https://github.com/riseongamestudio/MirrorTemplate) rồi làm theo README của template: workflow, bước gọi `Index` và phần tạo Release có sẵn, chỉ còn viết phần lấy danh sách version của hãng, rồi gửi mapping repo/package trong `sources.json` để registry maintainer duyệt theo [hợp đồng mirror](docs/mirrors.md).

Thêm repo vào bảng nguồn ở đầu README này. Gói của hãng mới có scope mới (như `appsflyer-unity-plugin`) thì thêm scope đó vào `scopes` của registry RiseOn ở mục [Dùng trong project](#dùng-trong-project), và vào `Packages/manifest.json` của mọi game dùng gói; thiếu scope thì Unity không tìm gói ở registry này.


## Singular-name migration

The registry serves new singular package IDs for Utility, Serialization, Notification, Friend, Transition, Proposition, and Bootstrap. Existing plural packuments and versions remain available as retired history and resolve through the replacement mapping in `sources.json`; consumers should update manifests and namespaces together.
