# Bảo trì network quảng cáo

Lead làm việc này khi được yêu cầu, khoảng mỗi năm một lần. Kết quả là một bộ phiên bản mới nhất build được trên cả Android và iOS, dùng cho ProjectTemplate. Game lấy đúng bộ này.

## Bộ đang dùng

Kiểm ngày 25/12/2026 bằng bản build Android (APK arm64) và iOS (Xcode 27.2, build và liên kết xong) trên Unity 6000.7.0f1. Bản build không chứng minh mạng trả quảng cáo: từng game mở debugger của AdMob và MAX để kiểm.

| Package | Version |
|---|---|
| `com.google.ads.mobile` | 11.8.0 |
| `com.google.ads.mobile.mediation.metaaudiencenetwork` | 3.20.3 |
| `com.google.ads.mobile.mediation.mintegral` | 2.4.0 |
| `com.google.ads.mobile.mediation.pangle` | 7.4.0 |
| `com.applovin.mediation.ads` | 9.7.1 |
| `com.google.external-dependency-manager` | 1.2.190 |

Adapter của MAX, tên đầy đủ là `com.applovin.mediation.adapters.<tên>.<android hoặc ios>`:

| Network | Tên | Android | iOS |
|---|---|---|---|
| BidMachine | `bidmachine` | 3080100.0.0 | 308030000.0.0 |
| BigoAds | `bigoads` | 6030000.0.0 | 6020000.0.0 |
| Pangle | `bytedance` | 805000400.0.0 | 805000500.0.0 |
| Meta | `facebook` | 6220100.0.0 | 6220100.0.0 |
| DT Exchange | `fyber` | 8050200.0.0 | 8050400.0.0 |
| Google AdMob | `google` | 25060000.0.0 | 13130000.0.0 |
| Google Ad Manager | `googleadmanager` | 25060000.0.0 | 13130000.0.0 |
| InMobi | `inmobi` | 11060000.0.0 | 11060000.0.0 |
| ironSource | `ironsource` | 908000000.0.0 | 908000000.0.0 |
| Mintegral | `mintegral` | 17024100.0.0 | 802000000.0.0 |
| Moloco | `moloco` | 4160000.0.0 | 4130100.0.0 |
| Unity Ads | `unityads` | 4220000.0.0 | 4220000.0.0 |
| Liftoff | `vungle` | 7080100.0.0 | 7080100.0.0 |
| Yandex | `yandex` | 8060000.0.0 | 8070100.0.0 |

Pangle iOS không phải bản mới nhất: MAX đã có 805000600.0.0 nhưng AdMob mới tới SDK 8.5.0.5.

## Cách làm

1. Clone ProjectTemplate vào một thư mục tạm. Chép `tools/ad-networks/NetTrial.cs.txt` thành `Assets/_NetTrial/Editor/NetTrial.cs`, tạo scene `Assets/_NetTrial/Trial.unity`.
2. Lấy bản mới nhất: `python tools/ad-networks/latest.py <project>/Packages/manifest.json --write`. Dòng có dấu `*` là gói đổi bản.
3. Build bằng Unity batchmode: `-buildTarget Android -executeMethod NetTrial.Android`, rồi `-buildTarget iOS -executeMethod NetTrial.IOS`. Bản build vào `Builds/`, kết quả nằm ở các dòng `NETTRIAL` trong log.
4. Build bản iOS trên Mac: `bash tools/ad-networks/mac_build.sh <thư mục Xcode>`.
5. Gói nào xung đột thì hạ gói đó xuống bản gần nhất hợp nhau, rồi build lại.
6. Cập nhật bảng trên và ProjectTemplate, xoá thư mục tạm trên máy và trên Mac.

## Chỗ hay hỏng

| Dấu hiệu | Lý do và cách sửa |
|---|---|
| iOS: `Dependencies could not be resolved`, hai gói `depends on` hai bản khác nhau của một SDK | Mỗi app chỉ chứa một bản SDK, mà gói iOS của AdMob và MAX đều đòi đúng một bản. Network có ở cả hai bên (Meta, Mintegral, Pangle) phải trùng bản SDK |
| iOS: `failed downloading ... 503` | Máy chủ của network quá tải. Script tự thử lại ba lần, sau đó chạy lại |
| Android: `Detected outdated SDK Cmdline-Tools` | Unity đang trỏ vào SDK của bản Unity khác. `NetTrial` tạm trỏ vào SDK đi kèm rồi trả lại |
| `AppLovin MAX runs its own consent flow` | `consentFlowEnabled` trong `ProjectSettings/AppLovinInternalSettings.json` phải là `false`, vì Consent của pack đã hỏi |
