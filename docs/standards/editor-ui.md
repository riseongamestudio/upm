# Editor UI — revision 2

Tác giả và reviewer trang Project Settings, Inspector và tool Editor áp checklist này cho người dùng là developer. Người viết pack cân nhắc Project Settings > RiseOn > <Pack> và menu RiseOn/<Pack> cho setup/validate/sync; tác động tới dịch vụ cần nút rõ ràng và quyền phù hợp.

- Đặt điều quan trọng, hay chỉnh lên trước; mục hiếm dùng thu gọn. Không lộ Script hay dùng tên field kỹ thuật làm tiêu đề. Tự đọc cấu hình pack khác khi có nguồn thật, không yêu cầu nhập trùng.
- Dùng Utils: SettingsSection, SectionRows, ChoiceFieldUtils, ChoiceSearchWindow, IconButton, HelpBoxUtils. Mỗi section một viền; không khung lồng bọc một phần tử, không field lạc nhóm. Nội dung tự có khung dùng padded:false; mọi TabGroup liên quan dùng Paddingless.
- Đưa mọi lỗi/cảnh báo lên đầu trang, có nút tới chỗ sửa; lỗi của mục con cũng ở đầu. Chọn giá trị dùng ChoiceSearchWindow, không popup mặc định/GenericMenu/hộp thoại hệ điều hành. DisplayDialog được dùng cho xác nhận có/không.
- Vẽ control trên bar trước khi đọc Open/fade. Dùng SectionRows.MarkFirstRow để hàng khi mở/đóng thẳng pixel. Mọi foldout Alt+click lan con, kể cả SessionState/tự vẽ. Mục đang tắt vẫn fold/edit nếu control còn có tác dụng; ẩn control vô tác dụng. Field phụ thuộc thụt dưới toggle/enum.
- Chỉnh asset ghi trực tiếp, Ctrl+Z đúng; trang đang mở gọi DeferredSave.Request mỗi draw để Undo/Redo xuống đĩa, AssetFindUtils.Paths có cache. Trang đã đóng thì Undo/Redo theo Unity: object dirty, lưu khi Save Project/build/thoát; pack không dựng registry/handler/static giữ asset để lưu hộ sau khi trang đóng. Không save/find asset trên mỗi draw/phím.
- List dùng thanh chung, +/- trên bar, không chrome Odin/ReorderableList dư. Item mới giữ cùng kiểu; + chỉ liệt kê thứ còn thiếu. Xóa mục đang dùng hỏi xác nhận và liệt kê ảnh hưởng. Kéo thả có animation, một Undo cho cả thao tác. Chip lặp lại cùng kích thước, empty list bố cục đúng.
- Layout dùng point nguyên; snap pixel lúc vẽ. Group wrap có margin dọc phù hợp. Rect đã indent dùng GUI.Label/Toggle hoặc indentLevel=0 để không indent hai lần. IconButton căn tâm, nét SDF rõ; bo góc theo Unity token radius 3.
- Hover dùng token Unity `--unity-colors-highlight-background-hover`/overlay có nguồn, trắng 15/255 dark và đen light; nền sọc theo Odin. Reviewer ưu tiên spec này khi gặp hướng dẫn hover nền đặc khác revision.
- Popup cách field standardVerticalSpacing, animation mở/đóng kể cả bấm lại. Menu/nút không hậu tố `...` hay `…`; ellipsis cắt label trên UI hẹp vẫn được. Tick/radio phải nói rõ đang chọn gì; icon platform chỉ dùng khi Android/iOS là cặp cạnh nhau. File/asset vẽ object field: icon+tên, click ping, double-click mở, không picker giả.
- Ở 300–360px không ẩn field/label theo ngưỡng width: label ellipsis, field co được; giữ thông tin nhận diện. Reviewer chụp thêm khoảng 700px để so.

Reviewer lưu ảnh gốc, DPI/theme/Unity version, đo cột/padding và open-close. Thử dark/light, DPI hỗ trợ, empty list, +/-/drag/Undo, popup open/close/outside click, gõ và trạng thái lỗi. Nếu chưa chụp/thao tác thì báo chỉ soát tĩnh. Lint và CompilePlayerScripts không xác nhận UX.

## Dòng trạng thái hay ô bật tắt

Pack tự làm việc gì thì trang settings có một dòng nói việc đó đang được làm, để dev biết mà không phải tự làm lại. Ô bật tắt là chuyện khác: chỉ thêm khi nêu được một trường hợp thật mà game cần tắt, và ghi trường hợp đó trong tooltip.

| Việc pack tự làm | Trang settings | Vì sao |
|---|---|---|
| Gửi symbol Android của Crashlytics | Ô bật tắt, mặc định bật, kèm kết quả lần gửi gần nhất | Máy build có thể không có mạng, hoặc pipeline đã tự gửi |
| Crashlytics theo Consent | Dòng trạng thái | Tắt đi là trái điều khoản của Google |
| Gửi symbol iOS | Dòng trạng thái | Plugin của Google làm trong Xcode, pack không can thiệp |

Dòng của một tính năng chỉ chạy khi có pack khác thì chỉ hiện khi pack đó đã cài.

## Nhắc dev lúc nào

Người viết pack chọn chỗ nhắc theo việc dev làm được gì ngay lúc đó:

- Lời nhắc có thể để sau, như pack có bản mới: một cửa sổ không chặn, mỗi lần mở Editor hiện một lần, có nút làm ngay, để sau và bỏ qua phiên bản đó. Lúc build chỉ ghi một dòng cảnh báo vào Console, vì lúc đó dev cần bản build và sẽ bấm bỏ qua theo phản xạ.
- Việc không làm thì bản build hỏng: chặn build bằng lỗi có đường dẫn tới chỗ sửa.
- Việc phải làm trong Console của nền tảng mà không API nào kiểm được: theo mục 6 của [platform.md](platform.md).
- Lời nhắc nào cũng tắt được trên trang settings và bằng CLI, mặc định bật, lưu trong project để cả team dùng chung.

## Kiểm UI Editor tự động

Người chạy test/tool nền không để bất kỳ cửa sổ nào xuất hiện trên desktop người dùng, kể cả Unity có đồ họa, EditorWindow, picker native và Prefab Stage. Đặt cửa sổ ra ngoài màn hình bằng tọa độ lớn/âm không đạt: khi mở vẫn có thể kích hoạt, giành focus chuột/bàn phím; Windows có thể kéo picker native về màn hình.

- Mặc định chạy Unity với `-batchmode -nographics`.
- Khi cần GPU nhưng không cần cửa sổ, dùng `-batchmode -force-d3d11` và không mở EditorWindow.
- Khi bắt buộc cần cửa sổ thật, chạy qua [hiddendesk](../../tools/hiddendesk/README.md) trên desktop Win32 riêng: `CreateDesktop`, `STARTUPINFO.lpDesktop=WinSta0\<tên>`, không gọi `SwitchDesktop`.
- Test cần focus dùng `EditorWindow.Focus()`/`SendEvent`, không dựa vào focus hệ điều hành.

Người chạy báo mục chưa thực hiện được theo các cách trên là “chưa đo được”; không mở cửa sổ trên desktop người dùng để đo. Reviewer chỉ chấp nhận bằng chứng UI khi lượt chạy tuân thủ quy tắc này.
