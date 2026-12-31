# Giao diện pack hiện cho người chơi

Tác giả đọc trang này trước khi vẽ bất kỳ popup hay màn nào của pack mà người chơi nhìn thấy. Reviewer đối chiếu từng mục trước khi phát hành.

1. **Đúng nền tảng.** Giao diện có sẵn giống hộp thoại của iOS trên iOS và của Android trên Android: góc bo, cỡ chữ, vị trí và kiểu nút. Dùng được hộp thoại thật của hệ điều hành thì dùng. Trên Android, hộp thoại thật vẫn phải được chỉnh theme: nhiều hãng để nguyên góc vuông và nút viết hoa của Android cũ. `PlatformSdk.ShowAlertAsync` đã làm sẵn việc này, nên pack gọi nó, không tự tạo `AlertDialog`. Xem ảnh trên một máy ngoài Pixel trước khi phát hành.
2. **Đúng sáng/tối của máy.** Máy đổi lúc màn đang mở thì màn đổi theo. Pack đọc `PlatformSdk.IsIOS` và `PlatformSdk.IsDark`, không tự hỏi hệ điều hành.
3. **Trong Editor** theo build target đang chọn và theme của Editor.
4. **Màn có nút dùng UI Toolkit**, kể cả prefab riêng của game, để không phụ thuộc EventSystem của game.
5. **Giao diện riêng của game** chọn trong trang setting, đáp ứng mọi lựa chọn như giao diện có sẵn, và nhận class nền tảng, sáng/tối để tự đổi theo.
6. Màn hiện ra và mất đi có chuyển động ngắn. Vùng bấm từ 44 point. Nội dung tránh tai thỏ. Chữ dài thì xuống dòng, không bị cắt.
7. Trước khi phát hành, tác giả xem ảnh đủ bốn kiểu: iOS sáng, iOS tối, Android sáng, Android tối, cả dọc lẫn ngang.

8. **Mở link cho người chơi** (trang chính sách, trang của quảng cáo, trang store) bằng `PlatformSdk.OpenWebPageAsync` hoặc `OpenStorePageAsync`, không gọi `Application.OpenURL`: trang hiện đè lên game, cả trong Editor. `Application.OpenURL` chỉ dành cho nút của dev trong trang setting và cho việc mở app khác.

## Kiểu riêng trên Android

Mục này chỉ áp dụng cho hộp thoại và màn do pack RiseOn tự vẽ. Màn của hệ điều hành, Google Play, Play Games hay form UMP không theo kiểu này: bản giả trong Editor vẽ theo ảnh chụp màn thật, và tác giả đặt ảnh bản giả cạnh ảnh thật để so trước khi phát hành.

Mọi máy Android dùng chung một kiểu Material 3 Expressive, không theo kiểu của từng hãng. Pack lấy màu từ `PlatformSdk.Colors` và dựng thẻ, chữ, nút bằng `PlatformDialogStyle`; không tự khai bảng màu.

- **Thẻ:** giữa màn, rộng 280–560 dp, cách mép ít nhất 24 dp, góc 28 dp, đệm 24 dp.
- **Chữ:** tiêu đề 24 sp, thân 14 sp, font sans-serif của máy. Nội dung dài thì cuộn, nút luôn đứng yên.
- **Nút:** hình viên thuốc cao 40 dp trong vùng bấm 48 dp, giữ nguyên hoa thường. Nút chính dùng màu chính, nút phụ nền nhạt, nút xoá hoặc phá huỷ màu đỏ. Không đủ chỗ thì xếp dọc, nút chính trên cùng, huỷ dưới cùng.
- iOS giữ nguyên kiểu của iOS.

## Thứ tự lớp

Lớp dưới không bao giờ được đặt số lấn lên lớp trên. Trang setting cho đổi số thì chặn đúng khoảng của lớp đó.

| Lớp | Sorting order |
|---|---|
| Game | dưới 10000 |
| Màn tải lúc khởi động | 10000 |
| Popup ad break | 19000 |
| Bảng debug quảng cáo | 20000–29999 |
| Quảng cáo giả trong Editor | 30000–30999 |
| Hộp thoại Consent | 31000 |
| Màn hình của hệ điều hành: hộp thoại, trang web, trang store | 32000 |
