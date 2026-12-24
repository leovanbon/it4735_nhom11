"""Summarize the real ESP32 and dashboard timing measurements."""

import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from statistics import median, quantiles

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

RESULTS = Path(__file__).resolve().parent / 'results'
ZONE = timezone(timedelta(hours=7))


def load(name):
    return json.loads((RESULTS / name).read_text(encoding='utf-8'))


def fmt(value, decimals=3):
    return f'{value:.{decimals}f}'.replace('.', ',')


def aggregate(values):
    return [median(values), quantiles(values, n=20, method='inclusive')[-1], max(values)]


def triplet(values):
    return ' / '.join(fmt(n) for n in aggregate(values))


def plots(display, commands):
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.9), layout='constrained')
    metrics = (
        ([trial['capture_to_dom_s'] for trial in display], 'Hiển thị 20 số đo', '#2763a0'),
        ([trial['seconds'] for trial in commands], 'Dashboard hiển thị 10 ACK', '#008165'),
    )
    for ax, (values, title, color) in zip(axes, metrics):
        positions = range(1, len(values) + 1)
        ax.plot(positions, values, 'o-', color=color, markersize=4, linewidth=1.3)
        ax.axhline(median(values), color='#59636e', linestyle='--', label='Trung vị')
        ax.set(title=title, xlabel='Lượt đo', ylabel='Thời gian (s)', ylim=(0, max(values)*1.22))
        ax.set_xticks(list(positions)[::2])
        ax.grid(axis='y', alpha=.25)
        ax.legend(frameon=False, loc='lower right')
    fig.savefig(RESULTS / 'benchmark-cuoi-ky.png', dpi=180)
    plt.close(fig)


def csv_export(display, commands, offline):
    with (RESULTS / 'benchmark-cuoi-ky.csv').open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['data_origin','requirement','trial','target_fan','observed_seconds',
                         'capture_to_vps_s','vps_to_dom_s','result','fresh_fan_state_matches'])
        for row in display:
            writer.writerow(['live_esp32_vps_firefox','NFR1',row['trial'],'',row['capture_to_dom_s'],
                             row['capture_to_vps_s'],row['vps_to_dom_s'],
                             'displayed_in_target' if row['capture_to_dom_s'] <= 10 else 'over_target',''])
        for row in commands:
            writer.writerow(['live_esp32_vps_firefox','NFR2',row['trial'],int(row['requested_fan_on']),
                             row['seconds'],'','',row['label'],row['fresh_telemetry_matched']])
        if offline:
            delay = offline['last_sample_to_offline_dom_s']
            writer.writerow(['live_esp32_vps_firefox','NFR3',1,'',round(delay,3),'','',
                             'displayed_in_target' if delay <= 15 else 'over_target',''])


def main():
    doc = load('do-tre-hien-thi-thiet-bi-that.json')
    display_result = doc['output']
    display = display_result['trials']
    baseline_commands = 'do-tre-quat-thiet-bi-that.json'
    commands_at_high = 'do-tre-quat-muc-h.json'
    command_file = commands_at_high if (RESULTS / commands_at_high).exists() else baseline_commands
    command_doc = load(command_file)
    commands = command_doc['output']['trials']
    offline = None
    if (RESULTS / 'do-tre-offline-thiet-bi-that.json').exists():
        offline = load('do-tre-offline-thiet-bi-that.json')['output']
    board_path = RESULTS / 'ket-qua-kiem-tra-mach-cuoi-ky.json'
    board = load(board_path.name) if board_path.exists() else {}
    active_high = board.get('relay_trigger') == 'HIGH'
    on_level, off_level = ('HIGH', 'LOW') if active_high else ('LOW', 'HIGH')
    contact = board.get('relay_contact', 'NO')
    relay_config = (
        f'Mạch thử dùng jumper H và tải qua COM–{contact} theo xác nhận tại mạch. '
        'Log khởi động xác nhận GPIO26 dùng cấu hình kích mức cao.'
        if active_high else
        'Firmware của đợt đo này dùng cấu hình kích mức thấp. Sơ đồ thiết kế đưa tải qua COM–NO.'
    )
    guided_on = board.get('guided_high_on_s' if active_high else 'guided_on_s')
    guided_off = board.get('guided_high_off_s' if active_high else 'guided_off_s')
    n_updates = sum(row['capture_to_dom_s'] <= 10 for row in display)
    n_acks = sum(row['applied'] and row['seconds'] <= 5 for row in commands)
    n_logical = sum(row['fresh_telemetry_matched'] for row in commands)
    capture = [row['capture_to_dom_s'] for row in display]
    receiver = [row['capture_to_vps_s'] for row in display]
    browser = [row['vps_to_dom_s'] for row in display]
    acks = [row['seconds'] for row in commands]
    frozen = datetime.fromisoformat(doc['started_at']).astimezone(ZONE).strftime('%d/%m/%Y')
    command_date = datetime.fromisoformat(command_doc['started_at']).astimezone(ZONE).strftime('%d/%m/%Y')
    rows = [
        f"| NFR1 · hiển thị trong 10 s | {n_updates}/{len(display)} bản tin | {triplet(capture)} |",
        f"| NFR2 · hiện ACK trong 5 s | {n_acks}/{len(commands)} lệnh Bật/Tắt | {triplet(acks)} |",
    ]
    if offline:
        delay = offline['last_sample_to_offline_dom_s']
        rows.append(f"| NFR3 · báo ngoại tuyến trong 15 s | Một lần gián đoạn khi nạp firmware | {fmt(delay)} s |")
    lines = [
        '# Benchmark ESP32 và dashboard',
        '',
        f'Phép đo hiển thị ngày {frozen} dùng ESP32, VPS Ubuntu và Firefox qua HTTPS. '
        'NFR1 bắt đầu từ dấu giờ lấy mẫu trên ESP32. NFR2 bắt đầu khi bấm nút quạt.',
        '',
        '| Chỉ tiêu | Số lượt | P50 / P95 / tối đa (s) |',
        '|---|---:|---:|',
        *rows,
        '',
        '![Độ trễ từng lượt hiển thị và ACK](benchmark-cuoi-ky.png)',
        '',
        f"Từ lúc lấy mẫu tới VPS, P50 / P95 / tối đa là {triplet(receiver)} s. "
        f"Từ lúc VPS nhận tới khi DOM cập nhật, ba mốc là {triplet(browser)} s. "
        "Dấu giờ ESP32 có độ phân giải một giây. "
        f"RTT nhỏ nhất khi đối chiếu đồng hồ trình duyệt và VPS là {fmt(display_result['clock_probe_rtt_s']*1000,1)} ms.",
        '',
        '## Đối chiếu lệnh quạt tại mạch',
        '',
        relay_config + f' GPIO26 ở {on_level} khi bật và {off_level} khi tắt.',
        f'Ngày {command_date}, {n_logical}/{len(commands)} bản tin mới sau lệnh khớp với trạng thái yêu cầu.',
    ]
    if guided_on is not None and guided_off is not None:
        lines.append(f'Thử riêng qua API, ACK Bật đến sau {fmt(guided_on)} s, ACK Tắt sau {fmt(guided_off)} s.')
    if board.get('physical_observation'):
        lines.append(board['physical_observation'])
    if offline:
        delay = offline['last_sample_to_offline_dom_s']
        lines += [
            '',
            '## Mất kết nối và phục hồi',
            '',
            f"Trong một lần nạp firmware, dashboard hiện ngoại tuyến sau {fmt(delay)} s "
            f"kể từ lúc VPS nhận mẫu cuối. Sau thêm {fmt(offline['offline_to_online_dom_s'])} s, "
            f"dashboard báo kết nối lại. RTT đối chiếu đồng hồ là {fmt(offline['clock_probe_rtt_s']*1000,1)} ms.",
        ]
    if board.get('radar_gate'):
        lines += [
            '',
            '## Cấu hình radar sau kiểm thử',
            '',
            f"LD2420 dùng gate {board['radar_gate']} và thời gian giữ {board['radar_hold_s']} giây. "
            "ESP32 đọc OT2 tại GPIO32.",
        ]
    lines += [
        '',
        '## Từng lượt đo',
        '',
        '- [Bảng CSV](benchmark-cuoi-ky.csv)',
        '- [Thời điểm DOM cập nhật](do-tre-hien-thi-thiet-bi-that.json)',
        f'- [Lệnh trên trình duyệt]({command_file})',
    ]
    if offline:
        lines.append('- [Ngoại tuyến và phục hồi](do-tre-offline-thiet-bi-that.json)')
    lines.extend(['', '[Cách chạy lại phép đo](../../docs/Runbook_vi.md).', ''])
    (RESULTS / 'benchmark-cuoi-ky.md').write_text('\n'.join(lines), encoding='utf-8')
    csv_export(display, commands, offline)
    plots(display, commands)


if __name__ == '__main__':
    main()
