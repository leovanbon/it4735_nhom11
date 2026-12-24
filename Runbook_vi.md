# Nhóm 11 · Giám sát môi trường và thông gió phòng học

Hệ thống IoT giám sát nhiệt độ, độ ẩm, CO₂ và hiện diện trong phòng học, tự động điều khiển quạt theo ngưỡng tại thiết bị và chủ động thông gió trước giờ có người dự kiến. Backend lưu dữ liệu, lập lịch theo thời khóa biểu, đồng bộ lịch xuống ESP32 qua MQTT; dashboard web cung cấp giám sát, điều khiển và phân quyền theo tòa nhà/phòng.

| Lớp      | Thành phần                                                                                                          |
| -------- | ------------------------------------------------------------------------------------------------------------------- |
| Thiết bị | ESP32, DHT22, cảm biến CO₂ MH-Z19/C8 qua UART, radar hiện diện LD2420, LED hiện diện xanh, LED cảnh báo, relay quạt |
| Mạng     | Wi-Fi 2,4 GHz, MQTT QoS 1; trên VPS thiết bị kết nối qua WSS tại `/mqtt`                                            |
| Máy chủ  | Ubuntu VPS: Nginx (TLS), Mosquitto, backend Python (HTTP API, receiver MQTT, scheduler), SQLite theo phòng          |
| Ứng dụng | Dashboard web qua HTTPS cho quản lý tòa nhà và giảng viên                                                           |

[Báo cáo, dàn ý thuyết trình và sơ đồ](../report/README.md)

## Mục lục

- [Tính năng chính](#tính-năng-chính)
- [Kiến trúc hệ thống](#kiến-trúc-hệ-thống)
- [Cấu trúc kho mã](#cấu-trúc-kho-mã)
- [Chạy bản demo cục bộ](#chạy-bản-demo-cục-bộ)
- [Cấu hình nhiều phòng và tài khoản](#cấu-hình-nhiều-phòng-và-tài-khoản)
- [Firmware ESP32 và phần cứng](#firmware-esp32-và-phần-cứng)
- [Giao thức MQTT và REST API](#giao-thức-mqtt-và-rest-api)
- [Thiết kế triển khai trên VPS Ubuntu](#thiết-kế-triển-khai-trên-vps-ubuntu)
- [Vận hành, sao lưu và nâng cấp](#vận-hành-sao-lưu-và-nâng-cấp)
- [Kiểm thử và đánh giá](#kiểm-thử-và-đánh-giá)

## Tính năng chính

- **Giám sát thời gian thực.** Thiết bị gửi số đo nhiệt độ, độ ẩm, CO₂, hiện diện, cảnh báo, chế độ và trạng thái quạt mỗi 5 giây. Dashboard hiển thị trạng thái kết nối (online nếu nhận bản tin trong 15 giây gần nhất), cảnh báo, trạng thái radar và lịch sử tới 7 ngày.
- **Điều khiển tại biên.** Trong chế độ tự động, quạt chạy nếu có yêu cầu từ nhiệt độ, CO₂ hoặc lịch. Hai cảm biến có trạng thái trễ riêng. Khi mất số đo, thiết bị giữ trạng thái tương ứng. Nhiệt độ dùng hai cặp ngưỡng theo hiện diện, CO₂ dùng chung một cặp.
- **Điều khiển từ xa.** Chuyển chế độ `auto`/`manual`, bật/tắt quạt thủ công, đổi ngưỡng, cấu hình kịch bản mô phỏng. Mỗi lệnh có ID, đích `target` và hạn `expires_at` 5 giây; thiết bị trả ACK `applied`/`rejected` qua MQTT.
- **Thông gió chủ động.** Chỉ lập lịch từ thời khóa biểu trong 24 giờ tới. Quạt bật trước 5/10/15 phút theo ngưỡng có người và CO₂. Dữ liệu hiện diện lịch sử không còn tạo lịch quạt.
- **Đồng bộ lịch bền vững.** Scheduler tính các khung quạt, gộp tối đa 32 khung, gửi xuống thiết bị kèm `revision` tăng dần và đối chiếu ACK cùng `schedule_revision` thiết bị báo về.
- **Chống mất dữ liệu khi gián đoạn.** Firmware đệm tối đa 1.024 mẫu trong RAM (khoảng 85 phút ở chu kỳ 5 giây), khi kết nối lại ưu tiên mẫu mới rồi gửi bù mẫu cũ kèm `measured_at`/`sample_age_ms`. Receiver đặt mẫu gửi bù vào đúng thời điểm đo, chống trùng bằng `sample_id`, không dùng mẫu gửi bù để làm mới trạng thái online.
- **Phân quyền và quản trị tài khoản.** Quản lý theo tòa nhà; giảng viên theo phòng được giao. Quản lý tạo/sửa/khóa tài khoản giảng viên, gán phòng, đổi mật khẩu trên web; thay đổi quyền hoặc mật khẩu thu hồi ngay các phiên đang mở. Mật khẩu băm bằng `scrypt`, phiên lưu trong SQLite, cookie `HttpOnly; SameSite=Strict` (thêm `Secure` trên VPS).
- **Kiểm thử tình huống.** Kịch bản mô phỏng: bình thường, CO₂ cao, lỗi cảm biến, mất mạng, có người, vắng người.

## Kiến trúc hệ thống

```mermaid
flowchart LR
    subgraph L1["Thiết bị"]
        S["DHT22 · CO₂ UART · LD2420"] --> E["ESP32 · luật ngưỡng · NVS · đệm RAM"]
        E --> A["Relay quạt · LED cảnh báo"]
    end
    subgraph L2["Mạng"]
        W["Wi-Fi 2,4 GHz / Internet"]
    end
    subgraph L3["VPS Ubuntu"]
        N["Nginx · TLS 443"]
        M["Mosquitto · listeners loopback"]
        P["Backend Python · HTTP API · Receiver · Scheduler"]
        D[("SQLite mỗi phòng · accounts.sqlite")]
        N <-->|"WebSocket → 127.0.0.1:18885"| M
        N <-->|"HTTP → 127.0.0.1:18081"| P
        M <-->|"MQTT → 127.0.0.1:18884"| P
        P <-->|"SQL"| D
    end
    subgraph L4["Ứng dụng"]
        B["Dashboard web · quản lý · giảng viên"]
    end
    E <-->|"WSS /mqtt"| N
    E <-->|"Wi-Fi"| W
    W <--> N
    B <-->|"HTTPS REST/JSON"| N
```

Luồng chính:

1. **Telemetry:** ESP32 → Mosquitto → receiver → SQLite/cache bộ nhớ → dashboard (`GET /api/state`, `/api/history`).
2. **Lệnh:** dashboard → backend kiểm tra quyền và trạng thái thiết bị → lưu `pending` → publish `command` → ESP32 kiểm tra `target`/`expires_at`, áp dụng → publish `ack` → backend cập nhật trạng thái lệnh. HTTP trả `202` kèm ID lệnh để theo dõi.
3. **Đồng bộ lịch:** scheduler chạy mỗi 2 giây cho từng phòng, dùng `revision` tăng dần và ACK thiết bị để tránh gửi lặp; lịch được ESP32 xác nhận và lưu NVS.

## Cấu trúc kho mã

```text
backend/
  server.py      HTTP server, REST API, khởi chạy receiver + scheduler
  receiver.py    nhận MQTT telemetry/ack, xác thực payload, ghi SQLite
  storage.py     SQLite theo phòng, giữ 7 ngày, lấy mẫu tối đa 600 điểm
  planning.py    thời khóa biểu và khung quạt
  scheduler.py   đồng bộ lịch quạt xuống thiết bị online
  commands.py    lưu lệnh, phát lệnh, trạng thái ACK
  access.py      site config, tài khoản, phiên, phân quyền, băm mật khẩu
common.py        helper MQTT, validate ngưỡng/lịch, luật quạt/cảnh báo
simulator/       thiết bị giả lập chạy bằng Mosquitto CLI
web/             dashboard HTML/CSS/JS thuần (tiếng Việt)
firmware/
  sensor_console/    firmware chính (telemetry.h, control.h, clock_sync.h)
  boot_fan_toggle/   sketch kiểm tra relay/BOOT
  serial_smoke_test/ sketch kiểm tra UART
  wokwi-sensors/     mô hình Wokwi cho cảm biến
deploy/ubuntu/   thiết kế triển khai VPS (script, systemd, Nginx, Mosquitto)
tests/           unittest cho luật, phân quyền, receiver, end-to-end
evaluation/      script đo benchmark và kết quả thực nghiệm
run.py           chạy broker + backend + simulator cho demo cục bộ
mosquitto.conf   cấu hình broker demo localhost
data/            dữ liệu runtime (không chứa trong git)
```

## Chạy bản demo cục bộ

Yêu cầu: Python 3.10+ và các lệnh `mosquitto`, `mosquitto_pub`, `mosquitto_sub` trong `PATH`.

```sh
python3 run.py
```

Mở **http://127.0.0.1:8080**. Mặc định chạy hai phòng giả lập `room01` (Phòng 101) và `room02` (Phòng 102) thuộc Tòa A; HTTP cổng `8080`, MQTT cổng `18883`.

| Tài khoản demo | Mật khẩu         | Quyền                                                                                                  |
| -------------- | ---------------- | ------------------------------------------------------------------------------------------------------ |
| `quanly`       | `quanly-demo`    | Quản lý Tòa A: xem tổng quan, điều khiển, đặt ngưỡng, sửa thời khóa biểu, quản lý tài khoản giảng viên |
| `giangvien`    | `giangvien-demo` | Xem Phòng 101, chuyển chế độ, bật/tắt quạt                                                             |

Tùy chọn `run.py`:

```sh
python3 run.py --web-port 8080 --mqtt-port 18883
python3 run.py --no-simulator
python3 run.py --site-config /path/to/site.json
python3 run.py --broker-config /path/to/mosquitto.conf
python3 run.py --esp32-lan 192.168.1.29 --no-simulator
```

- `--no-simulator`: không chạy tiến trình giả lập.
- `--site-config`: dùng cấu hình phòng/tài khoản riêng (xem phần sau).
- `--broker-config`: dùng file cấu hình Mosquitto có xác thực/ACL; kết hợp `MQTT_OPTIONS_FILE` nếu client cần thêm tùy chọn xác thực/TLS.
- `--esp32-lan <IPv4 LAN>`: mở thêm listener MQTT trên địa chỉ LAN cho một ESP32 thật. Listener demo này **không yêu cầu xác thực**, chỉ giới hạn topic bằng ACL theo phòng `source: hardware`; chỉ dùng trong mạng thử nghiệm riêng. Cần `IOT_SITE_CONFIG` hoặc dùng cấu hình mặc định đưa `room01` sang nguồn `hardware`.

Dashboard mở phòng đầu tiên được cấp quyền. Kiểm tra tên phòng trước khi gửi lệnh.

- **Tổng quan** hiển thị số đo, trạng thái quạt, điều khiển và kết quả lệnh. Nếu quạt đang bật mà không có số đo vượt ngưỡng bật, giao diện nêu hai khả năng là lịch quạt và độ trễ của ngưỡng. Thiết bị chưa gửi nguyên nhân cụ thể.
- **Lịch sử** tải biểu đồ khi mở.
- **Lịch học và quạt** hiển thị buổi học và các khung chạy quạt. Quản lý có thể sửa buổi học.
- **Cài đặt** dành cho quản lý, gồm ngưỡng và tài khoản giảng viên. Mở **Kịch bản thử nghiệm** trong phòng giả lập để thử các tình huống.

Chọn **Thủ công**, đợi xác nhận rồi **Bật quạt**/**Tắt quạt**. Chọn **Tự động** để dùng ngưỡng và lịch. Khi chạy lại demo, dữ liệu cũ nằm trong `data/` (đã bỏ qua trong git).

## Cấu hình nhiều phòng và tài khoản

Tạo file JSON theo mẫu, dùng `python3 backend/access.py` để tạo `password_hash` (hỏi mật khẩu tương tác, yêu cầu 12–256 ký tự):

```json
{
  "rooms": [
    {"id": "a101", "label": "Phòng 101", "building": "Tòa A", "source": "hardware", "device_id": "esp32-a101"},
    {"id": "a102", "label": "Phòng 102", "building": "Tòa A", "source": "hardware", "device_id": "esp32-a102"},
    {"id": "b201", "label": "Phòng 201", "building": "Tòa B", "source": "simulator", "device_id": "sim-b201"}
  ],
  "users": {
    "manager-a": {"role": "manager", "buildings": ["Tòa A"], "password_hash": "salt:hash"},
    "lecturer-1": {"role": "lecturer", "rooms": ["a101"], "password_hash": "salt:hash"}
  }
}
```

Quy tắc:

- Mỗi `room.id` và `device_id` duy nhất; `source` là `hardware` hoặc `simulator`.
- Quản lý gán theo tên tòa nhà; giảng viên gán theo mã phòng (có thể nhiều phòng).
- Cập nhật file cấu hình rồi khởi động lại backend để áp dụng phòng và tài khoản cấp ban đầu.
- Tài khoản giảng viên được tạo/sửa trên web lưu trong `DATA_DIR/accounts.sqlite` và được ưu tiên so với tài khoản giảng viên khai báo trong file cấu hình. Tài khoản quản lý chỉ đến từ file cấu hình.
- Dữ liệu runtime: `room.sqlite` cho `room01`, `room-<id>.sqlite` cho phòng khác, `accounts.sqlite` cho tài khoản/session, tất cả trong `DATA_DIR` (mặc định `./data`).

Biến môi trường chính của backend:

| Biến                     | Ý nghĩa                                                                     |
| ------------------------ | --------------------------------------------------------------------------- |
| `IOT_SITE_CONFIG`        | Đường dẫn file cấu hình phòng và tài khoản                                  |
| `DATA_DIR`               | Thư mục SQLite và cấu hình simulator                                        |
| `MQTT_HOST`, `MQTT_PORT` | Broker backend kết nối tới                                                  |
| `MQTT_OPTIONS_FILE`      | File tùy chọn cho `mosquitto_pub`/`mosquitto_sub` (xác thực, TLS)           |
| `IOT_WEB_PORT`           | Cổng HTTP backend (mặc định 8080)                                           |
| `IOT_SOURCE`             | Nguồn mặc định khi không có `IOT_SITE_CONFIG`                               |
| `IOT_SECURE_COOKIE=1`    | Dùng cookie `__Host-iot_session` có `Secure`, bắt buộc có `IOT_SITE_CONFIG` |
| `IOT_PUBLIC_ORIGIN`      | Origin HTTPS công khai; chặn request ghi có `Origin` khác                   |
| `IOT_TRUST_PROXY=1`      | Tin `X-Real-IP` khi request đến từ `127.0.0.1` (sau Nginx)                  |

Chạy riêng receiver hoặc backend với broker sẵn có:

```sh
IOT_SOURCE=hardware MQTT_HOST=127.0.0.1 MQTT_PORT=18883 python3 -m backend.receiver
IOT_SITE_CONFIG=/path/site.json MQTT_HOST=127.0.0.1 MQTT_PORT=18883 IOT_WEB_PORT=8080 python3 backend/server.py
```

Backend web tự chạy receiver và scheduler trong cùng tiến trình; không chạy thêm receiver riêng cho cùng dữ liệu.

## Firmware ESP32 và phần cứng

1. Sao chép `firmware/sensor_console/wifi_config.example.h` thành `firmware/sensor_console/wifi_config.h` (file này bị `.gitignore` bỏ qua, không đưa lên git).
2. Điền Wi-Fi 2,4 GHz, URI broker (`mqtt://<LAN-IP>:18883` cho demo LAN hoặc `wss://<domain>/mqtt` cho VPS), tài khoản/mật khẩu MQTT, CA certificate nếu dùng TLS, và cặp `G11_ROOM_ID`/`G11_DEVICE_ID` trùng với cấu hình phòng.
3. Biên dịch/nạp `firmware/sensor_console/sensor_console.ino` bằng Arduino ESP32 core 4.0.0, board **ESP32 Dev Module**, thư viện **DHT sensor library** của Adafruit. Serial Monitor 115200 baud.

Có thể đặt thêm `G11_WIFI_FALLBACK_SSID` và `G11_WIFI_FALLBACK_PASSWORD` trong `wifi_config.h` để dùng mạng dự phòng 2,4 GHz. Khi khởi động, ESP32 thử mạng chính trước. Nếu chưa có IP, thiết bị luân phiên hai mạng, cách nhau ít nhất 12 giây giữa các lần thử. Thiết bị giữ mạng đang có IP, kể cả khi MQTT mất kết nối. Thay đổi hồ sơ cần biên dịch lại. Có thể dùng USB hoặc bản OTA đã ký. Từ phiên bản 4, trường `wifi_profile` trên bản tin trực tuyến cho biết mạng chính (1) hoặc dự phòng (2). Không chia sẻ file cấu hình hoặc firmware đã nhúng mật khẩu.

Đấu nối mặc định:

| Thành phần         | Chân                                                                         |
| ------------------ | ---------------------------------------------------------------------------- |
| DHT22              | GPIO27                                                                       |
| Cảm biến CO₂ UART  | RX GPIO16, TX GPIO17 (9600 8N1; tự nhận MH-Z19 hoặc frame C8)                |
| Radar LD2420 (OT2) | GPIO33 mặc định, đổi bằng `G11_PRESENCE_PIN` (bộ mẫu thật dùng GPIO32)       |
| Relay quạt         | GPIO26, mặc định active LOW; relay active HIGH đặt `G11_RELAY_ACTIVE_HIGH 1` |
| LED cảnh báo       | GPIO25                                                                       |
| LED hiện diện xanh | GPIO23 → điện trở 220–330 Ω → anode LED, cathode → GND                       |

LED xanh sáng liên tục khi OT2 ở mức HIGH. Khi OT2 xuống LOW, đèn nhấp nháy trong 3 giây giữ trạng thái hiện diện rồi tắt nếu không phát hiện lại. Thời gian giữ bên trong radar được tính riêng. LED chỉ báo trạng thái, không thay đổi luật quạt.

Khi có người nhưng LED tắt, ghi lại vị trí ngồi, thời điểm và trạng thái quạt. Chu kỳ gửi dữ liệu 5 giây có thể bỏ qua cả khoảng nhấp nháy. Thiết bị bắt đầu với ngưỡng có người (mặc định bật trên 30 °C, tắt dưới 28 °C, giữ giá trị đã lưu khi nâng cấp). Sau 120 giây liên tục không có tín hiệu, thiết bị dùng ngưỡng phòng trống (35/33 °C). Tín hiệu mới khôi phục ngay ngưỡng có người. CO₂ mặc định 1000/800 ppm ở cả hai chế độ. Xem [thiết kế và quy trình thử radar](../report/Occupancy_and_Ventilation.md).

Hành vi chính:

- Chu kỳ lấy mẫu 5 giây; thời gian làm nóng CO₂ 180 giây, gửi `co2: null` kèm `co2_status` (`ok`, `warmup`, `uart_error`, `out_of_range`).
- Hiện diện giữ 3 giây sau tín hiệu radar.
- Ngưỡng và lịch lưu trong NVS; sau khi mất nguồn cần có giờ hợp lệ (SNTP, dự phòng qua header `Date` của HTTPS nếu đặt `G11_CLOCK_HTTPS_URL` và `G11_MQTT_CA_CERT`) để thực thi lịch và kiểm tra `expires_at`.
- Mẫu tươi gửi mỗi 5 giây; khi mất mạng đệm tối đa 1.024 mẫu, ưu tiên mẫu mới khi kết nối lại rồi gửi bù mẫu cũ (tối đa 7 ngày tuổi).

### Cập nhật firmware từ xa (OTA)

Phòng 101 dùng hai phân vùng ứng dụng mặc định, mỗi phân vùng 1.310.720 byte. Nạp qua USB một lần với bootloader hỗ trợ rollback. Các bản sau do người vận hành ký trên máy cá nhân và phát hành qua SSH. Dashboard và MQTT không có chức năng tải firmware lên.

- Máy ký cần Python với `cryptography`, Arduino ESP32 4.0.0 và thư viện DHT. Giữ thư mục khóa ngoài repo, sao lưu riêng có mã hóa. Không chia sẻ file `.bin`, `.ota` hoặc thư mục build vì chúng chứa thông tin Wi-Fi, MQTT và mã tải firmware.
- **Chỉ khi tạo thiết bị mới**, chạy `python3 firmware/ota.py "$keys" init` với đường dẫn mới trong biến `keys`. Trên VPS cài `token.sha256` thành `/etc/iot-g11/firmware/<device_id>.sha256`, chủ sở hữu root, nhóm iot-g11, quyền 0640, thư mục 0750. Chỉ đưa bản băm lên máy chủ để kiểm tra quyền tải. Cấu hình `wifi_config.h` cần CA tin cậy cho HTTPS của VPS. Tạo cấu hình OTA bằng lệnh `configure` bên dưới trước khi nạp USB lần đầu. Dùng khóa riêng cho từng thiết bị.
- Khi phát hành, chọn số nguyên lớn hơn mọi lần đã thử, kể cả lần đã rollback. Ví dụ sau dùng phiên bản 5 trên máy quản trị hiện tại.

```bash
set -euo pipefail
umask 077
keys="$HOME/.config/iot-g11/room01"
device=esp32-room01-01
version=5
cli=/opt/arduino-ide/resources/app/lib/backend/resources/arduino-cli
python3 firmware/ota.py "$keys" configure "$device" "$version"
"$cli" compile --fqbn esp32:esp32:esp32:PartitionScheme=default \
  --build-path "$keys/build-$version" firmware/sensor_console
python3 firmware/ota.py "$keys" sign "$device" "$version" \
  "$keys/build-$version/sensor_console.ino.bin"
ssh deptraiittn-prod 'set -e
  dest=/etc/iot-g11/firmware/esp32-room01-01.ota
  sudo -n install -m 0640 -g iot-g11 /dev/stdin "$dest.next"
  sudo -n mv "$dest.next" "$dest"' < "$keys/$device-$version.ota"
```

ESP32 kiểm tra sau khi khởi động 60 giây, sau đó mỗi 5 phút khi MQTT kết nối. Thiết bị kiểm tra chữ ký ECDSA P-256, mã thiết bị và phiên bản, ghi phân vùng còn lại rồi đối chiếu SHA-256 trước khi chọn phân vùng khởi động. Khi khởi động lại, quạt có thể ngắt trong giây lát, chế độ trở về tự động. Kiểm tra `firmware_version` và `ota_trial` trong `GET /api/state?room=room01` sau khi đăng nhập. Chỉ coi phiên bản mới đã được xác nhận khi `ota_trial=false` trên bản tin mới. Cần tối thiểu 30 giây hoạt động, kết nối MQTT và PUBACK cho telemetry. Nếu không đạt sau 180 giây, firmware yêu cầu quay về bản trước. Nếu không thể khởi động, dùng USB để phục hồi với cùng sơ đồ phân vùng. Chưa bật Secure Boot hay mã hóa flash.

## Giao thức MQTT và REST API

Topic (QoS 1, không retain):

```text
g11/<room-id>/telemetry   thiết bị → backend   số đo, trạng thái điều khiển
g11/<room-id>/command     backend → thiết bị   lệnh có id, target, expires_at
g11/<room-id>/ack         thiết bị → backend   {id, status: applied|rejected, error?}
```

Cấu hình hai bộ ngưỡng bổ sung đồng thời `vacant_temp_on`, `vacant_temp_off` và `vacancy_seconds` (số nguyên 5–1800). Mỗi ngưỡng phòng trống phải lớn hơn hoặc bằng ngưỡng tương ứng khi có người. Telemetry trực tiếp báo `profile`, `vacancy_remaining_s` và `fan_reason` (manual, co2, temperature, schedule, idle). Lý do hiển thị theo thứ tự ưu tiên này. Giá trị chờ cập nhật theo lần đo, độc lập với LED. Các ngưỡng cảnh báo giữ nguyên.

Để thử trên máy giả lập, đặt thời gian chờ 5 giây trong **Cài đặt**, chọn **Chỉ nhiệt độ cao**, rồi lần lượt **Có người** và **Phòng trống**. Chọn chế độ tự động, đảm bảo không có lịch đang chạy, sau đó trả thời gian chờ về 120 giây.

Loại lệnh: `mode` (`auto`/`manual`), `fan` (`true`/`false`, chỉ khi `manual`), `config` (ngưỡng `temp_on`, `temp_off`, `co2_on`, `co2_off`, tùy chọn `temp_alarm`, `co2_alarm`, `humidity_alarm`), `schedule` (`revision`, `windows` tối đa 32 khung), `scenario` (chỉ simulator).

Payload telemetry tươi từ phần cứng gồm `device_id`, `source`, `sample_id`, `measured_at`, `sample_age_ms`, `buffered`, `temperature`, `humidity`, `co2`, `co2_status`, `occupied`, `sensor_error`, và khi không phải bản ghi đệm: `alarm`, `fan`, `mode`, `schedule_revision`, `config`. Receiver kiểm tra kích thước ≤ 4 KiB, phạm vi số đo, cặp topic/device/source khớp cấu hình phòng, và thời gian đo.

REST API (JSON, trừ file tĩnh `/`, `/app.js`, `/style.css`):

| Phương thức và đường dẫn                             | Quyền / chức năng                                                             |
| ---------------------------------------------------- | ----------------------------------------------------------------------------- |
| `POST /api/login`, `POST /api/logout`                | Đăng nhập/đăng xuất; giới hạn thử theo IP+tài khoản, rate limit ở Nginx       |
| `GET /api/rooms`                                     | Tổng quan các phòng user được xem                                             |
| `GET /api/state?room=...`                            | Trạng thái mới nhất, trạng thái online, 10 lệnh gần nhất                      |
| `GET /api/history?room=...`                          | Lịch sử `hours` hoặc `start`/`end`, tối đa 7 ngày, tối đa 600 điểm            |
| `GET /api/plan?room=...`                             | Thời khóa biểu, buổi học sắp tới, khung quạt, trạng thái đồng bộ lịch         |
| `POST /api/commands`                                 | Gửi lệnh; `mode`/`fan` cho mọi user có phòng, `config`/`scenario` cần manager |
| `GET/POST /api/accounts`, `PUT /api/accounts/<name>` | Quản lý tài khoản giảng viên (chỉ manager)                                    |
| `POST/PUT/DELETE /api/timetable[/<id>]`              | Sửa thời khóa biểu (manager, theo phòng)                                      |
| `PUT /api/plan/<key>`                                | Đặt/hủy/khôi phục khung quạt cho một buổi học (manager)                       |

## Thiết kế triển khai trên VPS Ubuntu

Thiết kế mục tiêu: một VPS Ubuntu công khai phục vụ nhiều phòng theo cấu hình, với một bộ mẫu phần cứng ở Phòng 101. Toàn bộ thành phần được cài từ `deploy/ubuntu/` và vận hành bằng systemd.

### Phòng Demo trên VPS

Đăng nhập bằng tài khoản quản lý Tòa A, chọn **Phòng Demo · Giả lập** rồi mở **Cài đặt → Kịch bản thử nghiệm**. Dữ liệu mô phỏng được gửi mỗi 5 giây và lưu ở `room-demo.sqlite`. Không dùng lịch sử phòng này làm số liệu đo phần cứng.

1. Chọn chế độ tự động, kiểm tra không có lịch quạt đang chạy. Đặt thời gian chờ phòng trống là 10 giây như trên VPS demo (mặc định khi cài mới là 120 giây).
2. Chọn **Phòng trống** và **Chỉ nhiệt độ cao**. Khi đã chuyển sang ngưỡng phòng trống, nhiệt độ khoảng 32 °C chưa đủ bật quạt (35 °C).
3. Chọn **Có người**. Quạt giả lập bật vì ngưỡng hạ xuống 30 °C. Chọn **Phòng trống** và đợi 10–15 giây để thấy quạt tắt khi chuyển về ngưỡng tắt 33 °C.
4. Chọn **Bình thường** để khôi phục điều kiện môi trường. Trạng thái có người được điều khiển riêng.

Sau khi cài backend, chạy `sudo python3 -B deploy/ubuntu/demo.py` trên VPS để thêm hoặc cập nhật phòng. Script sao lưu cấu hình vào `/var/backups/g11-demo-*`, nạp lại quyền MQTT và khởi động lại backend. Dịch vụ `iot-g11-demo` dùng tài khoản riêng trên TCP loopback, chỉ nhận lệnh và gửi telemetry/ACK trong `g11/demo/`. Kiểm tra bằng `systemctl status iot-g11-demo`. Dùng `sudo systemctl disable --now iot-g11-demo` để dừng mô phỏng và giữ lịch sử phòng trên dashboard.

### 1. Sơ đồ mạng và cổng

```text
Internet / Wi-Fi phòng học
        │
        ├── HTTPS 443 ──► Nginx ──┬── /            ──► 127.0.0.1:18081  backend HTTP
        │                         ├── /api/login   ──► 127.0.0.1:18081  (rate limit 10 r/phút)
        │                         └── /mqtt (WSS)  ──► 127.0.0.1:18885  Mosquitto websockets
        │
        └── HTTP 80 ────► Nginx ──┬── /.well-known/acme-challenge/ (webroot)
                                  └── redirect 301 → HTTPS (sau publish)
Nội bộ loopback (không mở ra ngoài):
  127.0.0.1:18884  Mosquitto TCP cho backend (user backend, backend.acl)
  127.0.0.1:18081  backend Python (HTTP + receiver + scheduler)
```

| Thành phần                  | Bind / cổng                                        | Xác thực                             | Ghi chú                                      |
| --------------------------- | -------------------------------------------------- | ------------------------------------ | -------------------------------------------- |
| Nginx                       | `0.0.0.0:80`, `[::]:80`, `0.0.0.0:443`, `[::]:443` | TLS 1.2/1.3, chứng chỉ Let's Encrypt | Điểm vào công khai duy nhất                  |
| Mosquitto listener thiết bị | `127.0.0.1:18885`, protocol websockets             | `devices.passwd` + `devices.acl`     | Chỉ truy cập qua Nginx `/mqtt`               |
| Mosquitto listener backend  | `127.0.0.1:18884`, TCP                             | `backend.passwd` + `backend.acl`     | Backend dùng `mosquitto_pub`/`mosquitto_sub` |
| Backend                     | `127.0.0.1:18081`                                  | Cookie phiên + phân quyền API        | `IOT_SECURE_COOKIE=1`, `IOT_TRUST_PROXY=1`   |

Cấu hình Mosquitto (`mqtt-local.conf` + `mqtt-websocket.conf`): `per_listener_settings true`, `persistence false`, `retain_available false`, `max_packet_size 8192`. Không cho phép anonymous trên cả hai listener. Listener websockets chỉ được bật ở bước `publish` sau khi có TLS.

ACL được sinh bởi `provision.py`:

```text
user backend
  topic read  g11/+/telemetry
  topic read  g11/+/ack
  topic write g11/+/command

user esp32-room01-01
  topic write g11/room01/telemetry
  topic write g11/room01/ack
  topic read  g11/room01/command
```

Mỗi thiết bị chỉ đọc được lệnh và ghi được dữ liệu của đúng phòng mình. Receiver vẫn kiểm tra lại `topic` ↔ `device_id` ↔ `source` theo `site.json` (phòng thủ nhiều lớp).

### 2. Bố trí hệ thống tệp

```text
/opt/iot-g11/
  common.py, backend/*.py, web/{index.html,app.js,style.css}
  deploy/ubuntu/...              bản sao script và mẫu cấu hình
  bin/mosquitto, mosquitto_pub, mosquitto_sub, mosquitto_passwd
                                  symlink tới mosquitto-wrapper
  mqtt/                          gói .deb Mosquitto giải nén dự phòng (nếu cần)
/etc/iot-g11/                    root:iot-g11 0750
  bootstrap.json                 root 0600 – mật khẩu khởi tạo và thông tin thiết bị
  site.json                      root:iot-g11 0640 – phòng, quản lý, giảng viên ban đầu
  mqtt-client/mosquitto_pub, mosquitto_sub
                                 root:iot-g11 0640 – tùy chọn `-u backend -P ...`
/etc/mosquitto/iot-g11/          root:mosquitto 0750
  mosquitto.conf                 root:mosquitto 0640
  backend.passwd, devices.passwd  mosquitto:mosquitto 0400
  backend.acl, devices.acl        mosquitto:mosquitto 0400
  listeners/esp32.conf           mosquitto:mosquitto 0640 (bật ở publish)
/var/lib/iot-g11/                iot-g11:iot-g11 0700 (StateDirectory)
  room.sqlite, room-<id>.sqlite, accounts.sqlite (+ WAL/SHM)
/var/www/iot-g11-acme/           webroot ACME
/etc/systemd/system/iot-g11.service, iot-g11-mqtt.service
/etc/nginx/sites-available/iot-g11 → sites-enabled/iot-g11
/etc/letsencrypt/live/iot.handsomeinformaticsclub.xyz/
/etc/letsencrypt/renewal-hooks/deploy/iot-g11
```

### 3. Tài khoản hệ thống và systemd

- `iot-g11`: user hệ thống không đăng nhập, chạy backend; sở hữu dữ liệu `/var/lib/iot-g11`.
- `mosquitto`: user hệ thống chạy broker; đọc cấu hình/passwd/ACL.
- `iot-g11.service`: chạy `/usr/bin/python3 /opt/iot-g11/backend/server.py`, `WorkingDirectory=/opt/iot-g11`, `DATA_DIR=/var/lib/iot-g11`, `XDG_CONFIG_HOME=/etc/iot-g11/mqtt-client`, `PATH=/opt/iot-g11/bin:...`, `UMask=0077`, `StateDirectory=iot-g11` (mode 0700), `Restart=on-failure`, `NoNewPrivileges=true`, `ProtectSystem=strict`, `ProtectHome=true`, `PrivateTmp=true`. Phụ thuộc `iot-g11-mqtt.service` qua `After`/`Wants`.
- `iot-g11-mqtt.service`: chạy `/opt/iot-g11/bin/mosquitto -c /etc/mosquitto/iot-g11/mosquitto.conf` dưới user `mosquitto`, `ExecReload=/bin/kill -HUP`, cùng các tùy chọn hardening.
- `mosquitto-wrapper`: ưu tiên bộ Mosquitto giải nén trong `/opt/iot-g11/mqtt` (khi cài đặt hệ thống bị chặn), nếu không dùng `/usr/sbin` hoặc `/usr/bin`.
- Gói Mosquitto của hệ điều hành (nếu mới cài) bị tắt để tránh chiếm cổng/xung đột với broker riêng của dự án.

### 4. Cấp phát bí mật và tài khoản

`deploy/ubuntu/provision.py` chạy trong bước `stage`, với umask `077`:

- Tạo một lần `/etc/iot-g11/bootstrap.json` chứa mật khẩu ngẫu nhiên (`secrets.token_urlsafe`) cho quản lý `quanly`, giảng viên `giangvien`, thiết bị `esp32-room01-01` (kèm `room01`, URI `wss://<domain>/mqtt`) và mật khẩu riêng của `backend`.
- Tạo một lần `/etc/iot-g11/site.json` với phòng `room01` nguồn `hardware`, ánh xạ tài khoản quản lý/giảng viên và `password_hash` scrypt. **Đây là nơi lấy mật khẩu khởi tạo để đăng nhập lần đầu**; nên giao cho chủ hệ thống rồi bảo vệ hoặc xóa bản sao phù hợp chính sách.
- Tạo một lần file mật khẩu Mosquitto bằng `mosquitto_passwd`, file ACL backend/thiết bị, và tùy chọn client cho `mosquitto_pub`/`mosquitto_sub` của backend.
- Hàm `write_once` dùng hardlink nguyên tử và không ghi đè file đã tồn tại: chạy lại `stage` không đổi mật khẩu hay cấu hình site. Khi cần xoay bí mật hoặc thêm phòng/thiết bị, phải cập nhật đồng bộ `site.json`, `*.passwd`, `*.acl`, `bootstrap.json` và cấu hình firmware, sau đó cấp lại file quyền `0400`/`0640` và khởi động lại dịch vụ.
- Domain, tên phòng/thiết bị mẫu hiện được viết cố định trong `install.sh`, `provision.py` và các mẫu Nginx (`iot.handsomeinformaticsclub.xyz`). Triển khai tên miền khác cần thay đồng bộ các giá trị này trước khi chạy.

### 5. Nginx, TLS và bảo vệ điểm vào

- `install.sh stage` cài `nginx-http.conf`: chỉ phục vụ `/.well-known/acme-challenge/` từ `/var/www/iot-g11-acme`, mọi đường dẫn khác trả 404.
- `install.sh publish` xin chứng chỉ Let's Encrypt bằng webroot (`certbot certonly --webroot ... --keep-until-expiring`), cài hook gia hạn `/etc/letsencrypt/renewal-hooks/deploy/iot-g11` (reload Nginx khi đúng lineage chứng chỉ), bật listener WSS và cài `nginx-https.conf`.
- `nginx-https.conf`: chuyển hướng HTTP 80 → HTTPS 443 (trừ ACME); TLS 1.2/1.3; `client_max_body_size 4k`; `location = /mqtt` nâng cấp WebSocket tới `127.0.0.1:18885` (`proxy_read_timeout 180s`); `location = /api/login` giới hạn `10r/m` theo IP (`burst=10 nodelay`), trả 429 JSON khi vượt; các đường dẫn còn lại proxy tới backend `127.0.0.1:18081`.
- Header `X-Real-IP` được Nginx ghi đè; backend chỉ tin header này khi kết nối đến từ loopback (`IOT_TRUST_PROXY=1`) để giới hạn đăng nhập đúng theo IP thật.
- Nếu `systemctl restart iot-g11-mqtt` thất bại sau khi bật listener WSS, script tự vô hiệu hóa listener (`esp32.conf.disabled`), khởi động lại broker an toàn và dừng trước khi đổi vhost HTTPS.

### 6. Quy trình cài đặt

Điều kiện: VPS Ubuntu có quyền root, DNS bản ghi A của domain trỏ về VPS. Chuyển mã nguồn lên VPS (ví dụ vào thư mục bất kỳ; nếu khác `/opt/iot-g11`, script sẽ sao chép mã sang `/opt/iot-g11`).

**Cách chạy một lệnh (khuyến nghị):**

```sh
sudo bash deploy/ubuntu/bootstrap.sh
```

Script này gọi lần lượt `stage` và `publish`; chạy lại được (giữ nguyên bí mật, chứng chỉ và dữ liệu). Nếu `publish` thất bại (thường do DNS chưa trỏ hoặc cổng 80 bị chặn), hệ thống dừng ở trạng thái HTTP-only an toàn và script in hướng dẫn chạy lại riêng bước publish. Hai bước dưới đây giải thích từng lệnh bên trong script.

Bước 1: cài đặt nền, bảo mật HTTP/ACME:

```sh
sudo bash deploy/ubuntu/install.sh stage
```

Script sẽ:

1. Cài các gói còn thiếu (`python3`, `nginx`, `mosquitto`, `mosquitto-clients`, `certbot`, `ca-certificates`) bằng `apt-get`; nếu `dpkg --audit` chặn cài đặt, chỉ cho phép tiếp tục khi thiếu Mosquitto bằng cách tải và giải nén gói `.deb` vào `/opt/iot-g11/mqtt` (hỗ trợ `x86_64`/`aarch64`).
2. Tạo user `iot-g11`, `mosquitto`, thư mục `/opt/iot-g11`, `/etc/iot-g11`, `/etc/mosquitto/iot-g11`, `/var/www/iot-g11-acme`.
3. Sao chép mã backend/web/deploy, tạo wrapper và symlink công cụ Mosquitto.
4. Chạy `provision.py` tạo cấu hình và bí mật ban đầu; đặt quyền chặt cho passwd/ACL/cấu hình.
5. Cài hai unit systemd, bật `iot-g11-mqtt` và `iot-g11`, khởi động lại backend.
6. Cài vhost HTTP tạm cho ACME và kiểm tra các dịch vụ đang active.

Bước 2: phát hành HTTPS cho dashboard và WSS cho thiết bị:

```sh
sudo bash /opt/iot-g11/deploy/ubuntu/install.sh publish
```

Script xin/gia hạn chứng chỉ, cài hook renew, bật listener thiết bị `127.0.0.1:18885`, khởi động lại broker (có rollback), cài vhost HTTPS và reload Nginx.

Bước 3: cấu hình ESP32:

- Điền `G11_MQTT_URI "wss://iot.handsomeinformaticsclub.xyz/mqtt"`.
- Điền `G11_MQTT_USERNAME`/`G11_MQTT_PASSWORD` từ `bootstrap.json` (hoặc file passwd thiết bị) và đúng `G11_ROOM_ID "room01"`, `G11_DEVICE_ID "esp32-room01-01"`.
- Gắn chứng chỉ CA tin cậy (ISRG Root X1, PEM) vào `G11_MQTT_CA_CERT`; đặt `G11_CLOCK_HTTPS_URL "https://iot.handsomeinformaticsclub.xyz/"` để đồng bộ giờ dự phòng.
- Nạp firmware, kiểm tra Serial 115200; dashboard phải báo phòng online trong vòng 15 giây.

Bước 4: kiểm tra và tường lửa:

```sh
systemctl status iot-g11 iot-g11-mqtt nginx
curl -I https://iot.handsomeinformaticsclub.xyz/
```

Chỉ mở cổng công khai 80/443 (và 22 cho quản trị). Các cổng `18081`, `18884`, `18885` chỉ bind loopback và không được expose. Script không tự cấu hình firewall; dùng `ufw`/security group của nhà cung cấp để chặn các cổng khác.

### 7. Luồng khởi động và phụ thuộc

```text
iot-g11-mqtt.service ──(After/Wants)──► iot-g11.service
  Mosquitto                                backend/server.py
  ├─ 18884 backend listener                ├─ Receiver thread  subscribe g11/+/telemetry,ack
  ├─ 18885 device WSS listener (sau publish)├─ Scheduler thread sync mỗi 2 giây
  └─ include dir listeners                 ├─ overview cache nạp từ SQLite
                                           └─ HTTP 127.0.0.1:18081
Nginx (systemd) độc lập, proxy tới 18081/18885
certbot.timer → renewal hook → systemctl reload nginx
```

Backend và receiver dùng `mosquitto_sub`/`mosquitto_pub` (wrapped) kết nối TCP loopback tới broker; nếu broker tạm gián đoạn receiver tự thử lại mỗi 2 giây, lệnh gửi thất bại được đánh dấu `send_failed`. Firmware tự duy trì đọc cảm biến, luật ngưỡng và lịch đã lưu khi mạng hoặc VPS gián đoạn.

## Vận hành, sao lưu và nâng cấp

- **Xem log:** `journalctl -u iot-g11 -f`, `journalctl -u iot-g11-mqtt -f`, `/var/log/nginx/error.log`.
- **Khởi động lại/áp dụng cấu hình:** `systemctl restart iot-g11` khi đổi `site.json`; `systemctl reload nginx` khi đổi vhost; `systemctl restart iot-g11-mqtt` khi đổi listener/ACL.
- **Gia hạn TLS:** tự động qua `certbot.timer` (`certbot renew --dry-run` để kiểm tra); hook reload Nginx, không cần restart dịch vụ khác.
- **Sao lưu:** dừng `iot-g11` hoặc dùng `sqlite3 /var/lib/iot-g11/room.sqlite ".backup ..."` (và tương tự cho các `room-*.sqlite`, `accounts.sqlite`) để sao lưu nhất quán khi đang bật WAL. Cất giữ kèm `/etc/iot-g11` và `/etc/mosquitto/iot-g11` với quyền root. Mosquitto dùng `persistence false` nên không có hàng đợi bền trên broker.
- **Nâng cấp mã:** đưa mã mới lên VPS rồi chạy lại `sudo bash deploy/ubuntu/install.sh stage` (và `publish` nếu thay đổi liên quan TLS/WSS). Script cập nhật mã trong `/opt/iot-g11` (trừ khi chạy trực tiếp từ `/opt/iot-g11`), giữ nguyên dữ liệu, `site.json` và bí mật đã tạo, rồi restart backend. Luôn sao lưu SQLite trước khi nâng cấp.
- **Xoay bí mật:** tạo lại `backend.passwd`, `devices.passwd`, file tùy chọn client, ACL/passwd thiết bị và cập nhật firmware tương ứng; đặt lại owner/mode như mục bố trí tệp rồi restart broker/backend.
- **Giới hạn đã biết:** một tiến trình backend, một VPS, SQLite tách theo phòng; dữ liệu giữ 7 ngày, lịch sử trả tối đa 600 điểm/truy vấn. Mô hình chưa hỗ trợ nhiều backend đồng thời hoặc HA/failover; mở rộng nhiều tòa nhà quy mô lớn cần đo tải và tách dữ liệu/dịch vụ riêng. Domain và phòng mẫu đang cố định trong script triển khai.

## Kiểm thử và đánh giá

Chạy bộ kiểm thử:

```sh
python3 -m unittest discover -s tests -v
```

Kiểm tra giao diện riêng bằng `python3 evaluation/check_dashboard.py` với Playwright và Chromium. Có thể đặt `CHROMIUM_PATH` nếu dùng trình duyệt cài sẵn. Test tự chạy hai phòng giả lập trong thư mục tạm. Đặt `SCREEN_DIR` trỏ đến thư mục ảnh nếu cần chụp lại giao diện.

Bộ test bao gồm luật ngưỡng/trễ, chọn ngưỡng theo hiện diện, phân quyền theo tòa nhà/phòng, quản lý tài khoản và thu hồi phiên, receiver (chống trùng, mẫu gửi bù, retained/stale, payload lỗi, giới hạn lịch sử), luồng end-to-end và lập lịch quạt.

Thư mục `evaluation/` chứa script và kết quả đo: độ trễ hiển thị/ACK trên ESP32 thật qua trình duyệt (`check_hardware_browser.mjs`), đo demo cục bộ (`check_demo_timing.py`), sinh kịch bản thông gió/hiện diện/tải SQLite (`generate_scenarios.py`), thống kê dữ liệu thật (`profile_measurements.py`) và xuất báo cáo/biểu đồ (`render_report.py`, `render_hardware_benchmark.py`). Kết quả lưu trong `evaluation/results/`.

> Lưu ý bảo mật: các tệp `data/`, `firmware/sensor_console/wifi_config.h`, `.env`, khóa và log bị `.gitignore` bỏ qua. Không commit mật khẩu Wi-Fi, mật khẩu MQTT, chứng chỉ riêng tư, `bootstrap.json` hoặc dữ liệu vận hành thật lên kho mã.
