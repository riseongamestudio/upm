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

Registry maintainer giữ packument đã phục vụ làm nguồn bất biến: Index chỉ tải và validate asset của version mới, kể cả snapshot cũ chưa có ledger. Index lưu dấu giải quyết `SERVED_IMMUTABLE` một lần cho quarantine lịch sử của version đã phục vụ; lỗi asset mới vẫn tạo PARTIAL. Người kiểm asset cũ dùng doctor để đối chiếu checksum khi cần.

Người bảo trì dùng budget archive riêng: tgz 384 MiB, mỗi file 1 GiB, tổng tar giải nén 1.280 MiB. Các số có biên từ Firebase app 6.16.0 (tgz 270.762.969 byte, tar 959.139.840 byte, thư viện lớn nhất 891.556.344 byte); nguồn và trần GitHub nhỏ hơn 2 GiB nằm trong `tools/riseon/config.py`. Validator đọc hết gzip để kiểm CRC/trailer, nhận PAX/GNU long name và gzip nhiều member, vẫn chặn traversal/link/duplicate và archive bị cắt. Budget source/JSON giữ riêng.

Registry maintainer giữ mapping owner cho package retired trong `sources` và khai ID thay thế bằng `retiredPackages` tại [sources.json](../sources.json). Người kiểm lấy tập active từ `-/all` hoặc `-/v1/search`; project legacy vẫn resolve packument/version/dist lịch sử qua owner đã duyệt. Maintainer không dùng retirement để xóa ledger hoặc sửa asset đã served.

## Delisted external sources

`delistedPackages` is an explicit list of package IDs removed from the current registry. These IDs must have no source owner. Index omits their packuments before validating remaining ownership, removes them from discovery, and preserves the asset ledger unchanged. Unlisted ownership failures remain fatal. This differs from `retiredPackages`, whose historical packuments and source ownership remain available.

The former Google Play Games mirror has been removed. Active `com.google.play.games` consumers use OpenUPM only; keep Firebase on RiseOn through the longer `com.google.firebase` scope. Never fall back to a deleted mirror or repoint its historical tarballs to different bytes.

At rollout the maintainer must also remove each delisted root packument from the saved registry branch once. The existing workflow copies staged files without deleting old destination files; this explicit one-time removal makes the saved snapshot and deployed artifact agree. Preserve `-/assets.json` and previous Git history. Subsequent Index runs require no access to the removed repository.
