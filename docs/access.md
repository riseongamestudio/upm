# Vai trò và quyền — revision 1

Contributor dùng clone public, Python lint và project sandbox mới; không cần token cho PR/push lint. Người kiểm Odin cung cấp bản SDK có license ngoài repo/artifact public. Contributor gửi diff và log, không suy từ quyền đọc thành quyền remote write.

Reviewer kiểm luật/API/data, fixture, compile và giới hạn xác minh. Maintainer của pack duyệt thay đổi, pin tooling và chuẩn bị metadata/version/migration; quyền tạo release riêng phải được chủ repo cấp. Registry maintainer quản lý allowlist/index/Pages và kiểm served digest. Secret admin quản lý phạm vi repo, expiry và owner của credential; người giữ quyền này thực hiện cấu hình/rotation.

Người vận hành dùng quyền tối thiểu cho đúng repo/action. Lint chỉ contents:read, không secrets:inherit, không pull_request_target. Người chạy publisher cấp credential qua secret environment của job, không log token/header/body chứa secret. Token gọi Index chỉ cần quyền Actions write trên UPM; token đó không cấp quyền phát hành thay pack.

HTTP 403 chỉ chứng minh yêu cầu bị từ chối; secret admin kiểm owner/permission/policy/expiry trước khi kết luận credential hết hạn. Không đọc/in file pass, p8, keystore, riseon-play-api.json hoặc token để chẩn đoán. Người báo lỗi chỉ lưu HTTP status, request context đã bỏ credential và run URL. Việc publish SDK/dịch vụ/store dùng repo/project test được chỉ định và quyền riêng của người vận hành.

## Quyền vận hành registry

| Vai trò | Việc được phụ trách | Dấu kiểm hoàn tất |
|---|---|---|
| Contributor | Chuẩn bị code/config/docs và fixture local, gửi PR | Reviewer đọc được diff và log; không cần remote write |
| Pack/mirror maintainer | Duyệt tag SHA, version và asset của repo mình | Asset uploaded/nonzero, manifest và digest đạt; chưa suy thành registry served |
| Registry maintainer | Duyệt owner/package trong sources.json, chạy Index, kiểm branch registry và Pages | Snapshot revision đã served, receipt sau Pages success và doctor checksum đạt |
| Secret admin | Cấu hình scope/owner/expiry/policy và repo được cấp secret | Workflow đúng repo thực hiện được hành động được cấp; không in giá trị secret |
| Người tích hợp project | Duyệt scope/dependency trong manifest và cho Unity resolve | Package/version lấy đúng registry; doctor chỉ hỗ trợ kiểm đọc |

Người vận hành chuyển `INDEX_NOT_REQUESTED` cho pack maintainer/secret admin, lỗi ownership/Index/Pages cho registry maintainer và checksum asset cho maintainer repo phát hành. Người nhận lỗi dùng [runbook](troubleshooting.md); 403 không đủ phân biệt permission, policy, SSO hoặc expiry. Người chạy Index chỉ ghi receipt khi Pages thành công; quyền sửa branch registry không là bằng chứng revision đã được phục vụ.
