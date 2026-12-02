# Hợp đồng nguồn mirror và allowlist

Tác giả mirror dùng [MirrorTemplate](https://github.com/riseongamestudio/MirrorTemplate) và gửi PR vào [sources.json](../sources.json) để registry maintainer duyệt repository, kind và mapping package → thư mục. `kind: mirror` dùng tag version; `kind: riseon` dùng `v<version>` ở gốc hoặc `<package>/<version>` cho monorepo một cấp. Một package chỉ có một owner; Index dừng khi nguồn khác quảng bá tên đó hoặc nhiều asset cùng package/version. Topic GitHub chỉ giúp người bảo trì tìm ứng viên, không tự thêm nguồn hoặc cấp quyền phát hành.

```json
{
  "repository": "riseongamestudio/VendorMirror",
  "kind": "mirror",
  "packages": { "vendor-unity-plugin": "." }
}
```

Tác giả adapter liệt kê version/source snapshot, lấy đúng bytes hãng cung cấp hoặc đóng lại source SHA cố định theo quy trình được duyệt. Producer kiểm tgz regular files dưới `package/`, không traversal/link/duplicate, có manifest trùng tên/version asset và không vượt budget trước upload. Tác giả dùng validator cùng revision G01 và profile vendor cho vendor package; profile vendor không miễn kiểm cho namespace `com.riseon.*`. Producer lưu source SHA và digest để người kiểm tái tạo được kết quả.

Mirror maintainer phân biệt release chưa tồn tại với API lỗi; chỉ 404 đã xác định mới đi nhánh tạo mới, còn 401/403/429/5xx dừng theo [runbook](troubleshooting.md). Producer không coi tên asset hoặc state starter là upload xong. Người bảo trì giữ nguyên asset đã served; xử lý starter chưa phục vụ cần duyệt đúng ID, không tự dùng clobber.

Registry maintainer kiểm consumer độc lập: SemVer dùng module chung, download có timeout/byte budget, archive dùng `read_archive` của validator và manifest/dependency identity được kiểm trước staging. Consumer không thay thế cổng release code/docs/Unity của producer. Draft release bị bỏ qua; prerelease hợp lệ được nhận, `latest` ưu tiên stable nếu có, còn chỉ có prerelease thì so numeric identifier đúng SemVer. Flag prerelease của GitHub không thay version trong manifest.

Người vận hành mirror chỉ tuyên bố asset đã có sau khi kiểm upload. Nếu workflow có quyền `UPM_INDEX_TOKEN`, workflow có thể yêu cầu Index; thiếu secret là `INDEX_NOT_REQUESTED`, tạo Release bằng tay không tự dispatch. Người vận hành dùng Index tay hoặc chờ lịch rồi chạy doctor để xác minh version/dist. [Vai trò và quyền](access.md) tách quyền phát hành ở mirror với quyền Actions trên UPM; [runbook](troubleshooting.md) hướng dẫn khi snapshot partial hoặc Pages chưa phục vụ revision mới.

Người tích hợp thêm scope registry của vendor vào manifest project và README mirror theo [hướng dẫn registry](../README.md#dùng-trong-project). Unity chọn scope khớp dài nhất; người tích hợp giữ `com.google.firebase` ở RiseOn và `com.google` ở OpenUPM cho dependency ngoài Firebase.

Registry maintainer gi? packument ?? ph?c v? l?m ngu?n b?t bi?n: Index ch? t?i v? validate asset c?a version m?i, k? c? snapshot c? ch?a c? ledger. Index l?u d?u gi?i quy?t `SERVED_IMMUTABLE` m?t l?n cho quarantine l?ch s? c?a version ?? ph?c v?; l?i asset m?i v?n t?o PARTIAL. Ng??i ki?m asset c? d?ng doctor ?? ??i chi?u checksum khi c?n.

Ng??i b?o tr? d?ng budget archive ri?ng: tgz 384 MiB, m?i file 1 GiB, t?ng tar gi?i n?n 1.250 MiB. C?c s? c? bi?n t? Firebase app 6.16.0 (tgz 270.762.969 byte, tar 959.139.840 byte, th? vi?n l?n nh?t 891.556.344 byte); ngu?n v? tr?n GitHub nh? h?n 2 GiB n?m trong `tools/riseon/config.py`. Validator ??c h?t gzip ?? ki?m CRC/trailer, nh?n PAX/GNU long name v? gzip nhi?u member, v?n ch?n traversal/link/duplicate v? archive b? c?t. Budget source/JSON gi? ri?ng.
