# Đóng góp cho RiseOn

Tài liệu này dành cho tác giả pack, reviewer và người bảo trì tooling. Bộ luật công khai có **revision 1**, đi cùng `tools/riseon/__init__.py`; khi tích hợp, người bảo trì pin URL tài liệu, reusable workflow và tooling vào cùng **commit SHA đầy đủ**. Revision mô tả contract; SHA xác định chính xác code được chạy. Người bảo trì chỉ cập nhật pin bằng diff được review.

## Trước khi gửi thay đổi

1. Tác giả đọc [code](docs/standards/code.md), [module tùy chọn](docs/standards/modules.md), [Editor UI](docs/standards/editor-ui.md), [tài liệu](docs/standards/documentation.md), [phát hành](docs/standards/release.md) và [quyền](docs/access.md).
2. Tác giả dùng Python 3.11+ và clone UPM tại revision đã pin. Người chạy cài dependency đã ghim bằng `python -m pip install -r <clone-upm>/tools/riseon/requirements.txt` trước khi gọi CLI; trên Linux dùng `python3 -m pip`. Người dùng Windows gọi Python trực tiếp trong PowerShell; người dùng Linux gọi cùng CLI bằng `python3`.
3. Tác giả khai `riseon-pack.json` trong repo pack. Repo một pack dùng `path: "."`; monorepo chỉ hỗ trợ thư mục một cấp. Cấu hình phải khớp `package.json`, tree và namespace thực tế:

```json
{
  "schemaVersion": 1,
  "repository": "riseongamestudio/Firebase",
  "packages": [
    {"name": "com.riseon.firebase", "path": "Core", "namespace": "RiseOn.Firebase"},
    {"name": "com.riseon.firebase.remoteconfig", "path": "RemoteConfig", "namespace": "RiseOn.Firebase.RemoteConfig"}
  ]
}
```

4. Tác giả dùng `git add` để đưa file nguồn mới vào index trước khi kiểm worktree. Trong repo Git, index xác định file thuộc pack; validator đọc bytes hiện tại của các file đó, gồm thay đổi chưa stage và bỏ file đã xóa. File đã track vẫn được kiểm dù khớp ignore hoặc nằm trong thư mục có tên cache/temp. Checkout tooling, cache và file tạm chưa track trong workspace không thuộc nguồn pack. Thư mục nguồn được chọn ngoài Git được đọc đầy đủ. Tác giả kiểm worktree và bytes Git độc lập:

Người dùng PowerShell tạo thư mục báo cáo ngoài repo bằng thư mục tạm của hệ thống:

```powershell
$reports = Join-Path ([IO.Path]::GetTempPath()) ("riseon-check-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $reports | Out-Null
python <clone-upm>/tools/riseon/cli.py check --root <repo-pack> --all --worktree --repository <owner/repo> --json-output "$reports/worktree.json" --annotations "$reports/worktree.annotations"
python <clone-upm>/tools/riseon/cli.py check --root <repo-pack> --all --ref HEAD --repository <owner/repo> --json-output "$reports/blobs.json"
```

Người dùng Bash tạo thư mục tạm ngoài repo rồi chạy cùng CLI:

```bash
reports=$(mktemp -d)
python3 <clone-upm>/tools/riseon/cli.py check --root <repo-pack> --all --worktree --repository <owner/repo> --json-output "$reports/worktree.json" --annotations "$reports/worktree.annotations"
python3 <clone-upm>/tools/riseon/cli.py check --root <repo-pack> --all --ref HEAD --repository <owner/repo> --json-output "$reports/blobs.json"
```

Người chạy kiểm giữ report ngoài mọi repo/package; không thêm meta hay đưa report vào archive.

5. Tác giả tạo [sandbox mới](docs/sandbox.md), kiểm không Odin và có Odin. Người sửa UI bổ sung ảnh/thao tác theo checklist; người sửa native bổ sung build/thiết bị đúng mục tiêu. Reviewer không suy từ lint hoặc compile sang kết luận UI/native đã đạt.
6. Authors record changes in the `[Unreleased]` section of the English CHANGELOG with a natural sentence describing the change and impact. Group user migration instructions under “Upgrade” when needed; do not put internal byte/tooling details in a pack CHANGELOG unless users observe the difference. See the documentation standard; do not rewrite released entries for style. Public API or serialized-data changes include upgrade steps, type/GUID, field keys, and prefab override `propertyPath`; use the highest required package version. Byte-only implementation work does not raise the package version.
7. Reviewers check concept/interface/base/`Concretes` layout, `SetupEditor`/`Reset`, inheritance hooks, and symmetric API families against the code standard; check the English `package.json.description`, English GitHub About, and functional topics without dependency names against the documentation standard. Reviewers check public/protected APIs against consumers and extension contracts, error/SDK-code tables, data readers/writers, value-preserving migration, and idempotence. `R_*` is review evidence, not proof of a machine-detected violation.
8. Người tạo commit stage chính xác file thuộc nhóm việc, dùng `+Add`, `-Remove` hoặc `~` theo repo và đúng tên sản phẩm. Mỗi package một commit, gồm file sinh cần thiết; không rewrite lịch sử của người khác. Mặc định không thêm dòng `Co-Authored-By`. Chỉ dẫn trực tiếp của chủ dự án cho một tác vụ có thể yêu cầu trailer cụ thể và chỉ ghi đè mặc định trong phạm vi tác vụ đó; không áp ngoại lệ sang commit khác hoặc viết lại lịch sử.

## Kiểm tooling

Tác giả/reviewer tuân thủ [luật cài đặt chung](docs/standards/code.md#cài-đặt-chung-của-máy-và-tài-khoản): tooling, test và lệnh kiểm không đổi cài đặt máy/tài khoản. Mọi dotnet đi qua `dotnet_env`, test công cụ thật gắn `guard_user_wide_state`; cấu hình môi trường/Git chỉ có hiệu lực trong tiến trình. Lệnh riseon tự dọn đúng PATH analyzer tạm đã mất do bản cũ tạo một lần mỗi máy và báo số mục qua stderr, không cần thao tác của dev.

Người chạy test Editor cần cửa sổ thật trên Windows dùng [hiddendesk](tools/hiddendesk/README.md) theo [chuẩn Editor UI](docs/standards/editor-ui.md#kiểm-ui-editor-tự-động).

Tác giả pack có analyzer đọc [hướng dẫn analyzer](docs/analyzers.md) để tạo project/source-link helper, khai input/output/scope và ID trong `riseon-pack.json`, rồi chạy cả kiểm tĩnh và `analyzers check`. Reviewer yêu cầu parity DLL đã commit và semantic tests đạt trước phát hành. Người bảo trì cập nhật launcher, pin bundle và caller workflow cùng revision khi tích hợp tooling.

Người kiểm helper bằng .NET SDK 8.0.408 đặt `RISEON_ANALYZER_DOTNET` thành đường dẫn dotnet trước khi chạy unittest để bật fixture build/parity/Roslyn thật; CI bật biến này trên Windows, Linux và macOS. Người sửa build giữ `DebugType=none` của analyzer để ID/checksum PDB không đưa runtime patch của compiler vào DLL; chỉ cập nhật golden hash sau khi so bytes giữa Windows local và các runner CI.

Người sửa tooling cài `python -m pip install -r tools/riseon/requirements.txt`, rồi chạy `python -m unittest discover -s tests -v`. CI chạy fixture trên Windows, Linux và macOS, Python 3.11. Người dùng pack gọi reusable `pack-lint.yml` tại SHA của tooling đã duyệt; workflow nhận `tooling-sha` trùng SHA đó, kiểm checkout đúng pin và fingerprint source/harness/requirements đã ghi trong workflow. Reviewer kiểm `uses: ...@<SHA>` và `tooling-sha` dùng cùng SHA trong caller. PR/push lint chỉ có `contents: read`, không nhận secret và không dùng `pull_request_target`.

Người sửa bộ đọc nguồn hoặc reusable workflow giữ fixture `test_ci_checkout` trong toàn suite `tools/test_fixtures.py`. Fixture dựng workspace consumer như CI: pack đã commit ở gốc/monorepo, checkout tooling lồng theo đường dẫn trong workflow và cache/thư mục tạm chưa track ở cả workspace lẫn pack. Fixture chạy lệnh kiểm raw ref và worktree lấy trực tiếp từ workflow, kiểm report và xác nhận checkout không đổi. Reviewer yêu cầu fixture này đỏ khi thêm lại nguồn chưa track, đồng thời giữ phép thử lỗi bytes và file mới đã stage; chỉ lặp suite trên nhiều OS không thay thế được cấu trúc workspace này.

Bộ tooling cung cấp validator/harness, init và publisher. Người phát hành dùng [init/release CLI](README.md#phát-hành-pack-của-riseon); publisher gọi cùng validator cho **raw tag và tgz cuối trước create/upload**; người bảo trì index nhập `semver.parse`, `semver.version_order`, `semver.asset_identity` từ module chung. Người bảo trì index kiểm tích hợp parser và consumer contract trước khi coi toàn bộ pipeline hoàn chỉnh; publisher không chứng minh Index/Pages đã chạy.

## Repository metadata

Pack manifests are the source of truth for the public repository description, topics, and homepage. Validate or apply the projection with:

```text
python tools/riseon/cli.py repo-meta --check --repo <RepoName>
python tools/riseon/cli.py repo-meta --apply --repo <RepoName>
python tools/riseon/cli.py repo-meta --check --all
```

`package.json.description` must be a non-empty English sentence and `keywords` must contain lowercase domain terms. Topics always include `unity` and `upm`; `openupm` and its homepage are used only when the package is present in the OpenUPM registry. README, CHANGELOG, and CONTRIBUTING are English documentation for pack users and maintainers. Use `--local --root <checkout>` only for an explicit single-repository worktree check; the default reads the repository's remote default branch.
