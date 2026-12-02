# Lịch sử thay đổi tooling UPM

## [Unreleased]

### Thêm

- Tác giả và reviewer pack dùng bộ luật công khai revision 1, cấu hình repo, checklist UI/tài liệu/quyền và lệnh kiểm Python 3.11+.
- Người bảo trì kiểm worktree, Git blob và tgz bằng validator chung; báo cáo JSON/annotation phân biệt lỗi chắc chắn với bằng chứng cần review, kiểm exact dependency closure khi release.
- Người bảo trì dùng parser SemVer chung để kiểm version/asset và so prerelease theo số; publisher/index nhập module này khi tích hợp.
- Tác giả tạo sandbox Unity 6000.3.19f1 mới từ source đã chỉ định, có timeout, profile không Odin và profile Odin được cung cấp hợp lệ; harness kiểm Editor và CompilePlayerScripts Android/iOS.
- Người bảo trì chạy reusable lint chỉ đọc và fixture Windows/Linux; workflow kiểm immutable tooling pin/fingerprint và source C# được giữ đúng bytes trong Git.

### Đổi

- Người đọc README dùng validator cấu trúc để kiểm Odin và recipe sandbox công khai để sinh meta/compile.
