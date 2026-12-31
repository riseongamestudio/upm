# Làm việc với hệ điều hành và store

Tác giả và reviewer dùng quy ước này khi một pack gọi chức năng của iOS, Android, App Store hay Google Play: hộp thoại, quyền, đăng nhập, thanh toán, đánh giá, cập nhật, trang web, trang store, rung.

## Gọi thẳng hàm của hãng

1. Pack gọi hàm mới nhất của Apple và Google theo tài liệu của hãng. Trước khi dùng hàm có sẵn của Unity, tác giả kiểm nó chạy trên cả hai nền tảng và không gọi hàm hãng đã bỏ.
2. Pack chỉ nối với hệ điều hành và cho game một API ngắn. Lúc nào gọi, điều kiện gì là việc của game; README nói luật của store và gợi ý thời điểm.
3. Tác giả thử trên máy thật có dịch vụ thật (máy có Google Play, iPhone), không chỉ máy ảo. Một số lỗi chỉ hiện ở máy thật, như điện thoại có hai chợ ứng dụng hỏi người chơi chọn app.

## Mở đè lên game

Màn của hệ điều hành mở **đè lên game**, đóng lại là thấy game ngay. Pack chỉ đẩy người chơi sang app khác khi hệ điều hành không có màn trong game làm được việc đó.

1. **Mở đúng màn làm được việc, không mở trang hướng dẫn.** Trước khi kết luận "hãng không cho mở", tác giả tìm trong tài liệu, thử các màn hãng cho mở trên máy thật (Android thử cả `startActivityForResult`, vì có màn tự đóng nếu mở kiểu thường), và bấm hết menu trong màn đó: chỗ cần đến có thể nằm sau một menu. Trang hướng dẫn chỉ là đường dự phòng.
2. **Biết khi màn không hiện.** Có màn tự đóng ngay hoặc không mở mà không báo lỗi, ví dụ khi máy chưa đăng nhập. Pack phát hiện được và chuyển sang đường dự phòng, để người chơi bấm nút là luôn thấy gì đó.
3. **Thử bằng app mang package của một game đã phát hành.** Store đối xử khác với app nó không biết, nên kết quả của app thử không có trên store chưa đủ để kết luận.
4. **Xem màn đó trên cả bản hệ điều hành mới nhất, không chỉ trên máy đang có.** Hãng đổi giao diện theo từng bản lớn, nên nút cần đến có thể mất. Ví dụ: trang hồ sơ Game Center có đường tới Đăng xuất trên iOS 17 nhưng không còn từ giao diện mới của iOS 26. Không có iPhone đời mới thì chạy app iOS trên máy Mac chip Apple đã đăng nhập Game Center: Mac dùng cùng giao diện mới.
5. **Tính năng phải bật trong Console thì README dẫn link mở thẳng tới chỗ bật**, và nói người chơi thấy gì khi chưa bật.
6. **Việc rất nên làm trong Console, quên thì không ai biết và không API nào kiểm được, thì pack nhắc.** Dev bấm Build thì hiện popup có nút mở link (popup vẫn mở), nút bỏ qua lần này và nút xác nhận đã làm, bằng với ô tick trong trang settings. Build từ code, CLI hay CI chỉ ghi cảnh báo kèm link, vì không có ai để bấm popup. Nhắc ở mọi build tới khi dev xác nhận, và không chặn build. Xác nhận lưu trong project theo package name; lệnh CLI cũng xác nhận được. Bước mà quên là thử thấy lỗi ngay, hoặc API kiểm được, thì không dùng cách này.
7. **Chỉ nhắc, và chỉ viết README rằng một ô trong Console có tác dụng, sau khi đã đọc điều kiện được dùng của nhà cung cấp và thấy nó chạy với game của mình.** Ô tick được chưa có nghĩa là game đủ điều kiện. Ví dụ: Inline install của Google Play tick được cho mọi game nhưng chỉ có tác dụng với game rất lớn, nên `com.riseon.platform` không nhắc.
8. **Trước khi nói "không làm được", đọc bài gốc và thử đủ dạng.** Tác giả tìm xem app khác làm thế nào (mã công khai trên GitHub, bản đang có trên store), đọc bài gốc chứ không đọc bản tóm tắt tìm kiếm, và thử mọi dạng viết của lệnh trên máy thật. Báo rủi ro thì kèm nguồn, năm, và đúng trường hợp nguồn nói tới. Ví dụ: `App-prefs:root=GAMECENTER` không mở đúng trang, nhưng `App-prefs:GAMECENTER` mở thẳng trên iOS 17.
9. **Link hoặc lệnh hãng không ghi trong tài liệu chỉ dùng khi không còn đường chính thức**, và chủ dự án đã biết rủi ro. README ghi nó đã chạy ở bản nào, chưa thử ở bản nào, và rủi ro khi duyệt app. Link không mở được thì pack trả lỗi ngay để game báo người chơi.
10. **Một cách làm cho mọi bản hệ điều hành**, không rẽ nhánh cho bản mới, trừ khi hãng bắt buộc.
11. **Bấm một lần là tới đúng chỗ.** Pack không chen cửa sổ của mình vào trước màn của hãng khi cửa sổ đó chỉ lặp lại thứ màn kia đã có, và không đưa người chơi tới trang mà họ phải lùi ra mới tìm được chỗ cần. Ngoại lệ: việc mà người chơi phải tự làm trong cài đặt của máy, như đăng xuất Play Games, thì pack hiện hộp thoại của máy chỉ đường trước, bằng đúng chữ của hãng. Game không phải viết thêm hướng dẫn.
12. **Không làm nút chỉ giống như có tác dụng.** Muốn biết nút có thật hay không thì hỏi: máy có giữ trạng thái đó riêng cho từng game không? Android giữ đăng nhập của từng game, nên game chỉ quên người chơi là đăng xuất giả; pack phải đưa họ tới màn của Google. iOS chỉ có một người chơi cho cả máy và không giữ gì theo game, nên pack thôi hỏi Game Center và nhớ điều đó qua các lần mở là đăng xuất thật.

## Người chơi rời game và quay lại

1. **Pack mở màn ngoài thì đánh dấu trước khi mở**, bằng `using var leave = PlannedLeave.Begin();`, và giữ dấu tới khi người chơi về. Nhờ dấu này pack Ads không coi lần quay lại là một lượt vào game mới. Đánh dấu sau khi đã gọi hàm mở là sai thứ tự.
2. **Màn không báo lúc đóng thì mở qua pack Platform**: `OpenWebPageAsync`, `OpenStorePageAsync`, hoặc `LeaveAsync` cho màn do code khác mở. Platform tự đánh dấu và tự biết lúc người chơi về.
3. **Cần biết người chơi có thật sự rời game không thì nghe `PlatformSdk.ObservePlayer`.** Pause và focus của Unity không phân biệt được rời game với một màn mở đè lên, và focus còn mất khi người chơi kéo thanh thông báo. Pack vẫn dùng pause được cho việc làm thừa một lần không sao, như lưu dữ liệu.

## Bản giả lập trong Editor

Pack có bản giả lập (stand-in) cho mọi màn của hệ điều hành hay store mà nó mở, để người làm game thấy đúng thứ người chơi sẽ thấy khi bấm Play. Ghi log hoặc hiện một hộp chữ mô tả là chưa đạt.

Mọi màn hệ thống giả lập vẽ theo cùng một đời máy: iOS 26 trở lên, và Android đang phổ biến nhất trên máy thật mà mình có. Hộp thoại xin quyền và hộp thoại của app trên iOS là cùng một thẻ nên dùng chung một chỗ vẽ. Ảnh chụp từ máy đời cũ chỉ dùng để lấy câu chữ và thứ tự nút, vì trộn hai đời máy thì người làm game không biết người chơi sẽ thấy cái nào.

1. **Đúng nền tảng đang target**: Active Build Target là iOS thì vẽ kiểu iOS, Android thì vẽ kiểu Android.
2. **Đúng sáng/tối của Editor.** Đổi target hoặc theme lúc màn đang mở thì màn vẽ lại theo.
3. **Vẽ theo mẫu thật.** Tác giả chụp màn thật đủ từng trạng thái (chưa chọn, đã chọn, đã gửi), cả sáng lẫn tối, rồi mới vẽ. Chỉ dùng ảnh trong tài liệu của hãng khi không chụp được, và ghi rõ trong PR. Ảnh trong tài liệu thường là đời giao diện cũ: khi nó khác ảnh máy thật thì theo máy thật. Ví dụ Google Play hiện dùng nút bo tròn màu xanh dương, còn các trang của Play Games vẫn màu xanh lá, nên hai màu này là hai giá trị riêng trong `PlatformLook`.
4. **Bấm được như thật** và trả về đúng kết quả máy thật trả về; mở đóng mượt, vừa cả màn dọc lẫn ngang.
5. **Nút của dev đặt ở đâu thì phân tích từng nút**: ai bấm, bấm lúc nào, có cần nhìn màn game lúc bấm không, trang settings hay pack Debug đã có chỗ hợp hơn chưa. Bảng riêng trong màn game vẫn dùng được khi hai chỗ kia không đáp ứng; tác giả ghi lý do trong PR. Ví dụ: bảng của Auth, Friends và Leaderboard được bỏ vì mọi nút của nó hợp với trang settings hoặc pack Debug hơn, còn bảng thì che màn game.

### Editor đóng vai nền tảng

Nhiều việc xảy ra ở phía nền tảng, ngoài game: người chơi huỷ gói đăng ký trong store, được hoàn tiền, tắt thông báo hay quyền theo dõi trong Cài đặt máy, đăng xuất Game Center, store có bản mới. Trong Editor không có những chỗ đó, nên **trang settings của pack có nút làm thay**.

1. Tác giả liệt kê mọi thay đổi mà nền tảng có thể gây ra cho pack, mỗi thay đổi một nút hoặc một lựa chọn trong mục giả lập của trang settings.
2. Bấm nút thì pack phản ứng qua **đúng đường của máy thật** (cùng callback, cùng lúc quay lại game), không sửa thẳng kết quả.
3. Mọi dữ liệu giả lập, từ quyền đã cấp, đồ đã mua, tài khoản đến lựa chọn thử như "giả lỗi", nằm trong `UserSettings/RiseOn/` của project: riêng cho từng người, riêng cho từng project, không lên Git, không vào bản build. Vài giá trị lẻ thì dùng `EditorDevice` của Core; cả một bảng dữ liệu thì dùng `ScriptableSingleton` với `[FilePath("UserSettings/RiseOn/…", FilePathAttribute.Location.ProjectFolder)]`. Không dùng `PlayerPrefs` (đi theo tên game, và mất khi xoá dữ liệu game), `EditorPrefs` (chung cho mọi project trên máy) hay `Library` (dev hay xoá).
4. Máy chỉ hỏi quyền một lần thì Editor cũng chỉ hỏi một lần. Hỏi quyền bằng `PermissionStandIn` của pack Platform, không tự vẽ.
5. Lệnh CLI làm được mọi thứ nút làm được.
6. Cả project chỉ có **một máy giả lập**: nền tảng của nó là Active Build Target, tài khoản của nó nằm ở pack Auth. Pack khác đọc theo, không có lựa chọn riêng. Stand-in và trang settings sửa cùng một dữ liệu.

Reviewer xem ảnh chụp đủ iOS/Android và sáng/tối, đặt cạnh ảnh mẫu. Ảnh chụp trên một game có hình phía sau, trong dự án URP không gian màu Linear, với cả Direct3D 11 và 12: nền trống che mất lỗi game bị đen hoặc lật ngược. Chụp ở lần Play thứ hai với domain reload tắt, và chụp thêm một ảnh sau khi màn giả lập đã đóng.

## Khi game đang chạy không theo kịp thay đổi

Có thay đổi mà game đang chạy không thể tự theo, chủ yếu là người chơi đổi sang tài khoản khác nên phải dùng dữ liệu khác. Pack không cố dựng lại game từ bên trong: biến static, scene, SDK của hãng đều còn giữ dữ liệu cũ. Pack gọi `PlatformSdk.RestartAppAsync`:

| | Android | iOS |
|---|---|---|
| Popup một nút, không bấm thì không chơi tiếp | Khởi động lại | Đóng game, vì iOS không cho app tự mở lại |

1. Chỉ hiện khi khởi động lại chắc chắn có tác dụng. Chưa đọc được dữ liệu của tài khoản mới thì chưa hiện.
2. Lưu dữ liệu đang chơi sau khi người chơi bấm nút, rồi mới đóng game. Lúc popup còn hiện, game phía sau vẫn có thể lưu thêm.
3. Đăng xuất, hay đăng nhập lại đúng tài khoản cũ, không làm game khởi động lại.
4. Người làm game tắt được trong settings của pack để tự xử lý trong game.
5. iOS: đóng xong thì hiện một thông báo, chạm vào là game mở lại. Chỉ người chơi đã cho phép thông báo mới thấy, và không xin quyền ở bước này. Vì vậy popup vẫn phải tự nói đủ: đóng game rồi mở lại.

## Phần nào thuộc pack Platform

`com.riseon.platform` giữ những gì các pack cùng cần ở hệ điều hành, có giao diện hay không: hộp thoại, trang web và trang store mở trong game, lúc người chơi rời game và quay lại, sáng/tối, khung chứa stand-in. Một việc vào Platform khi đủ hai điều kiện: là chức năng của hệ điều hành, không dính nghiệp vụ của pack; và có từ hai pack cần. Pack giữ nghiệp vụ của nó: mở cái gì, lúc nào, và nội dung riêng như thẻ chấm sao hay màn thanh toán.

`PlannedLeave` nằm ở Core vì nhiều pack cần đánh dấu mà không cần Platform. Nó chỉ giữ dấu, không tự đoán người chơi đi hay về.

Trước khi viết phần native mới, tác giả tìm trong Platform và các pack khác xem đã có chưa.
