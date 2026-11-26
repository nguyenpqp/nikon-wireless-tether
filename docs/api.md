# API HTTP của Nikon Tether

Trang trong `app/static/` là một trang duy nhất, gọi các route dưới đây. Hướng dẫn dùng nằm trong [docs/README.md](README.md), còn cách các phần bên trong nối với nhau nằm trong [architecture.md](architecture.md).

## API danh sách ảnh

Trang xem ảnh dùng các route dưới đây, với đường dẫn tương đối, nên cùng một trang chạy ở `/` (trang quản trị trên máy này) và ở `/a/<mã>/` (album; mọi route bên dưới nằm sau tiền tố đó). Ở cổng trình xem, mọi request không từ loopback, hoặc có `X-Forwarded-For`, nhận `403` với một trang HTML báo xin link album, trước khi tới route nào.

Ngoài `/events`, trang hỏi `GET api/photos?limit=1` mỗi 10 giây (khi tab đang hiện), khi tab hiện lại, khi cửa sổ được chọn, khi có mạng lại, và khi luồng sự kiện bị server từ chối; `epoch` hoặc `total` khác với trang đang có thì nó đồng bộ lại. Trả `403` thì trang tải lại, để hiện trang báo album đang tạm tắt hoặc link không dùng được nữa. `GET api/photos` của album trả `503` trong lúc album chuyển sang thư viện riêng của nó, khi thư mục máy ảnh vừa rời thư mục của album; trang giữ nguyên và hỏi lại lần sau.

Mỗi ảnh có một `index`, là thứ tự của nó trong thư mục tính từ ảnh cũ nhất (0). Ảnh luôn được xếp theo giờ chụp rồi theo tên: khi lập danh sách, khi ảnh mới tới qua FTP, khi ảnh được chép vào thư mục bằng tay, trong album, và sau khi khởi động lại. Giờ chụp là `DateTimeOriginal` trong EXIF, cộng `SubSecTimeOriginal` khi có, đọc theo giờ của máy tính. Ảnh không có giờ chụp hợp lệ thì dùng giờ sửa file. Danh sách được gọi tên bằng `epoch` (một chuỗi bất kỳ), và trong một `epoch` index của một ảnh không bao giờ đổi. `epoch` đổi khi danh sách được lập lại (khởi động, đổi thư mục), khi ảnh rời thư mục (các ảnh còn lại giữ thứ tự, được đánh số lại liền từ 0), và khi một ảnh chụp trước ảnh mới nhất tới (các ảnh từ chỗ của nó trở đi lên một). Trang thấy `epoch` lạ thì bỏ mọi index đã biết và tải lại danh sách, rồi tìm lại ảnh đang mở và chỗ cuộn theo tên khi vẫn là thư mục đó. Riêng khi ảnh rời thư mục và khi ảnh chen vào giữa, sự kiện `photos-deleted` và `photo-inserted` cho trang tự đánh số lại mà không phải tải lại.

- `GET /api/photos?before=<i>&limit=<n>`: các ảnh có index từ `max(0, b - n)` tới `b - 1`, với `b` là `before` kẹp vào 0 tới `total` (thiếu `before` thì `b = total`, tức các ảnh mới nhất). `limit` mặc định 200, kẹp vào 1 tới 1000. Tham số không phải số nguyên thì `400`. Ảnh cũ trước, mới sau:

  ```json
  {"epoch": "3f9c1a2b7d4e", "total": 10000,
   "photos": [{"index": 9999, "name": "DSC_9999.JPG", "taken": 1794988987.22, "version": "1794988990123456789-10483210", "bytes": 10483210}]}
  ```

  `taken` là giờ chụp tính bằng giây Unix, hoặc giờ sửa file khi ảnh không có giờ chụp. Trang hiện nó trên thanh ảnh. `version` là một chuỗi đổi mỗi khi file đổi (nó ghép mtime tính bằng nano giây và cỡ file). Trong lúc chạy, server chỉ thấy một file đổi khi cỡ của nó đổi; file sửa mà giữ nguyên cỡ có `version` và chỗ mới từ lần lập danh sách sau. Trang thêm nó vào URL ảnh (`?v=`) để trình duyệt giữ ảnh trong cache. Ngoài giờ chụp, danh sách không có EXIF.
- `GET /api/photos?name=<tên>&name=<tên>…`: các ảnh có những tên đó trong danh sách hiện tại, ảnh cũ trước, cùng `epoch`, `total` và `id` (như `id` của `GET /api/folder`, đọc cùng lúc với danh sách). Tên không có trong danh sách thì bị bỏ qua. Tối đa 100 tên, quá thì `400`. Trang dùng route này để tìm các ảnh đã thích chưa tải, và để giữ ảnh đang mở và chỗ cuộn khi danh sách của cùng thư mục được lập lại:

  ```json
  {"epoch": "3f9c1a2b7d4e", "total": 10000, "id": "8e7cc6f3",
   "photos": [{"index": 42, "name": "DSC_0042.JPG", "taken": 1794988987.22, "version": "1794988990123456789-10483210", "bytes": 10483210}]}
  ```
- `GET /api/photos/<tên>`: các trường trên, cộng `width` và `height` (đã xoay theo EXIF Orientation) và `exif` gồm `model`, `lens`, `shutter` (như `"1/250"`), `aperture` (như `"f/2.8"`), `iso` (số nguyên), `focal_length` (như `"50mm"`). Trường nào không đọc được thì là `null`. Các trường này nằm ở đầu file, nên ảnh bị cắt ngắn vẫn có chúng; file không mở được như JPEG thì mọi trường đó `null`. Tên không có trong danh sách thì `404`. File đã bị xóa hay đổi tên ngoài chương trình cũng trả `404` và rời danh sách (mọi luồng nhận `photos-deleted`). Không ai hỏi thì nó vẫn rời danh sách sau khoảng 1 giây, khi chương trình quét thư mục. Trang gọi route này khi hiện một ảnh, và cho hai ảnh hai bên.
- `GET /events` (Server-Sent Events). Server gửi `retry: 2000` khi mở luồng, rồi các sự kiện sau:
  - `photo-added` có data là một mục của danh sách như trên cộng `epoch` của danh sách đó. `index` bằng `total` trước đó khi ảnh chụp sau mọi ảnh đã có, như ảnh máy ảnh vừa gửi. `index` bằng index của một ảnh đã có khi file của nó đổi cỡ mà giờ chụp mới vẫn nằm giữa hai ảnh bên cạnh (watcher thấy file đó đổi cỡ, ví dụ khi một FTP server khác tải tiếp một ảnh bị ngắt từ trước khi khởi động, hay khi ảnh được lưu đè). Khi đó trang thay mục đó, giữ nguyên chỗ của nó. Trang thấy `index` lớn hơn số ảnh nó biết thì tự tải phần thiếu.
  - `photo-inserted` có data là một mục của danh sách như trên cộng `"epoch": "<epoch cũ>"`, `"next_epoch": "<epoch mới>"` và `total` (số ảnh sau khi thêm). Server gửi nó khi ảnh tới chụp trước ảnh mới nhất, ví dụ ảnh cũ chép vào thư mục bằng tay hay ảnh từ máy ảnh thứ hai chậm giờ. `index` là chỗ của ảnh trong `next_epoch`. Ảnh có index `i` từ `index` trở lên trong `epoch` cũ có index mới `i + 1`. Trang đang ở `epoch` cũ, hay ở `next_epoch` của `photo-inserted` trước đó mà nó chưa áp dụng, thì giữ sự kiện lại. Cứ 2 giây một lần, và ngay trước mỗi `photo-added`, `photos-deleted` hay lần tải lại danh sách, trang áp dụng cả loạt đang giữ trong một lần: đánh số lại các ảnh và chỗ cuộn của nó theo cách đó rồi dùng `next_epoch` cuối, nên ảnh đang mở vẫn mở và lưới không xê dịch. Index trong `photo-added` đến sau đã tính các ảnh chen vào đó. Trang đã ở `next_epoch` thì bỏ qua. Trang ở `epoch` khác thì tải lại danh sách, và khi vẫn là thư mục đó thì tìm lại ảnh đang mở và chỗ cuộn theo tên. File bị chép đè bằng một ảnh có giờ chụp đưa nó qua một ảnh bên cạnh thì rời chỗ cũ (`photos-deleted`), rồi vào chỗ mới (`photo-added` hoặc `photo-inserted`).
  - `folder-changed` có data `{"name": "<tên thư mục>", "epoch": "<epoch mới>"}`. Luồng của album không bao giờ nhận sự kiện này. Khi thư mục máy ảnh rời thư mục của album, luồng đóng lại, rồi trang kết nối lại và nhận thư viện riêng của album.
  - `photos-deleted` có data `{"epoch": "<epoch cũ>", "next_epoch": "<epoch mới>", "indexes": [3, 7, 8], "total": 97}`, với `indexes` (tăng dần) là index trong `epoch` cũ của các ảnh vừa bị xóa và `total` là số ảnh còn lại. Ảnh có index `i` không bị xóa có index mới `i - (số phần tử của indexes nhỏ hơn i)`. Trang đang ở `epoch` cũ thì đánh số lại các ảnh và chỗ cuộn của nó theo cách đó rồi dùng `next_epoch`; trang đã ở `next_epoch` thì bỏ qua; trang ở `epoch` khác thì tải lại từ đầu.
  - `camera` có data là trạng thái máy ảnh, gửi ngay khi luồng mở và mỗi khi trạng thái đổi, ví dụ `{"state": "connected", "last_sent": 1763441300.2}`. `state` là `connected` (máy ảnh đang có phiên FTP đã đăng nhập), `idle` (đã đăng nhập ít nhất một lần, giờ không còn phiên nào), `none` (chưa đăng nhập lần nào từ khi server FTP khởi động), `ftp_down` (server FTP đang dừng, xem mã `ftp_down` ở [API của trang quản trị](#api-của-trang-quản-trị)), `folder_missing` (không thấy thư mục nhận ảnh, nên server FTP dừng tới khi bấm Thử lại hay đổi thư mục) hoặc `ftp_off` (`--no-ftp`). `last_sent` là giây Unix lúc ảnh cuối cùng từ máy ảnh được nhận, hoặc `null`. Cả hai về `none` và `null` mỗi khi server FTP khởi động lại. Chỉ luồng của trang quản trị nhận sự kiện này, kèm các trường của `GET /api/admin/status`. Request không từ loopback đã nhận trang báo xin link album trước khi tới đây, và luồng của album không bao giờ nhận `camera`. Trang ẩn chấm máy ảnh cho tới khi nhận sự kiện này, nên server không gửi nó thì trang vẫn chạy.
  - `share` (data `{}`), chỉ cho luồng của trang quản trị, xem `GET /api/admin/share` bên dưới.
  - `album-renamed` (data `{}`), chỉ cho luồng của album vừa được đổi tên. Trang hỏi lại `GET api/folder` rồi đổi tên trên đầu trang và tiêu đề tab.

  Khi không có sự kiện, server gửi một dòng chú thích `: heartbeat` mỗi 15 giây. Trên cổng album, một người xem mở quá 16 luồng thì luồng mới nhận `429`.
- `GET /thumbs/<tên>` (cạnh dài 320px, tối đa 15.000 byte), `GET /previews/<tên>` (1500px, tối đa 200.000 byte; ảnh quá nhiều chi tiết thì cạnh dài nhỏ hơn), `GET /photos/<tên>` (file gốc): JPEG, `Cache-Control: private, max-age=21600` (trình duyệt giữ tối đa 6 giờ, để dùng lâu với nhiều ảnh không dồn cache). Ảnh thu nhỏ và ảnh xem trước được làm khi được hỏi lần đầu (ảnh mới tới thì làm ngay), nên lần hỏi đầu có thể chậm. Ảnh Pillow không đọc được trả `500`, nhanh, không giải nén lại cho tới khi file đổi. File đã bị xóa hay đổi tên ngoài chương trình trả `404`, và ảnh đó rời danh sách ở lần quét thư mục sau, trong vòng một giây (mọi luồng nhận `photos-deleted`).

  Ảnh thu nhỏ và ảnh xem trước nằm trong thư mục `cache` cạnh chương trình, không trong thư mục ảnh. Mỗi lần trả một file có sẵn, server ghi giờ đó vào atime của file (giữ nguyên mtime, vì mtime so với ảnh gốc cho biết file còn đúng không). Khi tổng cỡ ảnh xem trước của mọi thư mục vượt `preview_cache_mb` × 1048576 byte, hay tổng cỡ ảnh thu nhỏ vượt `thumb_cache_mb` × 1048576 byte, server xóa các file có atime cũ nhất cho tới khi tổng còn dưới 90% mức đó, chạy nền nên không request nào phải chờ. Các file mới xem gần nhất của thư mục máy ảnh đang gửi vào, cộng lại tới một nửa mức, bị xóa sau cùng. Việc kiểm tra chạy lúc khởi động, khi đổi mức, và mỗi lần một file mới làm xong đẩy tổng đã biết qua mức. Cùng lúc đó, file `.tmp` (ảnh làm dở bị bỏ lại sau một lần tắt đột ngột) bị xóa. Không xóa file đang được làm hay đang được gửi cho một trình xem, và không đụng tới gì ngoài thư mục `cache`. Thư mục `.thumbs` và `.previews` mà bản cũ để trong thư mục ảnh không được đọc hay xóa.

  Các giới hạn khác, để chạy lâu không phình bộ nhớ: mỗi luồng `/events` giữ tối đa 1000 sự kiện chưa gửi; trình xem chậm hơn thế bị đóng luồng và tự kết nối lại, rồi tải lại danh sách như sau khi mất mạng. Tối đa 128 luồng `/events` cùng lúc: luồng thứ 129 đóng luồng cũ nhất, vì một tab bỏ quên vẫn giữ luồng của nó mãi. Server trình xem nhận tối đa 256 kết nối cùng lúc (kết nối thứ 257 nhận `503` với `Retry-After: 2`) và đóng kết nối không gửi gì trong 60 giây; một điện thoại đang xem lưới giữ khoảng 6 kết nối. Dòng request và header phải tới đủ trong 10 giây, tính từ lúc kết nối mở hoặc từ byte đầu của request sau trên một kết nối giữ lại; quá thì kết nối bị đóng và request không chạy. Khi hết chỗ, kết nối đã trả lời và đang chờ quá 1 giây bị đóng trước, rồi tới kết nối đang gửi header quá 2 giây, để người mới vào được. Câu trả lời có `Content-Length` phải gửi xong trong 10 giây cộng độ dài chia cho 16 KiB/s, nếu không kết nối bị đóng; luồng `/events` không bị tính giờ. Một địa chỉ không phải loopback giữ tối đa 32 kết nối, kết nối thứ 33 nhận `503` với `Retry-After: 2`. Trên cổng album, mỗi người xem có tối đa 32 request đang chạy cùng lúc, tính cả luồng `/events`; request thứ 33 nhận `429` với `Retry-After: 1`. Người xem là IP của kết nối, hoặc với kết nối từ loopback (Funnel) là mục cuối của `X-Forwarded-For`; một IPv6 được tính theo khối /64 của nó. Trang gặp `503` hoặc `429` thì hỏi lại sau `Retry-After` (ảnh thì sau 2 giây, vì thẻ ảnh không đọc được header), gấp đôi thời gian chờ mỗi lần, tối đa 3 lần; trong lúc chờ, hàng đợi ảnh thu nhỏ dừng hẳn. Thẻ ảnh không biết mã lỗi, nên khi một ảnh thu nhỏ lỗi lần đầu trang hỏi lại đúng URL đó một lần bằng `fetch`. Chỉ `503`, `429` hay mất kết nối mới làm hàng đợi dừng, còn lỗi khác (như `500` của ảnh không đọc được) chỉ để trống ô đó. Trên macOS và Linux, tether nâng giới hạn file mở của nó lên đủ cho mỗi kết nối một file đang gửi. Server FTP giữ tối đa 64 socket, tính cả cổng nghe và kết nối dữ liệu (quá thì `421`), và 8 phiên mỗi IP: phiên thứ 9 từ cùng một IP đóng phiên cũ nhất của IP đó, vì máy ảnh rớt Wi-Fi để lại phiên trông như còn mở tới 5 phút. Phiên không gửi lệnh nào trong 5 phút nhận `421` rồi bị đóng. Sau 10 lần đăng nhập sai từ một IP, IP đó bị từ chối trong 10 phút, kể cả với mật khẩu đúng và trong phiên đã mở từ trước. Lúc kết nối hoặc lúc gửi `PASS`, server trả `421` mà không kiểm tra mật khẩu. Lần bị từ chối không được đếm, nên khóa luôn hết 10 phút sau lần đoán sai cuối. Một lần đăng nhập đúng xóa số lần sai trước đó. Server nhớ EXIF của 1000 ảnh xem gần nhất, và khi ảnh tới nhanh hơn tốc độ làm ảnh thu nhỏ thì chỉ làm trước cho 500 ảnh mới nhất; ảnh cũ hơn được làm khi có trình xem mở.

## API của trang quản trị

Phần quản trị của trang (`app/static/admin/`, riêng trạng thái quản trị nằm trong `static/viewer/admin-state.js` và trạng thái máy ảnh trong `static/viewer/camera.js`) dùng các route dưới đây, cùng với hai route đã có: `GET /api/folder` (trường `local: true` là thứ bật nút bánh răng **Quản trị**; `album: true` trên trang album, với `name` là tên album) và `GET /qrcode.js` (file `app/static/qrcode.js`, chỉ trang quản trị tải).

`GET /api/folder` trả `{"name": ..., "path": ..., "can_change": ..., "local": ..., "album": ..., "id": ..., "missing": ..., "albums_missing": ...}`. `missing` là `true` khi không thấy thư mục nhận ảnh: danh sách rỗng cho tới khi bấm Thử lại (`POST /api/folder/retry`) hay đổi thư mục. `albums_missing` là `true` trên trang quản trị khi có album không thấy thư mục; trang tô đỏ nút bánh răng và mục trong menu. `path` là đường dẫn đầy đủ trên trang quản trị và `null` ở mọi nơi khác. `can_change` là `true` chỉ trên trang quản trị khi không chạy `--no-ftp`. `id` là tên mà trang dùng để lưu ảnh đã thích (và lựa chọn chỉ xem ảnh đã thích) trong localStorage. Trên trang album đó là mã của album, không đổi khi đổi tên hay đổi link; trên trang quản trị đó là 16 ký tự hex băm từ đường dẫn thư mục.

Mọi route quản trị chỉ trả lời khi kết nối đến từ loopback (`127.0.0.0/8`, `::1`); máy khác nhận `403`. Route ghi còn yêu cầu header `Origin` là `http://localhost:<cổng>`, `http://127.0.0.1:<cổng>` hoặc `http://[::1]:<cổng>` với đúng cổng trình xem, và `Content-Type: application/json`; thiếu thì `403`. Header `Host` phải là `localhost` hoặc một địa chỉ IP (chặn DNS rebinding), như mọi route khác. Thứ tự kiểm tra: `Host`, route có tồn tại (`404`), nguồn gửi (`403`), rồi mới phân tích body JSON.

Settings (JSON) có dạng sau. `ftp` là `null` khi chạy với `--no-ftp`. Mọi cổng là số nguyên JSON (không nhận `true`, `21.0` hay chuỗi).

```json
{
  "http_port": 8080,
  "preview_cache_mb": 256,
  "thumb_cache_mb": 128,
  "ftp": {"user": "nikon", "password": "12345678", "port": 2121, "passive_ports": [60000, 60100]}
}
```

| Trường | Quy tắc |
| --- | --- |
| `http_port`, `ftp.port` | 1 đến 65535 |
| `ftp.user` | 1 đến 32 ký tự `A-Z a-z 0-9 . _ -`, không phải `anonymous` (không phân biệt hoa thường) |
| `ftp.password` | 4 đến 32 ký tự ASCII in được từ `!` (0x21) tới `~` (0x7E), tức không có dấu cách |
| `ftp.passive_ports` | mảng `[thấp, cao]`, 1024 ≤ thấp ≤ cao ≤ 65535 |
| `preview_cache_mb` | số nguyên MB từ 100 đến 1024, có cả khi `ftp` là `null`; đổi nó không khởi động lại FTP |
| `thumb_cache_mb` | số nguyên MB từ 32 đến 512, có cả khi `ftp` là `null`; đổi nó không khởi động lại FTP |
| giữa các trường | `ftp.port` khác `http_port`; cả hai nằm ngoài dải PASV. `http_port` trong dải PASV thì cả `http_port` và `ftp.passive_ports` báo `conflict`, vì hai ô nằm ở hai cửa sổ khác nhau. Không ô nào được trùng cổng album (`share_port`), kể cả khi chia sẻ đang tắt; ô trùng báo `conflict`. Cổng album đã trùng từ lúc khởi động thì không chặn lần lưu, miễn lần lưu không tạo chỗ trùng mới |

`GET /api/admin/settings` trả `200`:

```json
{"settings": {...settings...}, "addresses": ["192.168.1.20"], "saved": true}
```

`addresses` là các IPv4 trong mạng LAN của máy (không có loopback và link-local), dùng cho bước Address trong cửa sổ **Cài máy ảnh**. `saved` là `false` khi lần lưu gần nhất đã áp dụng nhưng không ghi được vào file cấu hình.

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
 "albums": [
   {"id": "e5f6a7b8", "name": "Nikon", "path": "/Users/me/Pictures/Nikon", "secret": "Zr8uW2qNs5HxT1mK4vC7jA9d", "on": true, "shooting": true, "count": 230},
   {"id": "a1b2c3d4", "name": "Đám cưới", "path": "/Users/me/Pictures/Cuoi", "secret": "Kq3vX9tLm2PzR7wY5nB8cD1e", "on": false, "shooting": false, "count": 1500}]}
```

`remote` là `null` khi chia sẻ tắt. `remote.state` là `on`, `off` (Tailscale sẵn sàng, Funnel chưa trỏ vào cổng album), `missing`, `stopped`, `needs_login`, `no_https`, `no_funnel`, `port_blocked`, `busy` (443 đang chia sẻ thứ khác), `stale` (Funnel còn trỏ vào cổng album cũ của chương trình; bật lại sẽ chuyển nó) hoặc `failed` (với `detail` là dòng lỗi của tailscale). `missing` là `true` khi không thấy thư mục của album (album của thư mục nhận ảnh theo thư mục nhận ảnh), và khi đó `count` là `null`, link của album trả trang album đang tạm tắt, và trạng thái này còn tới khi `albums/retry` hay `albums/relocate` thành công. `error` là `port_in_use` khi cổng album đang bị chương trình khác dùng. Link của album là `remote.url + "/a/" + secret + "/"` và `http://<địa chỉ>:<port>/a/<secret>/`. Luồng `/events` từ loopback nhận sự kiện `share` (data `{}`) mỗi khi thẻ này có thể đã đổi; trang hỏi lại route trên.

`shooting` là `true` ở đúng một album, album của thư mục máy ảnh đang gửi vào, và album đó đứng đầu danh sách. Các album còn lại theo thứ tự thêm vào. Mỗi thư mục có tối đa một album. Chương trình tự thêm album cho thư mục nhận ảnh lúc khởi động và mỗi lần đổi thư mục, nếu thư mục đó chưa có. `on` là `false` khi album đã tắt. Khi đó link của nó trả `403` với trang báo album đang tạm tắt, trang này tự tải lại mỗi 10 giây, cho tới khi album bật lại với cùng mã. Link đã đổi hay album đã xóa trả `403` với trang báo link không dùng được nữa, không tự tải lại.

Các route ghi của thẻ, cùng điều kiện như mọi route ghi, body là object JSON, trả `200` với cùng body như trên:

- `POST /api/admin/share/on`, `POST /api/admin/share/off`: bật hoặc tắt chia sẻ. Bật lại khi đang bật thì chỉ kiểm tra lại Tailscale và bật Funnel nếu cần.
- `POST /api/admin/share/albums/add` (body `{}`): mở hộp thoại chọn thư mục trên máy này (`409` khi một hộp thoại đang mở); bấm hủy thì không đổi gì.
- `POST /api/admin/share/port` `{"port": 8091}`: đổi cổng album. Cổng mới được mở trước khi cổng cũ đóng, và Funnel của chương trình chuyển theo. Khi chia sẻ tắt thì chỉ lưu. Lỗi trả `400` `{"errors": {"share_port": "<mã>"}}` với mã `invalid` (không phải số nguyên từ 1 đến 65535), `conflict` (trùng `http_port`, `ftp.port` hoặc nằm trong dải PASV), `in_use` hoặc `unavailable`, như ở settings. `409` khi một lần lưu settings đang chạy. `500` `{"error": "unsaved"}` khi không ghi được file cấu hình; cổng cũ vẫn chạy.
- `POST /api/admin/share/albums/rename` `{"id": "...", "name": "..."}`, `.../albums/link` `{"id": "..."}` (đổi mã), `.../albums/on` và `.../albums/off` `{"id": "..."}` (bật, tắt một album; tắt thì luồng `/events` đang mở của album đó đóng lại, còn đổi tên thì các luồng đó nhận `album-renamed`), `.../albums/remove` `{"id": "..."}`.
- `POST /api/admin/share/albums/retry` `{"id": "..."}` (**Thử lại**: đọc lại thư mục của album; `409` `missing` khi vẫn chưa đọc được) và `.../albums/relocate` `{"id": "..."}` (**Chọn thư mục khác**: hộp thoại chọn thư mục như `albums/add`, rồi album giữ tên, mã và link trên thư mục mới).

Lỗi trả `{"error": "<mã>"}`: `400` `invalid_name` (tên 1 đến 80 ký tự in được) hoặc `not_a_folder`, `404` `no_album`, `404` `no_action` (route không có trong danh sách trên), `409` `duplicate` (thư mục đã là một album), `409` `shooting` (bỏ hay chuyển album của thư mục nhận ảnh), `409` `missing` (Thử lại khi thư mục vẫn chưa đọc được), `500` `unsaved` (không ghi được file cấu hình: album không đổi, bật chia sẻ không có tác dụng, còn tắt chia sẻ vẫn tắt ngay nhưng lần chạy sau lại bật).

`POST /api/admin/settings` với body là settings đầy đủ:

- `200` với cùng body như `GET /api/admin/settings`, khi đã áp dụng xong. Nếu `http_port` đổi, server đã mở cổng mới trước khi trả lời và đóng cổng cũ (kể cả các luồng `/events` đang mở) ngay sau khi trả lời. Trang chuyển sang cổng mới, cùng tên host.
- `400` với `{"errors": {"<trường>": "<mã>"}}` khi có lỗi. Cài đặt đang chạy giữ nguyên và server cũ vẫn chạy, trừ khi có mã `ftp_down`. Nếu lỗi xảy ra khi đổi FTP trên cùng cổng, server FTP cũ đã được khởi động lại nên máy ảnh phải đăng nhập lại. Nếu FTP đang dừng từ một lần lưu trước, mọi lần lưu đều thử mở lại nó; còn dừng thì `/api/admin/status` vẫn báo `ftp_down`. Trường là `http_port`, `preview_cache_mb`, `thumb_cache_mb`, `ftp.user`, `ftp.password`, `ftp.port`, `ftp.passive_ports`; `ftp` khi có `ftp` mà FTP đang tắt hoặc ngược lại; `""` cho lỗi của cả lần lưu, với mã `invalid` (body không phải một object JSON), `folder_missing` (không thấy thư mục nhận ảnh, mà FTP cần nó để khởi động lại) hoặc `ftp_down` (server FTP cũ đã dừng để nhường cổng và không mở lại được; máy ảnh không gửi được ảnh cho tới khi một lần lưu sau thành công, kể cả lưu lại đúng các giá trị cũ). Mã là `invalid` (sai quy tắc), `conflict` (trùng cổng khác), `held` (cổng đang được server kia của chính chương trình giữ, ví dụ đổi chỗ cổng FTP và cổng trình xem trong một lần lưu; cổng mới luôn được mở trước khi cổng cũ đóng nên việc này phải làm qua hai lần lưu), `in_use` (cổng đang có chương trình khác dùng), `unavailable` (không mở được cổng vì lý do khác), hoặc `reserved` (`ftp.user` là `anonymous`: pyftpdlib cho tên này đăng nhập với mật khẩu bất kỳ). Trang tự viết câu báo lỗi tiếng Việt từ mã.
- `409` khi một lần lưu khác đang được áp dụng.
- `500` với một dòng chữ khi lỗi không lường trước; server cũ đã được mở lại như trước lần lưu, chi tiết nằm trong log ở Terminal.

Chỉ các giá trị khác với giá trị đang chạy được ghi vào file cấu hình. Nếu ghi file thất bại, cài đặt mới vẫn chạy và trả `200` với `"saved": false`; lỗi được ghi vào log ở Terminal. Lần lưu sau, kể cả lưu lại đúng các giá trị đó, ghi lại những giá trị chưa ghi được.

`GET /api/admin/cache` trả `200` với số file (`files`) và số byte (`bytes`) của ảnh thu nhỏ và ảnh xem trước đang nằm trong thư mục `cache` của chương trình, cộng cho mọi thư mục ảnh. Mỗi ảnh có tối đa một file mỗi loại. File làm dở (`.tmp`) không được tính. Server đếm lại trên đĩa mỗi lần hỏi, trong một lượt đọc thư mục cho cả số file lẫn số byte.

```json
{"thumbs": {"files": 1204, "bytes": 13004800}, "previews": {"files": 1530, "bytes": 188743680}}
```

`POST /api/admin/cache/clear` (body `{}`, là route ghi như trên) xóa mọi ảnh thu nhỏ và ảnh xem trước trong thư mục đó và trả `200` với cùng dạng, là số file và số byte còn lại. File đang được làm hay đang được gửi cho một trình xem ở lại, nên con số có thể chưa về 0. Ảnh gốc và thư mục `.thumbs`, `.previews` mà bản cũ để trong thư mục ảnh không bị đụng tới. Mỗi ảnh được làm lại khi có người hỏi tới.

`POST /api/admin/cache/open` (body `{}`, là route ghi như trên) mở thư mục `cache` trong Finder hoặc Explorer, tạo nó trước nếu chưa có, và trả `204`; không mở được thì `500`.

Cả ba route chỉ dành cho trang quản trị. Ở cổng album chúng trả `404`.

`POST /api/folder/choose` (body `{}`) mở hộp thoại chọn thư mục trên máy này. Bấm hủy thì trả `200` với `{"changed": false}`. Chọn xong thì server chuyển sang thư mục đó, nhớ nó cho lần sau, và trả `200` với `{"changed": true, "saved": true}` cộng các trường của `GET /api/folder`. `saved` là `false` khi đã chuyển nhưng không ghi được vào file cấu hình, nên lần chạy sau không nhớ thư mục này; trang quản trị báo điều đó. Mọi luồng `/events` nhận `folder-changed`. `403` khi chạy `--no-ftp`, `409` khi một hộp thoại đang mở, `500` khi không dùng được thư mục đã chọn.

`POST /api/folder/retry` (body `{}`) đọc lại thư mục nhận ảnh. Đọc được thì trả `200` với các trường của `GET /api/folder`, mọi luồng nhận `folder-changed`, và server FTP chạy lại nếu nó đã dừng vì thư mục mất. Vẫn không đọc được thì `409`. Có cả khi chạy `--no-ftp`.

`POST /api/folder/open` (body `{}`) mở thư mục đang dùng trong Finder hoặc Explorer và trả `204`; không mở được thì `500`.
