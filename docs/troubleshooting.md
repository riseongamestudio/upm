# Chẩn đoán phát hành và registry

Người phát hành bắt đầu bằng `release-status` khi có clone pack và bằng doctor khi cần kiểm remote độc lập. Người báo lỗi gửi package/version, tag SHA mong đợi, run URL và report đã bỏ credential cho vai trò trong [quyền truy cập](access.md). Người vận hành cài requirements ở clone UPM cùng SHA đã duyệt trước các lệnh dưới đây.

```text
python <clone-upm>/tools/riseon/doctor.py com.riseon.utils 2.1.0 --expected-sha <40-hex-SHA> --client-manifest <project>/Packages/manifest.json --output <temp>/doctor.json
```

Người chạy doctor dùng `--sources` khi kiểm mapping ứng viên, `--release-receipt` để đọc trạng thái yêu cầu Index trong receipt workflow và `--snapshot <copy-registry>` để so revision toàn snapshot. Doctor chỉ thực hiện GET; kết quả `indexRequest: UNKNOWN` nghĩa là không có receipt, không chứng minh đã dispatch. Người chạy không đưa token hoặc file credential làm input. Doctor trả 0 khi version/dist đã kiểm đạt, 6 khi còn chờ, 3 khi dữ liệu hoặc client sai, 5 khi không thể kiểm do quyền/hạ tầng. Người kiểm site chưa có marker revision đọc `REVISION_NOT_AVAILABLE`; checksum của version vẫn được kiểm nhưng không suy thành xác nhận toàn snapshot.

| Điểm quan sát / trạng thái | Người xử lý | Việc kiểm và phục hồi |
|---|---|---|
| `TAG_NOT_FOUND`, `E_TAG_CONFLICT`, tag ở commit có workflow cũ | Pack maintainer | Đối chiếu remote tag SHA, commit đã duyệt và workflow tại chính tag. Với version chưa phục vụ, duyệt cách phục hồi đúng ref; với version đã phục vụ, tạo version mới. Không tự retag bản đang có consumer. |
| `TAG_PUSHED_RELEASE_PENDING`, `RUN_NOT_FOUND`, run queued/failed | Pack maintainer | Mở run đúng SHA/tag do doctor báo; kiểm filter `"**"`, pin/input tooling và quyền job. Sửa nguyên nhân rồi dùng resume cho cùng kế hoạch hợp lệ; run khác SHA không là bằng chứng của tag này. Mirror chạy theo branch/lịch có thể không có run khớp tag. |
| `ASSET_PENDING`, starter hoặc size 0 | Pack/mirror maintainer | Kiểm state, ID, size và việc version đã served chưa. Chỉ khi được duyệt riêng mới thay đúng asset ID chưa phục vụ; publisher/index/doctor không tự delete hoặc clobber. |
| `INDEX_NOT_REQUESTED` | Pack maintainer + secret admin | Asset đã có không có nghĩa đã lên registry. Secret admin kiểm repo có được cấp secret Actions trên UPM; người có quyền chạy Index tay hoặc chờ lịch. |
| `INDEX_REQUEST_FAILED`, HTTP 401/403 | Secret admin hoặc registry maintainer | Kiểm owner, phạm vi repo, Actions permission, policy/SSO và expiry. HTTP 403 không chứng minh token hết hạn. Sửa quyền/secret rồi yêu cầu Index bằng workflow đã duyệt; không phát hành lại asset. |
| HTTP 429/5xx, `E_TRANSPORT`, API 404 | Registry maintainer | Kiểm rate limit, availability, repo đã đổi tên/private hoặc thiếu quyền. Index không tạo snapshot khi lỗi này xảy ra. GET chỉ thử tối đa ba lần cho lỗi tạm thời với thời gian server cho phép trong budget; cooldown dài được trả lỗi để lần workflow sau thử lại. Không rút ngắn Retry-After. |
| Asset GET 404, `ASSET_PENDING` trong quarantine | Pack/mirror maintainer | Kiểm URL/ID và upload. Index giữ ID/reason/timestamps, thử lại ở lượt sau; không coi 404 asset là lỗi quyền API hoặc tự xóa metadata served. |
| `E_ARCHIVE`, `E_IDENTITY`, `E_VERSION`, `E_DIGEST`, `E_BUDGET` trong quarantine | Pack/mirror maintainer | Đối chiếu bytes producer, manifest, đường dẫn, size và digest. Asset ID lỗi vĩnh viễn không được tải lại tự động; gửi version mới/asset mới hợp lệ theo trạng thái served. Registry maintainer chỉ gỡ record để tái kiểm khi có lý do được duyệt, không đổi nội dung packument cũ. |
| `E_OWNERSHIP`, `E_COLLISION` | Registry maintainer | Đối chiếu [sources.json](../sources.json), owner của URL dist và các Release trùng package/version. Index dừng cứng trước staging; duyệt sửa nguồn hoặc asset chưa phục vụ, không chọn ngầm một repo thắng. Topic chỉ gợi ý ứng viên. |
| `E_SERVED_ASSET_CHANGED`, `E_SERVED_ASSET_MISSING`, `E_SERVED_SOURCE_MISSING`, `E_SERVED_DIGEST` | Pack/mirror + registry maintainer | Giữ metadata và receipt cũ làm bằng chứng. Kiểm asset bị thay/xóa, URL tải và checksum đã served. Phát hành version sửa, hoặc duyệt khôi phục đúng bytes/checksum; không đổi hash metadata để hợp thức hóa bytes khác. |
| Index `PARTIAL`, job kết thúc exit 8 | Registry maintainer | Đọc artifact `index-report` và `-/quarantine.json`; kiểm bước Save/Pages có thành công không. Dữ liệu tốt được staging/save/deploy trước bước báo partial. Lỗi lưu/deploy vẫn được báo riêng và giữ revision cần thử lại. |
| Save thành công, Pages fail/timeout, `DEPLOY_PENDING` | Registry maintainer | So `-/revision.json`, receipt `-/deployed.json` trên branch và marker public. Chạy lại Index sau khi sửa Pages/environment/permission. Revision bao phủ mọi packument, search, quarantine và ledger; thêm version cũ cũng làm revision đổi dù `-/all` giữ nguyên. |
| Pages thành công, ghi/push receipt thất bại | Registry maintainer | Kiểm run Pages và marker public; lần Index sau deploy lại cùng revision vì receipt chưa xác nhận. Không tự ghi receipt thành công khi Pages còn fail/pending. |
| `CLIENT_SCOPE_MISSING`, `CLIENT_SCOPE_WRONG`, `CLIENT_SCOPE_COLLISION`, `CLIENT_CONFIGURATION_REQUIRED` | Người tích hợp project | Kiểm `Packages/manifest.json`, scope khớp dài nhất, URL RiseOn và dependency version. Doctor chỉ đọc project; người tích hợp tự duyệt sửa manifest rồi cho Unity resolve. |
| `E_BOOTSTRAP`, thiếu branch `registry` | Registry maintainer | Không dùng lỗi checkout hoặc lỗi HTTP để tạo registry rỗng. Khi tạo registry mới được duyệt, chuẩn bị branch/snapshot và chạy `index.py <empty-folder> --bootstrap --staging <new-folder>` với ít nhất một package hợp lệ; chỉ sau kiểm report mới chạy quy trình save/Pages. |

## Quarantine, snapshot và receipt

Registry maintainer đọc `-/quarantine.json` theo asset ID: reason/message, repository/package/version, firstSeen, lastChecked, attempts, retryable và resolvedAt khi đã tái kiểm đạt. Record vĩnh viễn giữ nguyên qua các lượt để revision ổn định; issue của ID còn được quan sát vẫn làm job partial. Record lịch sử của asset đã biến mất không tự làm lượt sau partial, nhưng version served thiếu asset luôn có issue riêng. File `-/skipped` hiện hữu được giữ làm lịch sử, không dùng để bỏ qua validation mới.

Registry maintainer đọc `-/assets.json` để đối chiếu asset ID/URL/size/SHA-256 của từng version. Index tải và đối chiếu SHA-1/SHA-512 cho metadata served chưa có ledger trước khi gắn ID; nếu sai, Index giữ packument và báo partial. Các lượt có ledger kiểm identity/state/size/API digest; doctor tải lại dist để phát hiện bytes khác ngay cả khi host không báo digest. Index không cam kết phát hiện mọi thay đổi bytes cùng ID/size ở mỗi lịch chạy.

Người kiểm chạy Index local trên bản sao và lưu staging/report ngoài nguồn. Lệnh build trả 0 khi có staging, kể cả report có `exitCode: 8`; workflow lưu và deploy phần hợp lệ rồi bước cuối trả 8. Lỗi hạ tầng/ownership trả khác 0 và không có staging. Người chạy local đọc `partial` và `exitCode` trong report trước khi dùng snapshot. Người kiểm không chạy `--record-deployed` để giả lập thành công trên registry thật; workflow gọi lệnh đó sau `deploy-pages` success, kiểm lại digest toàn snapshot trước ghi receipt. Receipt được loại khỏi digest để việc ghi receipt không tạo revision mới.

## Đổi secret và kiểm khôi phục

Secret admin kiểm quyền Actions ghi trên UPM và danh sách repo được chia sẻ trước khi đổi credential trong giao diện quản trị được cấp phép. Secret admin không gửi/in giá trị secret, không dùng token phát hành pack thay cho quyền dispatch Index. Pack maintainer chạy workflow đã duyệt sau khi quyền được sửa; registry maintainer kiểm Index run, Pages run, marker revision và doctor dist checksum. Người kiểm không kết luận rotation xong chỉ từ việc secret có tên hoặc một yêu cầu API trả 403.

Nguồn kỹ thuật cho người bảo trì: [GitHub API retry/rate limit](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api) và [deploy-pages v4 inputs](https://github.com/actions/deploy-pages/blob/v4/action.yml).
