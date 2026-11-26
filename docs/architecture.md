# Kiến trúc của Nikon Tether

Tài liệu này dành cho người sửa mã. Nó mô tả mã ở commit hiện tại của nhánh, gồm các module, thread nào chạy gì và dùng chung gì, ảnh đi từ máy ảnh tới trình duyệt ra sao, và các giới hạn giữ cho chương trình chạy lâu không phình. Hướng dẫn dùng nằm trong [docs/README.md](README.md), các route HTTP nằm trong [api.md](api.md).

Chương trình là một process Python duy nhất, không có database và không có bước build. Trạng thái bền nằm ở thư mục ảnh, ở thư mục `cache` cạnh chương trình (ảnh thu nhỏ và ảnh xem trước) và ở file cấu hình `~/.nikon-tether.json`. Mọi thứ khác nằm trong bộ nhớ và được dựng lại khi khởi động.

## Các module

| File | Nội dung |
| --- | --- |
| `tether.py` | Điểm vào. Đọc cờ dòng lệnh, ghép chúng với `~/.nikon-tether.json` (`resolve_settings`, `resolve_password`, `resolve_photo_dir`, `resolve_share_port`), nâng giới hạn file mở (`raise_open_file_limit`), dựng các service, in hướng dẫn rồi chờ Ctrl+C. |
| `app/system/config.py` | `ConfigFile`, nơi duy nhất ghi file cấu hình. |
| `app/system/netaddr.py` | `local_ipv4_addresses()` đọc danh sách card mạng (qua ctypes, `getifaddrs` hoặc `GetAdaptersAddresses`), nên IP trong Wi-Fi của máy ảnh hiện ra dù mạng đó không có gateway. |
| `app/system/folder_dialog.py` | Hộp thoại chọn thư mục (`osascript` trên macOS, tkinter ở nơi khác) và mở thư mục trong Finder hoặc Explorer. |
| `app/library/model.py` | Các kiểu dữ liệu: `Photo`, `Details`, `Exif`, `Rendition` cùng `THUMB` và `PREVIEW`, các sự kiện (`Added`, `Inserted`, `Deleted`, `FolderChanged`, `FellBehind`), các lỗi (`IncompleteJpeg`, `Unreadable`, `Abandoned`). |
| `app/library/photo_library.py` | `PhotoLibrary`: danh sách ảnh của một thư mục, epoch, sự kiện, bỏ ảnh đã mất file khỏi danh sách, làm ảnh thu nhỏ và ảnh xem trước. |
| `app/library/cache.py` | `RenditionCache`: thư mục `cache` mà mọi thư viện dùng chung, khóa của từng file trong đó, mức dung lượng, trim, dung lượng đang dùng và nút xóa. |
| `app/library/render.py` | Mã hóa một rendition cho vừa mức byte (`_encoded`), file `.tmp` và các khóa có thể bỏ giữa chừng. |
| `app/library/exif.py` | Đọc EXIF và kích thước ảnh (`read_exif`, `describe`), và giờ chụp (`capture_time`). |
| `app/library/files.py` | Liệt kê JPEG, kiểm tra JPEG đã tới đủ, so sánh thư mục (`same_dir`), tên file chưa dùng. |
| `app/library/watcher.py` | `FolderWatcher`, thêm ảnh xuất hiện trong thư mục và bỏ ảnh biến mất khỏi đó mà không qua chương trình. |
| `app/library/prerender.py` | `Prerenderer`, làm trước rendition cho ảnh mới tới. |
| `app/camera/settings.py` | `Settings`, `FtpSettings` và `parse_settings`, cổng kiểm tra duy nhất cho cài đặt từ dòng lệnh, file cấu hình và trang quản trị. `port_clashes` là nơi duy nhất so các cổng với nhau, cả cổng album (`parse_share_port` khi đổi cổng album, `Station.apply` khi lưu cài đặt). Các mã lỗi (`INVALID`, `CONFLICT`, `HELD`, `IN_USE`, `FTP_DOWN`...) cũng ở đây. |
| `app/camera/ftp.py` | `FtpService` bọc pyftpdlib. `_TetherHandler` chặn ghi đè, chặn ghi vào `.thumbs` và `.previews` mà bản cũ để lại, và báo các sự kiện máy ảnh (`LoggedIn`, `LoginFailed`, `Disconnected`, `Uploaded`). |
| `app/camera/station.py` | `Station` giữ FTP server và server trình xem với cài đặt đang chạy, và đổi chúng khi trang quản trị lưu cài đặt mới. `Camera` và `after()` gom các sự kiện máy ảnh thành trạng thái. |
| `app/server/servers.py` | `ViewerServer` (trang quản trị trên máy này, trang báo `LAN_PAGE` cho máy khác), `AlbumServer` (cổng album), `RateLimit`, các giới hạn kết nối và trang báo lỗi của album. |
| `app/server/handler.py` | `_Handler`, phần chung của mọi request (gửi trả lời, phân quyền, `_sent_by_this_viewer`), và bảng route `_GET_ROUTES`, `_POST_ROUTES`. |
| `app/server/access.py` | `Role`, `Scope`, `Reply`, các kiểm tra `host_allowed`, `is_loopback`, `same_machine_origin`, và `visitor_address` (người xem album là ai). |
| `app/server/photo_api.py` | Route ảnh của `_Handler`: danh sách, chi tiết, file ảnh và rendition. |
| `app/server/folder_api.py` | Route thư mục của `_Handler`: thư mục nào, chọn thư mục khác, mở thư mục. |
| `app/server/admin_api.py` | Route quản trị của `_Handler`: cài đặt, trạng thái máy ảnh, chia sẻ. |
| `app/server/events.py` | Route `/events` của `_Handler` và các tin đi trong luồng (`CameraChanged`, `ShareChanged`, `EndStream`, `AlbumRenamed`). |
| `app/share/albums.py` | `Albums`, album đã lưu và thư viện ảnh của từng album. |
| `app/share/sharing.py` | `Share`, bật tắt cổng album và Funnel, và thẻ chia sẻ của trang quản trị. |
| `app/share/tailscale.py` | `Tailscale`, gọi CLI `tailscale` để bật tắt Funnel. |
| `app/server/page.py` | Ghép trang một lần lúc chạy: khung `static/index.html`, CSS trong `static/css/` vào một `<style>`, JavaScript trong `static/viewer/` và `static/admin/` nối theo thứ tự `SCRIPTS` thành một `<script>`. Chỉ trang quản trị có `admin/`. Gửi gzip khi trình duyệt nhận, và 304 khi ETag khớp. Sửa trang thì chạy lại chương trình. |
| `app/static/` | Giao diện, không framework: `index.html` (HTML), `css/`, `viewer/` (trình xem, trang quản trị và trang album) và `admin/` (menu bánh răng, cài máy ảnh, chia sẻ, cài đặt khác, đổi thư mục), mỗi file một phần. |
| `app/static/qrcode.js` | qrcode-generator 1.4.4 (MIT), vẽ mã QR trên trang quản trị. |

Thứ tự khởi động trong `tether.main` có lý do. Cài đặt được kiểm tra trước hộp thoại chọn thư mục, để cài đặt sai không bắt người dùng chọn thư mục rồi mới báo lỗi. `RenditionCache` được tạo trước thư viện ảnh, ở `CACHE_DIR` (thư mục `cache` cạnh `tether.py`). Không tạo được thư mục đó thì chương trình dừng và in lỗi. `Prerenderer` được tạo trước `Station` để không lỡ ảnh nào, nhưng chỉ chạy sau `Station.start()`, khi mức dung lượng ảnh thu nhỏ và ảnh xem trước đã lưu có hiệu lực và cache biết thư mục nào là thư mục máy ảnh (`RenditionCache.favour`). `Share.start()` chạy sau cùng, nên cổng album trùng cổng khác chỉ hiện lỗi trên thẻ chia sẻ, không làm hỏng lần chạy.

## Thread và thứ chúng dùng chung

Mọi thread mà chương trình tạo ra đều là daemon thread của `threading`. Không có asyncio.

| Tên thread | Ai tạo | Việc |
| --- | --- | --- |
| main | `tether.main` | Chờ Ctrl+C, rồi gọi `stop()` của từng service theo thứ tự ngược. |
| `ftp` | `FtpService` | Chạy IOLoop riêng của pyftpdlib (không dùng IOLoop chung của cả process). Mọi callback của `_TetherHandler`, kể cả `PhotoLibrary.add` và `Station._record`, chạy trên thread này. |
| `http` | `ViewerServer`, `AlbumServer` | `serve_forever` của `ThreadingHTTPServer`. Mỗi kết nối có một thread riêng, kể cả mỗi luồng `/events` đang mở. |
| `prerender` | `Prerenderer` | Làm ảnh thu nhỏ rồi ảnh xem trước cho ảnh mới tới, ảnh mới nhất trước. |
| `folder-watcher` | `FolderWatcher` | Quét thư mục mỗi giây. Luôn chạy cho thư mục máy ảnh, có FTP hay `--no-ftp`, và một cái cho mỗi album nằm ngoài thư mục máy ảnh. |
| `rendition-trim` | `RenditionCache._trim_soon_locked` | Xóa bớt ảnh thu nhỏ và ảnh xem trước trong `cache` khi vượt mức. Cả chương trình có nhiều nhất một thread này cùng lúc, vì mọi thư viện dùng chung một `RenditionCache`. |
| `albums` | `Albums` | Nghe `FolderChanged` của thư viện máy ảnh để đổi album nào dùng chung thư viện đó. |
| `funnel` | `Share.start` | Chỉ chạy lúc khởi động, khi Funnel cần chỉnh lại cho khớp cổng album. |

Những thứ được dùng chung giữa các thread:

- **`PhotoLibrary._lock`** giữ danh sách ảnh (`_photos`, `_by_name`), `epoch`, thư mục hiện tại, bộ nhớ EXIF `_details`, các ảnh Pillow không đọc được `_unreadable` và danh sách người nghe sự kiện. Mọi lần ghi các trường này đều đi qua lock. `directory` thì có chỗ đọc không qua lock (log của `FolderWatcher._run`, `_LibraryAuthorizer.get_home_dir`, `_folder_info`, `Albums._built`), vì nó chỉ được thay bằng một `Path` mới. `add` đọc file (`has_jpeg_end_marker`, `describe`, `capture_time`) trước khi lấy lock, để request khác không phải chờ việc đọc ảnh.
- **`PhotoLibrary._unlisting`** cho mỗi lúc chỉ một lần bỏ ảnh đã mất file khỏi danh sách (`_unlist_if_lost`, `unlist_gone`). Hai lần cùng đọc một epoch thì lần sau không bỏ được ảnh nào, vì lần trước đã đánh số lại danh sách. `add` không chờ lock này, vì `unlist_gone` giữ nó trong lúc đọc lại thư mục, và `add` của server FTP chạy trên vòng lặp duy nhất của pyftpdlib. Một ảnh chen vào giữa cũng đổi epoch, nên lần bỏ ảnh đang chạy lúc đó không bỏ được gì: file đã mất thì `FolderWatcher` bỏ nó ở lần quét sau, file bị cắt ngắn thì rời danh sách ở lần có người hỏi tới nó sau đó.
- **`RenditionCache._claims`** là lock theo từng file cache, chung cho mọi thư viện. Một request và `Prerenderer` cùng muốn một ảnh thu nhỏ thì chỉ một bên làm, bên kia chờ đúng file đó, không chờ ảnh khác. Trim hay nút xóa cache bỏ qua mọi file đang có claim.
- **`RenditionCache._lock`** giữ mức dung lượng, tổng đã biết của mỗi loại và cờ của thread trim. **`RenditionCache._sweeping`** cho mỗi lúc chỉ một lượt trim hay một lần xóa cache chạy. Mỗi lượt trim đếm lại từ đĩa. Một file làm xong trong lúc lượt đó đang đếm loại của nó được cộng vào `RenditionCache._landed_during_count`, và lượt đó lưu tổng đã biết bằng số nó đếm được cộng phần này, vì nó có thể đã đếm qua chỗ của file. Nếu lượt đếm cũng thấy file thì tổng dư, nhưng dư chỉ làm lượt trim sau đến sớm hơn, và lượt đó đếm lại từ đầu. Nhờ vậy một buổi chụp còn xa mức không làm các lượt trim chạy nối nhau. Một lượt lỗi thì không có số đếm, nên nó cộng phần này vào tổng đã biết từ trước, và gọi thêm một lượt khi có file làm xong trong lúc nó chạy và tổng đó vượt mức hay chưa có. Cache không bao giờ gọi ngược vào thư viện, nên không có thứ tự lock nào giữa hai bên.
- **`PhotoLibrary._render_slots`** giới hạn số ảnh làm cùng lúc cho mỗi loại ở `RENDER_SLOTS_PER_KIND`, bằng nửa số CPU (ít nhất 1).
- **`Station.camera`** là một `Camera` bất biến, luôn được thay cả object chứ không sửa tại chỗ. Thread `ftp` thay nó bằng `after(camera, event)`. Một lần lưu cài đặt (trên thread của request) đặt lại nó thành `Camera()` khi dừng FTP server. Các luồng `/events` chỉ đọc.
- **`Station._applying`** cho phép mỗi lúc chỉ một lần lưu cài đặt. Lần lưu thứ hai nhận `Busy`, thành `409`.
- **`dialog_lock`** của `Station` dùng chung cho mọi `ViewerServer`, nên mỗi lúc chỉ có một hộp thoại chọn thư mục (đổi thư mục hoặc thêm album).
- **`ConfigFile._lock`** giữ mọi lần ghi file cấu hình, vì chúng đều đi qua `ConfigFile.update`. Xem [File cấu hình](#file-cấu-hình).

Các thread không gọi nhau mà nói chuyện qua sự kiện. `PhotoLibrary._publish_locked` đặt mỗi sự kiện vào queue của từng người nghe. Sự kiện về ảnh là `Added`, `Inserted`, `FolderChanged` và `Deleted`. `notify()` gửi thêm `CameraChanged`, `ShareChanged`, `EndStream` và `AlbumRenamed` trên cùng đường đó. Mỗi luồng `/events` nghe bằng `subscribe()`, một queue có giới hạn. `Prerenderer` và `Albums` nghe bằng `subscribe_unbounded()`, vì chúng không được phép lỡ sự kiện nào.

## Ảnh đi từ máy ảnh tới trình duyệt

```text
Máy ảnh ─FTP STOR> _TetherHandler (thread ftp)
                     │ unused_path: không ghi đè
                     │ on_file_received
                     ├──────────────────────────────┐
                     v                              │ sau khi add trả về
                   PhotoLibrary.add                 v
                     │ has_jpeg_end_marker,       Station._record(Uploaded)
                     │ describe (EXIF),           CameraChanged -> sự kiện "camera"
                     │ capture_time (giờ chụp)
                     │ thêm Photo theo giờ chụp
                     │ _publish_locked(Added hay Inserted)
          ┌──────────┴──────────┐
          v                     v
     Prerenderer          luồng /events (thread http)
     làm ảnh thu nhỏ      ghi "photo-added"
     rồi ảnh xem trước          │
                                v
                   viewer/load/photos.js: grow(), rồi tải ảnh thu nhỏ khi ô hiện ra
```

Từng bước:

1. Máy ảnh gửi `STOR`. `_TetherHandler.ftp_STOR` đổi tên file nếu trùng (`unused_path`, thành `DSC_0001-1.JPG`). Riêng file trùng tên mà rỗng (0 byte) và có mtime trước lúc server FTP khởi động (`_removed_empty_leftover`) thì bị xóa để file mới lấy đúng tên, vì đó là phần còn lại của một lần tải bị cắt do tắt máy hay mất điện, và không phiên nào của lần chạy này còn giữ nó. File có dữ liệu thì không bao giờ bị xóa, kể cả khi đuôi của nó thiếu dấu kết thúc, vì đó có thể là một ảnh đủ có thêm dữ liệu ghi sau ảnh. Handler cũng từ chối `REST` (gửi tiếp file dở), tên có `:` (NTFS alternate data stream) và mọi đường dẫn vào `.thumbs` hay `.previews`, hai thư mục mà bản cũ để ảnh thu nhỏ và ảnh xem trước và người dùng xóa tay. User FTP chỉ có quyền `elw`: đổi thư mục, liệt kê và ghi, không xóa, không đổi tên, không tải về.
2. pyftpdlib gọi `on_incomplete_file_received` khi kết nối đứt giữa chừng, và handler xóa file đó. Khi file nhận xong, `on_file_received` gọi `PhotoLibrary.add` nếu `is_photo_name` nhận tên đó (đuôi JPEG, không bắt đầu bằng dấu chấm), cùng luật với `list_jpegs` khi quét thư mục. Lúc này pyftpdlib đã trả `226` (`DTPHandler.handle_close` đặt câu trả lời trước khi gọi `on_file_received`), nên file thiếu dấu kết thúc bị xóa sau khi máy ảnh đã được báo thành công. Muốn trả lỗi thay vào đó thì phải ghi đè `DTPHandler` và sửa thuộc tính riêng `_resp` của nó, và chưa ai thử máy ảnh làm gì khi nhận `426`, nên phần này giữ nguyên.
3. `PhotoLibrary.add` kiểm tra dấu kết thúc JPEG (`has_jpeg_end_marker`), vì một client đóng kết nối dữ liệu sớm trông như một lần tải xong. Thiếu dấu thì `IncompleteJpeg`, và handler xóa file. File đủ thì `describe()` đọc kích thước và EXIF, `capture_time()` đọc giờ chụp, rồi ảnh vào chỗ của nó theo giờ chụp. Ảnh chụp sau mọi ảnh đã có nhận index kế tiếp và `Added` được phát đi. Ảnh chụp trước ảnh mới nhất được chèn vào giữa, các ảnh sau nó lên một dưới epoch mới, và `Inserted` được phát đi (xem [Danh sách ảnh, index và epoch](#danh-sách-ảnh-index-và-epoch)). File đủ mà Pillow không đọc được vẫn vào danh sách với chi tiết rỗng, giống như khi `scan` gặp nó (xem [Ảnh không đọc được](#ảnh-không-đọc-được)).
4. Nếu máy ảnh vẫn giữ phiên FTP từ trước khi đổi thư mục, file nằm trong thư mục cũ. `add` chuyển nó sang thư mục hiện tại.
5. Mỗi luồng `/events` ghi `photo-added` (hay `photo-inserted`). Trang thêm ô vào danh sách và chỉ tải ảnh thu nhỏ khi ô hiện trên màn hình.
6. `Prerenderer` làm ảnh thu nhỏ và ảnh xem trước ngay, nên khi trang hỏi thì file đã có.

Ảnh chép vào thư mục bằng tay, hay do FTP server khác ghi khi có `--no-ftp`, không qua bước 1 và 2. `FolderWatcher` luôn chạy, có FTP hay không. `FolderWatcher.poll` lấy epoch, thư mục và danh sách ảnh trong một lần giữ lock (`PhotoLibrary.snapshot`), rồi quét đúng thư mục đó, nên một lần đổi thư mục giữa lần quét không ghép file của thư mục này với danh sách của thư mục kia. Nó gọi `add(path, move_in=False)` khi một file có cùng kích thước qua hai lần quét và có dấu kết thúc JPEG. `move_in=False` làm `add` bỏ qua file nếu thư mục đã đổi, thay vì chuyển file của người dùng ra khỏi thư mục cũ như bước 4. Một ảnh FTP đang tải cũng được watcher thấy lớn dần dưới tên cuối của nó, nhưng `add` thiếu dấu kết thúc thì không thêm, và `add` cùng kích thước với ảnh đã có thì trả ảnh đó, nên mỗi ảnh tải lên chỉ có một `Added` hay `Inserted`. Ảnh trong danh sách mà file không còn trong lần quét được `PhotoLibrary.unlist_gone` bỏ khỏi danh sách cùng một lần, với một `Deleted`, và ảnh thu nhỏ, ảnh xem trước của chúng bị xóa. Nó đọc lại thư mục và so đúng tên, nên file được đặt lại chỗ cũ thì ở lại, còn file chỉ đổi chữ hoa chữ thường thì mang tên mới. Khi cả thư mục không còn (như ổ đã rút) thì ảnh ở lại. `scan` và `switch` nhớ ổ (`st_dev`), inode (`st_ino`) và giờ tạo (`st_birthtime`) của thư mục lúc lập danh sách. Khi thư mục nằm trên ổ khác, trước hay sau lần đọc lại, mà không cùng inode và giờ tạo, như điểm mount trống còn lại khi ổ mạng rớt hay một ổ khác cắm vào cùng chỗ, thì `unlist_gone` không bỏ ảnh nào. Ổ được cắm lại sau khi một ổ khác đã cắm thì có `st_dev` mới nhưng thư mục giữ inode và giờ tạo, nên ảnh xóa bằng tay trên ổ đó vẫn rời danh sách. Inode được đánh số riêng trên mỗi ổ, nên chỉ inode thì hai ổ cùng loại có thể trùng. Thư mục không có inode hay giờ tạo (báo 0), như thư mục gốc của ổ ExFAT hay FAT32, vài ổ mạng, hay mọi thư mục trên Windows với Python trước 3.12, thì không được theo sang `st_dev` mới: ảnh xóa bằng tay trên ổ cắm lại với `st_dev` mới chỉ rời danh sách khi có người mở nó. Epoch của lần chụp đã cũ (thư mục đã đổi, vừa xóa ảnh hay vừa có ảnh chen vào giữa) thì nó không bỏ gì, lần quét sau làm lại. File không đọc được (như bị khóa quyền) chỉ được ghi log một lần, không phải mỗi giây. Lỗi bất ngờ trong một lần quét được ghi log và lần quét sau vẫn chạy, nên thread không bao giờ chết.

### Danh sách ảnh, index và epoch

`PhotoLibrary.scan` đọc tên, kích thước và mtime của mọi file, và giờ chụp của mỗi ảnh. Ảnh xếp theo giờ chụp rồi theo tên, index tính từ 0. `add` đặt ảnh mới theo cùng thứ tự đó, nên khi các file không đổi, danh sách sau khi khởi động lại giống hệt danh sách trước đó. Một ảnh được lưu đè giữ chỗ của nó khi giờ chụp mới vẫn nằm giữa hai ảnh bên cạnh (`_fits`), và trang chỉ nhận `photo-added` cho chỗ đó. `FolderWatcher` chỉ thấy file đổi cỡ, nên file sửa mà giữ nguyên cỡ (như khi chỉ sửa giờ trong EXIF, hay `touch` một ảnh không có giờ chụp) giữ `version` và chỗ cũ tới lần lập danh sách sau.

`capture_time` trong `exif.py` đọc giờ chụp: nó đi qua các segment JPEG tới segment Exif (APP1), rồi để `PIL.Image.Exif` đọc `DateTimeOriginal` và `SubSecTimeOriginal`. Nó không gọi `Image.open`, vì `Image.open` của 5000 ảnh mất khoảng 3 giây. Giờ chụp không có múi giờ, nên `_taken` đổi nó sang giây Unix theo giờ của máy tính. Ảnh không có giờ chụp hợp lệ (không có EXIF, hay máy ảnh chưa đặt giờ) thì dùng mtime. Mỗi lần lập danh sách đọc lại giờ chụp của mọi ảnh, trên `CAPTURE_READERS` (8) thread, và không ghi gì xuống đĩa. Đo trên máy M1 có Microsoft Defender, với 5005 ảnh: khoảng 1,4 giây mỗi lần (trước đây, khi chỉ đọc mtime, khoảng 50 ms). Mở file mất khoảng 140 µs mỗi file khi phần mềm diệt virus kiểm tra mỗi lần mở, còn phần lớn thời gian là `PIL.Image.Exif` đọc segment, khoảng 170 µs mỗi file và giữ GIL, nên thêm thread không nhanh hơn. Lỗi đọc đĩa thì ảnh đó dùng mtime trong lần này.

File 0 byte không vào danh sách. Một file còn mới hơn `STILL_ARRIVING_SECONDS` (60 giây) mà thiếu dấu kết thúc JPEG thì không vào danh sách, vì có thể nó còn đang được ghi. Lần tải xong hoặc `FolderWatcher` sẽ thêm nó sau. File cũ hơn thì không bị mở để kiểm tra, vì đọc đuôi 10.000 file mất khoảng 1,5 giây khi đĩa đã có trong cache và lâu hơn nhiều khi chưa. Nó vào danh sách, và lần đầu có người xem mà Pillow không đọc được thì nó bị bỏ khỏi danh sách (xem dưới).

### Ảnh không đọc được

Mọi lần Pillow đọc một ảnh đều đi qua `exif.decoded`. Mọi lỗi Pillow gây ra vì nội dung file thành `Unreadable`, ví dụ `DecompressionBombError` khi header khai hơn khoảng 179 MP, `struct.error` khi EXIF hỏng, hay `OSError` không có `errno` khi file cụt. `OSError` có `errno` là lỗi của đĩa, không phải của file, nên giữ nguyên và lần sau đọc lại.

- `PhotoLibrary._decode` nhớ `(mtime_ns, size)` của file lúc nó lỗi trong `_unreadable`, riêng cho phần đầu file (kích thước, EXIF) và phần ảnh, vì ảnh hỏng phần ảnh vẫn có thể đọc được phần đầu. `MemoryError` không được nhớ, vì lần sau có thể đủ bộ nhớ. Lần hỏi sau lỗi ngay mà không giải nén lại, cho tới khi file đổi. Lỗi được ghi log một lần.
- Ảnh thu nhỏ và ảnh xem trước của ảnh đó trả `500`, chi tiết của nó rỗng, file gốc vẫn tải về được. File `.tmp` chỉ được tạo sau khi giải nén xong, nên không còn file làm dở nào bị bỏ lại.
- Nếu file đó đã cũ hơn `STILL_ARRIVING_SECONDS` mà thiếu dấu kết thúc JPEG thì nó không bao giờ thành ảnh được. `_unlist_if_lost` bỏ nó khỏi danh sách như khi file mất, nên mọi trang nhận `photos-deleted`, và request trả `404`. File vẫn nằm trên đĩa.
- Ảnh bị xóa hay đổi tên ngoài chương trình thường được `FolderWatcher` bỏ khỏi danh sách trong vòng một giây. Trang hỏi tới nó trước lần quét đó thì đi đường này. Gặp `FileNotFoundError` khi đọc file gốc, khi làm ảnh thu nhỏ hay khi đọc chi tiết thì ảnh rời danh sách, ảnh thu nhỏ và ảnh xem trước của nó bị xóa, và request trả `404`. Riêng khi cả thư mục không còn (như ổ đã rút) thì ảnh vẫn ở lại, vì ổ có thể được cắm lại.

`epoch` là một chuỗi ngẫu nhiên đặt tên cho một danh sách. Trong một epoch, index của một ảnh không đổi. Epoch đổi khi danh sách được lập lại (`scan`, `switch`), khi ảnh rời thư mục (`_unlist` đánh số lại liền từ 0), và khi `add` chèn một ảnh chụp trước ảnh mới nhất (các ảnh sau nó lên một, và `Inserted` mang cả epoch cũ lẫn epoch mới, như `Deleted`). Ảnh vào cuối danh sách, hay thay đúng chỗ của chính nó, không đổi epoch. Trang dùng epoch để biết index nó đang giữ còn đúng không, xem [api.md](api.md).

## Ảnh thu nhỏ và ảnh xem trước

Mỗi loại là một `Rendition(dir, size, quality, cap, max_bytes)`:

| Hằng | `dir` | Cạnh dài | Chất lượng đầu | `cap` (mọi thư mục cộng lại) | `max_bytes` (mỗi file) |
| --- | --- | --- | --- | --- | --- |
| `THUMB` | `thumbs` | 320 | 82 | 64 MiB, đổi bằng `thumb_cache_mb` (32 đến 512) | 15.000 |
| `PREVIEW` | `previews` | 1500 | 85 | 128 MiB, đổi bằng `preview_cache_mb` (100 đến 1024) | 200.000 |

Đo trên 28 ảnh máy ảnh thật (24 ảnh Z5II, 4 ảnh 10 MB khác), ảnh thu nhỏ trung bình khoảng 8,6 KB và ảnh xem trước khoảng 113 KB. Nên 64 MiB chứa khoảng 7.500 ảnh thu nhỏ và 128 MiB chứa khoảng 1.150 ảnh xem trước. Mức nhỏ nhất của ảnh thu nhỏ (32 MiB) vẫn giữ hơn 2.000 ảnh sau một lượt trim, kể cả khi mọi file to tới `max_bytes`, nên đủ cho 500 ảnh mới nhất mà `Prerenderer` làm sẵn. `max_bytes` là giới hạn mỗi file, không phải số file, nên không đổi theo mức.

Cách làm một file (`PhotoLibrary._render`, `_encoded`):

- `Image.draft()` cho decoder thu nhỏ ngay khi giải nén JPEG, nhanh hơn nhiều với ảnh 24 MP. Rồi ảnh được xoay theo EXIF và thu về cạnh dài `size`.
- `_encoded` lưu ở chất lượng đầu, giảm 5 mỗi lần nhưng không xuống dưới `MIN_QUALITY` (60). Vẫn vượt `max_bytes` thì cạnh dài nhỏ đi còn 4/5 và thử lại. Nhờ vậy ảnh nhiều chi tiết được nén mạnh hơn, và nếu ở chất lượng 60 vẫn vượt thì được làm nhỏ lại.
- File được ghi vào `<tên>.tmp` mới tạo (không bao giờ ghi qua một symlink có sẵn), rồi `os.replace` vào chỗ, và chỉ sau đó mới nhận mtime của ảnh gốc lúc được đọc. Nếu file `.tmp` mang mtime cũ đó ngay từ đầu, một bản thứ hai của chương trình sẽ thấy nó cũ hơn `PARTIAL_STALE_SECONDS` và xóa nó giữa lúc đang ghi. Ghi hay `os.replace` lỗi (ví dụ đầy đĩa) thì file `.tmp` bị xóa rồi lỗi mới được báo lên, vì file dở không nằm trong tổng nào. Một bản thứ hai của chương trình không thấy claim nào ở đây, nên lượt trim của nó có thể xóa thư mục khóa vừa `mkdir` trước khi file `.tmp` được mở. Vì vậy lần mở lỗi thì nó `mkdir` và mở thêm một lần, với mọi `OSError`, vì macOS có thể báo trường hợp đó bằng `EINVAL` thay vì `FileNotFoundError`, và một thread khác có thể đã `mkdir` lại thư mục trước khi lần này kịp xem nó còn hay không.
- `_is_fresh` coi một file là còn dùng được khi mtime của nó bằng đúng mtime ảnh gốc và cỡ không vượt `max_bytes`. So bằng chứ không so mới hơn, vì Finder giữ mtime của file được chép, nên một ảnh chép đè có thể cũ hơn ảnh thu nhỏ của ảnh nó thay. File có sẵn từ bản trước thay đổi này mang mtime lúc làm, nên được làm lại một lần khi có người mở.

### Thư mục cache

Mọi rendition nằm ở `cache/<dir>/<khóa>/<tên ảnh>` (`RenditionCache.target`), ví dụ `cache/thumbs/3fa1c09e2b7d4e51/DSC_0001.JPG`. Thư mục ảnh chỉ có ảnh gốc, nên chép, nhập hay sao lưu nó không kéo theo gì của chương trình, và xóa `cache` là dọn hết.

- `<khóa>` là 16 ký tự hex đầu của SHA-256 của `normcase(realpath(thư mục ảnh))`. Hai thư mục có ảnh cùng tên (mọi máy Nikon đặt `DSC_0001.JPG`) vì vậy có hai file riêng. Khóa chỉ đến từ thư mục của thư viện, không bao giờ từ URL, nên người xem chỉ chọn được tên ảnh.
- Khóa đến từ đường dẫn, không từ inode, vì `st_dev` của ổ ngoài có thể đổi giữa các lần cắm, và cache phải còn dùng được sau khi khởi động lại. Giá là trên macOS `realpath` giữ chữ hoa, chữ thường như đã gõ, nên mở cùng một thư mục bằng `CAMERA` ở lần chạy này và `camera` ở lần sau thì các ảnh được làm lại một lần dưới khóa mới. Trong một lần chạy, mỗi thư mục chỉ có một thư viện (xem [Thư viện của từng album](#thư-viện-của-từng-album)) với một cách viết, nên không có file nào bị làm hai lần.
- `_is_fresh` giữ nguyên, nên ảnh gốc bị thay hay sửa vẫn được làm lại. Đổi tên thư mục ảnh thì khóa đổi theo, các file cũ thành file của thư mục không ai mở và bị trim trước.
- Thư mục `cache` cạnh chương trình không được đánh dấu ẩn trên Windows, vì nó không nằm giữa ảnh của người dùng.
- Ổ chứa `cache` có thể phân biệt chữ hoa khác với ổ chứa ảnh. Một thư mục ảnh trên ổ phân biệt chữ hoa có cả `a.JPG` và `A.JPG`, mà `cache` nằm trên ổ không phân biệt, thì hai ảnh đó dùng chung một file cache và lần lượt làm lại nhau. Claim vì vậy được khóa theo đường dẫn đã bỏ chữ hoa (`_claim_key`), nên hai lần làm không bao giờ đổi chỗ nửa file của nhau. Ảnh máy Nikon không đặt tên như vậy.
- Ảnh rời danh sách thì chỉ rendition dưới khóa của cách viết thư mục đang mở bị xóa. Rendition dưới khóa kia ở lại tới khi trim hay nút xóa cache dọn nó. Người xem không lấy được nó, vì chỉ tên có trong danh sách mới được gửi.
- Thư mục `.thumbs` và `.previews` mà bản cũ để trong thư mục ảnh không được đọc, sửa hay xóa. `list_jpegs` chỉ liệt kê file nên chúng không vào danh sách. Người dùng xóa tay khi muốn.

Ảnh mới tới được `Prerenderer` làm ngay. Hàng đợi của nó giữ nhiều nhất `PRERENDER_KEPT_PHOTOS` (500) ảnh mới nhất, ảnh mới nhất làm trước, ảnh thu nhỏ trước ảnh xem trước. Ảnh cũ hơn, và mọi ảnh có sẵn trong thư mục, chỉ được làm khi một trình xem hỏi.

### Xóa bớt cache theo lần xem gần nhất

Mỗi lần trả một file cache có sẵn, `_mark_served` ghi giờ đó vào atime và giữ nguyên mtime, vì mtime là thứ `_is_fresh` so với ảnh gốc. `RenditionCache.trim` cộng cỡ mọi file của một loại, ở mọi thư mục khóa. Vượt `cap` thì nó xóa theo thứ tự của `_eviction_order` cho tới khi tổng còn dưới `TRIM_TO_FRACTION` (90%) của `cap`.

- Các file mới xem gần nhất của thư mục máy ảnh (`favour`, do `Station.start` đặt bằng thư mục của thư viện máy ảnh), cộng lại tới `CAMERA_FOLDER_SHARE` (50%) của `cap`, bị xóa sau cùng. Mọi file khác, kể cả phần còn lại của thư mục máy ảnh, đi theo atime, cũ nhất trước.
- Lý do. Một mức chung mà xóa thuần theo atime thì một album lớn đang được lướt đẩy hết ảnh của buổi chụp đang tới, thứ mọi điện thoại ở sự kiện đang xem. Còn xóa thư mục máy ảnh sau cùng hẳn thì một buổi chụp lớn chiếm cả mức, và mỗi ảnh album vừa làm bị xóa ngay ở lượt trim sau. Nửa mức cho thư mục máy ảnh tránh cả hai. Mức nhỏ nhất của ảnh thu nhỏ (32 MiB) cho nửa đó hơn 1.100 ảnh kể cả khi mọi file to tới `max_bytes`, đủ cho 500 ảnh `Prerenderer` làm sẵn. Ảnh xem trước ở mức nhỏ nhất (100 MiB) giữ khoảng 460 ảnh cỡ trung bình trong nửa đó, và ảnh mới làm có atime mới nhất nên phần còn lại cũng giữ chúng trước.
- `LEFT_FOLDER_SHARE` của bản trước (thư mục vừa rời đi giữ 10% mức) không còn. Nó có vì mỗi thư mục từng giữ đủ cả hai mức. Với một mức chung, số thư mục đã mở không làm tổng lớn thêm, và file của thư mục không còn ai mở có atime cũ nên đi trước.

- Trim chạy trên thread `rendition-trim`, nên không request nào phải chờ. Mọi mức đổi cùng một lần gọi `set_caps` dùng chung một lượt trim. Nó chạy lúc khởi động (`Station.start` đặt mức qua `RenditionCache.set_caps`), khi `set_caps` đổi mức, khi một file mới đẩy tổng đã biết (`RenditionCache._known`) qua mức, và khi có file làm xong trong lúc một lượt đếm mà tổng lượt đó lưu, gồm cả các file này, vượt mức. `PhotoLibrary._render` báo mỗi file mới qua `RenditionCache.added`. Đổi thư mục không cần trim, vì mức không tính theo thư mục.
- Trim xóa luôn các file `.tmp` bị bỏ lại sau một lần tắt đột ngột, khi mtime của chúng cũ hơn `PARTIAL_STALE_SECONDS` (60 giây). Claim chỉ có trong một process, nên một bản thứ hai của chương trình chạy cùng lúc (với cổng khác) dùng chung `cache` mà không có claim nào ở đây. File `.tmp` mang mtime lúc nó được tạo cho tới khi `os.replace` xong, nên chờ 60 giây giữ cho file bản kia đang ghi không bị xóa. File nó đang gửi thì trên macOS và Linux vẫn gửi được sau khi bị xóa, còn Windows từ chối xóa file đang mở. Mỗi bản tự trim theo cùng mức trên cùng danh sách file, nên tổng vẫn có trần.
- Trim bỏ qua file đang có claim, tức file đang được làm, hoặc đang được gửi cho một trình xem.
- Trim chỉ liệt kê thư mục có tên đúng dạng khóa (16 ký tự hex), bỏ qua `cache/thumbs` hay `cache/previews` là symlink, không đi theo symlink nào bên dưới `cache` (bản thân `cache` có thể là symlink sang ổ khác), và không đụng tới gì ngoài `cache`. Ảnh gốc không bao giờ bị xóa hay tính vào mức.
- Thư viện riêng của từng album dùng chung `RenditionCache` của thư viện máy ảnh (`Albums._build`), nên mức có hiệu lực cho mọi album mà không phải báo cho từng cái.

### Xem và xóa cache

`RenditionCache.usage` đếm lại số file và cỡ file trên đĩa mỗi lần hỏi, từ cùng một lượt `_listed`, không đọc tổng đã biết, vì tổng đó có thể chưa có hoặc lệch sau một lần làm lại file. `RenditionCache.clear` là một lượt trim với mức 0 cho cả hai loại, dưới `_sweeping`, và trả số file và số byte mà lượt đó để lại. Sau đó tổng đã biết về `None`, vì file làm xong trong lúc clear chạy không nằm trong lượt đếm nào, nên file mới kế tiếp gọi một lượt đếm lại. Trang bỏ câu trả lời của `GET /api/admin/cache` hỏi trước một lần bấm xóa, để con số cũ không đè lên con số sau khi xóa.

- Clear xóa file qua cùng `_evict` với trim, nên bỏ qua file đang có claim. Request đang gửi một file, hay đang làm nó, giữ claim cho tới khi gửi xong, nên không câu trả lời nào bị cắt giữa chừng. File làm xong sau clear thì được `os.replace` vào chỗ như thường.
- Trim và clear xóa mọi thư mục khóa đã rỗng sau lượt của chúng, để thư mục từng mở không để lại gì. Chúng thử mọi thư mục khóa không còn file nào trong lượt đếm của chúng, kể cả thư mục được tạo sau lượt đếm, và `rmdir` lỗi (thư mục vừa có file mới) thì được bỏ qua. Thư mục có một claim bên trong thì được để lại, dưới `_claims_lock`, vì một lần làm ảnh lấy claim trước khi `mkdir`, nên trim không thể xóa thư mục giữa `mkdir` và lần mở file `.tmp` của nó. Trim của một bản thứ hai của chương trình thì có thể, nên lần làm ảnh tạo lại thư mục và mở lại một lần (xem [Ảnh thu nhỏ và ảnh xem trước](#ảnh-thu-nhỏ-và-ảnh-xem-trước)).

## Bộ nhớ có giới hạn

Chương trình phải chạy cả buổi chụp với hàng chục nghìn ảnh và nhiều điện thoại. Những thứ có thể lớn dần đều có trần:

| Hằng | Giá trị | Ở đâu | Vượt thì |
| --- | --- | --- | --- |
| `DETAILS_KEPT` | 1000 | `library/photo_library.py` | EXIF và kích thước của ảnh xem lâu nhất bị quên (LRU trên `OrderedDict`), đọc lại từ file khi cần. |
| `EVENTS_KEPT` | 1000 | `library/photo_library.py` | Luồng `/events` chậm nhận `FellBehind` và đóng. Trình duyệt kết nối lại và tải lại danh sách. |
| `PRERENDER_KEPT_PHOTOS` | 500 | `library/prerender.py` | Ảnh cũ hơn bỏ khỏi hàng đợi làm trước. |
| `MAX_STREAMS` | 128 mỗi server | `server/servers.py` | Luồng `/events` cũ nhất bị đóng, vì một tab bỏ quên giữ luồng của nó mãi. |
| `RateLimit(clients=1024)` | 1024 | `server/servers.py` | Bảng đếm request của cổng album bỏ các người xem đã đầy lại token, và xóa hết nếu vẫn đầy. |

Trang cũng không giữ cả danh sách. Nó tải danh sách theo khối `PAGE` (200 ảnh), và `forgetFar()` bỏ các khối cách xa phần đang hiện, ảnh đang mở và ảnh mới nhất hơn `KEEP_AROUND` (1) khối.

## Hai vai và hai server

Mỗi request nhận một `Scope` với một `Role`. Bảng route ghi vai nào được dùng route nào, bằng một trong hai tập `EVERYONE` và `ADMIN`.

```text
                     ViewerServer (cổng 8080)                 AlbumServer (cổng 8090)
Host phải là         localhost hoặc IP, không thì 403         không kiểm tra
Vai                  ADMIN nếu từ loopback và không có        luôn VISITOR
                     X-Forwarded-For, không thì LAN_PAGE 403
Đường dẫn            /...                                     /a/<mã>/... (mã sai: 403)
Route không đủ vai   403                                      404
```

`ViewerServer.scope` kiểm tra `Host` trước (`host_allowed`), để một trang web lạ không tới được server qua DNS rebinding. Rồi request từ loopback (`127.0.0.0/8`, `::1`) không có `X-Forwarded-For` là `ADMIN`. Mọi request khác nhận `403` với `LAN_PAGE`, một trang báo xin link album, trước khi tới bảng route, nên máy khác không thấy ảnh hay API nào ở cổng này. Trang đó không chứa link album, vì ai trong mạng cũng mở được nó. Tailscale Funnel cũng đi vào từ loopback nhưng thêm `X-Forwarded-For`, nên dù có ai trỏ Funnel vào cổng trình xem thì request đó cũng chỉ nhận trang báo.

### Album của thư mục nhận ảnh

Thư mục nhận ảnh là một `Album` thường. `Albums` không lưu album nào là album của thư mục nhận ảnh; `Albums.shooting()` tìm album có `folder` trùng `camera.directory` mỗi lần được hỏi, ngoài khóa, vì một ổ mạng treo có thể làm việc đọc đĩa chờ vài giây. `same_dir` so hai thư mục bằng thiết bị và inode (`os.stat`), vì macOS giữ nguyên chữ hoa, chữ thường và dạng Unicode (NFC, NFD) của tên đã gõ, nên `CAMERA` và `camera` là một thư mục mà chuỗi khác nhau. Thư mục không còn (ổ đã rút), hoặc ổ báo inode 0 cho mọi thư mục (một số ổ mạng, FUSE), thì so `realpath`. Đổi thư mục vì vậy không phải sửa cờ nào: album cũ tự thành album thường, và quay lại một thư mục đã có album thì album đó tự thành album của thư mục nhận ảnh.

Mỗi thư mục có tối đa một album, và chỉ `Albums` giữ quy tắc này, bằng `_for_folder`:

- `add` từ chối thư mục đã có album (`409 duplicate`).
- `_keep_shooting_locked` thêm album cho `camera.directory` khi nó chưa có. `start` gọi nó lúc khởi động, `_camera_moved` gọi sau mỗi `FolderChanged`. Ghi file cấu hình lỗi thì album vẫn có cho lần chạy đó, để khởi động hay đổi thư mục không dừng.
- Lúc đọc file cấu hình, album trùng thư mục với một album đứng trước bị bỏ, với một cảnh báo trong log. Album được lưu theo thứ tự thêm vào, nên album giữ lại là album có link cũ nhất. `start` ghi lại danh sách đã gộp.
- Đổi tên, đổi link, bật tắt không đổi `folder`, nên không tạo được album trùng.
- `remove` từ chối album của thư mục nhận ảnh (`409 shooting`), vì máy ảnh vẫn gửi vào đó và `_camera_moved` sẽ chỉ tạo lại một album với link mới.

Album có `on`. Album tắt bị `Albums.find` bỏ qua, nên `serves()` trả `false` cho luồng đăng ký muộn. `AlbumServer` tìm bằng `Albums.find_any`, nên link của album tắt trả `OFF_PAGE`, trang báo album đang tạm tắt và tự tải lại sau 10 giây, chứ không phải `GONE_PAGE`. `switch(id, False)` còn gửi `EndStream` cho các luồng đang mở. Bật lại thì cùng mã dùng tiếp.

Khóa `share_folder` của bản trước (công tắc riêng của thư mục nhận ảnh trong LAN) chỉ được đọc một lần ở `Albums.start`. `false` nghĩa là album tự thêm lúc đó bắt đầu tắt. Album đã có trên thư mục đó giữ nguyên. Khóa bị xóa trong cùng lần ghi `albums` (`ConfigFile.update(drop=...)`).

Một trang web bất kỳ mở trong trình duyệt của máy tính cũng kết nối từ loopback. Vì vậy mọi route ghi còn đòi header `Origin` là `http://localhost`, `http://127.0.0.1` hoặc `http://[::1]` với đúng cổng trình xem, và `Content-Type: application/json` (`_sent_by_this_viewer`).

### Cổng album

`AlbumServer` là một `ViewerServer` thứ hai, với `scope()` khác và không có `station` hay `share`. Mọi request ở đó là `VISITOR`, nên không route quản trị nào trả lời. `AlbumServer.scope` làm theo thứ tự:

1. Đếm request theo người xem (`RateLimit`). Người xem (`visitor_address`) là IP của kết nối, hoặc mục cuối của `X-Forwarded-For` khi kết nối tới từ loopback (Funnel tự đặt header này). IPv6 được tính theo khối /64. Lý do nằm ở [Giới hạn tải](#giới-hạn-tải).
2. Tìm album theo mã trong `/a/<mã>/` bằng `hmac.compare_digest` trên mọi album, để thời gian trả lời không lộ gì về mã. Không thấy thì trả `GONE_PAGE` với `403`. Album đang tắt thì trả `OFF_PAGE` với `403`.
3. Lấy thư viện của album (`Albums.library`). Thư mục không đọc được thì trả `UNAVAILABLE_PAGE` với `503`, trang này tự tải lại sau 30 giây.
4. Thiếu dấu `/` cuối thì `308` sang `/a/<mã>/`. Còn lại là `Scope(Role.VISITOR, ...)`.

Visitor chỉ thấy `404` cho route không phải của nó, để không biết chương trình còn phục vụ gì khác. Server không đọc body của POST từ visitor. `_within_album` từ chối mọi ảnh mà đường dẫn thật (sau symlink) nằm ngoài thư mục album. Thư mục chứa file được so với thư mục album bằng `same_dir`, nên album lưu là `CAMERA` vẫn gửi được ảnh khi thư viện máy ảnh gọi nó là `camera`. Rendition nằm ngoài thư mục album, trong `cache`, nên kiểm tra đặt ở ảnh gốc. `_send_photo` kiểm tra đúng `Path` của ảnh gốc rồi đưa chính `Path` đó cho `PhotoLibrary.rendition`, nên file được làm luôn là file đã được kiểm tra, kể cả khi thư viện máy ảnh vừa đổi thư mục. Vị trí của rendition chỉ đến từ thư mục của thư viện và tên ảnh đã có trong danh sách, nên một URL có `..`, có khóa của thư mục khác, hay trỏ vào `cache` chỉ nhận `404`. Ảnh là symlink ra ngoài album bị từ chối trước khi làm, nên không gì bên ngoài được chép vào cache. Cổng album thêm `Referrer-Policy: no-referrer`, và log thay mã trong URL bằng `/a/…`.

Mã album là `secrets.token_urlsafe(18)`, 144 bit. Album có `id` 8 ký tự hex riêng để trang quản trị gọi tới, nên đổi mã không đổi `id`.

### Thư viện của từng album

Album nằm đúng thư mục máy ảnh đang dùng thì dùng chung `PhotoLibrary` của máy ảnh, nên ảnh mới và ảnh xóa tới người xem cùng lúc. Album khác có `PhotoLibrary` và `FolderWatcher` riêng (`WATCH_SECONDS`, 1 giây), nên ảnh chép vào hay xóa khỏi thư mục album cũng tới người xem, chỉ được dựng lần đầu có người mở (`Albums._build`), để thẻ chia sẻ không chạy watcher cho album chưa ai xem.

Khi thư mục máy ảnh đổi sang thư mục của một album, `Albums._camera_moved` dừng thư viện riêng của album đó và gửi `EndStream`. Trang đang mở kết nối lại và nhận thư viện của máy ảnh. Hai thư viện trên một thư mục sẽ cùng liệt kê, báo và xóa các ảnh đó, nên mã tránh điều đó. Đổi mã hay bỏ album cũng gửi `EndStream` để luồng đang mở đóng lại. Thư viện mới lập lại danh sách với `epoch` mới, nên `syncNow` trong `sync.js` hỏi lại theo tên (`GET api/photos?name=`) ảnh đang mở và ảnh ở đầu lưới, danh sách ảnh, khi `id` của thư mục không đổi. Tìm thấy thì trang giữ ảnh đang mở và chỗ cuộn theo index mới; ảnh đang mở không còn thì trang bắt đầu lại từ đầu như trước.

### Tailscale Funnel

`Tailscale` gọi CLI `tailscale` (tìm trên PATH, rồi ở `/Applications/Tailscale.app/Contents/MacOS/Tailscale` trên macOS hoặc `Program Files\Tailscale\tailscale.exe` trên Windows), mỗi lệnh tối đa `CLI_TIMEOUT` (30 giây).

- `check()` đọc `tailscale status --json` và `tailscale funnel status --json`, rồi trả một trong các trạng thái `missing`, `failed`, `needs_login`, `stopped`, `no_https`, `no_funnel`, `port_blocked`, `busy`, `stale`, `off`, `on`.
- `enable()` chỉ chạy `tailscale funnel --bg --yes --https=443 <cổng>` khi trạng thái là `off`, tức cổng 443 của Funnel chưa chia sẻ gì khác. Trạng thái `stale` thì nó gỡ mục cũ trước. `disable()` chỉ chạy `tailscale funnel --https=443 --yes off` khi Funnel đang trỏ vào cổng của chương trình.
- `share_funnel` trong file cấu hình nhớ cổng mà chương trình đã trỏ Funnel vào. Nhờ đó Funnel còn trỏ vào cổng album cũ là `stale` (chương trình sửa được), không phải `busy` (của người khác).
- `Share._follow` giữ quy tắc "Funnel chỉ trỏ vào cổng album khi chương trình đang trả lời ở đó". Các lệnh `tailscale` chạy ngoài `Share._lock` nhưng dưới `_funnel_lock`, vì một lệnh có thể mất vài giây.

Test tự động của phần Tailscale dùng `tests/fake_tailscale.py`. Tailscale Funnel thật cũng đã được thử bằng tay, và album mở được qua Internet công cộng từ máy Mac.

## Giới hạn tải

Mỗi giới hạn dưới đây áp dụng cho từng server riêng, nên trình xem và cổng album mỗi bên có một bộ.

| Giới hạn | Hằng | Vượt thì |
| --- | --- | --- |
| Kết nối HTTP cùng lúc | `MAX_CONNECTIONS` = 256 | `process_request` trả ngay `503` với `Retry-After: 2` rồi đóng. |
| Kết nối im lặng | `IDLE_SECONDS` = 60 | Kết nối bị đóng. |
| Thời gian gửi dòng request và header | `HEAD_SECONDS` = 10, tính từ lúc kết nối mở hoặc từ byte đầu của request sau | `service_actions` đóng kết nối, và `parse_request` không chạy request bị cắt giữa header. |
| Kết nối mỗi địa chỉ không phải loopback | `CONNECTIONS_PER_ADDRESS` = 32 | `process_request` trả ngay `503` với `Retry-After: 2`. Trình duyệt trên máy này và proxy của Funnel nối từ loopback nên không bị giới hạn này. |
| Chỗ cho người mới khi hết kết nối | `RECLAIM_IDLE_SECONDS` = 1, `RECLAIM_HEAD_SECONDS` = 2 | `_reclaim` đóng kết nối đã trả lời và chờ lâu nhất, nếu không có thì kết nối đang gửi header lâu nhất. |
| Thời gian gửi câu trả lời có `Content-Length` | `SEND_GRACE_SECONDS` = 10 cộng độ dài chia `SEND_MIN_BYTES_PER_SECOND` = 16 KiB/s | Kết nối bị đóng. Luồng `/events` không có độ dài nên không bị tính giờ. |
| Luồng `/events` cùng lúc | `MAX_STREAMS` = `MAX_CONNECTIONS // 2` = 128 | Luồng cũ nhất bị đóng, luồng mới vẫn mở. Một nửa số kết nối luôn còn cho ảnh. |
| Request mỗi người xem album | `RATE_PER_SECOND` = 200, `RATE_BURST` = 2000 | `429` với `Retry-After: 1`. Chỉ trên cổng album. |
| Luồng `/events` mỗi người xem album | `STREAMS_PER_CLIENT` = 16 | `429`, không có `Retry-After`. Chỉ trên cổng album. |
| Request đang chạy mỗi người xem album | `REQUESTS_PER_CLIENT` = 32, tính cả luồng `/events` | `429` với `Retry-After: 1`. Chỉ trên cổng album. |
| Body của POST | `BODY_MAX` = 64 KiB | Phần thừa không được đọc. |
| Socket FTP | `FTP_CONNECTIONS` = 64, tính cả cổng nghe và kết nối dữ liệu | pyftpdlib trả `421`. |
| Phiên FTP mỗi IP | `FTP_CONNECTIONS_PER_IP` = 8 | `handle_max_cons_per_ip` đóng phiên cũ nhất của IP đó, vì máy ảnh rớt Wi-Fi để lại phiên trông như còn mở. |
| Thời gian để đăng nhập FTP | `LOGIN_SECONDS` = 30 | `421`, phiên bị đóng ngay, kể cả khi còn câu trả lời chưa gửi được cho client không đọc. Máy ảnh đăng nhập ngay sau khi kết nối. |
| Đăng nhập FTP sai mỗi IP | `FAILED_LOGINS` = 10, `LOCKOUT_SECONDS` = 600, nhớ tối đa `LOCKOUT_ADDRESSES` = 4096 IP | IP đó nhận `421` trong 10 phút, kể cả với mật khẩu đúng. Ghi log một lần. Mỗi lần khởi động FTP server có bảng riêng, nên lưu cài đặt làm FTP khởi động lại thì xóa mọi khóa. |

Một kết nối HTTP luôn ở một trong ba pha của `Phase`. `HEAD` là đang nhận dòng request và header, `WORKING` là đang chạy request, `IDLE` là đã trả lời và chờ request sau. Server giữ pha, lúc vào pha và hạn chót của mỗi kết nối trong `_connections`, nên hạn chót của header, hạn chót của câu trả lời, việc nhường chỗ cho người mới và số request của mỗi người xem đều đọc cùng một bảng. Timeout của socket chỉ tính cho từng lần `recv`, nên một header gửi từng byte cách nhau dưới 60 giây không bao giờ hết hạn theo nó. Vì vậy hạn chót được kiểm trong `service_actions`, mà `serve_forever` gọi mỗi 0,5 giây.

Số request mỗi người xem được đếm theo request chứ không theo kết nối, vì proxy của Funnel gửi request của mọi người xem qua cùng vài kết nối. Người xem là mục cuối của `X-Forwarded-For`, chỉ khi kết nối từ loopback. Proxy của Tailscale (`ipn/ipnlocal/serve.go`, hàm `addProxyForwardedHeaders`) là một `httputil.ReverseProxy` dùng `Rewrite`. Go xóa `X-Forwarded-For` mà người xem gửi trước khi gọi `Rewrite`, rồi Tailscale đặt header này bằng địa chỉ của người xem. Một proxy nối thêm thay vì đặt lại thì để mục của nó ở cuối, nên lấy mục cuối đúng trong cả hai trường hợp. Người xem gửi gì ở các mục trước đều không đổi được người xem là ai. IPv6 được tính theo khối /64, vì một nhà hay một máy thuê được cả khối đó. Một kết nối bị server cắt vẫn ở trong bảng với pha `CLOSING`, và vẫn được tính cho người xem của nó, tới khi thread của nó trả chỗ.

pyftpdlib gỡ một phiên khỏi vòng lặp trong lúc chờ trả lời một mật khẩu sai, rồi gắn lại mà không hỏi phiên đã đóng chưa. Một phiên bị đóng trong lúc đó (hết `LOGIN_SECONDS`, hoặc bị khóa) sẽ được gắn lại vào số file mà hệ điều hành có thể đã cho kết nối kế tiếp, thường là của máy ảnh. Vì vậy `_TetherHandler.add_channel` bỏ qua phiên đã đóng.

`RATE_BURST` đủ cho một lần lướt nhanh qua lưới 3000 ảnh, khoảng 200 ảnh thu nhỏ mỗi giây trong 15 giây. Một điện thoại đang xem lưới giữ khoảng 6 kết nối.

`raise_open_file_limit` nâng giới hạn file mở (macOS cho process mở từ Terminal 256) lên `2 * (2 * MAX_CONNECTIONS + FTP_CONNECTIONS) + 64`, vì mỗi kết nối có thể đang gửi một file. Windows không tính socket là file mở nên bỏ qua bước này.

Một luồng `/events` giữ một thread của server tới khi đóng. Khi không có gì để gửi, nó ghi `: heartbeat` mỗi `HEARTBEAT_SECONDS` (15 giây), nên client đã biến mất sẽ làm lần ghi thất bại và trả thread về.

## Trang tải ảnh thế nào

Trang (`viewer/load/` và `viewer/lightbox/show.js`) tải ảnh theo ba mức, từ ảnh thu nhỏ tới ảnh xem trước rồi ảnh gốc. Mục tiêu là lướt nhanh không tải gì thừa, và mạng chậm vẫn thấy ảnh nét sớm.

### Ảnh thu nhỏ trong danh sách và lưới

- Chỉ ô đang hiện trên màn hình mới có ảnh. `wantThumbs` đặt hàng đợi, `pumpThumbs` tải nhiều nhất `THUMB_MAX` (4) ảnh cùng lúc, chừa một trong sáu kết nối của trình duyệt cho luồng sự kiện và còn lại cho ảnh xem trước và danh sách.
- Số ảnh cùng lúc tự chỉnh. Ảnh về dưới 250 ms thì tăng dần lên `THUMB_MAX`. Server bận (`503`, `429`), kết nối rớt, hoặc ảnh chậm hơn 1 giây thì giảm một nửa, nhỏ nhất là 1.
- Khi cuộn nhanh hơn hai màn hình mỗi giây, danh sách không xin ảnh thu nhỏ nào. Nó xin lại khi tốc độ dưới một màn hình mỗi giây, hoặc 150 ms sau khi ngừng cuộn.
- Ảnh lỗi vì server bận hay kết nối rớt thì cả hàng đợi dừng một lúc rồi thử lại, nhiều nhất `BUSY_RETRIES` (3) lần, vì server bận từ chối mọi ảnh nhanh như nhau. Thẻ `<img>` không biết mã lỗi, nên lần lỗi đầu trang hỏi lại đúng URL đó một lần bằng `fetch`. Lỗi khác, như `500` của ảnh không đọc được, chỉ để trống ô đó, để một ảnh hỏng không giữ ảnh thu nhỏ của mọi ảnh khác.

### Ảnh lớn

`showImage` hiện ảnh thu nhỏ đã có trong cache ngay, rồi `sharpen` thay bằng ảnh nét hơn khi tải xong:

1. Ảnh xem trước (`previews/<tên>`) được xin ngay. Khi giữ phím mũi tên (hai ảnh cách nhau dưới `STEP_PAUSE_MS`, 150 ms), chỉ ảnh dừng lại mới xin ảnh xem trước.
2. Ảnh xem trước tải xong thì trang xin trước chi tiết và ảnh xem trước của hai ảnh hai bên.
3. Ảnh gốc (`photos/<tên>`) được xin khi người dùng phóng to, hoặc khi ảnh đã hiện quá `FULL_AFTER_MS` (1000 ms). Lối thứ hai chỉ chạy khi `fullArrivesSoon` tính rằng ảnh gốc về trong `FULL_QUICK_MS` (2000 ms), theo ảnh xem trước hoặc ảnh gốc gần nhất tải qua mạng (từ 16 KiB trở lên, lưu trong localStorage). Album xem từ xa qua mạng nhà chậm vì vậy chỉ tải ảnh gốc khi phóng to hoặc tải về. Nó luôn chờ ảnh xem trước xong trước, để mạng chậm thấy ảnh xem trước nét thay vì ảnh thu nhỏ nằm sau 5 MB. Ở lưới ảnh (chưa mở ảnh nào) không có ảnh gốc nào được xin.

Mọi URL ảnh có `?v=<version>`, và server trả `Cache-Control: private, max-age=21600`. `version` đổi mỗi khi file đổi, nên ảnh bị chép đè dưới cùng tên có URL mới và cache an toàn. `private` giữ proxy không phục vụ ảnh của album sau khi link đổi.

### Server bận và mất kết nối

- `getJson` gặp `503` hoặc `429` thì chờ theo `Retry-After` (thiếu thì `BUSY_MS`, 2 giây), gấp đôi mỗi lần với độ lệch ngẫu nhiên, nhiều nhất `BUSY_RETRIES` lần. Thẻ `<img>` không đọc được header nên ảnh luôn chờ 2 giây.
- Trang hỏi danh sách (`sync()`) ngay khi script chạy, cùng lúc với `connect()`, không chờ luồng sự kiện mở, vì qua link chậm việc chờ đó mất một lượt đi về. Danh sách đầu có thể được lấy trước khi luồng bắt đầu nghe, nên lần mở luồng đầu tiên, khi danh sách đã về, trang gọi `resync()` một lần. Ảnh tới giữa hai lúc đó làm `total` khác và trang đồng bộ lại. Những lần mở luồng sau, trang đồng bộ lại cả danh sách.
- `connect()` mở `EventSource("events")`. Trình duyệt tự kết nối lại sau 2 giây (`retry: 2000` từ server). Khi server trả lỗi, như `403` của link album đã đổi, trang tự mở lại luồng.
- `resync()` hỏi `api/photos?limit=1` mỗi `RESYNC_MS` (10 giây) và khi tab hiện lại, cửa sổ được chọn hoặc có mạng lại. `epoch` hay `total` khác thì trang đồng bộ lại. Nhờ đó ảnh mới vẫn tới khi proxy hay mạng di động chặn luồng sự kiện.
- `photo-inserted` không được áp dụng ngay: `queueInsert` giữ nó, và `applyInserts` áp dụng cả loạt trong một lần đánh số lại (`insertPhotos`, rồi `renumber`) sau `INSERT_MS` (2 giây), hay sớm hơn khi `photo-added`, `photos-deleted` tới, vì index trong các sự kiện đó đã tính những ảnh chen vào trước. Khi danh sách `syncNow` hỏi đã về và một lần chen đang giữ dẫn tới đúng danh sách đó, `applyInserts(page.epoch)` áp dụng tới lần chen ấy và giữ các lần sau, nên trang không phải lập lại danh sách. Mỗi `photo-inserted` có index trong danh sách mà sự kiện trước nó dẫn tới, nên `insertPhotos` dời mỗi ảnh qua lần lượt các lần chen sau nó. Sau khi `syncNow` thay danh sách, `applyInserts` bỏ những sự kiện đã giữ trước sự kiện bắt đầu từ `epoch` mới. Sự kiện mang `epoch` khác thì trang `sync()`. Gọi `sync()` lúc một lần đang chạy thì nó chạy thêm một lần sau đó, vì danh sách đang về có thể cũ hơn sự kiện. `syncNow` tìm lại ảnh đang mở và chỗ cuộn theo tên, hỏi lại khi danh sách đã sang epoch khác giữa hai lần hỏi.

## File cấu hình

`~/.nikon-tether.json` là một object JSON với các khóa phẳng:

| Khóa | Ai ghi | Nội dung |
| --- | --- | --- |
| `last_dir` | `tether.resolve_photo_dir`, đổi thư mục trên trang | Thư mục ảnh lần trước. |
| `password` | `resolve_password` lần chạy đầu, trang quản trị | Mật khẩu FTP. |
| `user`, `ftp_port`, `passive_ports`, `http_port`, `preview_cache_mb`, `thumb_cache_mb` | `Station._save`, `tether.resolve_settings` | Cài đặt lưu từ trang quản trị. Chỉ khóa vừa đổi được ghi. Lúc khởi động, `preview_cache_mb` lớn hơn 1024 (bản cũ cho tới 1048576) được hạ xuống 1024, ghi lại vào file và báo trong log. |
| `share_port` | `--share-port`, bật chia sẻ, `Share.move` | Cổng album. |
| `share_on` | `Share._turn_on`, `Share._turn_off` | Chia sẻ đang bật không. |
| `share_funnel` | `Share._remember` | Cổng mà chương trình đã trỏ Funnel vào, hoặc `null`. |
| `albums` | `Albums._save_locked` | Mảng `{"id", "name", "folder", "secret", "on"}`, theo thứ tự thêm vào. Thiếu `on` nghĩa là bật. Khóa `share_folder` của bản trước bị xóa lúc khởi động. |

`ConfigFile` là nơi duy nhất ghi file này. Mỗi lần `update` nó đọc lại file (để giữ chỗ người dùng sửa tay trong lúc chương trình chạy), gộp khóa mới, ghi vào `.nikon-tether.json.tmp` với quyền `0600`, đẩy file đó xuống đĩa, `os.replace`, rồi đẩy thư mục xuống đĩa (trừ Windows). Trên macOS việc đẩy dùng `F_FULLFSYNC`, vì `fsync` ở đó chỉ tới bộ nhớ đệm của ổ. Ổ không đẩy được (một số ổ mạng báo `EINVAL` hay `ENOTSUP`) vẫn được ghi như trước, chỉ không có bước đẩy. Một lần tắt hay mất điện giữa chừng vì vậy không để lại file hỏng. Ghi thất bại thì file `.tmp` bị xóa, file cũ giữ nguyên, và `update` báo `OSError` cho nơi gọi. Giá trị mới vẫn nằm trong bộ nhớ, nên lần ghi sau thành công cũng ghi cả nó (ví dụ mật khẩu tự tạo lúc thư mục nhà tạm chỉ cho đọc). Nơi gọi tự quyết cách xử lý. Lúc khởi động (`tether.save_or_warn`), khi album tự thêm, và khi lưu cài đặt FTP thì chương trình chạy tiếp với giá trị trong bộ nhớ và ghi cảnh báo. Đổi thư mục từ trang quản trị trả `"saved": false`. Thao tác chia sẻ trả `500 unsaved`. File rỗng hoặc chỉ có byte 0 lúc khởi động (dấu vết của một lần mất điện) được coi như chưa có, kèm một cảnh báo. File có nội dung nhưng không phải JSON hợp lệ thì chương trình dừng và in lỗi, để chỗ sửa tay bị gõ sai không bị ghi đè và mật khẩu máy ảnh đang dùng không bị đổi. Album có dòng không đọc được thì bị bỏ qua với một cảnh báo trong log, nhưng dòng đó được giữ nguyên trong file ở mỗi lần ghi, để sửa tay được. `on` khác `true` và `false` được đọc là tắt.

`DEFAULTS` trong `tether.py` giữ giá trị mặc định với cùng tên khóa. Với `user`, `password`, `ftp_port`, `passive_ports`, `http_port`, `preview_cache_mb` và `thumb_cache_mb`, cờ dòng lệnh thắng cho lần chạy đó mà không được lưu, rồi tới giá trị đã lưu, rồi mặc định, và kết quả đi qua `parse_settings`. `--dir` và `--share-port` thì được lưu (`last_dir`, `share_port`), nên với cổng album giá trị đổi sau cùng thắng, dù bằng cờ hay bằng ô **Cổng album**. Cổng album nằm ngoài `Settings`, để cổng album trùng cổng khác lúc khởi động chỉ hiện trên thẻ chia sẻ. `resolve_share_port` tự kiểm tra cổng album, còn `albums` được `_parse_album` kiểm tra từng dòng.

## Đổi cài đặt khi đang chạy

`Station.apply` đổi server mà không tắt chương trình:

- Cổng trình xem mới được mở trước. Server cũ được trả về cho handler, và handler dừng nó sau khi đã gửi câu trả lời, để trang kịp chuyển sang cổng mới.
- FTP đổi trên cổng khác thì server mới mở trước, rồi server cũ mới dừng. Trên cùng cổng thì server cũ phải dừng trước, và được mở lại nếu server mới lỗi. Mở lại cũng lỗi thì `_ftp_down` bật và trạng thái máy ảnh là `ftp_down` cho tới một lần lưu thành công.
- `Station.move_album` đổi cổng album dưới cùng khóa `_applying`. `parse_share_port` so cổng mới với cài đặt đang chạy, rồi `Share.move` mở cổng mới, lưu `share_port`, cho Funnel chuyển theo (`_follow`), và chỉ sau đó mới đóng cổng cũ.
- Đổi chỗ cổng FTP và cổng trình xem trong một lần lưu bị từ chối với `HELD` (`_refuse_ports_held_by_the_other_server`), vì cổng mới luôn mở trước khi cổng cũ đóng.
- `_listening_on_loopback` từ chối một cổng đã có chương trình khác nghe trên `127.0.0.1` hoặc `::1`. Nếu không, chương trình đó sẽ trả lời `http://localhost:<cổng>` thay cho trang quản trị. `Share` cũng dùng hàm này cho cổng album, vì Funnel gửi người xem tới `127.0.0.1`.

## Chạy test

Test dùng `unittest` của thư viện chuẩn và chạy trên cổng ngẫu nhiên, không cần mạng thật. Chạy từ thư mục gốc của repo:

```
.venv/bin/python -m unittest discover -s tests -t .
```

Windows dùng `.venv\Scripts\python.exe` thay cho `.venv/bin/python`. Muốn chạy một phần thì đổi `-s tests` thành một thư mục con, ví dụ `-s tests/share`.

Test nằm trong `tests/<phần>/test_*.py`, mỗi file một mảng:

- `tests/camera/` giả lập máy ảnh gửi ảnh bằng ftplib (PASV) và kiểm tra FTP server.
- `tests/library/` kiểm tra thư mục lớn, bộ nhớ có giới hạn và `FolderWatcher`.
- `tests/server/` kiểm tra giới hạn kết nối và luồng sự kiện, `Host`, loopback và client ngắt giữa chừng, và cách ghép trang (gzip, 304, trang album không có `admin/`, máy khác ở cổng trình xem chỉ nhận trang báo).
- `tests/folder/` kiểm tra mở thư mục và đổi thư mục.
- `tests/admin/` kiểm tra trang quản trị: cài đặt FTP, trạng thái máy ảnh, đổi cổng, quyền.
- `tests/launch/` kiểm tra `tether.py` lúc khởi động: mật khẩu, chọn thư mục, `--open`, giới hạn file mở, các IP in ra cho máy ảnh.
- `tests/share/` kiểm tra cổng album với một `tailscale` giả (`tests/fake_tailscale.py`), không chạm mạng thật hay tailnet của máy chạy test.
- `tests/system/` kiểm tra cách đọc danh sách IPv4 và hộp thoại chọn thư mục (với `osascript` và tkinter giả).

Hàm và lớp dùng chung giữa các phần nằm trong `tests/support.py`. Lớp nền riêng của một phần nằm trong `case.py` của phần đó (`tests/admin/case.py`, `tests/share/case.py`).

`tests/system/unsafe_folder_dialog.py` giữ test duy nhất gọi `choose_folder` mà không giả nền tảng, nên trên macOS nó mở một hộp thoại thật. Tên file cố ý không bắt đầu bằng `test`, nên lệnh trên bỏ qua nó. Chạy riêng bằng `.venv/bin/python -m unittest tests.system.unsafe_folder_dialog` khi ngồi trước máy.

Test không thay được việc thử với máy thật. Đã thử Z5II thật gửi ảnh về máy Mac theo [Cách A](camera.md#cách-a-chế-độ-station-máy-ảnh-và-máy-tính-cùng-router-wi-fi), Tailscale Funnel thật mở album từ máy Mac, và trang trên Safari của máy Mac và trong iPhone Simulator. Điện thoại và iPad thật, Android, Windows và [Cách B](camera.md#cách-b-access-point-mode-máy-ảnh-phát-wi-fi-máy-tính-nối-vào) chưa được thử.
