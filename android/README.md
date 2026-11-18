# Nikon Tether cho Android

Chụp bằng Nikon Z5II, ảnh JPEG tự gửi qua Wi-Fi về điện thoại Android, đủ độ phân giải, và hiện trong album **NikonTether** của Thư viện ảnh (Google Photos, Gallery). Không cần cáp, không cần máy tính.

Máy ảnh dùng FTP client có sẵn (Auto upload). App chạy một FTP server trên điện thoại, nhận từng ảnh rồi lưu vào `Pictures/NikonTether`.

Trạng thái kiểm thử: đã chạy trên emulator Android 17 (API 37), Android 16 (API 36) và Android 10 (API 29) với giả lập máy ảnh (Python ftplib, PASV). **Chưa thử với máy ảnh thật** và **chưa thử trên điện thoại thật**. Bản này chưa có trình xem ảnh trong app (để giai đoạn sau), ảnh xem bằng app Thư viện ảnh của điện thoại.

## Build

Cần Android SDK (platform 37, build-tools 36) và JDK 17 trở lên. JDK đi kèm Android Studio dùng được.

macOS:

```bash
cd android
echo "sdk.dir=$HOME/Library/Android/sdk" > local.properties
export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
./gradlew assembleDebug
```

File APK nằm ở `android/app/build/outputs/apk/debug/app-debug.apk`. `local.properties` chỉ dùng trên máy bạn và không được commit.

## Cài lên điện thoại

Cách 1, qua cáp USB (bật USB debugging trong Developer options):

```bash
~/Library/Android/sdk/platform-tools/adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```

Cách 2, không cần máy tính khi cài: chép `app-debug.apk` sang điện thoại, mở file, cho phép cài app từ nguồn này khi Android hỏi.

## Dùng app

1. Mở **Nikon Tether**. Lần đầu app xin các quyền sau:
   - Thiết bị ở gần (Android 17 trở lên, hộp thoại "Cho phép Nikon Tether tìm, kết nối và xác định vị trí tương đối của các thiết bị ở gần?"): bắt buộc. Thiếu quyền này, Android chặn mọi kết nối từ máy ảnh tới app. App vẫn bấm **Bắt đầu** được nhưng máy ảnh không kết nối được, và màn hình hiện dòng chữ đỏ nhắc cấp quyền. Đã lỡ từ chối thì vào Cài đặt > Ứng dụng > Nikon Tether > Quyền > Thiết bị ở gần, chọn Cho phép. Không cần bấm Dừng rồi Bắt đầu lại.
   - Thông báo: để hiện thông báo "Đang nhận ảnh" trong lúc chạy. Từ chối thì app vẫn nhận và lưu ảnh.
   - Ảnh: để kiểm tra trùng tên với mọi ảnh trong album. Từ chối thì app vẫn lưu ảnh, nhưng chỉ tránh trùng tên với ảnh do chính app lưu.
2. Bấm **Bắt đầu**. Thông báo "Đang nhận ảnh qua FTP, cổng 2121" hiện và ở đó cho tới khi bấm **Dừng** (trong app hoặc ngay trên thông báo).
3. Nhập vào máy ảnh các giá trị trong mục **Nhập vào máy ảnh** (xem phần dưới).

Mật khẩu là 8 chữ số ngẫu nhiên, tạo một lần lúc mở app lần đầu và giữ nguyên sau đó, nên profile trong máy ảnh vẫn dùng được sau mỗi lần khởi động lại.

Màn hình hiện số ảnh đã nhận và tên ảnh mới nhất trong lần chạy hiện tại.

## Thiết lập máy ảnh Z5II

Menu thực tế có thể khác nhẹ tùy phiên bản firmware, hãy đối chiếu với sách hướng dẫn của Nikon.

1. Network menu > Connect to FTP server > Network settings > Create profile.
2. Chọn kiểu kết nối (xem ba cách bên dưới).
3. Nhập thông tin FTP server:
   - Server type: FTP
   - Address: địa chỉ app hiện, chọn địa chỉ thuộc mạng mà máy ảnh đang dùng
   - Port: 2121
   - Anonymous login: tắt
   - User / Password: `nikon` / mật khẩu app hiện
   - PASV mode: ON
   - Destination folder: `/`
4. Lưu profile rồi kết nối. Chờ máy ảnh báo kết nối FTP thành công.
5. Options > Auto upload: ON.
6. Options > Upload RAW + JPEG as: JPEG only.

Ba cách nối máy ảnh với điện thoại:

- **Điện thoại vào Wi-Fi của máy ảnh** (máy ảnh ở chế độ Access point). Trên điện thoại, nối Wi-Fi vào SSID của máy ảnh. Địa chỉ cần nhập là dòng ghi **Wi-Fi (wlan0)**. Xem thêm mục Wi-Fi không có Internet bên dưới.
- **Máy ảnh vào điểm phát Wi-Fi của điện thoại.** Bật điểm phát Wi-Fi (hotspot) trên điện thoại, cho máy ảnh nối vào. Địa chỉ cần nhập là dòng ghi **Điểm phát Wi-Fi hoặc chia sẻ mạng**. Dòng này có thể hiện sau vài giây kể từ lúc bật điểm phát.
- **Cả hai cùng nối một router Wi-Fi.** Địa chỉ cần nhập là dòng ghi **Wi-Fi**, thường dạng `192.168.x.x`.

Dòng **Dữ liệu di động** là mạng 4G/5G, máy ảnh không tới được địa chỉ đó.

## Quy tắc lưu ảnh

- Ảnh vào album `Pictures/NikonTether`. Trùng tên không bao giờ ghi đè. Ảnh sau được đổi thành `DSC_0001-1.JPG`, `DSC_0001-2.JPG`... (giống bản PC).
- Mỗi ảnh được ghi vào bộ nhớ riêng của app trước. Chỉ file JPEG nguyên vẹn (kết thúc bằng dấu `FFD9`) mới vào album, nên ảnh tải dở vì mất sóng không bao giờ hiện trong Thư viện ảnh. File tạm luôn bị xóa.
- File có đuôi khác JPEG (NEF, HEIF...) bị bỏ. Máy ảnh vẫn nhận mã 226 để không gửi lại mãi. File `.JPG` tải dở, hỏng, hoặc không lưu được thì máy ảnh nhận mã 451 và có thể gửi lại.

## Giữ app chạy suốt buổi chụp

App chạy dưới dạng foreground service kèm thông báo cố định và giữ CPU thức khi tắt màn hình (Android 13 trở xuống giữ cả Wi-Fi ở chế độ hiệu năng cao). Một số hãng (Xiaomi, Samsung, Oppo, Vivo...) vẫn có thể tắt app chạy nền để tiết kiệm pin. Trước buổi chụp:

- Settings > Apps > Nikon Tether > Battery: chọn **Unrestricted** (hoặc "Không hạn chế", "Không tối ưu hóa").
- Samsung: Settings > Battery > Background usage limits, thêm Nikon Tether vào **Never sleeping apps**.
- Xiaomi: bật **Autostart** cho Nikon Tether và chọn Battery saver: **No restrictions**.

Nếu thông báo "Đang nhận ảnh" biến mất thì server đã dừng. Mở app và bấm **Bắt đầu** lại.

## Wi-Fi không có Internet

Khi điện thoại nối vào Wi-Fi của máy ảnh, Android thấy mạng này không có Internet và có thể tự chuyển sang dữ liệu di động hoặc ngắt Wi-Fi.

- Khi Android hỏi "Mạng này không có quyền truy cập Internet. Vẫn kết nối?", chọn **Có** và tích **Không hỏi lại cho mạng này**.
- Nếu vẫn bị ngắt: tắt **Tự chuyển sang dữ liệu di động** (Switch to mobile data automatically, Adaptive Wi-Fi hoặc Wi-Fi+ tùy hãng) trong cài đặt Wi-Fi.

## Khắc phục sự cố

- **Máy ảnh báo lỗi kết nối FTP:** trên Android 17 trở lên, kiểm tra app có quyền Thiết bị ở gần (không có dòng chữ đỏ trên màn hình). Kiểm tra địa chỉ đúng mạng với máy ảnh, app đang chạy (có thông báo), PASV mode đang ON, mật khẩu đúng.
- **Máy ảnh đăng nhập được nhưng ảnh không lên:** dải cổng dữ liệu thụ động là 60000-60100, nằm trong khoảng 32768-61000 mà Nikon cho phép. Điện thoại không có tường lửa chặn các cổng này, nên kiểm tra lại mạng.
- **App báo "Không mở được cổng 2121":** một app FTP khác đang dùng cổng này. Tắt app đó rồi bấm **Bắt đầu** lại.
- **Xem máy ảnh đã gửi những lệnh FTP nào:** nối điện thoại với máy tính qua USB và chạy `adb logcat -s NikonTether`. App ghi mọi lệnh FTP và câu trả lời (mật khẩu được che). Log này giúp xác nhận Z5II làm việc được với server của app.

## Lưu ý về FTP server của bên thứ ba

Sách hướng dẫn của Nikon ghi rằng FTP server của bên thứ ba không được hỗ trợ chính thức. Chưa có xác nhận app hoạt động với Z5II cho tới khi bạn thử với máy ảnh thật.

## Kiểm thử

Test JVM cho phần lưu ảnh (dấu kết thúc JPEG, đặt tên `-1`, `-2`):

```bash
cd android && ./gradlew testDebugUnitTest
```

Test đầu cuối trên emulator: cài APK, mở app, cho phép các quyền (trên API 37 phải cho phép Thiết bị ở gần, nếu không kết nối bị chặn và script báo timeout sau 30 giây), bấm **Bắt đầu**, rồi từ thư mục gốc của repo chạy:

```bash
.venv/bin/python android/tools/emulator_check.py --serial emulator-5554
```

Script chuyển cổng 2121 và 60000-60100 vào emulator, dùng `android/tools/fake_camera.py` giả lập máy ảnh gửi một ảnh đầy đủ, một ảnh trùng tên, một ảnh bị cắt giữa chừng và hai file không phải JPEG, rồi kiểm tra trong MediaStore rằng chỉ đúng hai ảnh đầu vào album với đúng nội dung đã gửi.

## Ghi chú kỹ thuật

- `targetSdk` là 37 (Android 17). Android chặn kết nối mạng nội bộ đi vào app nếu người dùng chưa cấp quyền `ACCESS_LOCAL_NETWORK` (nhóm Thiết bị ở gần). Trên emulator API 37, khi từ chối quyền này, kết nối từ máy tính tới cổng 2121 bị bỏ im lặng: app không nhận được kết nối nào, phía máy ảnh giả lập chờ hết 30 giây rồi báo timeout. Cấp lại quyền trong lúc server đang chạy thì kết nối tiếp theo vào bình thường. Android 16 trở xuống không có quyền này, app không xin.
- Foreground service dùng kiểu `connectedDevice`, không bị giới hạn thời gian. Kiểu `dataSync` chỉ được chạy 6 giờ mỗi 24 giờ từ Android 15, không đủ cho một ngày chụp.
