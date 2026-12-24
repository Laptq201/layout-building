# Dùng Kaggle như một server từ xa (SSH + Cloudflare Tunnel) để chạy Marker

Mục tiêu: laptop (4GB RAM, GTX 1650) không đủ tài nguyên cho Marker, nên dùng
Kaggle Notebook (31GB RAM, nhiều nhân CPU, 2x T4) như một VPS, SSH vào từ terminal máy cá nhân.

```
Máy cá nhân ──ssh──> cloudflared (client) ──> Cloudflare ──> cloudflared tunnel (Kaggle) ──> sshd :22
```

## 0. Những điều cần nhớ

| Điều | Chi tiết |
|---|---|
| URL tunnel đổi mỗi session | Quick Tunnel cấp hostname ngẫu nhiên mỗi lần chạy lại |
| Session Kaggle tối đa ~12 tiếng | Hết hạn thì mất sshd, tunnel, authorized_keys, pip install, `/kaggle/working` |
| Giữ tab Kaggle mở | Đóng tab có thể làm session idle rồi bị dừng |
| `!` chỉ dùng trong cell notebook | Trong terminal máy cá nhân hay SSH thì gõ lệnh không có `!` |
| `cloudflared access tcp` chỉ chạy ở máy cá nhân | Chạy nhầm trên Kaggle sẽ chiếm cổng 22 và làm SSH bị `unexpected EOF` |
| Dán lệnh dài dễ bị ngắt dòng | Chia nhỏ lệnh, dùng biến, hoặc dùng `cd` + đường dẫn tương đối |
| Không bao giờ upload private key | Chỉ dùng public key (`*.pub`). Không ghi mật khẩu vào file hay chat |

> **Không cần tunnel (từ 2026-12-23):** việc CPU tự chạy một mạch thì dùng Kaggle CLI: `kaggle auth login` một lần, rồi
> `scripts/kaggle_job.sh <tên-job> '<lệnh>'` (gửi code thành notebook private, chờ xong, kéo `$OUT` về `data/output/kaggle/<tên-job>/`).
> Script không gửi `data/`. Đã chạy thật 2026-12-23: bộ test đầy đủ 325 đạt, 54 bỏ qua (chạy riêng trên máy cá nhân), 62 s trên CPU Kaggle. Rớt mạng giữa chừng: thêm `--get` để lấy lại kết quả. Tunnel/SSH chỉ cần khi muốn vào máy gõ lệnh trực tiếp.

---

## 1. Cài đặt một lần trên máy cá nhân

### 1.1 Cài cloudflared (Ubuntu x86_64)
```bash
wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -O /tmp/cloudflared.deb
sudo dpkg -i /tmp/cloudflared.deb
cloudflared --version
```
Nếu `wget` bị ngắt dòng khi dán thì file có thể bị tải vào thư mục hiện tại; cài từ đó bằng `sudo dpkg -i ./cloudflared-linux-amd64.deb`.

`warp-cli` (Cloudflare WARP) là công cụ khác, không xung đột với `cloudflared`. Chỉ khi SSH treo thì thử `warp-cli disconnect`.

### 1.2 SSH key
Đã có sẵn `~/.ssh/id_ed25519(.pub)`. Chưa có thì tạo: `ssh-keygen -t ed25519`.
Xem public key để dán lên Kaggle: `cat ~/.ssh/id_ed25519.pub`

### 1.3 `~/.ssh/config`
```
Host kaggle
	HostName <hostname-tunnel>.trycloudflare.com
	User root
	ProxyCommand cloudflared access tcp --hostname %h
	ControlMaster auto
	ControlPath ~/.ssh/cm-%r@%h
	ControlPersist 10m
	ServerAliveInterval 30
```
Sau đó `chmod 600 ~/.ssh/config`.

- `ControlMaster/ControlPersist`: các lệnh `ssh kaggle ...` sau lần đầu dùng lại kết nối nên gần như tức thì (không phải mất ~3 giây bắt tay mỗi lần).
- Dừng kết nối được giữ lại: `ssh -O exit kaggle`.
- Nếu SSH chọn nhầm key: thêm `IdentityFile ~/.ssh/id_ed25519`.

### 1.4 `~/.zshrc`: hàm đổi hostname nhanh
```zsh
#--- Kaggle setup tunnel ----
setKaggle() {
	sed -i "/^Host kaggle/,/^Host /s|HostName .*|HostName $1|" ~/.ssh/config; ssh-keygen -R "$1" >/dev/null 2>&1; echo "kaggle -> $1";
}
```
Chạy `reload` (alias của `exec zsh`) hoặc `source ~/.zshrc` để nạp. Dùng:
```bash
setKaggle abc-def-ghi.trycloudflare.com   # chỉ hostname, không có https://
```
Hàm chỉ sửa dòng `HostName` trong khối `Host kaggle`, và xóa host key cũ của hostname mới (tránh cảnh báo).

---

## 2. Mỗi session Kaggle (làm lại từ đầu mỗi lần)

### 2.1 Cấu hình notebook
Settings: **Accelerator** tùy nhu cầu (CPU đủ cho Marker, xem mục 6), **Internet: On**.
Đổi accelerator sẽ khởi động lại session và mất mọi thứ bên dưới.

### 2.2 Cell Kaggle: cài cloudflared (nếu chưa có)
```
!wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -O /tmp/cf.deb
!dpkg -i /tmp/cf.deb
```

### 2.3 Cell Kaggle: sshd + public key
```
!apt-get install -y openssh-server
!ssh-keygen -A
!mkdir -p /run/sshd /root/.ssh && chmod 700 /root/.ssh
!echo "<NỘI DUNG FILE ~/.ssh/id_ed25519.pub>" >> /root/.ssh/authorized_keys
!chmod 600 /root/.ssh/authorized_keys
!pkill sshd; /usr/sbin/sshd -p 22
!ss -tlnp | grep :22
```
Dòng cuối phải thấy `sshd` ở `127.0.0.1:22` (hoặc `0.0.0.0:22`).

Có thể lưu public key vào **Kaggle Secrets** (Add-ons → Secrets, tên `SSH_PUBKEY`) rồi đọc bằng `UserSecretsClient().get_secret("SSH_PUBKEY")`. Public key không phải bí mật nên cách dán thẳng cũng ổn, nhưng không dán private key.

Muốn đăng nhập chỉ bằng key (an toàn hơn mật khẩu), kiểm tra `/etc/ssh/sshd_config` có `PasswordAuthentication no`, `PermitRootLogin prohibit-password` (hoặc `yes`).

### 2.4 Cell Kaggle: tunnel chạy nền và lấy URL
Kernel mới của Kaggle báo `OSError: Background processes not supported` với `!lệnh &`, nên mở bằng Python. Cell chỉ in
URL khi tên miền thật sự có trên mạng (có lúc cloudflared báo đã nối mà Cloudflare không tạo tên miền), không thì tự mở tunnel khác.
```python
import json, os, re, subprocess, time, urllib.request
LOG = "/kaggle/working/tunnel.log"
if os.path.exists(LOG): print("Log lần trước:\n" + open(LOG).read()[-1500:] + "\n-----")
def co_tren_mang(host):
    r = urllib.request.Request(f"https://1.1.1.1/dns-query?name={host}&type=A", headers={"accept": "application/dns-json"})
    return json.load(urllib.request.urlopen(r, timeout=10))["Status"] == 0
for proto in ["http2", "quic", "http2"]:
    subprocess.run(["pkill", "cloudflared"]); time.sleep(2)
    p = subprocess.Popen(["cloudflared", "tunnel", "--protocol", proto, "--url", "tcp://localhost:22"],
                         stdout=open(LOG, "w"), stderr=subprocess.STDOUT, start_new_session=True)
    ok = False
    for _ in range(15):
        time.sleep(4)
        log = open(LOG).read()
        url = re.findall(r"https://(?!api\.)([a-z0-9-]+\.trycloudflare\.com)", log)
        if p.poll() is not None: break
        if url and "Registered tunnel connection" in log and co_tren_mang(url[-1]): ok = True; break
    if ok: print("OK", proto, url[-1]); break
    print("Chưa được:", proto, url[-1:], "đã tắt" if p.poll() is not None else "còn chạy", "\n" + log[-700:])
```
(Nếu chạy tunnel ở foreground thì cell bị chiếm mãi và không chạy được cell khác.)

---

## 3. Mỗi session: trên máy cá nhân

```bash
setKaggle <hostname-moi>.trycloudflare.com     # cập nhật ~/.ssh/config
ssh kaggle "echo ok"                            # thử kết nối (lần đầu hỏi yes/no host key)
```

### CUDA và PATH
Mỗi `ssh kaggle "<lệnh>"` là một shell mới, không có PATH của CUDA. Muốn dùng `nvidia-smi`:
```bash
ssh kaggle "export PATH=/opt/bin:\$PATH LD_LIBRARY_PATH=/usr/local/nvidia/lib64; nvidia-smi"
```
`marker_single` thì tìm thấy mà không cần export.

---

## 4. Chạy Marker

### 4.1 Cài một lần mỗi session
```bash
ssh kaggle "pip install marker-pdf"
ssh kaggle "marker_single --help | head -20"      # xác nhận cú pháp
```
Option cần dùng: `--output_dir PATH`, `--output_format [markdown|json|html|chunks]`,
`--mode [auto|no_ocr|fast|balanced|vllm|indra|surya|accurate]`.

### 4.2 Upload PDF
Đổi tên file thành tên ngắn, không dấu cách (tránh lỗi nháy). Đường dẫn tuyệt đối với `scp` để dấu `:` trong tên file không bị hiểu thành tên máy.
```bash
ssh kaggle "mkdir -p /kaggle/working/papers"
scp ~/Documents/paper/*.pdf kaggle:/kaggle/working/papers/
ssh kaggle "ls -lh /kaggle/working/papers"
```
Đổi tên trên Kaggle: `ssh kaggle "cd /kaggle/working/papers && mv On*.pdf embeddings.pdf"`.

### 4.3 Chạy nền trong tmux (không bị chết khi rớt mạng)
Dùng biến để mỗi dòng ngắn, tránh bị ngắt dòng khi dán:
```bash
CMD='marker_single papers/embeddings.pdf --output_dir md --mode balanced'
ssh kaggle "cd /kaggle/working; tmux new -d -s w \"$CMD &> m.log\""
```
Theo dõi:
```bash
ssh kaggle "tail -n 20 /kaggle/working/m.log"
ssh kaggle "tmux ls"                          # hết phiên = đã xong hoặc bị lỗi
ssh kaggle "tmux capture-pane -t w -p | tail -n 20"
ssh kaggle "ls -R /kaggle/working/md"
```
Chạy lần lượt từng file để khỏi tranh tài nguyên. Muốn dừng: `ssh kaggle "tmux kill-session -t w"`.

Phiên tương tác (`ssh -t kaggle "tmux new -As work"`) dễ bị lag vì mỗi phím đi qua tunnel; ưu tiên chạy nền rồi chỉ đọc log.

### 4.4 Kéo kết quả về TRƯỚC khi session hết hạn
```bash
scp -r kaggle:/kaggle/working/md ~/Documents/paper_md
```

---

## 5. Xử lý sự cố

| Triệu chứng | Nguyên nhân thường gặp | Cách xử lý |
|---|---|---|
| `Connection closed by UNKNOWN port 65535` | Tunnel chết hoặc URL cũ | Lấy URL mới, `setKaggle <url>` |
| `unexpected EOF` / `close 1006` (log cloudflared) | Không có `sshd` ở cổng 22, hoặc `cloudflared access tcp` chạy nhầm trên Kaggle chiếm cổng 22 | `!ss -tlnp \| grep :22`; `!pkill cloudflared` rồi chạy lại đúng cell tunnel; chạy `sshd -p 22` |
| `no hostkeys available` | Chưa tạo host key | `!ssh-keygen -A` |
| `Permission denied (publickey)` | Server tắt mật khẩu và key chưa có trong `authorized_keys` | Thêm public key (mục 2.3) |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | URL mới trỏ tới máy mới | `ssh-keygen -R <hostname>` (`setKaggle` đã làm sẵn) |
| `nvidia-smi: command not found` | Session CPU, hoặc thiếu PATH | Bật GPU, hoặc export PATH/LD_LIBRARY_PATH |
| `bash: line N: --output_dir: command not found` | Lệnh bị ngắt dòng khi dán | Dùng biến `CMD=...` hoặc rút ngắn lệnh |
| `scp: stat local ... No such file` | Tên file bị chèn xuống dòng | Dùng ký tự đại diện `*` hoặc đổi tên ngắn |
| Terminal gõ lag | Máy cá nhân hết RAM/swap đầy, và đường truyền qua tunnel | Đóng bớt tab Firefox, dùng `ControlMaster`, chạy nền |
| SSH treo bất thường | WARP can thiệp | Thử `warp-cli disconnect` |

Chẩn đoán phía máy cá nhân (log chi tiết):
```bash
cloudflared access tcp --hostname <host> --url 127.0.0.1:2222 --loglevel debug
ssh -p 2222 root@127.0.0.1        # ở tab terminal khác
```

---

## 6. Ghi chú về GPU (chưa test, để làm sau)

- Marker lần chạy đầu đã chạy hoàn toàn trên **CPU**; GPU ở 0 MiB, vì:
  - `onnxruntime` chỉ có `CPUExecutionProvider`, nên phần Indra OCR chạy trên CPU.
  - Kaggle không có Docker/Podman nên Surya VLM server không chạy được, Marker báo `falling back to Indra full-page OCR`.
- Với mode `balanced`, Surya VLM là phần xử lý bảng, công thức, trang scan; GPU chỉ có giá trị khi phần này chạy được.
- Việc cần test sau: `onnxruntime-gpu` (chưa kiểm tra tương thích với CUDA 13) hoặc cách chạy Surya/vLLM không cần Docker; rồi so chất lượng bảng/công thức với kết quả CPU.

## 6b. Chiến lược dùng song song CPU và GPU

Có thể tận dụng cả hai loại session Kaggle:

| Loại | Hạn mức | Dùng cho |
|---|---|---|
| **CPU** | Miễn phí, không bị giới hạn giờ GPU | Mặc định cho Marker (văn bản thường), thử nghiệm, cài đặt, chạy hàng loạt |
| **GPU** (T4x2) | **Giới hạn khoảng 30 giờ/tuần** | Chỉ bật khi thật sự cần (ví dụ test GPU/Surya, tài liệu nhiều bảng và công thức) |

Gợi ý cách làm:
- Làm việc thường ngày trên session **CPU** để tiết kiệm giờ GPU.
- Khi cần GPU, đổi accelerator (session sẽ restart, nên làm lại mục 2 và 3), chạy xong tác vụ nặng rồi tắt session để không tốn giờ.
- Nhớ kéo kết quả về máy (mục 4.4) trước khi đổi accelerator hoặc tắt session.
- Có thể mở **hai notebook** (một CPU, một GPU) với hai URL tunnel khác nhau. Khi đó cần hai khối `Host` trong `~/.ssh/config` (ví dụ `kaggle-cpu` và `kaggle-gpu`) và hai hàm đổi hostname.
- Kiểm tra số giờ GPU còn lại ở trang Kaggle (Settings của tài khoản hoặc góc phải notebook); hạn mức có thể thay đổi theo chính sách của Kaggle.

## 7. Bảo mật

- Tunnel là URL công khai: ai biết URL đều thử đăng nhập được. Dùng **chỉ key**, tắt mật khẩu, và dừng tunnel khi không dùng.
- Không ghi mật khẩu root vào file, chat hay notebook công khai. Nếu từng đặt mật khẩu yếu thì đổi bằng `passwd` hoặc bỏ hẳn (session Kaggle là tạm thời).
- Notebook công khai lộ nội dung cell và comment của public key (thường là email).
- Quick Tunnel không có đảm bảo uptime và không được hỗ trợ chính thức cho TCP/SSH. Cần ổn định hơn thì dùng Named Tunnel với domain riêng, hoặc `bore`/Tailscale.
