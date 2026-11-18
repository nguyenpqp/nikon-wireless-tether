# Nikon Tether

Chụp bằng Nikon Z5II, ảnh JPEG tự gửi qua FTP về máy tính và hiện ngay trên trình duyệt (máy tính, điện thoại, iPad cùng mạng). Không cần cáp.

Máy ảnh dùng FTP client có sẵn (Auto upload). `tether.py` chạy một FTP server nhận ảnh và một web viewer cập nhật tức thì bằng Server-Sent Events.

Trạng thái kiểm thử: đã chạy thử trên Windows 11 với giả lập máy ảnh (ftplib, PASV). **Chưa thử với máy ảnh thật** và **chưa thử trên macOS**.

## Cách nhanh nhất

Bấm đúp `run.command` (Mac) hoặc `run.bat` (Windows). Cần Python 3.10 trở lên.

- Lần đầu script tự tạo `.venv` và cài thư viện, cần internet và mất vài phút. Các lần sau chạy ngay.
- Mac: nếu macOS cảnh báo không mở được file, bấm chuột phải vào `run.command` > Open > Open (chỉ cần một lần).
- Trình duyệt tự mở trình xem. Cửa sổ Terminal/CMD phải để mở suốt buổi chụp. Đóng cửa sổ hoặc nhấn Ctrl+C để dừng.
- Mỗi lần khởi động hiện hộp thoại chọn thư mục lưu ảnh, mở sẵn ở thư mục lần trước. Bấm Cancel thì dùng lại đúng thư mục đó (lần đầu là `~/Pictures/NikonTether`).
- Muốn bỏ qua hộp thoại hoặc thêm tùy chọn khác, chạy script từ Terminal: `./run.command --dir ~/Pictures/Shoot1` (Windows: `run.bat --dir D:\Shoot1`).

## Cài đặt

Bản đã dùng để phát triển và chạy test: Python 3.15.0 (Windows), pyftpdlib 2.2.0, Pillow 13.0.0. Các bản Python khác chưa được thử (mã không dùng API riêng của Windows). Trên Python 3.12 trở lên, pyftpdlib cần thêm `pyasyncore` và `pyasynchat` (đã ghi trong `requirements.txt`).

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tether.py
```

macOS (Apple Silicon):

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python tether.py
```

## Chạy

```
python tether.py [--dir THƯ_MỤC] [--ftp-port 2121] [--http-port 8080]
                 [--user nikon] [--password MẬT_KHẨU]
                 [--passive-ports 60000-60100] [--no-ftp] [--open] [--no-dialog]
```

Thư mục lưu ảnh: mỗi lần chạy, nếu không có `--dir` thì hiện hộp thoại chọn thư mục (macOS dùng hộp thoại hệ thống, Windows dùng tkinter). Hộp thoại mở sẵn ở thư mục lần trước, lưu trong khóa `last_dir` của `~/.nikon-tether.json`. Bấm Cancel, hoặc máy không có hộp thoại, thì dùng lại thư mục lần trước; chưa có thì dùng `~/Pictures/NikonTether`. Chương trình in ra thư mục đang dùng. `--dir THƯ_MỤC` bỏ qua hộp thoại và cũng được nhớ cho lần sau. `--no-dialog` bỏ qua hộp thoại và dùng thư mục lần trước, dùng khi chạy qua ssh hoặc không có màn hình. Hộp thoại trên macOS chưa được thử.

Nếu không có `--password`, mật khẩu FTP được đọc từ `~/.nikon-tether.json` (khóa `password`). Lần chạy đầu file chưa có thì chương trình tự tạo mật khẩu ngẫu nhiên 8 chữ số, lưu vào đó và in ra khi khởi động, nên profile trong máy ảnh vẫn dùng được sau mỗi lần khởi động lại. Có thể sửa file đó hoặc truyền `--password` để tự đặt.

Khi khởi động, chương trình in ra các địa chỉ IPv4 của máy, đúng các giá trị cần nhập vào máy ảnh, địa chỉ trình xem, và lệnh mở tường lửa. Mở trình xem tại `http://<IP máy tính>:8080`. Trình xem chỉ nhận địa chỉ `localhost` hoặc IP (chặn DNS rebinding), nên mở bằng IP chứ không bằng tên máy.

Quy tắc lưu file: ảnh vào thẳng thư mục đã chọn (không chia thư mục theo ngày). Trùng tên không bao giờ ghi đè, file sau được đổi thành `DSC_0001-1.JPG`, `DSC_0001-2.JPG`... Chỉ JPEG hiện trong trình xem. File khác vẫn được giữ trong thư mục nhưng không hiện. File tải dở (mất kết nối giữa chừng) bị xóa và không bao giờ vào danh sách. Ảnh thu nhỏ nằm trong thư mục ẩn `.thumbs`, ảnh xem trước cạnh dài 1500px nằm trong thư mục ẩn `.previews`.

Trình xem hiện mọi ảnh JPEG có trong thư mục đã chọn, mới nhất ở đầu dải ảnh, và ảnh mới nhất được mở lớn. Ảnh mới từ máy ảnh được thêm vào ngay. Muốn bắt đầu một buổi chụp trống, chọn hoặc tạo một thư mục mới trong hộp thoại khi khởi động.

Trình xem có hai kiểu, đổi bằng hai nút ở đầu trang hoặc phím `g`: **Xem từng ảnh** (ảnh lớn kèm danh sách ảnh; màn hình ngang thì danh sách thành cột bên phải, hai ảnh mỗi hàng) và **Lưới ảnh** (bấm một ảnh để mở to trên nền tối; bấm **← Lưới**, bấm ra ngoài ảnh, Esc hoặc nút Back để về lưới). Máy tính chạy chương trình mặc định xem từng ảnh, máy khác mặc định xem lưới, và lựa chọn được nhớ theo trình duyệt. Điện thoại hoặc cửa sổ có cạnh ngắn dưới 600 px luôn dùng lưới. Khi xem ảnh to, mọi nút nằm trên một thanh ngang phía trên ảnh (tên file, giờ, nút (i), nút xoay, nút Mới nhất), nên không có gì che ảnh. Nút (i) mở bảng thông số (tốc độ, khẩu, ISO, tiêu cự, máy, ống kính, kích thước) đè lên góc ảnh; bấm lại (i), Esc hoặc bấm chỗ khác để đóng. Có thể vuốt ngang để chuyển ảnh, chụm hai ngón hoặc bấm đúp để phóng to. Nút **Xoay ảnh** (trên điện thoại) bật khóa xoay: ảnh ngang và thanh nút được vẽ xoay để lấp đầy màn hình dọc, xem bằng cách xoay điện thoại ngược chiều kim đồng hồ (đầu điện thoại sang trái). Nút **Mới nhất** sáng màu thành **Ảnh mới ›** khi có ảnh mới trong lúc bạn đang xem ảnh cũ. Trên điện thoại hoặc máy khác (không phải máy chạy chương trình), thanh trên có nút **Tải ảnh về** để lưu ảnh gốc. Trình duyệt nhớ ảnh nào đã tải: nút chuyển thành dấu ✓, ảnh trong lưới có dấu ✓ ở góc, và muốn tải lại thì bấm nút thêm một lần khi nó hiện **Tải lại?**. Trang web không xem được file trong máy, nên dấu này chỉ nhớ theo trình duyệt đó (xóa dữ liệu trình duyệt thì mất). Trên iPhone và iPad, Safari không lưu được file vào app Ảnh, nên nút này chỉ nhắc cách lưu: nhấn giữ ảnh rồi chọn **Thêm vào Ảnh**. Menu này chỉ hiện khi ảnh gốc đã tải xong (thanh tải phía trên ảnh đã tắt), để không bao giờ lưu nhầm ảnh xem trước 1500px. Cách này không đánh dấu ✓.

Đầu trình xem hiện thư mục đang dùng. Trên chính máy tính chạy chương trình (mở bằng `http://localhost:8080`) thấy đường dẫn đầy đủ và nút **Đổi thư mục**. Bấm vào đường dẫn thì thư mục đó mở trong Explorer (Mac: Finder), kể cả ở chế độ `--no-ftp`. Bấm nút thì hộp thoại chọn thư mục hiện trên máy tính đó. Chọn xong, mọi trình xem đang mở chuyển sang ảnh của thư mục mới mà không cần tải lại trang, ảnh tiếp theo từ máy ảnh vào thư mục mới (kể cả khi máy ảnh vẫn giữ kết nối FTP cũ), và thư mục này được nhớ cho lần khởi động sau. Điện thoại hoặc máy khác trong mạng chỉ thấy tên thư mục, không thấy đường dẫn và không có nút đổi. Chế độ `--no-ftp` không cho đổi thư mục, vì FTP server bên ngoài vẫn ghi vào thư mục cũ.

## Thiết lập máy ảnh Z5II

Menu thực tế có thể khác nhẹ tùy phiên bản firmware, hãy đối chiếu với sách hướng dẫn của Nikon.

### Cách A: chế độ station (máy ảnh và máy tính cùng router Wi-Fi)

1. Chạy `tether.py` trên máy tính, ghi lại IP của máy tính trong mạng router (một trong các IP được in ra, thường dạng `192.168.x.x`).
2. Trên máy ảnh: Network menu > Connect to FTP server > Network settings > Create profile.
3. Chọn kết nối tới router Wi-Fi của bạn (Search for Wi-Fi network).
4. Nhập thông tin FTP server:
   - Server type: FTP
   - Address: IP máy tính
   - Port: 2121
   - Anonymous login: tắt
   - User / Password: `nikon` / mật khẩu in ra khi khởi động (hoặc giá trị bạn đặt)
   - PASV mode: ON
   - Destination folder: `/`
5. Lưu profile rồi kết nối. Chờ máy ảnh báo kết nối FTP thành công.
6. Options > Auto upload: ON.
7. Options > Upload RAW + JPEG as: JPEG only (máy vẫn ghi RAW + JPEG vào thẻ nhớ, chỉ gửi JPEG).

Chụp thử. Ảnh sẽ hiện trên trình xem sau khoảng một giây kể từ khi gửi xong.

### Cách B: access point mode (máy tính nối thẳng vào Wi-Fi của máy ảnh)

1. Trên máy ảnh tạo kết nối ở chế độ Access point (Network menu > Connect to FTP server > Network settings > Create profile, chọn kết nối trực tiếp).
2. Trên máy tính, nối Wi-Fi vào SSID của máy ảnh, nhập mật khẩu hiển thị trên máy ảnh. Máy tính sẽ không có Internet trong lúc này.
3. Chạy `tether.py`. Chọn IP thuộc dải của máy ảnh (thường `192.168.1.x`) làm Address trong profile FTP.
4. Các bước còn lại giống cách A.

## Tường lửa

Cần cho phép kết nối đến: TCP 2121 (FTP), TCP 60000-60100 (dữ liệu FTP thụ động), TCP 8080 (trình xem).

Windows, chạy một lần trong PowerShell hoặc CMD với quyền Administrator (cũng được in ra khi khởi động):

```
netsh advfirewall firewall add rule name="Nikon Tether FTP" dir=in action=allow protocol=TCP localport=2121
netsh advfirewall firewall add rule name="Nikon Tether FTP passive" dir=in action=allow protocol=TCP localport=60000-60100
netsh advfirewall firewall add rule name="Nikon Tether HTTP" dir=in action=allow protocol=TCP localport=8080
```

macOS: khi hộp thoại "Allow incoming network connections" hiện cho Python, chọn Allow. Nếu đã từ chối: System Settings > Network > Firewall, thêm Python vào danh sách được phép hoặc tắt Firewall.

## Khắc phục sự cố

- **Máy ảnh báo lỗi kết nối FTP:** kiểm tra IP đúng mạng với máy ảnh, tường lửa đã mở cả cổng 2121 lẫn dải 60000-60100, PASV mode đang ON, mật khẩu đúng. Log của `tether.py` hiện từng lệnh FTP, xem máy ảnh có tới được server không.
- **Máy ảnh đăng nhập được nhưng ảnh không lên:** thường là cổng thụ động bị chặn. Nikon cho phép cổng trong khoảng 32768-61000, mặc định 60000-60100 nằm trong khoảng này. Nếu đổi `--passive-ports`, hãy mở đúng dải đó trong tường lửa.
- **Có nhiều IP được in ra:** các IP của card ảo (VPN, WSL, Hyper-V) cũng hiện. Chọn IP cùng dải mạng với máy ảnh.
- **Trình xem báo "Mất kết nối":** trình duyệt tự kết nối lại mỗi 2 giây và tự đồng bộ ảnh bị lỡ. Nếu mãi không được, kiểm tra `tether.py` còn chạy và cổng 8080 được mở.
- **Cổng đang bận:** đổi `--ftp-port` hoặc `--http-port`, và cập nhật lại profile trong máy ảnh nếu đổi cổng FTP.
- **Ảnh không lên dù đã gửi RAW:** Auto upload phải ở chế độ JPEG only. File NEF/HEIF không được hiển thị.

## Lưu ý quan trọng: FTP server của bên thứ ba

Sách hướng dẫn của Nikon ghi rằng FTP server của bên thứ ba không được hỗ trợ chính thức. Chưa có xác nhận pyftpdlib hoạt động với Z5II cho tới khi bạn thử với máy ảnh thật.

Nếu máy ảnh không chịu kết nối, phương án dự phòng:

1. Cài IIS FTP trên Windows (Windows Features > Internet Information Services > FTP Server), tạo site FTP trỏ vào cùng thư mục ảnh, cho phép user ghi, đặt dải cổng thụ động trong cấu hình Firewall Support của IIS.
2. Chỉ chạy trình xem:

   ```
   python tether.py --no-ftp --dir <cùng thư mục>
   ```

   Chế độ này quét thư mục mỗi giây và chỉ thêm file JPEG khi kích thước ổn định qua hai lần quét liên tiếp và có đủ dấu kết thúc JPEG, nên file đang copy dở sẽ không hiện. Độ trễ khoảng 1 đến 2 giây.

## Chạy test

```
python -m unittest discover -s tests -v
```

Test giả lập máy ảnh bằng ftplib (PASV) trên cổng ngẫu nhiên, không cần mạng thật.
