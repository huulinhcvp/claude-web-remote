# claude-web-remote

*Self-hosted web chat for the Claude Code sessions on your own Linux server: watch, continue and start sessions from a phone or desktop, approve tool calls, send files, and check plan limits. Password protected, no build step, no database. The interface and docs are in Vietnamese.*

> Dự án cộng đồng, **không phải sản phẩm của Anthropic** và không được Anthropic bảo trợ. "Claude" và "Claude Code" là tên của Anthropic. Bạn cần tài khoản Claude Code của riêng mình và tự tuân thủ điều khoản sử dụng của họ.
>
> *Unofficial community project, not affiliated with or endorsed by Anthropic.*

Web app tự host để chat từ xa (điện thoại, máy tính) với các session Claude Code trên một server Linux. Mặc định nghe ở `0.0.0.0:8888`, có mật khẩu.

- **Triển khai trên server:** làm theo [DEPLOY.md](DEPLOY.md).
- **Sửa code, hoặc bạn là agent:** đọc [CLAUDE.md](CLAUDE.md) trước.

Tóm tắt cho server đã cài và đăng nhập Claude Code, chạy trong thư mục repo:

```bash
./setup.sh && ./tests/smoke.sh && ./ctl.sh start
cat data/initial-password.txt      # mật khẩu lần đầu
```

> **Ai đăng nhập được thì gần như có toàn quyền shell của user chạy app.** App chỉ nói HTTP. Đừng mở thẳng cổng 8888 ra internet; hãy đi qua HTTPS, VPN hoặc tunnel (DEPLOY.md, bước 4).

## Tính năng

- **Session:** xem mọi session Claude Code của user trên máy, chat tiếp, tạo mới ở thư mục bất kỳ, đổi tên, ghim, tìm kiếm. Session quá 4 giờ không có tin nhắn được gom lại cuối danh sách.
- **Chạy ngầm:** đóng trang hay khóa màn hình thì Claude vẫn chạy. Mở lại là tự kết nối; tin gửi lúc rớt mạng được gửi lại và chỉ tới một lần.
- **Quyền:** duyệt hoặc từ chối từng lệnh, trả lời câu hỏi của Claude, duyệt kế hoạch, dừng giữa chừng.
- **Model và mức suy luận:** danh sách lấy từ chính Claude Code, đổi được giữa session.
- **Ảnh và file:** tải lên, kéo thả, dán. Tối đa 20 file mỗi tin, 100 MB mỗi file.
- **Tài khoản Claude:** dùng luôn phiên đăng nhập sẵn có của Claude Code (VS Code, terminal), hoặc đăng xuất và đăng nhập tài khoản khác ngay trên web bằng link và mã.
- **Hạn mức:** phần trăm hạn mức phiên và tuần, giờ đặt lại, số token theo phiên, ngày, tuần, model.
- **Sao chép:** câu hỏi, trả lời, cặp hỏi đáp, khối code, cả đoạn chat (hoặc tải `.md`).

## Cách hoạt động

```
trình duyệt ──HTTP + SSE──> server.py (aiohttp) ──claude-agent-sdk──> tiến trình claude (mỗi session một cái)
                                 │                                          │ ghi
                                 └────── đọc ~/.claude/projects/*/<id>.jsonl ┘
```

- **File transcript là nguồn dữ liệu chính.** Tin nhắn đã hoàn tất luôn được đọc từ file `.jsonl` mà Claude Code ghi. Nhờ vậy session mở từ terminal hay IDE cũng xem trực tiếp được, và không cần cơ sở dữ liệu riêng.
- **SDK chỉ lo phần sống:** chữ đang gõ dở, yêu cầu duyệt quyền, trạng thái bận. Trình duyệt nhận qua Server-Sent Events, gửi lệnh qua POST.
- **Session đang mở ở nơi khác:** gửi tin sẽ được hỏi tạo bản sao hay chat chung, vì hai tiến trình cùng ghi một session có thể làm rẽ nhánh lịch sử.
- **Một phiên đăng nhập chung:** app gọi `claude auth login/logout/status`, không tự giữ token hay ghi lại mã. Đổi tài khoản ở đây là đổi cho cả VS Code và terminal của user đó. Session web đang bận làm nốt bằng tài khoản cũ rồi mới chuyển.
- **Giám sát:** `ctl.sh run` bật lại `server.py` nếu nó chết. Session để không 24 giờ thì tiến trình của nó được đóng; lịch sử vẫn còn.

| File | Vai trò |
|---|---|
| `server.py` | Toàn bộ backend |
| `static/` | Giao diện (HTML, CSS, JS thuần, không cần build) |
| `ctl.sh` | Bật, tắt, xem trạng thái, log, đổi mật khẩu |
| `setup.sh` | Cài đặt trên server mới |
| `update.sh` | Cập nhật khi mọi session đã rảnh, tự quay về bản cũ nếu lỗi |
| `tests/` | `smoke.sh` thử cả app bằng một bản chạy riêng; `account.py` thử đăng nhập, đăng xuất bằng CLI giả |
| `deploy/` | Mẫu cho systemd, Caddy, nginx |
| `data/` | Mật khẩu (đã băm), phiên đăng nhập, ghim, file tải lên, log. Không commit |

## Cấu hình

Chép `config.example.env` thành `config.env`, sửa, rồi `./ctl.sh restart`.

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `CW_PORT` | `8888` | Cổng |
| `CW_HOST` | `0.0.0.0` | Địa chỉ nghe. Đặt `127.0.0.1` khi có proxy hoặc tunnel trên cùng server |
| `CW_CLAUDE` | tự tìm | Đường dẫn lệnh `claude` |
| `CW_DATA` | `./data` | Nơi lưu mật khẩu, ghim, file tải lên |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | Chỉ cần nếu Claude Code dùng thư mục khác |

## Bảo mật

- Mật khẩu băm bằng scrypt. Cookie `HttpOnly`, `SameSite=Strict`, hạn 30 ngày, thêm `Secure` khi đi qua HTTPS.
- Sai 5 lần thì IP bị khóa 15 phút. Sau reverse proxy, mọi người chung một IP nên bị khóa chung.
- Mọi POST cần header riêng để chặn trang khác gửi lệnh giả. CSP chặn script lạ. Nội dung chat không bao giờ được chèn dưới dạng HTML.
- Session mới mặc định ở chế độ hỏi quyền. App không có chế độ bỏ qua toàn bộ kiểm tra quyền.

## Giới hạn đã biết

- Chỉ chạy trên Linux, một người dùng, một mật khẩu.
- Khởi động lại app sẽ dừng việc đang chạy dở và tác vụ nền trong các session mở từ web.
- File tải lên trong `data/uploads/` không tự xóa.
- Ảnh có cạnh trên 2000 px hoặc nặng hơn khoảng 3,6 MB được đổi sang JPG nhỏ hơn trước khi gửi.
- Không có thông báo đẩy về điện thoại.
- Giao diện đã test bằng Chromium ở cỡ desktop và iPhone 11, chưa chạy test tự động trên Safari.

## Báo lỗi

Khi mở issue, hãy xóa tên miền, IP, đường dẫn và nội dung chat khỏi log hay ảnh chụp trước khi gửi. Đừng đính kèm thư mục `data/` hoặc file `.jsonl`. Lỗi bảo mật thì báo riêng qua mục Security của repo, đừng mở issue công khai.

## Giấy phép

[MIT](LICENSE). Các thư viện trong `requirements.txt` và Claude Code có giấy phép riêng, repo này không kèm mã của chúng.
