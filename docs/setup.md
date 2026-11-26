# Cài đặt và chạy

## Cách nhanh nhất

Bấm đúp `run.command` (Mac) hoặc `run.bat` (Windows). Cần Python 3.10 trở lên. Mac: `brew install python` hoặc tải từ [python.org](https://www.python.org/downloads/). Windows: tải từ python.org và tích **Add python.exe to PATH**.

- Script tự chọn bản Python 3.10 trở lên mới nhất trên máy (Windows: bản mà `py -3` chọn) và in ra bản đang dùng.
- Lần đầu script tự tạo `.venv` và cài thư viện, cần internet và mất vài phút. Các lần sau chạy ngay.
- Nếu Python trong `.venv` không còn chạy được, ví dụ sau khi nâng cấp Python bằng Homebrew, script tự tạo lại `.venv` và cài lại thư viện.
- Mac: nếu macOS cảnh báo không mở được file, bấm chuột phải vào `run.command` > Open > Open (chỉ cần một lần).
- Trình duyệt tự mở trình xem trên chính máy tính đó. Khi thư mục còn trống, cửa sổ **Cài máy ảnh** tự mở nổi trên trình xem (xem [Trang trên máy tính chạy chương trình](admin.md)).
- Khi tường lửa hỏi có cho Python nhận kết nối không, chọn **Allow** (xem [Tường lửa](troubleshooting.md#tường-lửa)).
- Cửa sổ Terminal/CMD phải để mở suốt buổi chụp. Đóng cửa sổ hoặc nhấn Ctrl+C để dừng.
- Mỗi lần khởi động hiện hộp thoại chọn thư mục lưu ảnh, mở sẵn ở thư mục lần trước. Bấm Cancel thì dùng lại đúng thư mục đó (lần đầu là `~/Pictures/NikonTether`).
- Muốn bỏ qua hộp thoại hoặc thêm tùy chọn khác, chạy script từ Terminal: `./run.command --dir ~/Pictures/Shoot1` (Windows: `run.bat --dir D:\Shoot1`).

Sau đó cài profile FTP trên máy ảnh theo [camera.md](camera.md), rồi chụp. Ảnh hiện trên trình xem khoảng một giây sau khi máy ảnh gửi xong, ảnh gốc được lưu nguyên vẹn trong thư mục đã chọn. Muốn người nhà xem cùng, bật chia sẻ album theo [sharing.md](sharing.md).

## Cài đặt

Bản đang dùng để phát triển và chạy test là Python 3.15.0 trên macOS, pyftpdlib 2.2.0 và Pillow 13.0.0. Các bản Python khác chưa được thử. Trên Python 3.12 trở lên, pyftpdlib cần thêm `pyasyncore` và `pyasynchat` (đã ghi trong `requirements.txt`).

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
                 [--share-port 8090]
```

Khi khởi động, chương trình in ra các địa chỉ IPv4 của máy, đúng các giá trị cần nhập vào máy ảnh, địa chỉ trình xem, và lệnh mở tường lửa. Mở trình xem trên máy này tại `http://localhost:8080`. Điện thoại, iPad xem qua link album (xem [docs/sharing.md](sharing.md)). Trình xem chỉ nhận địa chỉ `localhost` hoặc IP (chặn DNS rebinding), nên mở bằng IP chứ không bằng tên máy.

### Thư mục lưu ảnh

- Mỗi lần chạy, nếu không có `--dir` thì hiện hộp thoại chọn thư mục (macOS dùng hộp thoại hệ thống, Windows dùng tkinter).
- Hộp thoại mở sẵn ở thư mục lần trước, lưu trong khóa `last_dir` của `~/.nikon-tether.json`.
- Bấm Cancel, hoặc máy không có hộp thoại, thì dùng lại thư mục lần trước. Chưa có thì dùng `~/Pictures/NikonTether`. Chương trình in ra thư mục đang dùng.
- Thư mục lần trước không còn (ổ đã rút, bị xóa) thì chương trình vẫn chạy trên đúng thư mục đó, không tạo lại nó, và chưa nhận ảnh: trang quản trị báo đỏ với nút **Thử lại** và **Chọn thư mục khác**. Chỉ thư mục vừa chọn (bằng `--dir` hay hộp thoại) và `~/Pictures/NikonTether` lần đầu được tạo khi chưa có.
- `--dir THƯ_MỤC` bỏ qua hộp thoại và cũng được nhớ cho lần sau.
- Thư mục không tạo được (ví dụ `~/Pictures` chỉ cho đọc) thì chương trình dừng và in ra thư mục đó.
- `--no-dialog` bỏ qua hộp thoại và dùng thư mục lần trước, dùng khi chạy qua ssh hoặc không có màn hình.

Hộp thoại trên macOS chưa được thử.

### Mật khẩu FTP và các cài đặt khác

Nếu không có `--password`, mật khẩu FTP được đọc từ `~/.nikon-tether.json` (khóa `password`). Lần chạy đầu file chưa có thì chương trình tự tạo mật khẩu ngẫu nhiên 8 chữ số, lưu vào đó và in ra khi khởi động. Nhờ vậy profile trong máy ảnh vẫn dùng được sau mỗi lần khởi động lại. Có thể sửa file đó, đổi trên trang quản trị, hoặc truyền `--password` để tự đặt.

Nếu không ghi được `~/.nikon-tether.json` (thư mục nhà chỉ cho đọc), chương trình vẫn chạy với các giá trị của lần này và in cảnh báo trong log. Lần chạy sau không nhớ chúng, nên mật khẩu tự tạo sẽ khác và phải sửa lại profile trong máy ảnh. Bấm **Đổi thư mục** lúc đó thì trang báo rằng lần chạy sau sẽ không nhớ thư mục mới.

`--user`, `--password`, `--ftp-port`, `--passive-ports` và `--http-port` chỉ có tác dụng cho lần chạy đó và không được lưu. Riêng `--share-port` được lưu (khóa `share_port`), như khi đổi **Cổng album** trong cửa sổ **Chia sẻ album**. Không có cờ thì chương trình dùng giá trị đã lưu từ trang quản trị (khóa `user`, `password`, `ftp_port`, `passive_ports`, `http_port` trong `~/.nikon-tether.json`), chưa lưu thì dùng mặc định `nikon`, 2121, 60000-60100, 8080.

Mức tối đa của ảnh xem trước (khóa `preview_cache_mb`, mặc định 256, tối đa 1024) và của ảnh thu nhỏ (khóa `thumb_cache_mb`, mặc định 128, tối đa 512) không có cờ. Chúng chỉ đổi được ở ô **Tối đa** của phần **Cache ảnh** trong **Cài đặt khác** trên trang quản trị hoặc trong file cấu hình. Giá trị không hợp lệ (ví dụ sửa tay file cấu hình) làm chương trình dừng và in ra ô nào sai. Riêng `preview_cache_mb` lớn hơn 1024, như 1048576 mà bản cũ cho phép, được hạ xuống 1024 và ghi lại vào file, để chương trình vẫn chạy.

### Ảnh được lưu thế nào

- Ảnh vào thẳng thư mục đã chọn (không chia thư mục theo ngày).
- Trùng tên không bao giờ ghi đè, file sau được đổi thành `DSC_0001-1.JPG`, `DSC_0001-2.JPG`... Ngoại lệ duy nhất là file cùng tên rỗng (0 byte) còn lại từ trước lần chạy này, khi máy tắt hay mất điện giữa lúc nhận. File đó được thay bằng file máy ảnh gửi lại, để ảnh giữ đúng tên.
- Chỉ JPEG hiện trong trình xem. File khác vẫn được giữ trong thư mục nhưng không hiện.
- File tải dở (mất kết nối giữa chừng) bị xóa và không bao giờ vào danh sách.
- Ảnh thu nhỏ và ảnh xem trước cạnh dài 1500px nằm trong thư mục `cache` cạnh chương trình (cạnh `tether.py`), không nằm trong thư mục ảnh. Thư mục ảnh chỉ có ảnh gốc. Mỗi ảnh thu nhỏ không quá 15 KB và mỗi ảnh xem trước không quá 200 KB.
- Bản cũ để ảnh thu nhỏ và ảnh xem trước trong thư mục ẩn `.thumbs` và `.previews` ngay trong thư mục ảnh. Bản này không đọc, không sửa và không xóa chúng. Muốn lấy lại chỗ trống thì xóa tay hai thư mục đó, ảnh gốc nằm ngoài chúng nên không mất gì.
- Ảnh mới từ máy ảnh có ngay ảnh thu nhỏ và ảnh xem trước. Ảnh có sẵn trong thư mục chỉ được làm khi một trình xem cần tới.
- Ảnh xem trước của mọi thư mục cộng lại giữ tối đa `preview_cache_mb` MB (mặc định 128 MB, khoảng 1.150 ảnh), ảnh thu nhỏ tối đa `thumb_cache_mb` MB (mặc định 64 MB, khoảng 7.500 ảnh). Vượt mức thì các ảnh lâu nhất chưa được xem bị xóa trước, xem lại thì được làm lại. Ảnh mới xem gần đây của thư mục máy ảnh đang gửi vào bị xóa sau cùng.
- Xóa cả thư mục `cache` lúc chương trình đã tắt cũng an toàn, hoặc bấm **Xóa ảnh thu nhỏ và xem trước** trong **Cài đặt khác** khi đang chạy. Nút **Mở thư mục cache** cạnh đó mở thư mục này.
- Ảnh gốc không bao giờ bị xóa hay tính vào các mức này.

Trình xem hiện mọi ảnh JPEG có trong thư mục đã chọn, mới nhất ở đầu dải ảnh, và ảnh mới nhất được mở lớn. Ảnh mới từ máy ảnh được thêm vào ngay. Muốn bắt đầu một buổi chụp trống, chọn hoặc tạo một thư mục mới trong hộp thoại khi khởi động.

Thư mục hàng nghìn ảnh vẫn mở nhanh. Khi khởi động hay đổi thư mục, chương trình chỉ đọc tên, kích thước và giờ của từng file, không mở ảnh nào; thông số EXIF được đọc khi ảnh được mở. Trang chỉ tải phần danh sách và ảnh thu nhỏ đang ở trên màn hình. Khi cuộn nhanh, ảnh thu nhỏ đợi tới lúc cuộn chậm lại mới tải, và khi máy chủ hoặc mạng trả lời chậm, trang tải ít ảnh cùng lúc hơn. Một file JPEG hỏng mà chương trình không vẽ được vẫn có ô trong danh sách nhưng không có ảnh, và không làm chậm các ô khác. File 0 byte không vào danh sách. File tải dở (ví dụ trước khi chương trình tắt) rời danh sách ngay lần đầu ô của nó được xem. Ảnh bị xóa hay đổi tên trong Finder hay Explorer cũng rời danh sách khi trang hỏi tới nó.
