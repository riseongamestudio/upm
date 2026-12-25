# Quảng cáo

Tác giả và reviewer dùng quy ước này khi sửa pack Ads, Consent hay bước khởi động cần mạng.

## Không có mạng thì không vào game

1. Người chơi không có mạng không vào được game: game sống bằng quảng cáo. Đây là mặc định của pack, game không phải đặt gì.
2. Bước nào cần mạng mà SDK của nó không báo lỗi khi mất mạng (SDK quảng cáo vẫn khởi động bình thường) thì bước đó tự kiểm mạng trước.
3. Bước thất bại vì mất mạng trả `BootFailure` với `offline: true`. Popup chỉ có Retry, không có Continue, dù thất bại bao nhiêu lần. Lỗi khác (cài đặt sai, SDK hỏng) vẫn có Continue từ lần thứ ba, vì người chơi không sửa được.
4. Popup nói rõ là mất mạng. Không làm popup riêng cho từng pack.

## Báo trước quảng cáo (ad break)

1. Ad break là phần mở rộng của interstitial (cả native) và rewarded interstitial, không phải format mới. Game gọi hàm hiện quảng cáo như cũ và truyền thêm `AdBreakOptions`.
2. Các format khác không có: rewarded thì người chơi đã tự bấm, app open không cắt ngang lúc chơi, end card đi liền sau quảng cáo khác, banner/MRec/collapsible không chiếm màn hình.
3. Interstitial không có nút từ chối và không kèm phần thưởng. Rewarded interstitial luôn có nút từ chối, và lời gọi phải nói người chơi nhận được gì ([Google yêu cầu](https://developers.google.com/admob/unity/rewarded-interstitial)).
4. Cách mở quảng cáo chọn được cho từng loại: đếm ngược rồi tự mở (mặc định), hoặc người chơi bấm nút.
5. Trang setting giữ giá trị mặc định, lời gọi ghi đè được. Popup của pack và popup của game đều đáp ứng mọi lựa chọn của lời gọi; popup của game thiếu phần nào thì trang báo đỏ và build dừng.
6. Popup chỉ hiện khi quảng cáo đã sẵn sàng. Game dừng và banner ẩn từ lúc popup hiện tới khi quảng cáo đóng.
