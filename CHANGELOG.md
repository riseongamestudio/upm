# Lịch sử thay đổi tooling UPM

## [Unreleased]

### Thêm

- Tác giả và reviewer pack dùng bộ luật công khai revision 1, cấu hình repo, checklist UI/tài liệu/quyền và lệnh kiểm Python 3.11+.
- Người bảo trì kiểm worktree, Git blob và tgz bằng validator chung; báo cáo JSON/annotation phân biệt lỗi chắc chắn với bằng chứng cần review, kiểm exact dependency closure khi release.
- Người bảo trì dùng parser SemVer chung để kiểm version/asset và so prerelease theo số; publisher/index nhập module này khi tích hợp.
- Tác giả tạo sandbox Unity 6000.3.19f1 mới từ source đã chỉ định, có timeout, profile không Odin và profile Odin được cung cấp hợp lệ; harness kiểm Editor và CompilePlayerScripts Android/iOS.
- Người bảo trì chạy reusable lint chỉ đọc và fixture Windows/Linux; workflow kiểm immutable tooling pin/fingerprint và source C# được giữ đúng bytes trong Git.

### Đổi

- Người chạy validator cài requirements đã ghim trước khi gọi CLI. Bộ kiểm link dùng markdown-it-py CommonMark và github-slugger thay parser/slug regex tự viết; hai workflow cài dependency trước khi chạy, fingerprint bao gồm requirements. Reviewer kiểm thêm reference link, heading Setext, table và custom anchor HTML bằng fixture.

- Người đọc README dùng validator cấu trúc để kiểm Odin và recipe sandbox công khai để sinh meta/compile.

### Sửa

- Người phát hành kiểm heading có emphasis/link theo text hiển thị; validator nhận destination/title Markdown và link bao ảnh, giữ đúng component URI percent-encoded và bỏ qua code span trong lazy continuation của blockquote/list.

- Người phát hành kiểm đúng anchor của heading có inline code liền chữ và slug trùng; validator bỏ qua link mẫu trong fenced/indented code ở blockquote/list, xét chẵn/lẻ backslash trước dấu mở link và giữ đúng dòng diagnostic.

- Người kiểm sandbox xét constraint nền tảng đúng context Editor/Android/iOS, giữ assembly có feature constraint trong profile bắt buộc và chọn target Editor rõ ràng cho mỗi lượt chạy.
- Người phát hành nhận E_ASMDEF khi versionDefines hoặc cờ boolean sai kiểu; Odin gate so chính xác identifier, giữ constraint bổ sung có tiền tố/hậu tố khác.
- Người chạy CLI vẫn nhận JSON/annotation khi DEFLATE hỏng hoặc JSON lồng vượt khả năng parser; reviewer kiểm link/anchor thật bên ngoài fenced code và inline code Markdown.

- Người kiểm sandbox nhận kết quả theo DLL RiseOn bắt buộc của từng target; inventory bao gồm dependency registry bắc cầu, đối chiếu Requirements theo đường dẫn và chặn lỗi Unity ngoài compiler.
- Người chạy validator nhận diagnostic cho JSON sai kiểu/hằng không hợp lệ và gzip bị cắt cụt; tài liệu LF/CRLF và link thư mục được kiểm đúng nội dung.
- Người phát hành kiểm meta archive độc lập với ngoại lệ source và kiểm module Unity theo inventory 6000.3.19f1; reusable lint đối chiếu identity với repo caller thực.
- Contributor ghi report vào thư mục tạm ngoài repo/package theo ví dụ PowerShell/Bash; người tích hợp Python truyền `source_kind="archive"` khi kiểm bytes archive bằng `validate_files`, CLI tự truyền đúng loại nguồn.
