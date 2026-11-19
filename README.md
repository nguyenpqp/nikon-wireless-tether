# Nikon Tether

Chụp bằng Nikon Z5II, ảnh JPEG tự gửi qua FTP về máy tính và hiện ngay trên trình duyệt (máy tính, điện thoại, iPad cùng mạng). Không cần cáp.

Máy ảnh dùng FTP client có sẵn (Auto upload). `tether.py` chạy một FTP server nhận ảnh và một web viewer cập nhật tức thì bằng Server-Sent Events.

Trạng thái kiểm thử: đã chạy thử trên Windows 11 với giả lập máy ảnh (ftplib, PASV). **Chưa thử với máy ảnh thật** và **chưa thử trên macOS**.

## Cách nhanh nhất

Bấm đúp `run.command` (Mac) hoặc `run.bat` (Windows). Cần Python 3.10 trở lên.

- Lần đầu script tự tạo `.venv` và cài thư viện, cần internet và mất vài phút. Các lần sau chạy ngay.
- Mac: nếu macOS cảnh báo không mở được file, bấm chuột phải vào `run.command` > Open > Open (chỉ cần một lần).
- Trình duyệt tự mở trình xem trên chính máy tính đó, kèm thẻ **Cài máy ảnh** (xem [Trang trên máy tính chạy chương trình](#trang-trên-máy-tính-chạy-chương-trình)). Cửa sổ Terminal/CMD phải để mở suốt buổi chụp. Đóng cửa sổ hoặc nhấn Ctrl+C để dừng.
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

Nếu không có `--password`, mật khẩu FTP được đọc từ `~/.nikon-tether.json` (khóa `password`). Lần chạy đầu file chưa có thì chương trình tự tạo mật khẩu ngẫu nhiên 8 chữ số, lưu vào đó và in ra khi khởi động, nên profile trong máy ảnh vẫn dùng được sau mỗi lần khởi động lại. Có thể sửa file đó, đổi trên trang quản trị, hoặc truyền `--password` để tự đặt.

`--user`, `--password`, `--ftp-port`, `--passive-ports` và `--http-port` chỉ có tác dụng cho lần chạy đó và không được lưu. Không có cờ thì chương trình dùng giá trị đã lưu từ trang quản trị (khóa `user`, `password`, `ftp_port`, `passive_ports`, `http_port` trong `~/.nikon-tether.json`), chưa lưu thì dùng mặc định `nikon`, 2121, 60000-60100, 8080. Dung lượng ảnh xem trước (khóa `preview_cache_mb`, mặc định 1024) không có cờ, chỉ đổi được từ trang quản trị hoặc file cấu hình. Giá trị không hợp lệ (ví dụ sửa tay file cấu hình) làm chương trình dừng và in ra ô nào sai.

Khi khởi động, chương trình in ra các địa chỉ IPv4 của máy, đúng các giá trị cần nhập vào máy ảnh, địa chỉ trình xem, và lệnh mở tường lửa. Mở trình xem tại `http://<IP máy tính>:8080`. Trình xem chỉ nhận địa chỉ `localhost` hoặc IP (chặn DNS rebinding), nên mở bằng IP chứ không bằng tên máy.

Quy tắc lưu file: ảnh vào thẳng thư mục đã chọn (không chia thư mục theo ngày). Trùng tên không bao giờ ghi đè, file sau được đổi thành `DSC_0001-1.JPG`, `DSC_0001-2.JPG`... Chỉ JPEG hiện trong trình xem. File khác vẫn được giữ trong thư mục nhưng không hiện. File tải dở (mất kết nối giữa chừng) bị xóa và không bao giờ vào danh sách. Ảnh thu nhỏ nằm trong thư mục ẩn `.thumbs`, ảnh xem trước cạnh dài 1500px nằm trong thư mục ẩn `.previews`. Mỗi ảnh thu nhỏ không quá 15 KB và mỗi ảnh xem trước không quá 200 KB: ảnh nhiều chi tiết được nén mạnh hơn, và nếu ở chất lượng 60 vẫn vượt thì được làm nhỏ lại. File có sẵn từ bản cũ mà vượt mức thì được làm lại khi có người mở. Ảnh mới từ máy ảnh có ngay ảnh thu nhỏ và ảnh xem trước; ảnh có sẵn trong thư mục chỉ được làm khi một trình xem cần tới. `.previews` của thư mục đang dùng giữ tối đa `preview_cache_mb` MB (mặc định 1024 MB, khoảng 10.000 ảnh Z5II), `.thumbs` tối đa 256 MB (khoảng 20.000 ảnh): vượt mức thì các ảnh lâu nhất chưa được xem bị xóa, xem lại thì được làm lại. Ảnh gốc không bao giờ bị xóa hay tính vào các mức này.

Trình xem hiện mọi ảnh JPEG có trong thư mục đã chọn, mới nhất ở đầu dải ảnh, và ảnh mới nhất được mở lớn. Ảnh mới từ máy ảnh được thêm vào ngay. Muốn bắt đầu một buổi chụp trống, chọn hoặc tạo một thư mục mới trong hộp thoại khi khởi động.

Thư mục hàng nghìn ảnh vẫn mở nhanh. Khi khởi động hay đổi thư mục, chương trình chỉ đọc tên, kích thước và giờ của từng file, không mở ảnh nào; thông số EXIF được đọc khi ảnh được mở. Trang chỉ tải phần danh sách và ảnh thu nhỏ đang ở trên màn hình. Khi cuộn nhanh, ảnh thu nhỏ đợi tới lúc cuộn chậm lại mới tải, và khi máy chủ hoặc mạng trả lời chậm, trang tải ít ảnh cùng lúc hơn. Một file JPEG hỏng có sẵn trong thư mục (ví dụ tải dở trước khi chương trình tắt) vẫn có ô trong danh sách nhưng không có ảnh.

Trình xem có hai kiểu, đổi bằng hai nút ở đầu trang hoặc phím `g`: **Xem từng ảnh** (ảnh lớn kèm danh sách ảnh; màn hình ngang thì danh sách thành cột bên phải, hai ảnh mỗi hàng) và **Lưới ảnh** (bấm một ảnh thì ảnh phóng to ra từ ô của nó trên nền tối, hoặc dùng phím mũi tên để đi qua các ô rồi nhấn Enter; bấm **← Lưới**, Esc, nút Back, hoặc trên máy cảm ứng vuốt ảnh lên hay xuống, thì ảnh thu nhỏ về ô của nó trong lưới). Máy tính chạy chương trình mặc định xem từng ảnh, máy khác mặc định xem lưới, và lựa chọn được nhớ theo trình duyệt. Điện thoại hoặc cửa sổ có cạnh ngắn dưới 600 px luôn dùng lưới. Khi xem ảnh to, mọi nút nằm trên một thanh ngang phía trên ảnh (tên file, giờ, nút (i), nút xoay, nút Mới nhất), nên không có gì che ảnh. Nút (i) mở bảng thông số (tốc độ, khẩu, ISO, tiêu cự, máy, ống kính, kích thước) đè lên góc ảnh; bấm lại (i), Esc hoặc bấm chỗ khác để đóng. Chuyển ảnh bằng phím mũi tên, vuốt ngang, hoặc bấm (chạm) vào nửa trái của khung ảnh để sang ảnh mới hơn, nửa phải để sang ảnh cũ hơn, kể cả vùng tối cạnh ảnh. Nút < hoặc > chỉ hiện thoáng qua ở mép bên đó, khi vừa chuyển ảnh hoặc khi chuột vừa rê sang nửa bên đó, rồi tự ẩn để không che ảnh. Bấm như vậy thì dấu ‹ hoặc › nháy nhẹ ở mép đó; ở ảnh đầu hay cuối danh sách thì phía không còn ảnh không có dấu và bấm không làm gì. Ảnh mới vào bằng một cú trượt ngắn có mờ dần, không quét cả màn hình (nếu ảnh mới xoay khác ảnh cũ thì chỉ mờ dần). Khi vuốt, ảnh đứng yên; buông tay sau khi vuốt quá 30% bề ngang hoặc vuốt nhanh thì sang ảnh bằng cú trượt ngắn như khi bấm, không thì ảnh giữ nguyên. Giữ phím mũi tên hoặc chuyển thật nhanh thì ảnh đổi ngay, không có hiệu ứng; máy đặt chế độ giảm chuyển động thì mọi hiệu ứng tắt. Bấm gần hai mép thì chuyển ảnh ngay; bấm vào phần giữa ảnh thì trang đợi khoảng 0,3 giây xem có phải bấm đúp không. Bấm đúp vào phần giữa ảnh hoặc chụm hai ngón để phóng to; khi đang phóng to, kéo để di chuyển ảnh và bấm một lần không làm gì. Ở kiểu Xem từng ảnh trên máy cảm ứng, vuốt ảnh lên hoặc xuống thì chuyển sang Lưới ảnh, như nút Lưới. Ảnh lớn hiện ảnh xem trước 1500px; ảnh gốc chỉ được tải khi bạn phóng to hoặc khi xem một ảnh quá 1 giây, nên lướt nhanh qua nhiều ảnh không tải ảnh gốc nào. Trên điện thoại và iPad, ảnh tự xoay một góc vuông khi xoay thì ảnh hiện to hơn (ảnh ngang trên màn hình dọc, ảnh dọc trên màn hình ngang; ảnh gần vuông thì không xoay). Thanh nút xoay theo ảnh, và luôn xem bằng cách xoay máy ngược chiều kim đồng hồ (đầu máy sang trái). Nút **Tự xoay ảnh** trên thanh tắt hoặc bật lại việc này, và lựa chọn được nhớ theo trình duyệt. Máy tính không xoay ảnh và không có nút này. Nút **Mới nhất** sáng màu thành **Ảnh mới ›** khi có ảnh mới trong lúc bạn đang xem ảnh cũ. Trên điện thoại hoặc máy khác (không phải máy chạy chương trình), thanh trên có nút **Tải ảnh về** để lưu ảnh gốc. Trình duyệt nhớ ảnh nào đã tải: nút chuyển thành dấu ✓, ảnh trong lưới có dấu ✓ ở góc, và muốn tải lại thì bấm nút thêm một lần khi nó hiện **Tải lại?**. Trang web không xem được file trong máy, nên dấu này chỉ nhớ theo trình duyệt đó (xóa dữ liệu trình duyệt thì mất). Trên iPhone và iPad, Safari không lưu được file vào app Ảnh, nên nút này chỉ nhắc cách lưu: nhấn giữ ảnh rồi chọn **Thêm vào Ảnh**. Menu này chỉ hiện khi ảnh gốc đã tải xong, để không bao giờ lưu nhầm ảnh xem trước 1500px; bấm nút này thì ảnh gốc được tải ngay. Cách này không đánh dấu ✓.

Đầu trình xem hiện thư mục đang dùng. Trên chính máy tính chạy chương trình (mở bằng `http://localhost:8080`) thấy đường dẫn đầy đủ và nút **Đổi thư mục**. Bấm vào đường dẫn thì thư mục đó mở trong Explorer (Mac: Finder), kể cả ở chế độ `--no-ftp`. Bấm nút thì hộp thoại chọn thư mục hiện trên máy tính đó. Chọn xong, mọi trình xem đang mở chuyển sang ảnh của thư mục mới mà không cần tải lại trang, ảnh tiếp theo từ máy ảnh vào thư mục mới (kể cả khi máy ảnh vẫn giữ kết nối FTP cũ), và thư mục này được nhớ cho lần khởi động sau. Điện thoại hoặc máy khác trong mạng chỉ thấy tên thư mục, không thấy đường dẫn và không có nút đổi. Chế độ `--no-ftp` không cho đổi thư mục, vì FTP server bên ngoài vẫn ghi vào thư mục cũ.

Hàng đầu của trình xem có hai chấm trạng thái. Chấm nhỏ đầu tiên là kết nối của trang tới chương trình trên máy tính (rê chuột vào để xem tên): xanh là đang nối; mất kết nối thì chấm chuyển vàng, chữ **Mất kết nối, đang thử lại…** hiện ngay dưới hàng đầu và trạng thái máy ảnh mờ đi vì có thể đã cũ. Chấm thứ hai kèm chữ là máy ảnh:

- **Máy ảnh đang gửi**: máy ảnh đang có phiên FTP mở.
- **Gửi lần cuối HH:MM**: máy ảnh đã đóng phiên; giờ là lúc ảnh cuối cùng tới. Z5II mở phiên khi có ảnh cần gửi và đóng ngay sau loạt ảnh đó, nên đây là trạng thái bình thường giữa các loạt chụp. Máy ảnh đã đăng nhập mà chưa gửi ảnh nào thì là **Chưa gửi ảnh**.
- **Chưa kết nối**: máy ảnh chưa đăng nhập lần nào từ khi server FTP khởi động, hoặc khởi động lại vì cài đặt FTP vừa đổi.
- **FTP tắt**: chạy với `--no-ftp`, hoặc server FTP đang dừng.
- **Sai mật khẩu** / **Sai user** (màu vàng): lần đăng nhập gần nhất bị từ chối. Chỉ trang quản trị thấy dòng này; máy khác vẫn thấy trạng thái trước đó. IP của máy ảnh chỉ hiện trong thẻ **Cài máy ảnh**.

Trên màn hình hẹp chữ ngắn hơn (**Đang gửi**, **Gửi HH:MM**). Khi xem từng ảnh trên màn hình ngang, cột bên phải bỏ chữ NIKON TETHER để hai chấm nằm ngay hàng đầu. Máy ảnh rời Wi-Fi mà không đóng phiên thì vẫn hiện **Máy ảnh đang gửi** cho tới khi server FTP cắt phiên im lặng (sau 5 phút).

## Trang trên máy tính chạy chương trình

Trình duyệt trên chính máy tính chạy `tether.py` (mở bằng `http://localhost:8080`) là trang quản trị. Mọi máy khác trong mạng chỉ xem ảnh: không thấy nút, không thấy mật khẩu, và khi thư mục còn trống chỉ hiện "Đang chờ ảnh từ máy ảnh…". Không cần đăng nhập.

Thẻ **Cài máy ảnh** tự mở khi thư mục còn trống và tự đóng khi ảnh đầu tiên tới (trừ khi đang mở phần sửa cài đặt). Khi đã có ảnh, nút **Cài máy ảnh** (hình máy ảnh trên màn hình hẹp) ở đầu trang mở lại thẻ. Thẻ có:

- Các bước trong menu Z5II, với hai tab: **Cùng router Wi-Fi** (mặc định) và **Máy ảnh phát Wi-Fi (Access point)**; trình duyệt nhớ tab đã chọn. Cả hai tab dùng chung đúng các giá trị cần nhập vào profile FTP: mọi IPv4 của máy, cổng, user, mật khẩu, PASV ON, Folder `/`. Khi thẻ đang mở, danh sách IPv4 và mã QR tự cập nhật mỗi vài giây, nên máy tính vừa nối vào Wi-Fi của máy ảnh thấy IP mới mà không cần tải lại.
- Trạng thái máy ảnh, cập nhật ngay khi đổi: chưa kết nối, đang kết nối hay đã ngắt (kèm IP và giờ đăng nhập), hoặc đăng nhập sai User hay sai Password. Kèm tên và giờ của ảnh mới nhất.
- Một mã QR cho mỗi địa chỉ trình xem trong mạng LAN, để điện thoại quét. Mã được vẽ ngay trong trình duyệt bằng `nikon_tether/static/qrcode.js` (qrcode-generator 1.4.4, MIT), không cần internet.
- **Sửa cài đặt**: User (1 đến 32 ký tự: chữ không dấu, số, `.` `_` `-`; không dùng `anonymous`, vì pyftpdlib cho tên đó vào với mật khẩu bất kỳ), Password (4 đến 32 ký tự ASCII, không dấu cách), cổng FTP, dải cổng PASV (1024 đến 65535), cổng trình xem, dung lượng ảnh xem trước (100 đến 1048576 MB). Giới hạn ký tự của bàn phím Z5II chưa được kiểm tra, nên các quy tắc này cố ý chặt.

Bấm **Lưu và áp dụng** thì FTP server khởi động lại với giá trị mới mà không cần tắt chương trình. Máy ảnh đang kết nối bị ngắt và phải đăng nhập lại bằng giá trị mới, nên hãy sửa profile trong máy ảnh. Chỉ đổi dung lượng ảnh xem trước thì FTP không khởi động lại; ảnh xem trước vượt mức mới được xóa dần ở chế độ nền. Giá trị sai, hoặc cổng đang có chương trình khác dùng, thì báo lỗi ngay dưới ô đó và server cũ vẫn chạy như trước. Chỉ những giá trị vừa đổi được lưu vào `~/.nikon-tether.json`, và Terminal in lại toàn bộ hướng dẫn với giá trị mới.

Đổi cổng trình xem: cổng mới được mở trước, rồi trang quản trị tự chuyển sang `http://localhost:<cổng mới>`. Cổng cũ được đóng, nên điện thoại và iPad đang xem báo mất kết nối và phải mở lại bằng địa chỉ mới (mã QR đã đổi theo). Nhớ mở cổng mới trong tường lửa.

Ở chế độ `--no-ftp`, thẻ chỉ nói rằng FTP đang tắt, hiện mã QR và cho đổi cổng trình xem và dung lượng ảnh xem trước.

### Xóa ảnh

Chỉ trang quản trị xóa được ảnh. Xóa một ảnh: nút thùng rác trên thanh ảnh khi đang xem từng ảnh, hoặc phím Delete (⌫ trên Mac). Xóa nhiều ảnh: ở lưới ảnh bấm nút **Chọn ảnh để xóa** (ô có dấu tích ở đầu trang), bấm từng ảnh để chọn hoặc bỏ chọn, giữ Shift khi bấm để chọn cả dãy từ ảnh bấm trước, rồi bấm **Xóa** (hoặc phím Delete). Esc thoát chế độ chọn.

Trước khi xóa, trang hỏi lại bằng một hộp thoại nói số ảnh và nơi chúng sẽ tới. Ảnh vào Thùng rác của máy tính (Thùng rác trên macOS, Recycle Bin trên Windows, thùng rác freedesktop trên Linux), lấy lại được bằng **Put Back** / **Restore**; ảnh lấy lại hiện trong trình xem từ lần chạy sau (với `--no-ftp` thì ngay, như một ảnh mới tới). Ảnh thu nhỏ và ảnh xem trước của chúng bị xóa hẳn (sẽ được làm lại khi cần). Nếu thư mục nằm trên ổ không có Thùng rác (ổ mạng, ổ chỉ đọc; trên Windows là mọi ổ không phải ổ cứng gắn trong, kể cả USB), hộp thoại nói trước rằng ảnh sẽ bị xóa vĩnh viễn. Mọi máy đang xem bỏ các ảnh đó ngay, giữ nguyên chỗ đang cuộn; ảnh đang mở bị xóa thì chuyển sang ảnh cũ hơn kế bên. Ảnh còn đang được ghi vào (khi một FTP server khác ghi tiếp) và ảnh mà máy tính không cho xóa được báo riêng từng ảnh, các ảnh khác vẫn được xóa.

Thùng rác được gọi qua hệ điều hành bằng thư viện chuẩn của Python (ctypes), không cần cài thêm gì: trên macOS là `NSFileManager trashItemAtURL`, không cần quyền điều khiển Finder; trên Windows là `SHFileOperationW` với `FOF_ALLOWUNDO`.

Giới hạn đã biết: một giá trị sửa trên trang mà chỉ hợp lệ khi đi cùng một cờ của lần chạy này (ví dụ cổng FTP 8080 khi đang chạy với `--http-port 9000`) vẫn được lưu, nên lần chạy sau không có cờ đó dừng ngay với thông báo cổng trùng; và nếu `~/.nikon-tether.json` là symlink thì lần ghi đầu tiên (lưu cài đặt hoặc đổi thư mục) thay symlink bằng một file thường, file đích giữ nguyên.

## Chia sẻ album cho gia đình

Mỗi album là một thư mục bất kỳ trên máy tính này, không phụ thuộc thư mục máy ảnh đang gửi vào (thư mục máy ảnh cũng làm album được). Mỗi album có một link bí mật riêng. Ai có link chỉ xem, phóng to và tải ảnh gốc của đúng album đó, trên cùng trang xem ảnh; không xóa, không sửa, không thấy album khác, không thấy thư mục máy ảnh hay cài đặt. Ảnh mới vào thư mục hiện trên trang của người xem mà không cần tải lại.

Trên trang quản trị, bấm nút **Chia sẻ album** (hình ba chấm nối nhau ở đầu trang; trên màn hình hẹp là nút trong thẻ **Cài máy ảnh**):

1. **Thêm album…**, chọn thư mục. Tên album mặc định là tên thư mục, sửa ngay trong ô tên.
2. **Bật chia sẻ**. Mỗi album có hai link, mỗi link có nút chép và mã QR:
   - **Trong nhà**: `http://<IP máy này>:8090/a/<mã>/`, cho người cùng Wi-Fi với máy này, kể cả khi không có Internet (máy ảnh phát Wi-Fi, máy này phát Wi-Fi). Nhanh nhất. Cổng 8090 cần mở trong tường lửa như cổng trình xem.
   - **Ở xa**: `https://<tên máy>.<tailnet>.ts.net/a/<mã>/`, qua [Tailscale Funnel](https://tailscale.com/kb/1223/funnel), miễn phí. Người xem không cần cài gì.
3. Gửi link cho người nhà.

Link giữ nguyên khi tắt mở chương trình và khi khởi động lại máy: mã của album, cổng 8090 và trạng thái bật chia sẻ nằm trong `~/.nikon-tether.json`, còn Funnel do Tailscale tự bật lại. Người nhà chỉ xem được khi máy này bật và đang chạy Nikon Tether. Xem ở xa thì ảnh đi ra từ mạng nhà, nên tốc độ tải tùy tốc độ upload của mạng (ảnh gốc Z5II khoảng 10 MB một tấm).

- **Đổi link**: album có mã mới. Link cũ, kể cả trang đang mở, chỉ còn trang báo "Link này không dùng được nữa" trong vòng vài giây. Dùng khi link lỡ gửi nhầm người.
- **Bỏ chia sẻ**: album và link của nó không còn; ảnh trong thư mục vẫn giữ nguyên.
- **Tắt chia sẻ**: đóng cổng 8090 và tắt Funnel của chương trình. Mọi link ngừng hoạt động cho tới khi bật lại, rồi lại dùng được như cũ.

Link ở xa cần Tailscale trên máy này, một lần:

1. Cài Tailscale ([tailscale.com/download](https://tailscale.com/download); Windows cũng có `winget install tailscale.tailscale`), mở ứng dụng và đăng nhập (tài khoản miễn phí).
2. Trong [trang DNS của Tailscale](https://login.tailscale.com/admin/dns), bật **HTTPS Certificates**.
3. Cho máy này dùng Funnel: thêm quyền `funnel` trong **Access controls** theo [hướng dẫn của Tailscale](https://tailscale.com/kb/1223/funnel).

Thiếu bước nào thì thẻ chia sẻ nói đúng bước đó, có nút **Kiểm tra lại**, và chương trình không đổi gì trong Tailscale. Chương trình chỉ chạy `tailscale funnel --bg --yes --https=443 8090` khi cổng 443 của Funnel chưa chia sẻ thứ gì khác, và khi tắt chỉ gỡ đúng mục đó (`tailscale funnel --https=443 --yes off`). Nếu Funnel đang dùng cho việc khác, thẻ báo và không ghi đè. Link trong nhà vẫn chạy khi thiếu Tailscale.

Cổng cho link album đổi bằng `--share-port` (giá trị đó được lưu lại cho các lần sau). Nếu cổng đó trùng cổng khác hoặc đang bị chương trình khác dùng, chương trình vẫn chạy bình thường, chỉ thẻ chia sẻ báo cổng bận. Funnel do chương trình bật sẽ tự chuyển sang cổng mới khi khởi động lại. Nếu bấm **Tắt chia sẻ** lúc Tailscale đang tắt, Funnel được gỡ ở lần chạy sau.

An toàn: link là chìa khóa duy nhất (mã ngẫu nhiên 144 bit), nên chỉ gửi cho người cần xem. Cổng 8090 không bao giờ là trang quản trị, kể cả với kết nối từ chính máy này (Funnel đi vào từ `127.0.0.1`): mọi yêu cầu ở đó chỉ xem được album có trong link, các route khác trả `404`, mã sai hoặc cũ trả trang `403`. File trong album là symlink trỏ ra ngoài thư mục album không được gửi. Mỗi người xem được tối đa khoảng 200 yêu cầu mỗi giây (đủ để lướt nhanh qua album vài nghìn ảnh) và 16 luồng cập nhật mở cùng lúc, để một link bị lộ không chiếm hết máy.

Album nằm trên thư mục máy ảnh đang gửi vào thì ảnh mới hiện cho người xem cùng lúc với trang trong mạng LAN, và ảnh xóa trên trang quản trị cũng biến mất ở họ. Album trên thư mục khác thấy ảnh chép vào bằng tay sau khoảng một đến hai giây (chương trình kiểm tra thư mục mỗi giây). Album trên ổ đã rút (hoặc thư mục máy này không được đọc) trả trang `503` báo album tạm thời chưa mở được và tự thử lại; trang đang mở giữ ảnh cũ và tự cập nhật khi ổ được cắm lại.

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

### Cách B: access point mode (máy ảnh phát Wi-Fi, máy tính nối vào)

Máy ảnh tự phát Wi-Fi, máy tính nối vào đó và vẫn là nơi chạy FTP server. Thẻ **Cài máy ảnh** có tab **Máy ảnh phát Wi-Fi (Access point)** với đúng các bước dưới đây.

1. Chạy `tether.py` trên máy tính.
2. Trên máy ảnh: Network menu > Connect to FTP server > Network settings > Create profile > Connection wizard.
3. Đặt tên profile, chọn Direct connection to computer. Máy ảnh hiện SSID và encryption key.
4. Trên máy tính: mở danh sách Wi-Fi (macOS: biểu tượng Wi-Fi trên thanh menu; Windows: biểu tượng mạng trên taskbar), chọn SSID của máy ảnh và nhập encryption key. Máy tính sẽ mất Internet trong lúc nối, trừ khi còn có kết nối mạng dây.
5. Máy ảnh hỏi tiếp thông tin FTP server:
   - Server type: FTP
   - Address: IP mới của máy tính trong Wi-Fi của máy ảnh. Thẻ **Cài máy ảnh** tự cập nhật danh sách IP vài giây sau khi máy tính nối xong, nên không cần tải lại trang. Terminal chỉ in các IP có lúc khởi động, hãy xem IP trên thẻ.
   - Port: 2121 (hoặc giá trị bạn đặt)
   - Anonymous login: tắt
   - User / Password: `nikon` / mật khẩu in ra khi khởi động (hoặc giá trị bạn đặt)
   - PASV mode: ON
   - Destination folder: `/`
6. Lưu profile. Khi tên profile trong Connect to FTP server chuyển xanh là đã nối; nếu chưa, nối lại Wi-Fi của máy ảnh trên máy tính.
7. Options > Auto upload: ON, Options > Upload RAW + JPEG as: JPEG only.
8. Điện thoại hoặc iPad muốn xem ảnh cũng phải nối vào Wi-Fi của máy ảnh. Mã QR trên thẻ **Cài máy ảnh** dùng địa chỉ mới.

Tên menu theo sách hướng dẫn Nikon Z5II, có thể khác nhẹ theo firmware.

## Tường lửa

Cần cho phép kết nối đến: TCP 2121 (FTP), TCP 60000-60100 (dữ liệu FTP thụ động), TCP 8080 (trình xem), TCP 8090 (link album trong nhà, chỉ khi bật chia sẻ).

Windows, chạy một lần trong PowerShell hoặc CMD với quyền Administrator (cũng được in ra khi khởi động):

```
netsh advfirewall firewall add rule name="Nikon Tether FTP" dir=in action=allow protocol=TCP localport=2121
netsh advfirewall firewall add rule name="Nikon Tether FTP passive" dir=in action=allow protocol=TCP localport=60000-60100
netsh advfirewall firewall add rule name="Nikon Tether HTTP" dir=in action=allow protocol=TCP localport=8080
netsh advfirewall firewall add rule name="Nikon Tether album" dir=in action=allow protocol=TCP localport=8090
```

macOS: khi hộp thoại "Allow incoming network connections" hiện cho Python, chọn Allow. Nếu đã từ chối: System Settings > Network > Firewall, thêm Python vào danh sách được phép hoặc tắt Firewall.

## Khắc phục sự cố

- **Máy ảnh báo lỗi kết nối FTP:** kiểm tra IP đúng mạng với máy ảnh, tường lửa đã mở cả cổng 2121 lẫn dải 60000-60100, PASV mode đang ON, mật khẩu đúng. Log của `tether.py` hiện từng lệnh FTP, xem máy ảnh có tới được server không.
- **Máy ảnh đăng nhập được nhưng ảnh không lên:** thường là cổng thụ động bị chặn. Nikon cho phép cổng trong khoảng 32768-61000, mặc định 60000-60100 nằm trong khoảng này. Nếu đổi `--passive-ports`, hãy mở đúng dải đó trong tường lửa.
- **Có nhiều IP được in ra:** các IP của card ảo (VPN, WSL, Hyper-V) cũng hiện. Chọn IP cùng dải mạng với máy ảnh.
- **Trình xem báo "Mất kết nối":** trình duyệt tự kết nối lại mỗi 2 giây và tự đồng bộ ảnh bị lỡ. Ngoài luồng sự kiện, trang còn hỏi danh sách mỗi 10 giây và khi được mở lại, nên ảnh mới vẫn hiện (chậm tối đa khoảng 10 giây) cả khi mạng di động hay proxy chặn luồng sự kiện. Nếu mãi không được, kiểm tra `tether.py` còn chạy và cổng 8080 được mở.
- **Cổng đang bận:** đổi cổng trong thẻ **Cài máy ảnh** (hoặc `--ftp-port`, `--http-port` cho một lần chạy), và cập nhật lại profile trong máy ảnh nếu đổi cổng FTP.
- **Thẻ Cài máy ảnh báo đăng nhập sai:** ô User hoặc Password trong profile FTP của máy ảnh không khớp với giá trị trong thẻ **Cài máy ảnh**.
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

## API danh sách ảnh

Trang xem ảnh dùng các route dưới đây, với đường dẫn tương đối, nên cùng một trang chạy ở `/` (trình xem trong LAN) và ở `/a/<mã>/` (album; mọi route bên dưới nằm sau tiền tố đó). Một server khác phục vụ cùng trang (ví dụ app Android) cần làm đúng như vậy.

Ngoài `/events`, trang hỏi `GET api/photos?limit=1` mỗi 10 giây (khi tab đang hiện), khi tab hiện lại, khi cửa sổ được chọn, khi có mạng lại, và khi luồng sự kiện bị server từ chối; `epoch` hoặc `total` khác với trang đang có thì nó đồng bộ lại. Trả `403` thì trang tải lại, để hiện trang báo link không dùng được. Trả `503` (thư mục album tạm thời không đọc được) thì trang giữ nguyên và hỏi lại lần sau.

Mỗi ảnh có một `index`, là thứ tự của nó trong thư mục tính từ ảnh cũ nhất (0). Khi lập danh sách, ảnh có sẵn được xếp theo giờ sửa file rồi theo tên; ảnh mới tới nhận index kế tiếp. Danh sách được gọi tên bằng `epoch` (một chuỗi bất kỳ), và trong một `epoch` index của một ảnh không bao giờ đổi. `epoch` đổi khi danh sách được lập lại (khởi động, đổi thư mục) và khi xóa ảnh: các ảnh còn lại giữ thứ tự, được đánh số lại liền từ 0. Trang thấy `epoch` lạ thì bỏ mọi index đã biết và tải lại từ đầu; riêng khi xóa ảnh, sự kiện `photos-deleted` cho trang tự đánh số lại mà không phải tải lại.

- `GET /api/photos?before=<i>&limit=<n>`: các ảnh có index từ `max(0, b - n)` tới `b - 1`, với `b` là `before` kẹp vào 0 tới `total` (thiếu `before` thì `b = total`, tức các ảnh mới nhất). `limit` mặc định 200, kẹp vào 1 tới 1000. Tham số không phải số nguyên thì `400`. Ảnh cũ trước, mới sau:

  ```json
  {"epoch": "3f9c1a2b7d4e", "total": 10000,
   "photos": [{"index": 9999, "name": "DSC_9999.JPG", "received_at": 1794988987.22, "bytes": 10483210}]}
  ```

  `received_at` là giây Unix: giờ sửa file với ảnh có sẵn, giờ nhận với ảnh mới. Trang thêm nó vào URL ảnh (`?v=`) để trình duyệt giữ ảnh trong cache. Danh sách không mở file ảnh nên không có EXIF.
- `GET /api/photos/<tên>`: các trường trên, cộng `width` và `height` (đã xoay theo EXIF Orientation) và `exif` gồm `model`, `lens`, `shutter` (như `"1/250"`), `aperture` (như `"f/2.8"`), `iso` (số nguyên), `focal_length` (như `"50mm"`). Trường nào không đọc được thì là `null`. Các trường này nằm ở đầu file, nên ảnh bị cắt ngắn vẫn có chúng; file không mở được như JPEG thì mọi trường đó `null`. Tên không có trong danh sách thì `404`. Trang gọi route này khi hiện một ảnh, và cho hai ảnh hai bên.
- `GET /events` (Server-Sent Events): `photo-added` có data là một mục của danh sách như trên cộng `epoch` của danh sách đó, với `index` bằng `total` trước đó, hoặc bằng index của một ảnh đã có khi file của nó đổi cỡ (với `--no-ftp`, lúc server FTP kia tải tiếp một ảnh bị ngắt từ trước khi khởi động): trang thay mục đó, giữ nguyên chỗ của nó; `folder-changed` có data `{"name": "<tên thư mục>", "epoch": "<epoch mới>"}`; `photos-deleted` có data `{"epoch": "<epoch cũ>", "next_epoch": "<epoch mới>", "indexes": [3, 7, 8], "total": 97}`, với `indexes` (tăng dần) là index trong `epoch` cũ của các ảnh vừa bị xóa và `total` là số ảnh còn lại. Ảnh có index `i` không bị xóa có index mới `i - (số phần tử của indexes nhỏ hơn i)`. Trang đang ở `epoch` cũ thì đánh số lại các ảnh, lựa chọn và chỗ cuộn của nó theo cách đó rồi dùng `next_epoch`; trang đã ở `next_epoch` thì bỏ qua; trang ở `epoch` khác thì tải lại từ đầu. Trang thấy `index` lớn hơn số ảnh nó biết thì tự tải phần thiếu. `camera` có data là trạng thái máy ảnh, gửi ngay khi luồng mở và mỗi khi trạng thái đổi: `{"state": "connected", "last_sent": 1763441300.2}`. `state` là `connected` (máy ảnh đang có phiên FTP đã đăng nhập), `idle` (đã đăng nhập ít nhất một lần, giờ không còn phiên nào), `none` (chưa đăng nhập lần nào từ khi server FTP khởi động), `ftp_down` (server FTP đang dừng, xem mã `ftp_down` ở [API của trang quản trị](#api-của-trang-quản-trị)) hoặc `ftp_off` (`--no-ftp`). `last_sent` là giây Unix lúc ảnh cuối cùng từ máy ảnh được nhận, hoặc `null`. Cả hai về `none` và `null` mỗi khi server FTP khởi động lại. Luồng mở từ loopback nhận thêm các trường của `GET /api/admin/status`; luồng từ máy khác không bao giờ có IP hay lần đăng nhập sai. Trang ẩn chấm máy ảnh cho tới khi nhận sự kiện này, nên server không gửi nó thì trang vẫn chạy.
- `GET /thumbs/<tên>` (cạnh dài 320px, tối đa 15.000 byte), `GET /previews/<tên>` (1500px, tối đa 200.000 byte; ảnh quá nhiều chi tiết thì cạnh dài nhỏ hơn), `GET /photos/<tên>` (file gốc): JPEG, `Cache-Control: private, max-age=21600` (trình duyệt giữ tối đa 6 giờ, để dùng lâu với nhiều ảnh không dồn cache). Ảnh thu nhỏ và ảnh xem trước được làm khi được hỏi lần đầu (ảnh mới tới thì làm ngay), nên lần hỏi đầu có thể chậm. Ảnh hỏng trả `500`.

  Giới hạn `.thumbs` và `.previews`: mỗi lần trả một file có sẵn, server ghi giờ đó vào atime của file (giữ nguyên mtime, vì mtime so với ảnh gốc cho biết file còn đúng không). Khi tổng cỡ các file trong một thư mục đó của thư mục ảnh đang dùng vượt mức của nó (`.previews`: `preview_cache_mb` × 1048576 byte; `.thumbs`: 256 MiB), server xóa các file có atime cũ nhất cho tới khi tổng còn dưới 90% mức đó, chạy nền nên không request nào phải chờ. Việc kiểm tra chạy lúc khởi động, khi đổi thư mục, khi đổi mức, và mỗi lần một file mới làm xong đẩy tổng đã biết qua mức. Cùng lúc đó, file `.tmp` (ảnh làm dở bị bỏ lại sau một lần tắt đột ngột hay đầy đĩa) bị xóa. Không xóa file đang được làm, đang được gửi cho một trình xem hay đang bị xóa cùng ảnh gốc, và không đụng tới gì ngoài hai thư mục đó.

  Các giới hạn khác, để chạy lâu không phình bộ nhớ: mỗi luồng `/events` giữ tối đa 1000 sự kiện chưa gửi; trình xem chậm hơn thế bị đóng luồng và tự kết nối lại, rồi tải lại danh sách như sau khi mất mạng. Tối đa 128 luồng `/events` cùng lúc: luồng thứ 129 đóng luồng cũ nhất, vì một tab bỏ quên vẫn giữ luồng của nó mãi. Server trình xem nhận tối đa 256 kết nối cùng lúc (kết nối thứ 257 nhận `503` với `Retry-After: 2`) và đóng kết nối không gửi gì trong 60 giây; một điện thoại đang xem lưới giữ khoảng 6 kết nối. Trang gặp `503` thì hỏi lại sau `Retry-After` (ảnh thì sau 2 giây, vì thẻ ảnh không đọc được header), gấp đôi thời gian chờ mỗi lần, tối đa 3 lần; trong lúc chờ, hàng đợi ảnh thu nhỏ dừng hẳn. Trên macOS và Linux, tether nâng giới hạn file mở của nó lên đủ cho mỗi kết nối một file đang gửi. Server FTP giữ tối đa 64 socket, tính cả cổng nghe và kết nối dữ liệu (quá thì `421`), và 8 phiên mỗi IP: phiên thứ 9 từ cùng một IP đóng phiên cũ nhất của IP đó, vì máy ảnh rớt Wi-Fi để lại phiên trông như còn mở tới 5 phút. Server nhớ EXIF của 1000 ảnh xem gần nhất, và khi ảnh tới nhanh hơn tốc độ làm ảnh thu nhỏ thì chỉ làm trước cho 500 ảnh mới nhất; ảnh cũ hơn được làm khi có trình xem mở.

## API của trang quản trị

Phần quản trị của trang `nikon_tether/static/index.html` dùng các route dưới đây, cùng với hai route đã có: `GET /api/folder` (trường `local: true` là thứ bật thẻ **Cài máy ảnh** và nút xóa ảnh; `album: true` trên trang album, với `name` là tên album) và `GET /qrcode.js` (file `nikon_tether/static/qrcode.js`, chỉ trang quản trị tải). Một server khác (ví dụ app Android) phục vụ cùng trang đó cần làm đúng các route này, ngoài các route xem ảnh ở [API danh sách ảnh](#api-danh-sách-ảnh) và `/`.

Mọi route quản trị chỉ trả lời khi kết nối đến từ loopback (`127.0.0.0/8`, `::1`); máy khác nhận `403`. Route ghi còn yêu cầu header `Origin` là `http://localhost:<cổng>`, `http://127.0.0.1:<cổng>` hoặc `http://[::1]:<cổng>` với đúng cổng trình xem, và `Content-Type: application/json`; thiếu thì `403`. Header `Host` phải là `localhost` hoặc một địa chỉ IP (chặn DNS rebinding), như mọi route khác. Thứ tự kiểm tra: `Host`, route có tồn tại (`404`), nguồn gửi (`403`), rồi mới phân tích body JSON.

Settings (JSON) có dạng sau. `ftp` là `null` khi chạy với `--no-ftp`. Mọi cổng là số nguyên JSON (không nhận `true`, `21.0` hay chuỗi).

```json
{
  "http_port": 8080,
  "preview_cache_mb": 1024,
  "ftp": {"user": "nikon", "password": "12345678", "port": 2121, "passive_ports": [60000, 60100]}
}
```

| Trường | Quy tắc |
| --- | --- |
| `http_port`, `ftp.port` | 1 đến 65535 |
| `ftp.user` | 1 đến 32 ký tự `A-Z a-z 0-9 . _ -`, không phải `anonymous` (không phân biệt hoa thường) |
| `ftp.password` | 4 đến 32 ký tự ASCII in được từ `!` (0x21) tới `~` (0x7E), tức không có dấu cách |
| `ftp.passive_ports` | mảng `[thấp, cao]`, 1024 ≤ thấp ≤ cao ≤ 65535 |
| `preview_cache_mb` | số nguyên MB từ 100 đến 1048576, có cả khi `ftp` là `null`; đổi nó không khởi động lại FTP |
| giữa các trường | `ftp.port` khác `http_port`; cả hai nằm ngoài dải PASV |

`GET /api/admin/settings` trả `200`:

```json
{"settings": {...settings...}, "addresses": ["192.168.1.20"], "saved": true}
```

`addresses` là các IPv4 trong mạng LAN của máy (không có loopback và link-local), dùng cho bước Address và mã QR `http://<ip>:<http_port>`. `saved` là `false` khi lần lưu gần nhất đã áp dụng nhưng không ghi được vào file cấu hình.

`GET /api/admin/status` trả `200` với trạng thái máy ảnh: các trường của sự kiện `camera` trên `/events`, cộng `ip` và `at` (giây Unix) của lần đăng nhập thành công gần nhất khi `state` là `connected` hoặc `idle`. Có thêm trạng thái `login_failed` khi không còn phiên nào mà lần đăng nhập gần nhất bị từ chối, với `ip`, `at` và `wrong` của lần đó; trạng thái này còn tới lần đăng nhập thành công sau. Mật khẩu đã thử không bao giờ có trong đây. Trạng thái về `none` mỗi khi cài đặt FTP đổi, và là `ftp_down` khi server FTP đang dừng (xem mã `ftp_down` bên dưới). Trang quản trị không gọi route này mà đọc cùng dữ liệu đó từ `/events`.

```json
{"camera": {"state": "none", "last_sent": null}}
{"camera": {"state": "ftp_down", "last_sent": null}}
{"camera": {"state": "ftp_off", "last_sent": null}}
{"camera": {"state": "connected", "last_sent": null, "ip": "192.168.1.31", "at": 1763441234.5}}
{"camera": {"state": "idle", "last_sent": 1763441300.2, "ip": "192.168.1.31", "at": 1763441234.5}}
{"camera": {"state": "login_failed", "last_sent": null, "ip": "192.168.1.31", "at": 1763441230.1, "wrong": "password"}}
```

`wrong` là `"user"` khi tên đăng nhập không khớp, ngược lại là `"password"`.

`GET /api/admin/share` trả `200` với thẻ chia sẻ:

```json
{"on": true, "listening": true, "error": null, "port": 8090, "addresses": ["192.168.1.20"], "platform": "darwin",
 "remote": {"state": "on", "url": "https://may-anh.tail1234.ts.net", "detail": null},
 "albums": [{"id": "a1b2c3d4", "name": "Đám cưới", "path": "/Users/me/Pictures/Cuoi", "secret": "Kq3vX9tLm2PzR7wY5nB8cD1e", "count": 1500}]}
```

`remote` là `null` khi chia sẻ tắt. `remote.state` là `on`, `off` (Tailscale sẵn sàng, Funnel chưa trỏ vào cổng album), `missing`, `stopped`, `needs_login`, `no_https`, `no_funnel`, `port_blocked`, `busy` (443 đang chia sẻ thứ khác), `stale` (Funnel còn trỏ vào cổng album cũ của chương trình; bật lại sẽ chuyển nó) hoặc `failed` (với `detail` là dòng lỗi của tailscale). `count` là `null` khi thư mục album không còn. `error` là `port_in_use` khi cổng album đang bị chương trình khác dùng. Link của album là `remote.url + "/a/" + secret + "/"` và `http://<địa chỉ>:<port>/a/<secret>/`. Luồng `/events` từ loopback nhận sự kiện `share` (data `{}`) mỗi khi thẻ này có thể đã đổi; trang hỏi lại route trên.

Các route ghi của thẻ, cùng điều kiện như mọi route ghi, body là object JSON, trả `200` với cùng body như trên:

- `POST /api/admin/share/on`, `POST /api/admin/share/off`: bật hoặc tắt chia sẻ. Bật lại khi đang bật thì chỉ kiểm tra lại Tailscale và bật Funnel nếu cần.
- `POST /api/admin/share/albums/add` (body `{}`): mở hộp thoại chọn thư mục trên máy này (`409` khi một hộp thoại đang mở); bấm hủy thì không đổi gì.
- `POST /api/admin/share/albums/rename` `{"id": "...", "name": "..."}`, `.../albums/link` `{"id": "..."}` (đổi mã), `.../albums/remove` `{"id": "..."}`.

Lỗi trả `{"error": "<mã>"}`: `400` `invalid_name` (tên 1 đến 80 ký tự in được) hoặc `not_a_folder`, `404` `no_album`, `409` `duplicate` (thư mục đã là một album), `500` `unsaved` (không ghi được file cấu hình: album không đổi, bật chia sẻ không có tác dụng, còn tắt chia sẻ vẫn tắt ngay nhưng lần chạy sau lại bật).

`POST /api/admin/settings` với body là settings đầy đủ:

- `200` với cùng body như `GET /api/admin/settings`, khi đã áp dụng xong. Nếu `http_port` đổi, server đã mở cổng mới trước khi trả lời và đóng cổng cũ (kể cả các luồng `/events` đang mở) ngay sau khi trả lời. Trang chuyển sang cổng mới, cùng tên host.
- `400` với `{"errors": {"<trường>": "<mã>"}}` khi có lỗi. Cài đặt đang chạy giữ nguyên và server cũ vẫn chạy, trừ khi có mã `ftp_down`. Nếu lỗi xảy ra khi đổi FTP trên cùng cổng, server FTP cũ đã được khởi động lại nên máy ảnh phải đăng nhập lại. Nếu FTP đang dừng từ một lần lưu trước, mọi lần lưu đều thử mở lại nó; còn dừng thì `/api/admin/status` vẫn báo `ftp_down`. Trường là `http_port`, `preview_cache_mb`, `ftp.user`, `ftp.password`, `ftp.port`, `ftp.passive_ports`; `ftp` khi có `ftp` mà FTP đang tắt hoặc ngược lại; `""` cho lỗi của cả lần lưu, với mã `invalid` (body không phải một object JSON), `folder_missing` (thư mục ảnh không còn, mà FTP cần nó để khởi động lại; server cũ vẫn chạy) hoặc `ftp_down` (server FTP cũ đã dừng để nhường cổng và không mở lại được; máy ảnh không gửi được ảnh cho tới khi một lần lưu sau thành công, kể cả lưu lại đúng các giá trị cũ). Mã là `invalid` (sai quy tắc), `conflict` (trùng cổng khác), `held` (cổng đang được server kia của chính chương trình giữ, ví dụ đổi chỗ cổng FTP và cổng trình xem trong một lần lưu; cổng mới luôn được mở trước khi cổng cũ đóng nên việc này phải làm qua hai lần lưu), `in_use` (cổng đang có chương trình khác dùng), `unavailable` (không mở được cổng vì lý do khác), hoặc `reserved` (`ftp.user` là `anonymous`: pyftpdlib cho tên này đăng nhập với mật khẩu bất kỳ). Trang tự viết câu báo lỗi tiếng Việt từ mã.
- `409` khi một lần lưu khác đang được áp dụng.
- `500` với một dòng chữ khi lỗi không lường trước; server cũ đã được mở lại như trước lần lưu, chi tiết nằm trong log ở Terminal.

Chỉ các giá trị khác với giá trị đang chạy được ghi vào file cấu hình. Nếu ghi file thất bại, cài đặt mới vẫn chạy và trả `200` với `"saved": false`; lỗi được ghi vào log ở Terminal. Lần lưu sau, kể cả lưu lại đúng các giá trị đó, ghi lại những giá trị chưa ghi được.

`GET /api/folder/trash` trả `200` với `{"trash": true}` khi ổ chứa thư mục đang dùng có Thùng rác, `{"trash": false}` khi không. Trang hỏi route này mỗi lần mở hộp thoại xóa.

`POST /api/photos/delete` (là route ghi, cùng điều kiện loopback, `Origin` và `Content-Type` như trên; có cả khi chạy `--no-ftp`) với body:

```json
{"epoch": "3f9c1a2b7d4e", "indexes": [3, 7, 8], "permanent": false}
```

`epoch` và `indexes` là những gì trang thấy khi mở hộp thoại hỏi lại; `permanent` là `true` khi hộp thoại đã nói ảnh sẽ bị xóa vĩnh viễn (tức `GET /api/folder/trash` trả `false`). Body tới 1 MiB; các route ghi khác nhận tới 64 KiB.

- `200` với `{"deleted": ["DSC_0003.JPG"], "failed": [{"name": "DSC_0007.JPG", "reason": "receiving"}]}`. Mỗi ảnh được chuyển vào Thùng rác (hoặc xóa hẳn khi `permanent`), ảnh thu nhỏ và ảnh xem trước của nó bị xóa, rồi danh sách được đánh số lại dưới `epoch` mới và mọi luồng `/events` nhận `photos-deleted` (chỉ khi có ít nhất một ảnh bị xóa). Ảnh mà file đã không còn trong thư mục cũng tính là đã xóa. `reason` là `receiving` (cỡ file khác với danh sách, tức còn đang được ghi) hoặc `failed` (Thùng rác hay ổ đĩa từ chối; chi tiết trong log ở Terminal). Ảnh không xóa được vẫn ở trong danh sách.
- `409` với `{"error": "stale"}` khi `epoch` không còn là danh sách hiện tại (ảnh vừa bị xóa từ trang khác, hoặc đã đổi thư mục): index lúc đó có thể trỏ tới ảnh khác, nên không ảnh nào bị xóa. `{"error": "trash"}` khi `permanent` không khớp với việc ổ có Thùng rác hay không.
- `400` khi body sai dạng (`indexes` phải là mảng số nguyên JSON, `permanent` là `true`/`false`) hoặc có index ngoài danh sách.

## Chạy test

```
python -m unittest discover -s tests -v
```

`tests/test_public.py` kiểm tra cổng album với một `tailscale` giả (`tests/fake_tailscale.py`), không chạm mạng thật hay tailnet của máy chạy test.

Test giả lập máy ảnh bằng ftplib (PASV) trên cổng ngẫu nhiên, không cần mạng thật.
