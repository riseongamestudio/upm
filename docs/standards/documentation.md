# Tài liệu — revision 1

Tác giả viết README/CHANGELOG tiếng Việt, code/comment tiếng Anh Mỹ. Reviewer kiểm mỗi câu có người đọc và việc cần làm; README chỉ mô tả code hiện tại, dùng ví dụ tích hợp chung. Lịch sử đổi hành vi/migration nằm trong CHANGELOG, không nằm trong README hay tooltip. README con chỉ giữ contract/bẫy/quyết định không suy được từ code, có link về README chính; không nhắc tên game, prefab, class hay commit riêng của game.

Mỗi package có README với mục lục, Yêu cầu, Cài đặt, Tổng quan, Hướng dẫn nhanh, Thành phần (bảng có link), Lịch sử thay đổi và Giấy phép. Bảng Yêu cầu ghi mọi dependency theo `Phụ thuộc | Cách có | Dùng cho`; phân biệt tự cài qua package.json, cài tay có license, và adapter tùy chọn. Odin luôn có hàng dù pack không trực tiếp dùng Odin. Mỗi package có CHANGELOG.md theo Keep a Changelog và LICENSE.md MIT, RiseOn Game Studio.

Người cài pack được cung cấp đủ registry, Git và local. Scope RiseOn là `com.riseon`, `com.google.firebase`, `appsflyer-unity-plugin`; OpenUPM dùng scope rộng phù hợp `com.cysharp`, `com.annulusgames`, `com.google`. Unity chọn scope dài nhất. Người ghi ví dụ không dùng scope hẹp cho từng module và không thêm com.riseon vào OpenUPM. Dependency closure ngoài các scope mặc định cần mapping rõ trong cấu hình tooling và manifest game.

Tác giả đặt đúng một block self-install để validator/release CLI chỉ đổi version của chính package:

```text
<!-- riseon:self-install -->
"com.riseon.example": "1.0.0"
<!-- /riseon:self-install -->
```

Trong README thật, người bảo trì thay ID/version mẫu bằng identity hiện tại và bao block trong ví dụ JSON phù hợp. Ví dụ API phải compile với version chỉ dẫn. Người bảo trì không thay tất cả số version trong tài liệu một cách mù quáng.

Git URL cài đặt không ghim version tag; nhánh được chỉ định như #upm được phép. Monorepo dùng `https://github.com/<owner>/<repo>.git?path=/Core`; local dùng `file:D:/path/to/<repo>/Core`. Repo name và package leaf là hai dữ liệu riêng. `documentationUrl` phải trỏ README ở đúng tag theo [contract phát hành](release.md).

Tác giả ghi đổi mới trong `[Unreleased]`. Parser cũng đọc heading `[x.y.z] - Chưa phát hành` đang có; người phát hành chuyển nội dung đã duyệt sang version/ngày thật. Không rewrite lịch sử chỉ để đổi nhãn mục. Reviewer kiểm link/anchor tương đối, `.meta`, bảng thành phần, ngữ nghĩa ví dụ, dependency optional và instruction cài SDK. Máy kiểm mục/URL/marker không chứng minh chất lượng nội dung hay sample compile.

Người chạy validator kiểm inline link/ảnh tương đối và anchor ATX (`#`–`######`) trong mọi file `.md` của package. Scanner nhận label có ngoặc vuông lồng, ảnh trong link, destination có ngoặc cân bằng hoặc nằm trong `<...>`, title bằng nháy đơn/nháy kép/ngoặc tròn và escape Markdown; diagnostic giữ số dòng của dấu mở link/ảnh. Người viết dùng URL percent-encoded cho ký tự đặc biệt trong tên file; validator tách component URI trước khi giải mã path và fragment riêng một lần.

Tác giả có thể dùng emphasis, link/ảnh và inline code trong heading: anchor lấy nội dung hiển thị, bỏ markup/destination, giữ underscore literal và cấp suffix duy nhất cho mọi slug đã dùng. Scanner phân biệt fenced/indented code trong blockquote/list và inline code, kể cả code span nhiều dòng trong paragraph có lazy continuation. Reviewer kiểm thêm các cú pháp ngoài phạm vi scanner như reference link, heading Setext và cấu trúc HTML; validator không thay renderer GFM đầy đủ.
