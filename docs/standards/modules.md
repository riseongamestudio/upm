# Module tùy chọn và pack mở rộng

Tác giả và reviewer dùng quy ước này để chọn ranh giới phần mở rộng của một pack chính.

## Module trong pack chính

Tác giả đặt phần mở rộng thành module trong pack chính khi đủ cả ba điều kiện:

1. Điều kiện bật chỉ là có một pack RiseOn khác; có pack đó đồng nghĩa với muốn dùng tính năng.
2. Module không làm gì khi chưa được cấu hình.
3. Module không kéo thêm SDK bên thứ ba hoặc native.

Tác giả tạo asmdef riêng trong pack chính, tham chiếu assembly của pack kia. Asmdef dùng `versionDefines` theo package ID, dải major được hỗ trợ và `defineConstraints` tương ứng. Tác giả không khai pack kia trong `package.json` của pack chính. Validator báo `E_OPTIONAL_DEPENDENCY` khi một dependency RiseOn cũng là điều kiện bật module qua `versionDefines` và `defineConstraints`.

Tác giả khai trong `package.json` mọi package mà code ngoài test biên dịch vào, kể cả package có sẵn trong template của Unity như `com.unity.ugui` và `com.unity.nuget.newtonsoft-json`. Validator báo `E_DEP_UNDECLARED` khi thiếu; package tùy chọn thì khai qua `versionDefines` của asmdef.

Tác giả cho module cắm vào điểm mở rộng của pack chính; lõi không rải `#if` để biết từng module. Field cấu hình module nằm trong settings asset của pack chính và dùng kiểu do pack chính sở hữu, để gỡ hoặc cài lại pack kia không mất cấu hình.

Người dùng luôn thấy mục cấu hình module trên trang settings của pack chính, cạnh các setting liên quan; module không có trang riêng. Khi thiếu pack kia, mục này mờ, ghi rõ package và version cần có, kèm nút Install theo mẫu `PackAdapters` của Utils, như Ads với mediation. Khi pack kia sai major, trang báo cảnh báo trong Issues; module không tắt lặng lẽ. Tác giả chạy CI compile và test cả khi có lẫn khi không có pack kia.

Tác giả tham khảo `Debug/Runtime/Tools/InputChecks/RiseOn.Debug.InputChecks.asmdef` cho `versionDefines`, `Ads/Core/Editor/MediationListDrawer.cs` và `Utils/Core/Editor/Utils/PackAdapters.cs` cho giao diện cài pack.

## Pack riêng

Tác giả tạo pack riêng nếu phần mở rộng thiếu bất kỳ điều kiện nào trong ba điều kiện trên. Quan hệ với pack chính tùy vai trò:

- Pack chính cần nhà cung cấp mới làm được nhiệm vụ của nó, như Ads cần mediation hoặc Analytics cần provider: trang settings của pack chính liệt kê các pack nhà cung cấp qua `PackAdapters`, có Install, Update và Uninstall.
- Pack chính hoạt động đầy đủ một mình, như Data với Data.Cloud hoặc Achievement với Achievement.Cloud: pack chính không chứa tên, gợi ý cài hay tham chiếu đến pack mở rộng. Pack mở rộng có trang settings riêng.

Reviewer kiểm cả manifest, assembly, code, settings và README của package lõi. README gốc monorepo vẫn liệt kê các package có trong repo. Lint chỉ kiểm được một phần ranh giới này; review và compile/test hai cấu hình vẫn bắt buộc.

## Bọc SDK bên thứ ba có thể lỗi lúc boot

Tác giả tạo một pack riêng để bọc khi có pack RiseOn dùng một SDK bên ngoài mà SDK đó phải khởi động lúc boot và có thể lỗi. Pack bọc giữ bước boot, xử lý lỗi bằng câu chữ của chính nó, và các pack dùng SDK đó phụ thuộc vào nó. Ví dụ: `com.riseon.firebase`.

Tác giả không đặt bước như vậy trong Bootstrap. Bootstrap chỉ là khung chạy các bước; ở đó không ai chịu trách nhiệm cho lỗi, nên người chơi chỉ thấy một câu chung chung.

## Tên pack

Tác giả đặt tên pack ở số ít, như `com.riseon.notification`. Hai ngoại lệ là `ads` và `analytics`, vì đó là cách gọi quen thuộc.
