# Thiết lập máy ảnh

Chương trình dùng với máy Nikon Z có sẵn FTP qua Wi-Fi, như Z9, Z8, Z6III, Z5II, Zf, Z50II và ZR. Các bước dưới đây theo menu **Connect to FTP server** của các máy này. Tên menu có thể khác nhẹ theo dòng máy và firmware, hãy đối chiếu với sách hướng dẫn của Nikon.

Z6, Z7, Z6II và Z7II không có FTP sẵn trong máy và có thể cần bộ phát WT-7. Cách này chưa được thử.

Máy ảnh còn có Server type SFTP và FTPS. Chương trình chỉ nhận FTP thường, nên luôn chọn **FTP**.

## Cách A: chế độ station (máy ảnh và máy tính cùng router Wi-Fi)

Đây là cách duy nhất đã thử với Z5II thật (gửi về máy Mac).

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

## Cách B: access point mode (máy ảnh phát Wi-Fi, máy tính nối vào)

Máy ảnh tự phát Wi-Fi, máy tính nối vào đó và vẫn là nơi chạy FTP server. Cửa sổ **Cài máy ảnh** có tab **Máy ảnh phát Wi-Fi (Access point)** với đúng các bước dưới đây. Cách này chưa được thử với máy ảnh thật.

1. Chạy `tether.py` trên máy tính.
2. Trên máy ảnh: Network menu > Connect to FTP server > Network settings > Create profile > Connection wizard.
3. Đặt tên profile, chọn Direct connection to computer. Máy ảnh hiện SSID và encryption key.
4. Trên máy tính, mở danh sách Wi-Fi (macOS: biểu tượng Wi-Fi trên thanh menu; Windows: biểu tượng mạng trên taskbar), chọn SSID của máy ảnh và nhập encryption key. Máy tính sẽ mất Internet trong lúc nối, trừ khi còn có kết nối mạng dây.
5. Máy ảnh hỏi tiếp thông tin FTP server:
   - Server type: FTP
   - Address: IP mới của máy tính trong Wi-Fi của máy ảnh. Cửa sổ **Cài máy ảnh** tự cập nhật danh sách IP vài giây sau khi máy tính nối xong, nên không cần tải lại trang. Terminal chỉ in các IP có lúc khởi động, hãy xem IP trên thẻ.
   - Port: 2121 (hoặc giá trị bạn đặt)
   - Anonymous login: tắt
   - User / Password: `nikon` / mật khẩu in ra khi khởi động (hoặc giá trị bạn đặt)
   - PASV mode: ON
   - Destination folder: `/`
6. Lưu profile. Khi tên profile trong Connect to FTP server chuyển xanh là đã nối; nếu chưa, nối lại Wi-Fi của máy ảnh trên máy tính.
7. Options > Auto upload: ON, Options > Upload RAW + JPEG as: JPEG only.
8. Điện thoại hoặc iPad muốn xem ảnh cũng phải nối vào Wi-Fi của máy ảnh. Mã QR **Trong nhà** của album trong cửa sổ **Chia sẻ album** dùng địa chỉ mới.

Tên menu theo sách hướng dẫn của Nikon, có thể khác nhẹ theo dòng máy và firmware.

## Máy tính phát Wi-Fi

Tab **Máy này phát Wi-Fi** trong cửa sổ **Cài máy ảnh** có các bước cho cách thứ ba, khi máy tính tự phát Wi-Fi và máy ảnh nối vào đó. Cách này chưa được thử với máy ảnh thật.
