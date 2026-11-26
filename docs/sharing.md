# Chia sẻ album cho gia đình

Mỗi album là một thư mục bất kỳ trên máy tính này, không phụ thuộc thư mục máy ảnh đang gửi vào (thư mục máy ảnh đang gửi vào tự có album). Mỗi album có một link bí mật riêng.

Ai có link chỉ xem, phóng to và tải ảnh gốc của đúng album đó, trên cùng trang xem ảnh. Họ không xóa, không sửa, không thấy album khác, không thấy thư mục máy ảnh hay cài đặt. Ảnh mới vào thư mục hiện trên trang của người xem mà không cần tải lại.

## Bật chia sẻ

Trên trang quản trị, bấm nút bánh răng ở cuối đầu trang, rồi chọn **Chia sẻ album**.

Thư mục nhận ảnh, tức thư mục máy ảnh đang gửi vào, tự có một album. Album này nằm đầu danh sách, có nhãn **Thư mục nhận ảnh**, và dùng y như mọi album khác. Điểm khác duy nhất là nó không có nút **Xóa album**.

- Lần chạy đầu tiên, chương trình tự thêm thư mục nhận ảnh làm album, tên là tên thư mục.
- Đổi thư mục chụp thì album cũ ở lại thành album thường (có nút **Xóa album**, link không đổi), và thư mục mới được thêm làm album mới với link mới. Người đang xem một album có thư mục không đổi ảnh vẫn ở nguyên ảnh đang mở và chỗ đang cuộn.
- Mỗi thư mục chỉ có tối đa một album. Thư mục mới đã là album thì album đó thành album của thư mục nhận ảnh, không thêm gì. Thêm album cho thư mục đã có album thì cửa sổ báo "Thư mục này đã là một album".
- Bản trước có nút **Tắt chia sẻ** riêng cho thư mục nhận ảnh (`share_folder` trong `~/.nikon-tether.json`). Nếu nút đó đang tắt, album tự thêm lúc nâng cấp bắt đầu ở trạng thái tắt, và khóa `share_folder` được xóa. Album đã có sẵn trên thư mục đó giữ nguyên.

Chia sẻ một thư mục khác:

1. **Thêm album…**, chọn thư mục. Tên album mặc định là tên thư mục, sửa ngay trong ô tên. Trang của người đang xem album đổi theo tên mới ngay, không cần tải lại.
2. **Bật chia sẻ**. Mỗi album có hai link, mỗi link có nút chép và mã QR để điện thoại, iPad quét. Mã QR được vẽ ngay trong trình duyệt bằng `app/static/qrcode.js` (qrcode-generator 1.4.4, MIT), không cần internet.
   - **Trong nhà**: `http://<IP máy này>:8090/a/<mã>/`, cho người cùng Wi-Fi với máy này, kể cả khi không có Internet (máy ảnh phát Wi-Fi, máy này phát Wi-Fi). Nhanh nhất. Cổng 8090 cần mở trong tường lửa. Khi cửa sổ đang mở, link tự cập nhật mỗi vài giây khi IP của máy đổi.
   - **Ở xa**: `https://<tên máy>.<tailnet>.ts.net/a/<mã>/`, qua [Tailscale Funnel](https://tailscale.com/kb/1223/funnel), miễn phí. Người xem không cần cài gì.
3. Gửi link cho người nhà.

Điện thoại hay máy khác mở cổng trình xem (`http://<IP máy này>:8080`) chỉ thấy trang báo "Trang này chỉ mở trên máy tính nhận ảnh", không thấy ảnh. Trang đó nhắc họ xin link album. Chỉ máy tính này mở `http://localhost:8080` mới thấy trình xem và trang quản trị.

Link giữ nguyên khi tắt mở chương trình và khi khởi động lại máy. Mã của album, cổng 8090 và trạng thái bật chia sẻ nằm trong `~/.nikon-tether.json`, còn Funnel do Tailscale tự bật lại. Người nhà chỉ xem được khi máy này bật và đang chạy Nikon Tether. Xem ở xa thì ảnh đi ra từ mạng nhà, nên tốc độ tải tùy tốc độ upload của mạng (ảnh gốc Z5II khoảng 10 MB một tấm).

Các nút của từng album và của cả cửa sổ:

- **Tắt album**: link của album trả trang báo "Album đang tạm tắt", và trang đang mở chuyển sang trang đó trong vài giây. Tên và mã vẫn giữ, nên **Bật album** cho link cũ dùng tiếp; trang báo tự thử lại mỗi 10 giây, nên người đang mở thấy lại album mà không phải làm gì.
- **Đổi link**: album có mã mới. Link cũ, kể cả trang đang mở, chỉ còn trang báo "Link này không dùng được nữa" trong vòng vài giây. Dùng khi link lỡ gửi nhầm người.
- **Xóa album**: album và link của nó không còn; ảnh trong thư mục vẫn giữ nguyên. Ảnh thu nhỏ và ảnh xem trước của nó ở lại trong thư mục `cache` của chương trình và bị xóa dần khi cache vượt mức, trước ảnh của thư mục nhận ảnh. Album của thư mục nhận ảnh không xóa được, vì máy ảnh vẫn gửi vào đó.
- **Tắt chia sẻ** của cả cửa sổ: đóng cổng 8090 và tắt Funnel của chương trình. Mọi link ngừng hoạt động cho tới khi bật lại, rồi lại dùng được như cũ.

## Cài Tailscale cho link ở xa

Link ở xa cần Tailscale trên máy này, một lần:

1. Cài Tailscale ([tailscale.com/download](https://tailscale.com/download); Windows cũng có `winget install tailscale.tailscale`), mở ứng dụng và đăng nhập (tài khoản miễn phí).
2. Trong [trang DNS của Tailscale](https://login.tailscale.com/admin/dns), bật **HTTPS Certificates**.
3. Cho máy này dùng Funnel: thêm quyền `funnel` trong **Access controls** theo [hướng dẫn của Tailscale](https://tailscale.com/kb/1223/funnel).

Thiếu bước nào thì cửa sổ chia sẻ nói đúng bước đó, có nút **Kiểm tra lại**, và chương trình không đổi gì trong Tailscale.

- Chương trình chỉ chạy `tailscale funnel --bg --yes --https=443 8090` khi cổng 443 của Funnel chưa chia sẻ thứ gì khác, và khi tắt chỉ gỡ đúng mục đó (`tailscale funnel --https=443 --yes off`).
- Nếu Funnel đang dùng cho việc khác, cửa sổ báo và không ghi đè.
- Link trong nhà vẫn chạy khi thiếu Tailscale.

## Đổi cổng album

Cửa sổ **Chia sẻ album** có ô **Cổng album** (1 đến 65535) và nút **Đổi cổng**.

- Cổng mới được mở trước, rồi cổng cũ mới đóng. Không cần tắt chương trình.
- Link **Trong nhà** và mã QR của nó theo cổng mới ngay. Link Trong nhà đã gửi trước đó không mở được nữa, nên cần gửi lại.
- Link **Ở xa** không có cổng, nên không đổi. Nếu Funnel của chương trình đang bật, nó được chuyển sang cổng mới trước khi cổng cũ đóng.
- Cổng trùng cổng FTP, dải PASV hoặc cổng trang quản trị thì bị từ chối. Cổng đang có chương trình khác dùng cũng vậy. Lỗi hiện ngay dưới ô, và cổng cũ vẫn chạy.
- Chia sẻ đang tắt thì cổng mới chỉ được lưu, và được mở khi bấm **Bật chia sẻ**. Cổng này vẫn được giữ, nên **Cài máy ảnh** và **Cài đặt khác** không lưu được cổng trùng nó.
- Cổng mới được lưu vào `share_port` trong `~/.nikon-tether.json`. Không lưu được thì cổng không đổi.
- Terminal in lại toàn bộ hướng dẫn với cổng mới. Trên Windows, chạy lại lệnh tường lửa cho cổng album mới, không thì điện thoại không mở được link Trong nhà.

Cờ `--share-port` cũng đổi cổng này và cũng được lưu cho các lần sau, nên giá trị đổi sau cùng, dù bằng cờ hay bằng ô, là giá trị được dùng. Khi khởi động, nếu cổng album trùng cổng khác hoặc đang bị chương trình khác dùng, chương trình vẫn chạy bình thường, chỉ cửa sổ chia sẻ báo cổng bận. Funnel do chương trình bật sẽ tự chuyển sang cổng mới khi khởi động lại. Nếu bấm **Tắt chia sẻ** lúc Tailscale đang tắt, Funnel được gỡ ở lần chạy sau.

## An toàn

Link là chìa khóa duy nhất (mã ngẫu nhiên 144 bit), nên chỉ gửi cho người cần xem.

- Cổng 8090 không bao giờ là trang quản trị, kể cả với kết nối từ chính máy này (Funnel đi vào từ `127.0.0.1`).
- Mọi yêu cầu ở đó chỉ xem được album có trong link, các route khác trả `404`, mã sai hoặc cũ trả trang `403`.
- File trong album là symlink trỏ ra ngoài thư mục album không được gửi.
- Mỗi người xem được tối đa khoảng 200 yêu cầu mỗi giây (đủ để lướt nhanh qua album vài nghìn ảnh), 32 yêu cầu đang chạy cùng lúc (`REQUESTS_PER_CLIENT`, quá thì `429`) và 16 luồng cập nhật mở cùng lúc, để một link bị lộ không chiếm hết máy. Mỗi địa chỉ không phải loopback giữ tối đa 32 kết nối (`CONNECTIONS_PER_ADDRESS`, quá thì `503`).

## Ảnh mới trong album

Album của thư mục nhận ảnh thì ảnh mới hiện cho người xem cùng lúc với trình xem trên máy này, và ảnh xóa khỏi thư mục cũng biến mất ở họ cùng lúc. Album trên thư mục khác thấy ảnh chép vào bằng tay sau khoảng một đến hai giây (chương trình kiểm tra thư mục mỗi giây).

Album trên ổ đã rút, bị xóa hay đổi tên, hay thư mục máy này không được đọc, thì ngừng chia sẻ: link của nó trả trang album đang tạm tắt, và trang đang mở chuyển sang trang đó. Trong **Chia sẻ album**, dòng của album hiện đỏ với nút **Thử lại** và **Chọn thư mục khác**, và nút bánh răng cùng mục **Chia sẻ album** trong menu có chấm đỏ. Cắm lại ổ thì album vẫn tắt tới khi bấm **Thử lại**. **Chọn thư mục khác** giữ tên và link của album. Album của thư mục nhận ảnh thì theo thư mục nhận ảnh (xem [admin.md](admin.md)).
