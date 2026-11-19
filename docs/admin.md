# Trang trên máy tính chạy chương trình

Trình duyệt trên chính máy tính chạy `tether.py` (mở bằng `http://localhost:8080`) là trang quản trị. Mọi máy khác trong mạng chỉ xem ảnh, và chỉ khi thư mục đang chụp đang được chia sẻ (mặc định là có, xem [Bật chia sẻ](sharing.md#bật-chia-sẻ)). Chúng không thấy nút, không thấy mật khẩu, và khi thư mục còn trống chỉ hiện "Đang chờ ảnh từ máy ảnh…". Không cần đăng nhập.

**Cài máy ảnh** và **Chia sẻ album** mở thành cửa sổ nổi đè lên trình xem, có nền tối phía sau (trên điện thoại thì phủ cả màn hình). Trình xem bên dưới vẫn nhận ảnh mới. Đóng bằng nút ×, Esc, hoặc bấm vào nền tối (kể cả lên nút đã mở nó, nếu nút đó không bị cửa sổ che); riêng khi đang sửa cài đặt mà chưa lưu, bấm vào nền tối không đóng, trừ khi bấm đúng nút **Cài máy ảnh**, để không mất phần đang gõ.

Cửa sổ **Cài máy ảnh** tự mở khi thư mục còn trống và tự đóng khi ảnh đầu tiên tới (trừ khi đang mở hoặc đã gõ vào phần sửa cài đặt). Khi đã có ảnh, nút **Cài máy ảnh** (hình máy ảnh trên màn hình hẹp) ở đầu trang mở lại cửa sổ. Cửa sổ có:

- Các bước trong menu Z5II, với ba tab: **Cùng router Wi-Fi** (mặc định), **Máy ảnh phát Wi-Fi (Access point)** và **Máy này phát Wi-Fi** (máy tính bật Mobile hotspot trên Windows hoặc Internet Sharing trên macOS, máy ảnh nối vào đó). Trình duyệt nhớ tab đã chọn.
- Các giá trị cần nhập vào profile FTP, chung cho mọi tab: mọi IPv4 của máy, cổng, user, mật khẩu, PASV ON, Folder `/`. Khi cửa sổ đang mở, danh sách IPv4 tự cập nhật mỗi vài giây, nên máy tính vừa nối vào Wi-Fi của máy ảnh thấy IP mới mà không cần tải lại.
- Trạng thái máy ảnh, cập nhật ngay khi đổi: chưa kết nối, đang kết nối hay đã ngắt (kèm IP và giờ đăng nhập), hoặc đăng nhập sai User hay sai Password. Kèm tên và giờ của ảnh mới nhất.
- **Sửa cài đặt**, với các ô sau:
  - User (1 đến 32 ký tự: chữ không dấu, số, `.` `_` `-`; không dùng `anonymous`, vì pyftpdlib cho tên đó vào với mật khẩu bất kỳ).
  - Password (4 đến 32 ký tự ASCII, không dấu cách).
  - Cổng FTP, dải cổng PASV (1024 đến 65535), cổng trình xem.
  - Dung lượng ảnh xem trước (100 đến 1048576 MB).

  Giới hạn ký tự của bàn phím Z5II chưa được kiểm tra, nên các quy tắc này cố ý chặt.

## Lưu cài đặt

Bấm **Lưu và áp dụng** thì FTP server khởi động lại với giá trị mới mà không cần tắt chương trình.

- Máy ảnh đang kết nối bị ngắt và phải đăng nhập lại bằng giá trị mới, nên hãy sửa profile trong máy ảnh.
- Chỉ đổi dung lượng ảnh xem trước thì FTP không khởi động lại; ảnh xem trước vượt mức mới được xóa dần ở chế độ nền.
- Giá trị sai, hoặc cổng đang có chương trình khác dùng, thì báo lỗi ngay dưới ô đó và server cũ vẫn chạy như trước.
- Chỉ những giá trị vừa đổi được lưu vào `~/.nikon-tether.json`, và Terminal in lại toàn bộ hướng dẫn với giá trị mới.

Khi đổi cổng trình xem, cổng mới được mở trước, rồi trang quản trị tự chuyển sang `http://localhost:<cổng mới>`. Cổng cũ được đóng, nên điện thoại và iPad đang xem báo mất kết nối và phải mở lại bằng địa chỉ mới (mã QR trong cửa sổ **Chia sẻ album** đã đổi theo). Nhớ mở cổng mới trong tường lửa.

Ở chế độ `--no-ftp`, cửa sổ chỉ nói rằng FTP đang tắt và cho đổi cổng trình xem và dung lượng ảnh xem trước. Link và mã QR cho điện thoại nằm ở mục **Thư mục đang chụp** trong cửa sổ **Chia sẻ album**.

Giới hạn đã biết:

- Một giá trị sửa trên trang mà chỉ hợp lệ khi đi cùng một cờ của lần chạy này (ví dụ cổng FTP 8080 khi đang chạy với `--http-port 9000`) vẫn được lưu, nên lần chạy sau không có cờ đó dừng ngay với thông báo cổng trùng.
- Nếu `~/.nikon-tether.json` là symlink thì lần ghi đầu tiên (lưu cài đặt hoặc đổi thư mục) thay symlink bằng một file thường, file đích giữ nguyên.

## Xóa ảnh

Chỉ trang quản trị xóa được ảnh.

- Xóa một ảnh bằng nút thùng rác trên thanh ảnh khi đang xem từng ảnh, hoặc phím Delete (⌫ trên Mac).
- Xóa nhiều ảnh ở lưới ảnh. Bấm nút **Chọn ảnh để xóa** (ô có dấu tích ở đầu trang), bấm từng ảnh để chọn hoặc bỏ chọn, giữ Shift khi bấm để chọn cả dãy từ ảnh bấm trước, rồi bấm **Xóa** (hoặc phím Delete). Esc thoát chế độ chọn.

Trước khi xóa, trang hỏi lại bằng một hộp thoại nói số ảnh và nơi chúng sẽ tới.

- Ảnh vào Thùng rác của máy tính (Thùng rác trên macOS, Recycle Bin trên Windows, thùng rác freedesktop trên Linux), lấy lại được bằng **Put Back** / **Restore**.
- Ảnh lấy lại hiện trong trình xem từ lần chạy sau (với `--no-ftp` thì ngay, như một ảnh mới tới).
- Ảnh thu nhỏ và ảnh xem trước của chúng bị xóa hẳn (sẽ được làm lại khi cần).
- Nếu thư mục nằm trên ổ không có Thùng rác (ổ mạng, ổ chỉ đọc; trên Windows là mọi ổ không phải ổ cứng gắn trong, kể cả USB), hộp thoại nói trước rằng ảnh sẽ bị xóa vĩnh viễn.
- Mọi máy đang xem bỏ các ảnh đó ngay, giữ nguyên chỗ đang cuộn. Ảnh đang mở bị xóa thì chuyển sang ảnh cũ hơn kế bên.
- Ảnh còn đang được ghi vào (khi một FTP server khác ghi tiếp) và ảnh mà máy tính không cho xóa được báo riêng từng ảnh, các ảnh khác vẫn được xóa.

Việc xóa không cần cài thêm gì và không cần quyền điều khiển Finder.
