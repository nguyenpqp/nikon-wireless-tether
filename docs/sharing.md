# Chia sẻ album cho gia đình

Mỗi album là một thư mục bất kỳ trên máy tính này, không phụ thuộc thư mục máy ảnh đang gửi vào (thư mục máy ảnh cũng làm album được). Mỗi album có một link bí mật riêng.

Ai có link chỉ xem, phóng to và tải ảnh gốc của đúng album đó, trên cùng trang xem ảnh. Họ không xóa, không sửa, không thấy album khác, không thấy thư mục máy ảnh hay cài đặt. Ảnh mới vào thư mục hiện trên trang của người xem mà không cần tải lại.

## Bật chia sẻ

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

Cổng cho link album đổi bằng `--share-port` (giá trị đó được lưu lại cho các lần sau). Nếu cổng đó trùng cổng khác hoặc đang bị chương trình khác dùng, chương trình vẫn chạy bình thường, chỉ cửa sổ chia sẻ báo cổng bận. Funnel do chương trình bật sẽ tự chuyển sang cổng mới khi khởi động lại. Nếu bấm **Tắt chia sẻ** lúc Tailscale đang tắt, Funnel được gỡ ở lần chạy sau.

## An toàn

Link là chìa khóa duy nhất (mã ngẫu nhiên 144 bit), nên chỉ gửi cho người cần xem.

- Cổng 8090 không bao giờ là trang quản trị, kể cả với kết nối từ chính máy này (Funnel đi vào từ `127.0.0.1`).
- Mọi yêu cầu ở đó chỉ xem được album có trong link, các route khác trả `404`, mã sai hoặc cũ trả trang `403`.
- File trong album là symlink trỏ ra ngoài thư mục album không được gửi.
- Mỗi người xem được tối đa khoảng 200 yêu cầu mỗi giây (đủ để lướt nhanh qua album vài nghìn ảnh) và 16 luồng cập nhật mở cùng lúc, để một link bị lộ không chiếm hết máy.

## Ảnh mới trong album

Album nằm trên thư mục máy ảnh đang gửi vào thì ảnh mới hiện cho người xem cùng lúc với trang trong mạng LAN, và ảnh xóa trên trang quản trị cũng biến mất ở họ. Album trên thư mục khác thấy ảnh chép vào bằng tay sau khoảng một đến hai giây (chương trình kiểm tra thư mục mỗi giây).

Album trên ổ đã rút (hoặc thư mục máy này không được đọc) trả trang `503` báo album tạm thời chưa mở được và tự thử lại. Trang đang mở giữ ảnh cũ và tự cập nhật khi ổ được cắm lại.
