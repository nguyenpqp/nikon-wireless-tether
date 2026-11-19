# Nikon Tether

Chụp bằng Nikon Z5II, ảnh JPEG tự gửi qua FTP về máy tính và hiện ngay trên trình duyệt (máy tính, điện thoại, iPad cùng mạng). Không cần cáp.

Máy ảnh dùng FTP client có sẵn (Auto upload). `tether.py` chạy một FTP server nhận ảnh và một web viewer cập nhật tức thì bằng Server-Sent Events. Ảnh trong một thư mục bất kỳ còn chia sẻ được cho người nhà qua một link bí mật.

Trạng thái kiểm thử:

- Đã thử với Z5II thật gửi ảnh về máy Mac, theo [Cách A](docs/camera.md#cách-a-chế-độ-station-máy-ảnh-và-máy-tính-cùng-router-wi-fi) (máy ảnh và máy tính cùng router Wi-Fi).
- [Cách B](docs/camera.md#cách-b-access-point-mode-máy-ảnh-phát-wi-fi-máy-tính-nối-vào), tab **Máy này phát Wi-Fi** và Windows chưa được thử với máy ảnh thật.
- Đã chạy kiểm tra tự động trên Safari của máy Mac và Safari trong iPhone Simulator; chưa thử trên điện thoại hay iPad thật.
- Tailscale Funnel thật đã bật và mở được album qua đường Internet công cộng từ máy Mac; chưa thử từ điện thoại qua 4G.
- Test tự động giả lập máy ảnh bằng ftplib (PASV), xem [docs/architecture.md](docs/architecture.md#chạy-test).

## Cách nhanh nhất

Bấm đúp `run.command` (Mac) hoặc `run.bat` (Windows). Cần Python 3.10 trở lên.

Hoặc cài và chạy từ Terminal trên macOS:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python tether.py
```

Lệnh cho Windows và các tùy chọn khác nằm trong [docs/setup.md](docs/setup.md). Sau đó cài profile FTP trên máy ảnh theo [docs/camera.md](docs/camera.md).

## Tính năng

- Nhận ảnh JPEG từ Z5II qua Wi-Fi bằng FTP, không cần cáp.
- Trình xem trên trình duyệt hiện ảnh mới ngay khi tới, với hai kiểu xem từng ảnh và lưới ảnh.
- Chuyển ảnh bằng phím, vuốt hoặc bấm, phóng to và xem thông số EXIF.
- Xoay ảnh cho to nhất trên điện thoại và iPad.
- Tải ảnh gốc về điện thoại.
- Thả tim ảnh bằng nút ♥ và bấm **Chỉ xem ảnh đã thích** để chỉ xem các ảnh đó. Danh sách chỉ gồm tên file, lưu trong trình duyệt của từng người xem, riêng cho từng album.
- Trang quản trị trên máy tính để cài máy ảnh, đổi thư mục, sửa cài đặt FTP và xóa ảnh vào Thùng rác.
- Chia sẻ album cho người nhà qua link bí mật, trong nhà hoặc ở xa qua Tailscale Funnel.
- Chế độ `--no-ftp` chỉ chạy trình xem, cho thư mục mà một FTP server khác ghi vào.

## Tài liệu

[docs/README.md](docs/README.md) là mục lục đầy đủ, kèm link tới từng mục chính.

| Tài liệu | Nội dung |
| --- | --- |
| [docs/setup.md](docs/setup.md) | Cài đặt, chạy, các cờ, thư mục lưu ảnh, file cấu hình và cách ảnh được lưu. |
| [docs/camera.md](docs/camera.md) | Cài profile FTP trên Z5II theo Cách A, Cách B hoặc khi máy tính phát Wi-Fi. |
| [docs/viewer.md](docs/viewer.md) | Dùng trình xem ảnh. |
| [docs/admin.md](docs/admin.md) | Trang quản trị trên máy tính chạy chương trình, gồm lưu cài đặt và xóa ảnh. |
| [docs/sharing.md](docs/sharing.md) | Chia sẻ album, Tailscale Funnel và an toàn của link. |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Tường lửa, khắc phục sự cố và phương án dự phòng khi máy ảnh không nhận FTP server. |
| [docs/api.md](docs/api.md) | Mô tả các route HTTP mà trang xem ảnh và trang quản trị dùng. |
| [docs/architecture.md](docs/architecture.md) | Giải thích mã nguồn cho người sửa nó, gồm các module, thread, luồng dữ liệu, giới hạn tải và cách chạy test. |

## Lưu ý quan trọng về FTP server của bên thứ ba

Sách hướng dẫn của Nikon ghi rằng FTP server của bên thứ ba không được hỗ trợ chính thức. pyftpdlib đã chạy được với Z5II thật trên máy Mac theo Cách A; các cách nối khác chưa được thử. Nếu máy ảnh không chịu kết nối, hai phương án dự phòng nằm trong [docs/troubleshooting.md](docs/troubleshooting.md#lưu-ý-quan-trọng-ftp-server-của-bên-thứ-ba).
