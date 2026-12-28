# Hướng dẫn cho agent

Web app chat từ xa với Claude Code. Tổng quan ở README.md. Được giao triển khai thì làm theo DEPLOY.md.

## Đừng tự cắt kết nối của mình

Người dùng có thể đang chat với bạn **qua chính app này**. Khi đó khởi động lại app sẽ giết phiên của bạn giữa câu trả lời, cùng tác vụ nền của mọi session khác trên web.

- Trước khi `stop`, `restart` hay kill, kiểm tra xem `server.py` có phải tiến trình cha của bạn không: `ps -o args= -p "$(ps -o ppid= -p "$CLAUDE_PID" | tr -d ' ')"`.
- Nếu app đang có session chạy thì cập nhật bằng `update.sh` tách rời (DEPLOY.md, "Cập nhật phiên bản"). Nó tự đợi lúc rảnh.
- Sửa `static/` của bản đang chạy có hiệu lực ngay cho người dùng, trong khi `server.py` cũ vẫn chạy. Hãy sửa ở bản sao.

## Thử thay đổi

- `./tests/smoke.sh` chạy bản riêng với cổng, mật khẩu và dữ liệu riêng. Thêm `--chat` khi đổi phần gửi tin hoặc luồng sự kiện.
- `.venv/bin/python tests/account.py` khi đổi phần tài khoản. **Không chạy `claude auth login` hay `logout` với cấu hình thật để thử**: phiên đăng nhập dùng chung, đăng xuất là cắt mọi session của người dùng, kể cả bạn. Dùng `CLAUDE_CONFIG_DIR` riêng.
- Thử tay thì dùng cổng khác và `CW_DATA` riêng: `CW_DATA=/thư/mục/tạm .venv/bin/python server.py --host 127.0.0.1 --port 18888`.
- Đổi giao diện thì xem thật trong trình duyệt, ở cả desktop và cỡ 414×808. `smoke.sh` không chạy JavaScript.
- Session tạo khi test nằm trong `~/.claude/projects/`. Dọn đúng những file bạn đã tạo.

## Những chỗ dễ vỡ

- **API riêng của SDK:** `client._query._send_control_request` được dùng cho `apply_flag_settings` (đổi mức suy luận) và `get_usage` (hạn mức), vì SDK chưa có hàm công khai. Vì vậy `requirements.txt` ghim phiên bản. Nâng SDK thì chạy lại smoke test và thử đổi mức suy luận giữa session.
- **Định dạng transcript** (`~/.claude/projects/**/*.jsonl`) và `~/.claude/sessions/*.json` là định dạng nội bộ của Claude Code, có thể đổi theo phiên bản. Phần đọc nằm ở `to_items`, `prompt_items`, `scan`, `external`; một dòng lạ không được làm hỏng cả trang.
- **Câu chữ của `claude auth login`:** `account_login` và `account_code` nhận biết link và lỗi qua nội dung CLI in ra ("full code", "Couldn't log in"). CLI đổi câu chữ thì sửa ở đó và trong CLI giả của `tests/account.py`.
- **Biến môi trường:** `server.py` xóa các biến `CLAUDE*` lúc khởi động để session con không thừa hưởng phiên của người đã bật app. Giữ nguyên bước này.
- **Mỗi `Live` do một task duy nhất connect và disconnect** SDK client. Đừng gọi `disconnect` từ task khác, hãy dùng `Live.close()`.
- **HTTP thường:** `navigator.clipboard` và `crypto.randomUUID` không có khi trang không chạy HTTPS. Code đã có đường khác, giữ nó.
- **iOS:** ô nhập phải có cỡ chữ từ 16px (nhỏ hơn thì Safari tự phóng to). Bàn phím được xử lý trong `fit()`.

## Quy ước

- Không framework, không bước build, không tải gì từ CDN (CSP chặn). Giao diện viết bằng tiếng Việt.
- Nội dung chat chỉ được đưa vào trang qua `textContent` hoặc nút DOM, không dùng `innerHTML`.
- Commit theo Conventional Commits (`feat:`, `fix:`, `docs:`, `chore:`…).
- Endpoint mới đặt dưới `/api/` để `guard` kiểm tra đăng nhập và header `X-CW`.
- Repo này công khai. Không commit `data/`, `config.env`, transcript, hay tên miền, IP, tên user, đường dẫn thật của server nào. Không in mật khẩu hay token vào chat, log.
