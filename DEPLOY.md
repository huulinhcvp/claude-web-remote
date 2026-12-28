# Triển khai trên server mới

Viết cho một agent Claude Code chạy trên server đích; người làm tay cũng theo được. Làm lần lượt, mỗi bước có phần kiểm tra. Kiểm tra không đạt thì dừng lại sửa, đừng đi tiếp.

## Hỏi người dùng trước khi bắt đầu

1. **Truy cập từ ngoài bằng cách nào?** Mạng riêng/VPN, tên miền có HTTPS, hay tunnel. Câu trả lời quyết định bước 4.
2. **Chạy bằng user nào?** Phải là user có các session Claude Code cần dùng. Nên tránh `root`.
3. **Cổng có đổi không?** Mặc định 8888.

Agent không tự mở firewall, không tự sửa cấu hình proxy có sẵn và không cài dịch vụ hệ thống khi người dùng chưa đồng ý.

## 1. Chuẩn bị

Cần: Linux, Python 3.10 trở lên có `venv`, `curl`, `ps`/`pgrep` (gói `procps`), `setsid` (gói `util-linux`), khoảng 500 MB đĩa, và ra được internet.

Đưa repo vào `~/claude-web-remote` trên server, bằng `git clone <địa chỉ repo> ~/claude-web-remote`, hoặc chép từ một máy đang có:

```bash
# Không chép data/, .venv/ và config.env: chúng thuộc về máy cũ
rsync -a --exclude data --exclude .venv --exclude config.env ~/claude-web-remote/ user@server-moi:claude-web-remote/
```

Cài Claude Code nếu chưa có, rồi đăng nhập **bằng đúng user sẽ chạy app**:

```bash
curl -fsSL https://claude.ai/install.sh | bash
claude            # đăng nhập theo hướng dẫn trên màn hình, rồi thoát
```

Bước đăng nhập cần người dùng tự làm. Agent không xin mã hay mật khẩu của họ.

Có thể bỏ qua đăng nhập ở đây và làm sau trên web: mở app, chọn **Tài khoản → Đăng nhập Claude**, mở link trên máy bất kỳ rồi dán mã nhận được.

**Kiểm tra:** `claude auth status` in ra `"loggedIn": true`, trừ khi sẽ đăng nhập trên web.

## 2. Cài đặt

```bash
cd ~/claude-web-remote
./setup.sh
./tests/smoke.sh          # không gửi prompt nào, không tốn hạn mức
.venv/bin/python tests/account.py   # đăng nhập, đăng xuất với CLI giả, không đụng tài khoản thật
./tests/smoke.sh --chat   # cần đã đăng nhập; gửi một prompt rất ngắn cho Haiku để thử trọn vòng
```

**Kiểm tra:** mọi lần chạy test đều in `TẤT CẢ ĐẠT`. `--chat` để lại một session test có chữ "PONG" trong danh sách.

## 3. Chạy

Đổi cổng hoặc địa chỉ nghe thì tạo `config.env` trước (xem README, mục Cấu hình). Kiểm tra cổng còn trống rồi bật:

```bash
ss -ltnp | grep ':8888 ' || echo trống
./ctl.sh start
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8888/                # 200
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8888/api/sessions    # 401
ss -ltnp | grep ':8888 '                                                       # 0.0.0.0:8888
```

**Kiểm tra:** đúng `200` và `401`. Nếu ra `200` ở dòng thứ hai thì cổng đang do chương trình khác giữ.

Mật khẩu lần đầu nằm trong `data/initial-password.txt`. Chỉ cho người dùng lệnh để tự xem và đổi, đừng in mật khẩu vào chat:

```bash
cat ~/claude-web-remote/data/initial-password.txt
~/claude-web-remote/ctl.sh password     # từ 12 ký tự; mọi thiết bị phải đăng nhập lại
```

## 4. Mở cho bên ngoài

Mặc định app đã nghe ở `0.0.0.0:8888`, tức mọi card mạng. Chọn **một** cách:

**A. Mạng riêng hoặc VPN (Tailscale, WireGuard).** Giữ `0.0.0.0`, chỉ cho phép dải mạng riêng vào cổng 8888. Ví dụ với ufw, thay dải mạng cho đúng:

```bash
sudo ufw allow from 100.64.0.0/10 to any port 8888 proto tcp
```

Server trên cloud còn một lớp nữa: security group hoặc firewall của nhà cung cấp. Đừng mở 8888 cho `0.0.0.0/0`.

**B. Tên miền có HTTPS.** Đặt `CW_HOST=127.0.0.1` trong `config.env`, `./ctl.sh restart`, rồi dùng [deploy/Caddyfile](deploy/Caddyfile) hoặc [deploy/nginx.conf](deploy/nginx.conf). Mở cổng 80 và 443, không mở 8888. Proxy khác thì cần: tắt buffering (câu trả lời truyền qua SSE), timeout đọc dài, cho phép body 100 MB, và gửi `X-Forwarded-Proto`.

**C. Tunnel.** Đặt `CW_HOST=127.0.0.1` rồi trỏ tunnel vào `http://127.0.0.1:8888`. Thử nhanh từ máy cá nhân bằng SSH: `ssh -L 8888:127.0.0.1:8888 user@server`, sau đó mở `http://localhost:8888`.

App dùng URL tương đối nên có thể đặt dưới một đường dẫn con (chưa test qua proxy thật) như `https://host/claude/`, miễn là proxy cắt tiền tố và URL có dấu `/` ở cuối.

**Kiểm tra từ một máy khác, không phải trên server:**

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://ĐỊA-CHỈ:8888/     # hoặc https://tên-miền/
```

Ra `200` là được. Trên server chạy tốt mà từ ngoài bị timeout thì gần như chắc chắn là firewall hoặc security group.

## 5. Tự chạy lại sau khi máy khởi động

`ctl.sh start` tự bật lại app khi app chết, nhưng không sống qua lần khởi động lại máy. Chọn cách hợp với server:

**Có systemd:** dừng bản chạy tay rồi giao cho systemd.

```bash
./ctl.sh stop
mkdir -p ~/.config/systemd/user && cp deploy/claude-web.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now claude-web
sudo loginctl enable-linger "$USER"      # chạy cả khi không ai đăng nhập
```

Từ đó bật tắt bằng `systemctl --user stop|start|restart claude-web`. Đừng dùng `ctl.sh stop` hay `restart` nữa, vì systemd sẽ bật lại và tranh nhau. `ctl.sh status`, `log`, `password` vẫn dùng được.

**Có cron, không có systemd:** `crontab -e` rồi thêm `@reboot $HOME/claude-web-remote/ctl.sh start`.

**Container không có cả hai:** gọi `ctl.sh start` từ entrypoint, hoặc để `ctl.sh run` làm tiến trình chính.

**Kiểm tra:** khởi động lại máy (hỏi người dùng trước), rồi chạy lại hai lệnh `curl` ở bước 3.

## 6. Báo lại cho người dùng

Địa chỉ truy cập, lệnh xem và đổi mật khẩu, cách bật tắt, app có tự chạy sau khi khởi động lại máy hay không, và bước nào chưa kiểm tra được. Trên iPhone: mở bằng Safari, chọn Chia sẻ → Thêm vào MH chính để dùng toàn màn hình.

## Cập nhật phiên bản

Để bản mới ở thư mục khác, rồi chạy:

```bash
cd ~/claude-web-remote
setsid nohup ./update.sh /đường/dẫn/bản-mới >>data/update.log 2>&1 </dev/null &
```

Script đợi mọi session trên web rảnh (tối đa 6 giờ), thay `server.py` và `static/`, khởi động lại, và quay về bản cũ nếu bản mới không trả lời. Nó không cập nhật thư viện hay các script. Nếu `requirements.txt` đổi thì chép sang và chạy `./setup.sh` trước.

## Xử lý sự cố

| Hiện tượng | Nguyên nhân thường gặp |
|---|---|
| Báo chưa đăng nhập dù đã đăng nhập | Đã đăng nhập bằng user khác. `claude auth status` phải đạt với đúng user chạy app |
| Đổi tài khoản trên web nhưng VS Code hoặc terminal vẫn dùng tài khoản cũ | Tiến trình Claude ở đó mở từ trước. Tải lại cửa sổ VS Code hoặc mở lại `claude` |
| Mục Tài khoản báo có biến môi trường được ưu tiên | Server đặt sẵn `ANTHROPIC_API_KEY` hoặc biến tương tự. Gỡ ra rồi khởi động lại app |
| Danh sách session trống | App chạy bằng user khác, hoặc Claude Code dùng `CLAUDE_CONFIG_DIR` khác |
| Trang mở được nhưng chữ không hiện dần, hoặc báo mất kết nối liên tục | Proxy đang buffer hoặc timeout ngắn. Xem bước 4B |
| Không gửi được file lớn (413) | Giới hạn body của proxy |
| "Sai quá nhiều lần" | Đợi 15 phút, hoặc khởi động lại app |
| Quên mật khẩu | `./ctl.sh password` trên server |
| Thiếu danh sách model hoặc hạn mức, `tests/smoke.sh` hỏng ở mục model | Claude Code quá cũ (`claude update`), hoặc SDK đã đổi. Xem CLAUDE.md |
| App tắt sau khi máy khởi động lại | Chưa làm bước 5 |
| Lỗi khác | `./ctl.sh log` |

## Chuyển session cũ sang (tùy chọn)

Session không nằm trong repo này. Chúng ở `~/.claude/projects/<đường-dẫn-dự-án>/` trên máy cũ, và chỉ chat tiếp được khi thư mục dự án tồn tại ở cùng đường dẫn trên máy mới. Các file này chứa toàn bộ nội dung chat và kết quả lệnh, có thể gồm cả bí mật, nên chỉ chép khi người dùng yêu cầu.
