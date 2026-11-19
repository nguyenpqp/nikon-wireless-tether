# Nikon Tether

Chụp bằng Nikon Z5II, ảnh JPEG tự gửi qua FTP về máy tính và hiện ngay trên trình duyệt (máy tính, điện thoại, iPad cùng mạng). Không cần cáp.

Máy ảnh dùng FTP client có sẵn (Auto upload). `tether.py` chạy một FTP server nhận ảnh và một web viewer cập nhật tức thì bằng Server-Sent Events. Ảnh trong một thư mục bất kỳ còn chia sẻ được cho người nhà qua một link bí mật.

Trạng thái kiểm thử:

- Đã thử với Z5II thật gửi ảnh về máy Mac, theo [Cách A](#cách-a-chế-độ-station-máy-ảnh-và-máy-tính-cùng-router-wi-fi) (máy ảnh và máy tính cùng router Wi-Fi).
- [Cách B](#cách-b-access-point-mode-máy-ảnh-phát-wi-fi-máy-tính-nối-vào), tab **Máy này phát Wi-Fi** và Windows chưa được thử với máy ảnh thật.
- Chưa thử trên điện thoại hay iPad thật, iPhone, Safari, hoặc với Tailscale Funnel thật.
- Test tự động giả lập máy ảnh bằng ftplib (PASV), xem [docs/architecture.md](docs/architecture.md#chạy-test).

Tài liệu khác:

- [docs/api.md](docs/api.md) mô tả các route HTTP mà trang xem ảnh và trang quản trị dùng.
- [docs/architecture.md](docs/architecture.md) giải thích mã nguồn cho người sửa nó, gồm các module, thread, luồng dữ liệu, giới hạn tải và cách chạy test.

## Cách nhanh nhất

Bấm đúp `run.command` (Mac) hoặc `run.bat` (Windows). Cần Python 3.10 trở lên.

- Lần đầu script tự tạo `.venv` và cài thư viện, cần internet và mất vài phút. Các lần sau chạy ngay.
- Mac: nếu macOS cảnh báo không mở được file, bấm chuột phải vào `run.command` > Open > Open (chỉ cần một lần).
- Trình duyệt tự mở trình xem trên chính máy tính đó, kèm cửa sổ **Cài máy ảnh** nổi trên trình xem (xem [Trang trên máy tính chạy chương trình](#trang-trên-máy-tính-chạy-chương-trình)).
- Cửa sổ Terminal/CMD phải để mở suốt buổi chụp. Đóng cửa sổ hoặc nhấn Ctrl+C để dừng.
- Mỗi lần khởi động hiện hộp thoại chọn thư mục lưu ảnh, mở sẵn ở thư mục lần trước. Bấm Cancel thì dùng lại đúng thư mục đó (lần đầu là `~/Pictures/NikonTether`).
- Muốn bỏ qua hộp thoại hoặc thêm tùy chọn khác, chạy script từ Terminal: `./run.command --dir ~/Pictures/Shoot1` (Windows: `run.bat --dir D:\Shoot1`).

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

Khi khởi động, chương trình in ra các địa chỉ IPv4 của máy, đúng các giá trị cần nhập vào máy ảnh, địa chỉ trình xem, và lệnh mở tường lửa. Mở trình xem tại `http://<IP máy tính>:8080`. Trình xem chỉ nhận địa chỉ `localhost` hoặc IP (chặn DNS rebinding), nên mở bằng IP chứ không bằng tên máy.

### Thư mục lưu ảnh

- Mỗi lần chạy, nếu không có `--dir` thì hiện hộp thoại chọn thư mục (macOS dùng hộp thoại hệ thống, Windows dùng tkinter).
- Hộp thoại mở sẵn ở thư mục lần trước, lưu trong khóa `last_dir` của `~/.nikon-tether.json`.
- Bấm Cancel, hoặc máy không có hộp thoại, thì dùng lại thư mục lần trước. Chưa có thì dùng `~/Pictures/NikonTether`. Chương trình in ra thư mục đang dùng.
- `--dir THƯ_MỤC` bỏ qua hộp thoại và cũng được nhớ cho lần sau.
- `--no-dialog` bỏ qua hộp thoại và dùng thư mục lần trước, dùng khi chạy qua ssh hoặc không có màn hình.

Hộp thoại trên macOS chưa được thử.

### Mật khẩu FTP và các cài đặt khác

Nếu không có `--password`, mật khẩu FTP được đọc từ `~/.nikon-tether.json` (khóa `password`). Lần chạy đầu file chưa có thì chương trình tự tạo mật khẩu ngẫu nhiên 8 chữ số, lưu vào đó và in ra khi khởi động. Nhờ vậy profile trong máy ảnh vẫn dùng được sau mỗi lần khởi động lại. Có thể sửa file đó, đổi trên trang quản trị, hoặc truyền `--password` để tự đặt.

`--user`, `--password`, `--ftp-port`, `--passive-ports` và `--http-port` chỉ có tác dụng cho lần chạy đó và không được lưu. Không có cờ thì chương trình dùng giá trị đã lưu từ trang quản trị (khóa `user`, `password`, `ftp_port`, `passive_ports`, `http_port` trong `~/.nikon-tether.json`), chưa lưu thì dùng mặc định `nikon`, 2121, 60000-60100, 8080.

Dung lượng ảnh xem trước (khóa `preview_cache_mb`, mặc định 1024) không có cờ, chỉ đổi được từ trang quản trị hoặc file cấu hình. Giá trị không hợp lệ (ví dụ sửa tay file cấu hình) làm chương trình dừng và in ra ô nào sai.

### Ảnh được lưu thế nào

- Ảnh vào thẳng thư mục đã chọn (không chia thư mục theo ngày).
- Trùng tên không bao giờ ghi đè, file sau được đổi thành `DSC_0001-1.JPG`, `DSC_0001-2.JPG`...
- Chỉ JPEG hiện trong trình xem. File khác vẫn được giữ trong thư mục nhưng không hiện.
- File tải dở (mất kết nối giữa chừng) bị xóa và không bao giờ vào danh sách.
- Ảnh thu nhỏ nằm trong thư mục ẩn `.thumbs`, ảnh xem trước cạnh dài 1500px nằm trong thư mục ẩn `.previews`. Mỗi ảnh thu nhỏ không quá 15 KB và mỗi ảnh xem trước không quá 200 KB.
- Ảnh mới từ máy ảnh có ngay ảnh thu nhỏ và ảnh xem trước. Ảnh có sẵn trong thư mục chỉ được làm khi một trình xem cần tới.
- `.previews` của thư mục đang dùng giữ tối đa `preview_cache_mb` MB (mặc định 1024 MB, khoảng 10.000 ảnh Z5II), `.thumbs` tối đa 256 MB (khoảng 20.000 ảnh). Vượt mức thì các ảnh lâu nhất chưa được xem bị xóa, xem lại thì được làm lại.
- Ảnh gốc không bao giờ bị xóa hay tính vào các mức này.

Trình xem hiện mọi ảnh JPEG có trong thư mục đã chọn, mới nhất ở đầu dải ảnh, và ảnh mới nhất được mở lớn. Ảnh mới từ máy ảnh được thêm vào ngay. Muốn bắt đầu một buổi chụp trống, chọn hoặc tạo một thư mục mới trong hộp thoại khi khởi động.

Thư mục hàng nghìn ảnh vẫn mở nhanh. Khi khởi động hay đổi thư mục, chương trình chỉ đọc tên, kích thước và giờ của từng file, không mở ảnh nào; thông số EXIF được đọc khi ảnh được mở. Trang chỉ tải phần danh sách và ảnh thu nhỏ đang ở trên màn hình. Khi cuộn nhanh, ảnh thu nhỏ đợi tới lúc cuộn chậm lại mới tải, và khi máy chủ hoặc mạng trả lời chậm, trang tải ít ảnh cùng lúc hơn. Một file JPEG hỏng có sẵn trong thư mục (ví dụ tải dở trước khi chương trình tắt) vẫn có ô trong danh sách nhưng không có ảnh.

## Xem ảnh

### Hai kiểu xem

Trình xem có hai kiểu, đổi bằng hai nút ở đầu trang hoặc phím `g`:

- **Xem từng ảnh**: ảnh lớn kèm danh sách ảnh. Màn hình ngang thì danh sách thành cột bên phải, hai ảnh mỗi hàng.
- **Lưới ảnh**: bấm một ảnh thì ảnh phóng to ra từ ô của nó trên nền tối, hoặc dùng phím mũi tên để đi qua các ô rồi nhấn Enter. Bấm **← Lưới**, Esc, nút Back, hoặc trên máy cảm ứng vuốt ảnh lên hay xuống, thì ảnh thu nhỏ về ô của nó trong lưới.

Máy tính chạy chương trình mặc định xem từng ảnh, máy khác mặc định xem lưới, và lựa chọn được nhớ theo trình duyệt. Điện thoại, cửa sổ có cạnh ngắn dưới 600 px hoặc cửa sổ hẹp từ 720 px trở xuống luôn dùng lưới.

### Thanh nút và bảng thông số

Khi xem ảnh to, mọi nút nằm trên một thanh ngang phía trên ảnh (nút ←, tên file, ngày giờ dạng `2026-11-19 · 14:03:22`, nút (i), nút xoay, nút Mới nhất, nút ✕), nên không có gì che ảnh. Nút ← ở đầu thanh và nút ✕ ở cuối thanh làm cùng một việc là đóng ảnh, để tay nào cũng bấm được. Nút (i) mở bảng thông số (tốc độ, khẩu, ISO, tiêu cự, máy, ống kính, kích thước) đè lên góc ảnh. Bấm lại (i), Esc hoặc bấm chỗ khác để đóng.

Nút **Mới nhất** sáng màu thành **Ảnh mới ›** khi có ảnh mới trong lúc bạn đang xem ảnh cũ. Ở kiểu Lưới ảnh, nút này sáng lên khi có ảnh mới trong lúc bạn đã cuộn xuống, và bấm thì cuộn lên đầu lưới.

### Chuyển ảnh và phóng to

- Chuyển ảnh bằng phím mũi tên, vuốt ngang, hoặc bấm (chạm) vào 1/3 bên trái của khung ảnh để sang ảnh mới hơn, 1/3 bên phải để sang ảnh cũ hơn, kể cả vùng tối cạnh ảnh. Bấm một lần vào 1/3 ở giữa thì không làm gì.
- Nút < hoặc > chỉ hiện thoáng qua ở mép bên đó, khi vừa chuyển ảnh hoặc khi chuột vừa rê vào 1/3 bên đó, rồi tự ẩn để không che ảnh. Khi đang phóng to thì không hiện. Lúc nút đang hiện, bấm vào nó thì chuyển ảnh ngay, bấm liên tục thì chuyển liên tục và không bao giờ bị hiểu là bấm đúp để phóng to. Rê chuột vào đúng chỗ của nút thì nút hiện lên, kể cả khi nó đã ẩn, và không ẩn cho tới khi chuột rời đi.
- Bấm như vậy thì dấu ‹ hoặc › nháy nhẹ ở mép đó. Ở ảnh đầu hay cuối danh sách thì phía không còn ảnh không có dấu và bấm không làm gì.
- Ảnh cũ mờ dần thành ảnh mới ngay trong khung ảnh, không có gì trượt ngang.
- Khi vuốt, ảnh đứng yên. Buông tay sau khi vuốt quá 30% bề ngang hoặc vuốt nhanh thì sang ảnh bằng hiệu ứng mờ dần như khi bấm, không thì ảnh giữ nguyên.
- Giữ phím mũi tên hoặc chuyển thật nhanh thì ảnh đổi ngay, không có hiệu ứng. Máy đặt chế độ giảm chuyển động thì mọi hiệu ứng tắt.
- Bấm vào vùng tối cạnh ảnh ở 1/3 bên trái hay bên phải thì chuyển ảnh ngay. Bấm lên chính ảnh thì trang đợi khoảng 0,3 giây xem có phải bấm đúp không rồi mới chuyển.
- Bấm đúp vào bất kỳ chỗ nào trên ảnh hoặc chụm hai ngón để phóng to, không bao giờ chuyển ảnh. Khi đang phóng to, kéo để di chuyển ảnh và bấm một lần không làm gì.
- Ở kiểu Xem từng ảnh trên máy cảm ứng, vuốt ảnh lên hoặc xuống thì chuyển sang Lưới ảnh, như nút Lưới.

### Ảnh xem trước và ảnh gốc

Ảnh lớn hiện ảnh xem trước 1500px; ảnh gốc chỉ được tải khi bạn phóng to hoặc khi xem một ảnh quá 1 giây, nên lướt nhanh qua nhiều ảnh không tải ảnh gốc nào. Xem quá 1 giây chỉ tải ảnh gốc khi đường truyền đủ nhanh để nó về trong khoảng 2 giây (đo theo ảnh xem trước hoặc ảnh gốc tải gần nhất; trình duyệt nhớ số đo này cả khi mở lại trang); xem album từ xa qua mạng nhà chậm thì ảnh gốc chỉ tải khi phóng to hoặc bấm **Tải ảnh về**, để ảnh xem trước của mọi người xem không bị chậm theo.

Ảnh đã có ảnh gốc trong bộ nhớ đệm của trình duyệt (đã tải trong 6 giờ qua, kể cả trước khi mở lại trang) thì hiện ngay ảnh gốc, không tải ảnh xem trước.

### Tự xoay ảnh trên điện thoại và iPad

Trên điện thoại và iPad, ảnh tự xoay một góc vuông khi xoay thì ảnh hiện to hơn (ảnh ngang trên màn hình dọc, ảnh dọc trên màn hình ngang; ảnh gần vuông thì không xoay). Thanh nút xoay theo ảnh, và luôn xem bằng cách xoay máy ngược chiều kim đồng hồ (đầu máy sang trái). Nút **Tự xoay ảnh** trên thanh tắt hoặc bật lại việc này, và lựa chọn được nhớ theo trình duyệt. Máy tính không xoay ảnh và không có nút này.

### Tải ảnh gốc về điện thoại

Trên điện thoại hoặc máy khác (không phải máy chạy chương trình), thanh trên có nút **Tải ảnh về** để lưu ảnh gốc.

- Trình duyệt nhớ ảnh nào đã tải. Nút chuyển thành dấu ✓, ảnh trong lưới có dấu ✓ ở góc, và muốn tải lại thì bấm nút thêm một lần khi nó hiện **Tải lại?**.
- Trang web không xem được file trong máy, nên dấu này chỉ nhớ theo trình duyệt đó (xóa dữ liệu trình duyệt thì mất).
- Trên iPhone và iPad, Safari không lưu được file vào app Ảnh, nên nút này chỉ nhắc cách lưu là nhấn giữ ảnh rồi chọn **Thêm vào Ảnh**. Menu này chỉ hiện khi ảnh gốc đã tải xong, để không bao giờ lưu nhầm ảnh xem trước 1500px; bấm nút này thì ảnh gốc được tải ngay. Cách này không đánh dấu ✓.

### Thư mục đang dùng

Đầu trình xem hiện thư mục đang dùng.

- Trên chính máy tính chạy chương trình (mở bằng `http://localhost:8080`) thấy đường dẫn đầy đủ và nút **Đổi thư mục**.
- Bấm vào đường dẫn thì thư mục đó mở trong Explorer (Mac: Finder), kể cả ở chế độ `--no-ftp`.
- Bấm nút thì hộp thoại chọn thư mục hiện trên máy tính đó. Chọn xong, mọi trình xem đang mở chuyển sang ảnh của thư mục mới mà không cần tải lại trang, ảnh tiếp theo từ máy ảnh vào thư mục mới (kể cả khi máy ảnh vẫn giữ kết nối FTP cũ), và thư mục này được nhớ cho lần khởi động sau.
- Điện thoại hoặc máy khác trong mạng chỉ thấy tên thư mục, không thấy đường dẫn và không có nút đổi.
- Chế độ `--no-ftp` không cho đổi thư mục, vì FTP server bên ngoài vẫn ghi vào thư mục cũ.

### Hai chấm trạng thái

Hàng đầu của trình xem có hai chấm trạng thái.

Chấm nhỏ đầu tiên là kết nối của trang tới chương trình trên máy tính (rê chuột vào để xem tên). Xanh là đang nối. Mất kết nối thì chấm chuyển vàng, chữ **Mất kết nối, đang thử lại…** hiện ngay dưới hàng đầu và trạng thái máy ảnh mờ đi vì có thể đã cũ.

Chấm thứ hai kèm chữ là máy ảnh:

- **Máy ảnh đang gửi**: máy ảnh đang có phiên FTP mở.
- **Gửi lần cuối HH:MM**: máy ảnh đã đóng phiên; giờ là lúc ảnh cuối cùng tới. Z5II mở phiên khi có ảnh cần gửi và đóng ngay sau loạt ảnh đó, nên đây là trạng thái bình thường giữa các loạt chụp. Máy ảnh đã đăng nhập mà chưa gửi ảnh nào thì là **Chưa gửi ảnh**.
- **Chưa kết nối**: máy ảnh chưa đăng nhập lần nào từ khi server FTP khởi động, hoặc khởi động lại vì cài đặt FTP vừa đổi.
- **FTP tắt**: chạy với `--no-ftp`, hoặc server FTP đang dừng.
- **Sai mật khẩu** / **Sai user** (màu vàng): lần đăng nhập gần nhất bị từ chối. Chỉ trang quản trị thấy dòng này; máy khác vẫn thấy trạng thái trước đó. IP của máy ảnh chỉ hiện trong cửa sổ **Cài máy ảnh**.

Trên màn hình hẹp chữ ngắn hơn (**Đang gửi**, **Gửi HH:MM**). Khi xem từng ảnh trên màn hình ngang, cột bên phải bỏ chữ NIKON TETHER để hai chấm nằm ngay hàng đầu. Máy ảnh rời Wi-Fi mà không đóng phiên thì vẫn hiện **Máy ảnh đang gửi** cho tới khi server FTP cắt phiên im lặng (sau 5 phút).

## Trang trên máy tính chạy chương trình

Trình duyệt trên chính máy tính chạy `tether.py` (mở bằng `http://localhost:8080`) là trang quản trị. Mọi máy khác trong mạng chỉ xem ảnh, và chỉ khi thư mục đang chụp đang được chia sẻ (mặc định là có, xem [Bật chia sẻ](#bật-chia-sẻ)). Chúng không thấy nút, không thấy mật khẩu, và khi thư mục còn trống chỉ hiện "Đang chờ ảnh từ máy ảnh…". Không cần đăng nhập.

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

### Lưu cài đặt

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

### Xóa ảnh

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

## Chia sẻ album cho gia đình

Mỗi album là một thư mục bất kỳ trên máy tính này, không phụ thuộc thư mục máy ảnh đang gửi vào (thư mục máy ảnh cũng làm album được). Mỗi album có một link bí mật riêng.

Ai có link chỉ xem, phóng to và tải ảnh gốc của đúng album đó, trên cùng trang xem ảnh. Họ không xóa, không sửa, không thấy album khác, không thấy thư mục máy ảnh hay cài đặt. Ảnh mới vào thư mục hiện trên trang của người xem mà không cần tải lại.

### Bật chia sẻ

Trên trang quản trị, bấm nút **Chia sẻ album** (hình ba chấm nối nhau ở đầu trang; trên màn hình hẹp là nút trong cửa sổ **Cài máy ảnh**).

Mục đầu tiên trong danh sách album là **Thư mục đang chụp**, tức thư mục máy ảnh đang gửi vào. Nó trông và dùng như một album: mỗi IPv4 của máy trong mạng LAN có một link `http://<IP>:8080`, với nút **Chép link** và **Mã QR** để điện thoại, iPad cùng Wi-Fi quét. Khi cửa sổ đang mở, link tự cập nhật mỗi vài giây khi IP của máy đổi. Mã QR được vẽ ngay trong trình duyệt bằng `nikon_tether/static/qrcode.js` (qrcode-generator 1.4.4, MIT), không cần internet.

Mục này khác album ở ba chỗ:

- Nó mở được ngay, không cần bật chia sẻ, và có nút **Tắt chia sẻ** riêng. Tắt thì mọi máy khác trong mạng bị chặn: trang đang mở chuyển sang trang báo "Thư mục đang chụp đã tắt chia sẻ" trong vài giây, mọi yêu cầu khác nhận lỗi `403`. Trang quản trị trên máy này và các link album vẫn chạy. **Bật chia sẻ** mở lại, và trang báo trên điện thoại tự quay về trình xem trong vòng 30 giây. Lựa chọn được lưu (`share_folder` trong `~/.nikon-tether.json`) và giữ qua các lần chạy; mặc định là bật.
- Nó chỉ có link trong nhà. Trình xem không có mã bí mật như album, nên không được đưa ra Internet. Muốn người ở xa xem thư mục đang chụp thì thêm chính thư mục đó làm album.
- Nó không đổi tên, đổi link hay bỏ được, vì nó không phải album thật.

Chia sẻ album cho người ở xa hay cho một thư mục khác:

1. **Thêm album…**, chọn thư mục. Tên album mặc định là tên thư mục, sửa ngay trong ô tên.
2. **Bật chia sẻ**. Mỗi album có hai link, mỗi link có nút chép và mã QR:
   - **Trong nhà**: `http://<IP máy này>:8090/a/<mã>/`, cho người cùng Wi-Fi với máy này, kể cả khi không có Internet (máy ảnh phát Wi-Fi, máy này phát Wi-Fi). Nhanh nhất. Cổng 8090 cần mở trong tường lửa như cổng trình xem.
   - **Ở xa**: `https://<tên máy>.<tailnet>.ts.net/a/<mã>/`, qua [Tailscale Funnel](https://tailscale.com/kb/1223/funnel), miễn phí. Người xem không cần cài gì.
3. Gửi link cho người nhà.

Link giữ nguyên khi tắt mở chương trình và khi khởi động lại máy. Mã của album, cổng 8090 và trạng thái bật chia sẻ nằm trong `~/.nikon-tether.json`, còn Funnel do Tailscale tự bật lại. Người nhà chỉ xem được khi máy này bật và đang chạy Nikon Tether. Xem ở xa thì ảnh đi ra từ mạng nhà, nên tốc độ tải tùy tốc độ upload của mạng (ảnh gốc Z5II khoảng 10 MB một tấm).

Các nút của từng album và của cả cửa sổ:

- **Đổi link**: album có mã mới. Link cũ, kể cả trang đang mở, chỉ còn trang báo "Link này không dùng được nữa" trong vòng vài giây. Dùng khi link lỡ gửi nhầm người.
- **Bỏ chia sẻ**: album và link của nó không còn; ảnh trong thư mục vẫn giữ nguyên.
- **Tắt chia sẻ** của cả cửa sổ: đóng cổng 8090 và tắt Funnel của chương trình. Mọi link ngừng hoạt động cho tới khi bật lại, rồi lại dùng được như cũ.

### Cài Tailscale cho link ở xa

Link ở xa cần Tailscale trên máy này, một lần:

1. Cài Tailscale ([tailscale.com/download](https://tailscale.com/download); Windows cũng có `winget install tailscale.tailscale`), mở ứng dụng và đăng nhập (tài khoản miễn phí).
2. Trong [trang DNS của Tailscale](https://login.tailscale.com/admin/dns), bật **HTTPS Certificates**.
3. Cho máy này dùng Funnel: thêm quyền `funnel` trong **Access controls** theo [hướng dẫn của Tailscale](https://tailscale.com/kb/1223/funnel).

Thiếu bước nào thì cửa sổ chia sẻ nói đúng bước đó, có nút **Kiểm tra lại**, và chương trình không đổi gì trong Tailscale.

- Chương trình chỉ chạy `tailscale funnel --bg --yes --https=443 8090` khi cổng 443 của Funnel chưa chia sẻ thứ gì khác, và khi tắt chỉ gỡ đúng mục đó (`tailscale funnel --https=443 --yes off`).
- Nếu Funnel đang dùng cho việc khác, cửa sổ báo và không ghi đè.
- Link trong nhà vẫn chạy khi thiếu Tailscale.

### Đổi cổng album

Cổng cho link album đổi bằng `--share-port` (giá trị đó được lưu lại cho các lần sau). Nếu cổng đó trùng cổng khác hoặc đang bị chương trình khác dùng, chương trình vẫn chạy bình thường, chỉ cửa sổ chia sẻ báo cổng bận. Funnel do chương trình bật sẽ tự chuyển sang cổng mới khi khởi động lại. Nếu bấm **Tắt chia sẻ** lúc Tailscale đang tắt, Funnel được gỡ ở lần chạy sau.

### An toàn

Link là chìa khóa duy nhất (mã ngẫu nhiên 144 bit), nên chỉ gửi cho người cần xem.

- Cổng 8090 không bao giờ là trang quản trị, kể cả với kết nối từ chính máy này (Funnel đi vào từ `127.0.0.1`).
- Mọi yêu cầu ở đó chỉ xem được album có trong link, các route khác trả `404`, mã sai hoặc cũ trả trang `403`.
- File trong album là symlink trỏ ra ngoài thư mục album không được gửi.
- Mỗi người xem được tối đa khoảng 200 yêu cầu mỗi giây (đủ để lướt nhanh qua album vài nghìn ảnh) và 16 luồng cập nhật mở cùng lúc, để một link bị lộ không chiếm hết máy.

### Ảnh mới trong album

Album nằm trên thư mục máy ảnh đang gửi vào thì ảnh mới hiện cho người xem cùng lúc với trang trong mạng LAN, và ảnh xóa trên trang quản trị cũng biến mất ở họ. Album trên thư mục khác thấy ảnh chép vào bằng tay sau khoảng một đến hai giây (chương trình kiểm tra thư mục mỗi giây).

Album trên ổ đã rút (hoặc thư mục máy này không được đọc) trả trang `503` báo album tạm thời chưa mở được và tự thử lại. Trang đang mở giữ ảnh cũ và tự cập nhật khi ổ được cắm lại.

## Thiết lập máy ảnh Z5II

Menu thực tế có thể khác nhẹ tùy phiên bản firmware, hãy đối chiếu với sách hướng dẫn của Nikon.

### Cách A: chế độ station (máy ảnh và máy tính cùng router Wi-Fi)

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

### Cách B: access point mode (máy ảnh phát Wi-Fi, máy tính nối vào)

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
8. Điện thoại hoặc iPad muốn xem ảnh cũng phải nối vào Wi-Fi của máy ảnh. Mã QR ở mục **Thư mục đang chụp** trong cửa sổ **Chia sẻ album** dùng địa chỉ mới.

Tên menu theo sách hướng dẫn Nikon Z5II, có thể khác nhẹ theo firmware.

### Máy tính phát Wi-Fi

Tab **Máy này phát Wi-Fi** trong cửa sổ **Cài máy ảnh** có các bước cho cách thứ ba, khi máy tính tự phát Wi-Fi và máy ảnh nối vào đó. Cách này chưa được thử với máy ảnh thật.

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
- **Trình xem báo "Mất kết nối".** Trình duyệt tự kết nối lại mỗi 2 giây và tự đồng bộ ảnh bị lỡ. Ngoài luồng sự kiện, trang còn hỏi danh sách mỗi 10 giây và khi được mở lại, nên ảnh mới vẫn hiện (chậm tối đa khoảng 10 giây) cả khi mạng di động hay proxy chặn luồng sự kiện. Nếu mãi không được, kiểm tra `tether.py` còn chạy và cổng 8080 được mở.
- **Cổng đang bận.** Đổi cổng trong cửa sổ **Cài máy ảnh** (hoặc `--ftp-port`, `--http-port` cho một lần chạy), và cập nhật lại profile trong máy ảnh nếu đổi cổng FTP.
- **Cửa sổ Cài máy ảnh báo đăng nhập sai.** Ô User hoặc Password trong profile FTP của máy ảnh không khớp với giá trị trong cửa sổ **Cài máy ảnh**.
- **Ảnh không lên dù đã gửi RAW.** Auto upload phải ở chế độ JPEG only. File NEF/HEIF không được hiển thị.

## Lưu ý quan trọng: FTP server của bên thứ ba

Sách hướng dẫn của Nikon ghi rằng FTP server của bên thứ ba không được hỗ trợ chính thức. pyftpdlib đã chạy được với Z5II thật trên máy Mac theo Cách A; các cách nối khác chưa được thử.

Nếu máy ảnh không chịu kết nối, có hai phương án dự phòng:

1. Cài IIS FTP trên Windows (Windows Features > Internet Information Services > FTP Server), tạo site FTP trỏ vào cùng thư mục ảnh, cho phép user ghi, đặt dải cổng thụ động trong cấu hình Firewall Support của IIS.
2. Chỉ chạy trình xem:

   ```
   python tether.py --no-ftp --dir <cùng thư mục>
   ```

   Chế độ này quét thư mục mỗi giây và chỉ thêm file JPEG khi kích thước ổn định qua hai lần quét liên tiếp và có đủ dấu kết thúc JPEG, nên file đang copy dở sẽ không hiện. Độ trễ khoảng 1 đến 2 giây.
