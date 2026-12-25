# Giao diện pack hiện cho người chơi

Tác giả đọc trang này trước khi vẽ bất kỳ popup hay màn nào của pack mà người chơi nhìn thấy. Reviewer đối chiếu từng mục trước khi phát hành.

1. **Đúng nền tảng.** Giao diện có sẵn giống hộp thoại của iOS trên iOS và của Android trên Android: góc bo, cỡ chữ, vị trí và kiểu nút. Dùng được hộp thoại thật của hệ điều hành thì dùng.
2. **Đúng sáng/tối của máy.** Máy đổi lúc màn đang mở thì màn đổi theo. Pack đọc `PlatformSdk.IsIOS` và `PlatformSdk.IsDark`, không tự hỏi hệ điều hành.
3. **Trong Editor** theo build target đang chọn và theme của Editor.
4. **Màn có nút dùng UI Toolkit**, kể cả prefab riêng của game, để không phụ thuộc EventSystem của game.
5. **Giao diện riêng của game** chọn trong trang setting, đáp ứng mọi lựa chọn như giao diện có sẵn, và nhận class nền tảng, sáng/tối để tự đổi theo.
6. Màn hiện ra và mất đi có chuyển động ngắn. Vùng bấm từ 44 point. Nội dung tránh tai thỏ. Chữ dài thì xuống dòng, không bị cắt.
7. Trước khi phát hành, tác giả xem ảnh đủ bốn kiểu: iOS sáng, iOS tối, Android sáng, Android tối, cả dọc lẫn ngang.
