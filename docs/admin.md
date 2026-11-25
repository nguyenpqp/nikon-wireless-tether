# Trang trên máy tính chạy chương trình

Trình duyệt trên chính máy tính chạy `tether.py` (mở bằng `http://localhost:8080`) là trang quản trị. Máy khác mở cổng này chỉ nhận trang báo xin link album, và xem ảnh qua link album (xem [Bật chia sẻ](sharing.md#bật-chia-sẻ)). Người xem album không thấy nút, không thấy mật khẩu. Không cần đăng nhập.

Trang quản trị trông giống trang album. Nó thêm chấm trạng thái máy ảnh, tên thư mục bấm được để mở thư mục, nút thùng rác khi xem ảnh to, và một nút bánh răng (**Quản trị**) ở cuối đầu trang. Bấm nút bánh răng thì hiện một menu nhỏ, chia theo ba việc của chương trình, rồi tới **Cài đặt khác**:

- **Nhận ảnh**: **Cài máy ảnh**.
- **Xem ảnh**: **Chọn ảnh để xóa**, chỉ có ở Lưới ảnh (ở kiểu xem khác thì cả nhóm ẩn).
- **Chia sẻ**: **Chia sẻ album**.
- **Cài đặt khác**, tách bằng một đường kẻ.

Tên nhóm chỉ là nhãn, không phải mục menu. Phím mũi tên lên, xuống đi qua các mục và bỏ qua tên nhóm, Home và End tới mục đầu và cuối. Esc, Tab hoặc bấm ra ngoài thì menu đóng. Lần bấm ra ngoài đó chỉ đóng menu, không mở ảnh hay bấm nút bên dưới.

**Cài máy ảnh**, **Chia sẻ album** và **Cài đặt khác** mở thành cửa sổ nổi đè lên trình xem, có nền tối phía sau (trên điện thoại thì phủ cả màn hình). Trình xem bên dưới vẫn nhận ảnh mới. Đóng bằng nút ×, Esc, hoặc bấm vào nền tối. Riêng khi đang sửa cài đặt mà chưa lưu, bấm vào nền tối không đóng, để không mất phần đang gõ. Đóng cửa sổ thì con trỏ bàn phím về lại nút bánh răng.

Cửa sổ **Cài máy ảnh** tự mở khi thư mục còn trống và tự đóng khi ảnh đầu tiên tới (trừ khi đang mở hoặc đã gõ vào phần sửa cài đặt). Khi đã có ảnh, mục **Cài máy ảnh** trong menu bánh răng mở lại cửa sổ. Cửa sổ có:

- **Thư mục nhận ảnh** ở đầu cửa sổ: đường dẫn đầy đủ của thư mục máy ảnh gửi ảnh vào, và nút **Đổi thư mục** (không có ở chế độ `--no-ftp`, nhưng đường dẫn vẫn hiện).
- Các bước trong menu của máy ảnh, với ba tab: **Cùng router Wi-Fi** (mặc định), **Máy ảnh phát Wi-Fi (Access point)** và **Máy này phát Wi-Fi** (máy tính bật Mobile hotspot trên Windows hoặc Internet Sharing trên macOS, máy ảnh nối vào đó). Trình duyệt nhớ tab đã chọn.
- Các giá trị cần nhập vào profile FTP, chung cho mọi tab: mọi IPv4 của máy, cổng, user, mật khẩu, PASV ON, Folder `/`. Khi cửa sổ đang mở, danh sách IPv4 tự cập nhật mỗi vài giây, nên máy tính vừa nối vào Wi-Fi của máy ảnh thấy IP mới mà không cần tải lại.
- Trạng thái máy ảnh, cập nhật ngay khi đổi: chưa kết nối, đang kết nối hay đã ngắt (kèm IP và giờ đăng nhập), hoặc đăng nhập sai User hay sai Password. Kèm tên và giờ của ảnh mới nhất.
- **Sửa cài đặt**, chỉ gồm những gì nhập vào máy ảnh:
  - User (1 đến 32 ký tự: chữ không dấu, số, `.` `_` `-`; không dùng `anonymous`, vì pyftpdlib cho tên đó vào với mật khẩu bất kỳ).
  - Password (4 đến 32 ký tự ASCII, không dấu cách).
  - Cổng FTP, dải cổng PASV (1024 đến 65535).

  Giới hạn ký tự của bàn phím máy ảnh chưa được kiểm tra, nên các quy tắc này cố ý chặt.

Cửa sổ **Cài đặt khác** có ba ô:

- **Cổng trang quản trị** (1 đến 65535). Chỉ máy tính này dùng cổng này, ở `http://localhost:<cổng>`. Điện thoại và máy khác mở cổng này chỉ thấy trang báo xin link album.
- **Dung lượng ảnh xem trước** (100 đến 1024 MB, mặc định 256).
- **Dung lượng ảnh thu nhỏ** (32 đến 512 MB, mặc định 128).

Hai mức dung lượng tính chung cho mọi thư mục ảnh và mọi album. Bên dưới các ô, cửa sổ ghi dung lượng đang dùng, ví dụ "Đang dùng 12,4 MB ảnh thu nhỏ, 180 MB ảnh xem trước.".

Nút **Xóa ảnh thu nhỏ và xem trước** xóa hết ảnh thu nhỏ và ảnh xem trước trong thư mục `cache` cạnh chương trình. Ảnh gốc không bị đụng tới. Bấm được cả khi đang chụp hay đang có người xem album. Ảnh đang được gửi hay đang được làm đúng lúc đó được giữ lại, nên con số sau khi xóa có thể chưa về hẳn 0. Mỗi ảnh được làm lại khi có người xem, nên lưới ảnh có thể chậm hơn một lúc.

Cổng album nằm trong cửa sổ **Chia sẻ album** (xem [Đổi cổng album](sharing.md#đổi-cổng-album)).

## Lưu cài đặt

Mỗi cửa sổ có nút **Lưu và áp dụng** riêng và chỉ đổi các ô của nó. Lưu ở **Cài máy ảnh** thì FTP server khởi động lại với giá trị mới mà không cần tắt chương trình.

- Máy ảnh đang kết nối bị ngắt và phải đăng nhập lại bằng giá trị mới, nên hãy sửa profile trong máy ảnh.
- Chỉ đổi dung lượng ảnh xem trước hay ảnh thu nhỏ thì FTP không khởi động lại; ảnh vượt mức mới được xóa dần ở chế độ nền.
- Giá trị sai, hoặc cổng đang có chương trình khác dùng, thì báo lỗi ngay dưới ô đó và server cũ vẫn chạy như trước.
- Cổng trùng **Cổng album** cũng bị từ chối, kể cả khi chia sẻ đang tắt, vì **Bật chia sẻ** sẽ mở đúng cổng đó.
- Chỉ những giá trị vừa đổi được lưu vào `~/.nikon-tether.json`, và Terminal in lại toàn bộ hướng dẫn với giá trị mới.

Cửa sổ luôn cho biết còn thay đổi chưa lưu hay không:

- Nút **Lưu và áp dụng** (ở **Cổng album** là **Đổi cổng**) chỉ bấm được khi có ô khác giá trị đã lưu. Gõ lại đúng giá trị đã lưu thì nút tắt lại.
- Bên cạnh nút hiện **Có thay đổi chưa lưu**. Sau khi lưu, dòng **Đã lưu.** nằm đó cho tới khi bạn sửa tiếp hoặc đóng cửa sổ.
- Đóng cửa sổ bằng nút ×, phím Esc hoặc bấm ra ngoài khi còn thay đổi chưa lưu thì hiện hỏi **Bỏ thay đổi chưa lưu?**. **Tiếp tục sửa** giữ nguyên các ô; **Bỏ thay đổi** đóng cửa sổ và lần mở sau hiện lại giá trị đã lưu.
- Khi thông báo nói đã áp dụng nhưng chưa ghi được vào file cài đặt, nút Lưu vẫn bấm được để ghi lại dù chưa sửa ô nào.

Khi đổi cổng trang quản trị, cổng mới được mở trước, rồi trang tự chuyển sang `http://localhost:<cổng mới>` và mở lại cửa sổ **Cài đặt khác**. Cổng cũ được đóng. Link album nằm ở cổng album riêng, nên không đổi.

Ở chế độ `--no-ftp`, cửa sổ **Cài máy ảnh** chỉ nói rằng FTP đang tắt, và **Thư mục nhận ảnh** chỉ hiện đường dẫn. Link và mã QR cho điện thoại là link album, trong cửa sổ **Chia sẻ album**.

Giới hạn đã biết:

- Một giá trị sửa trên trang mà chỉ hợp lệ khi đi cùng một cờ của lần chạy này (ví dụ cổng FTP 8080 khi đang chạy với `--http-port 9000`) vẫn được lưu, nên lần chạy sau không có cờ đó dừng ngay với thông báo cổng trùng.
- Nếu `~/.nikon-tether.json` là symlink thì lần ghi đầu tiên (lưu cài đặt hoặc đổi thư mục) thay symlink bằng một file thường, file đích giữ nguyên.

## Xóa ảnh

Chỉ trang quản trị xóa được ảnh.

- Xóa một ảnh bằng nút thùng rác trên thanh ảnh khi đang xem từng ảnh, hoặc phím Delete (⌫ trên Mac).
- Xóa nhiều ảnh ở lưới ảnh. Bấm nút bánh răng, chọn **Chọn ảnh để xóa**, rồi bấm từng ảnh để chọn hoặc bỏ chọn, giữ Shift khi bấm để chọn cả dãy từ ảnh bấm trước, rồi bấm **Xóa** (hoặc phím Delete). Esc thoát chế độ chọn.

Trước khi xóa, trang hỏi lại bằng một hộp thoại nói số ảnh và nơi chúng sẽ tới.

- Ảnh vào Thùng rác của máy tính (Thùng rác trên macOS, Recycle Bin trên Windows, thùng rác freedesktop trên Linux), lấy lại được bằng **Put Back** / **Restore**.
- Ảnh lấy lại hiện ngay trong trình xem, như một ảnh mới tới.
- Ảnh thu nhỏ và ảnh xem trước của chúng bị xóa hẳn (sẽ được làm lại khi cần).
- Nếu thư mục nằm trên ổ không có Thùng rác (ổ mạng, ổ chỉ đọc; trên Windows là mọi ổ không phải ổ cứng gắn trong, kể cả USB), hộp thoại nói trước rằng ảnh sẽ bị xóa vĩnh viễn.
- Mọi máy đang xem bỏ các ảnh đó ngay, giữ nguyên chỗ đang cuộn. Ảnh đang mở bị xóa thì chuyển sang ảnh cũ hơn kế bên.
- Ảnh còn đang được ghi vào (khi một FTP server khác ghi tiếp) và ảnh mà máy tính không cho xóa được báo riêng từng ảnh, các ảnh khác vẫn được xóa.

Việc xóa không cần cài thêm gì và không cần quyền điều khiển Finder.
