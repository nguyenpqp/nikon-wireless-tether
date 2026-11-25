# Tường lửa và khắc phục sự cố

## Tường lửa

Cần cho phép kết nối đến:

- TCP 2121 (FTP)
- TCP 60000-60100 (dữ liệu FTP thụ động)
- TCP 8080 (trình xem)
- TCP 8090 (link album trong nhà, chỉ khi bật chia sẻ)

Windows, chạy một lần trong PowerShell hoặc CMD với quyền Administrator (cũng được in ra khi khởi động):

```
netsh advfirewall firewall add rule name="Nikon Tether FTP" dir=in action=allow protocol=TCP localport=2121
netsh advfirewall firewall add rule name="Nikon Tether FTP passive" dir=in action=allow protocol=TCP localport=60000-60100
netsh advfirewall firewall add rule name="Nikon Tether HTTP" dir=in action=allow protocol=TCP localport=8080
netsh advfirewall firewall add rule name="Nikon Tether album" dir=in action=allow protocol=TCP localport=8090
```

macOS: khi hộp thoại "Allow incoming network connections" hiện cho Python, chọn Allow. Nếu đã từ chối, vào System Settings > Network > Firewall, thêm Python vào danh sách được phép hoặc tắt Firewall.

## Khắc phục sự cố

- **Máy ảnh báo lỗi kết nối FTP.** Kiểm tra IP đúng mạng với máy ảnh, tường lửa đã mở cả cổng 2121 lẫn dải 60000-60100, PASV mode đang ON, mật khẩu đúng. Log của `tether.py` hiện từng lệnh FTP, xem máy ảnh có tới được server không.
- **Máy ảnh đăng nhập được nhưng ảnh không lên.** Thường là cổng thụ động bị chặn. Nikon cho phép cổng trong khoảng 32768-61000, mặc định 60000-60100 nằm trong khoảng này. Nếu đổi `--passive-ports`, hãy mở đúng dải đó trong tường lửa.
- **Có nhiều IP được in ra.** Các IP của card ảo (VPN, WSL, Hyper-V) cũng hiện. Chọn IP cùng dải mạng với máy ảnh.
- **Trình xem báo "Mất kết nối".** Trình duyệt tự kết nối lại mỗi 2 giây và tự đồng bộ ảnh bị lỡ. Ngoài luồng sự kiện, trang còn hỏi danh sách mỗi 10 giây và khi được mở lại, nên ảnh mới vẫn hiện (chậm tối đa khoảng 10 giây) cả khi mạng di động hay proxy chặn luồng sự kiện. Nếu mãi không được, kiểm tra `tether.py` còn chạy. Trên điện thoại hay máy khác thì trang là link album, nên cổng album (8090) phải được mở.
- **Cổng đang bận.** Đổi cổng trong cửa sổ **Cài máy ảnh** (hoặc `--ftp-port`, `--http-port` cho một lần chạy), và cập nhật lại profile trong máy ảnh nếu đổi cổng FTP.
- **Cửa sổ Cài máy ảnh báo đăng nhập sai.** Ô User hoặc Password trong profile FTP của máy ảnh không khớp với giá trị trong cửa sổ **Cài máy ảnh**.
- **Ảnh không lên dù đã gửi RAW.** Auto upload phải ở chế độ JPEG only. File NEF/HEIF không được hiển thị.

## Lưu ý quan trọng: FTP server của bên thứ ba

Sách hướng dẫn của Nikon ghi rằng FTP server của bên thứ ba không được hỗ trợ chính thức. pyftpdlib đã chạy được với Z5II thật trên máy Mac theo [Cách A](camera.md#cách-a-chế-độ-station-máy-ảnh-và-máy-tính-cùng-router-wi-fi); các cách nối khác chưa được thử.

Nếu máy ảnh không chịu kết nối, có hai phương án dự phòng:

1. Cài IIS FTP trên Windows (Windows Features > Internet Information Services > FTP Server), tạo site FTP trỏ vào cùng thư mục ảnh, cho phép user ghi, đặt dải cổng thụ động trong cấu hình Firewall Support của IIS.
2. Chỉ chạy trình xem:

   ```
   python tether.py --no-ftp --dir <cùng thư mục>
   ```

   Chương trình luôn quét thư mục mỗi giây, có FTP hay không, và chỉ thêm file JPEG khi kích thước ổn định qua hai lần quét liên tiếp và có đủ dấu kết thúc JPEG, nên file đang copy dở sẽ không hiện. File bị xóa khỏi thư mục cũng rời trình xem. Độ trễ khoảng 1 đến 2 giây.
