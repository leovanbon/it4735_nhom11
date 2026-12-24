# Classroom air quality monitoring and proactive ventilation using edge control and occupancy-aware scheduling

**IT4735E · IoT and Applications · School of Information and Communication Technology, Hanoi University of Science and Technology**

**Group 11 · Final project report · 24 December 2026**

| Item       | Value                                                                                                            |
| ---------- | ---------------------------------------------------------------------------------------------------------------- |
| Course     | IT4735E, IoT and Applications (SoICT, HUST)                                                                      |
| Project    | Classroom monitoring and proactive ventilation, per-room deployment                                              |
| Devices    | ESP32, DHT22, CO₂ sensor (MH-Z19/C8), LD2420 mmWave presence radar, fan relay, alarm LED and green occupancy LED |
| Server     | Ubuntu VPS: Nginx TLS, Mosquitto, Python backend, SQLite                                                         |
| Repository | Group 11 source tree (this repository)                                                                           |
| Demo       | `python3 run.py` at `http://127.0.0.1:8080`, rooms `room01`, `room02`                                            |

## Team

| Member | Student ID | Role (architecture layer) | Main deliverables owned | Peer-assessment average |
|---|---|---|---|---|
| Bùi Tiến Dũng | 202416167 | Device lead: hardware, wiring, firmware | BOM, pin table, firmware sources, circuit and radar tests | TO FILL |
| Nguyễn Thị Hải Linh | 202416263 | Backend and interface lead: server, database, API, dashboard | Schema, endpoint list, tests, simulation, dashboard views, demo script | TO FILL |
| Nguyễn Gia Khánh | 202416803 | Deployment, operations and security lead (VPS owner) | Install and provisioning scripts, Nginx TLS, Mosquitto ACLs, systemd units, security dossier, backup and trial-operation hosting | TO FILL |

Git history in this working copy attributes commits to one account, so
contribution evidence for the teamwork criterion comes from this ownership
table, the per-member work log in Section 8.2 and the peer assessment in
Appendix L.2 rather than from commit authorship alone.

## Abstract

Group 11 built a classroom monitor that measures temperature, humidity, CO₂
and presence. The controller can start a fan before class and continue
operating during a network outage. The hardware tests verified relay control.
The reduction in entry CO₂ was evaluated in simulation and depends on outdoor
air exchange. The device is an
ESP32 with three sensors and a relay. It sends telemetry over MQTT every 5 s,
executes hysteresis thresholds and a stored schedule in firmware, and buffers
up to 1,024 samples in RAM during outages. A Python backend stores each room in
its own SQLite database. It retains raw telemetry for seven days. Timetable
entries determine the next 24 hours of fan windows. The revised ESP32
firmware switches temperature thresholds after sustained vacancy while
keeping CO₂ control independent. The backend
sends each revised schedule to the device over MQTT. Lecturers can monitor and
control assigned rooms. Managers also set thresholds, edit the timetable and
manage lecturer accounts. The system ran against a real VPS
over HTTPS/WSS. Hardware benchmarks recorded before the profile update: 20/20 new samples displayed within
10 s (median 2.232 s, max 2.262 s capture to screen), 10/10 fan commands
acknowledged (median 1.448 s), and offline detection at 14.973 s from the last
received sample against a 15 s target. A 60.35 h field profile recorded 35,107
samples with 98.14 percent of samples carrying all three measurements valid.
Simulated seven-day storage handled 120,960 records with median history queries
of 294.68 ms. Signed OTA uses two application slots. Open issues include
mutual TLS, a seven-day continuous live trial, audit logging of admin actions,
and a legal basis statement for occupancy data.

## Table of contents

1. [Introduction](#1-introduction)
2. [Requirements analysis](#2-requirements-analysis)
3. [System design](#3-system-design)
4. [Implementation](#4-implementation)
5. [Testing and results](#5-testing-and-results)
6. [Evaluation](#6-evaluation)
7. [Conclusion and future work](#7-conclusion-and-future-work)
8. [Teamwork and project management](#8-teamwork-and-project-management)
9. [References](#9-references)
- [Appendix A: Requirements tables](#appendix-a-requirements-tables)
- [Appendix B: Bill of materials](#appendix-b-bill-of-materials)
- [Appendix C: Architecture diagram](#appendix-c-architecture-diagram)
- [Appendix D: Wiring diagram and pin table](#appendix-d-wiring-diagram-and-pin-table)
- [Appendix E: Database schema](#appendix-e-database-schema)
- [Appendix F: API endpoint list](#appendix-f-api-endpoint-list)
- [Appendix G: Interface screenshots and demo script](#appendix-g-interface-screenshots-and-demo-script)
- [Appendix H: Fault log and lessons learned](#appendix-h-fault-log-and-lessons-learned)
- [Appendix I: Trial operation log](#appendix-i-trial-operation-log)
- [Appendix J: Security dossier](#appendix-j-security-dossier)
- [Appendix K: Handover dossier](#appendix-k-handover-dossier)
- [Appendix L: Teamwork and peer assessment](#appendix-l-teamwork-and-peer-assessment)

## Abbreviations

| Term | Meaning |
|---|---|
| ACL | Access control list (Mosquitto topic permission file) |
| ACH | Air changes per hour |
| ACK | Acknowledgement message from device to server |
| BOM | Bill of materials |
| CO₂ | Carbon dioxide concentration in ppm |
| CSV / JSON | Common data exchange formats used by the evaluation scripts |
| GPIO | General purpose input/output pin |
| HTTPS / WSS | HTTP over TLS, WebSocket over TLS |
| MQTT | Lightweight publish/subscribe protocol, version 3.1.1 |
| NVS | Non-volatile storage on ESP32 (Preferences) |
| OTA | Over-the-air firmware update |
| QoS | MQTT quality of service level (1 = at least once) |
| RH | Relative humidity in percent |
| RP | Reading period, 5 s sample cycle in this project |
| SNTP | Simple network time protocol |
| TCO | Total cost of ownership |
| UART | Serial interface used by the CO₂ sensor |
| VPS | Virtual private server |
| WAL | SQLite write-ahead logging |

# 1. Introduction

## 1.1 The problem

Can a classroom controller start ventilation before occupants arrive and keep
working when the network fails? A threshold-only controller responds after
a reading rises. A timetable provides advance notice, while the local
controller can respond to unexpected occupancy and rising CO₂ even when the
server is unavailable. The field trial must separately establish whether
running the fan brings enough outdoor air into the room to lower CO₂.

Three gaps make the problem measurable rather than anecdotal.

1. Nobody knows what the room actually looked like. There is no record of
   temperature, humidity, CO₂ or occupancy over the day, so decisions about
   ventilation are based on how people feel at the moment, not on data.
2. The fan is only manual. A threshold that triggers automatically, such as
   turning the fan on above 1,000 ppm and off again below 800 ppm, does not
   exist, and a threshold without hysteresis would chatter.
3. Prevention is impossible. Waiting for the CO₂ threshold means accepting a
   bad first ten minutes. The room needs ventilation *before* people arrive,
   which requires knowing when people will arrive.

## 1.2 User groups

| User | What they need | What the system gives them |
|---|---|---|
| Building manager | One view of many rooms, control over thresholds and schedules, account administration | Overview of all rooms with online status, threshold editing per room, timetable editing and schedule inspection, lecturer account creation |
| Lecturer | Know whether their assigned room is currently healthy, override the fan when needed | Room view limited to their assignments, mode switch and manual fan, recent command status |
| Facility team (indirect) | Evidence of room conditions after the fact | Seven-day history per room with 600-point charts and retention deletion |
| Occupants (indirect) | Air that is already fresh when they sit down | Proactive ventilation driven by the timetable |

The distinction between direct and indirect users matters for the security
design. Lecturers get only their assigned rooms. The building manager sees
every room in their buildings. Occupants never see the dashboard and are not
identified by the system.

## 1.3 Objectives

The project set measurable objectives so that later chapters can compare
intention against evidence.

| Objective | Target |
|---|---|
| Measure temperature, humidity, CO₂ and presence per room | Every 5 s, errors reported as `co2_status` values rather than silently dropped |
| Local control survives network loss | Hysteresis thresholds and stored schedule execute on the device without the server |
| Remote control is safe | Command carries an ID, target device and 5 s expiry; device ACKs applied or rejected |
| History is retained but bounded | 7 days per room, maximum 600 chart points per query, deduplicated by `sample_id` |
| Adapt thermal control to vacancy | Switch after 120 s by default, immediately restore occupied limits on detection and preserve independent CO₂ demand |
| Pre-ventilate before class | Fan starts 5, 10 or 15 minutes before occupancy depending on current conditions |
| Display latency | New sample visible on the dashboard within 10 s |
| Command acknowledgement latency | Fan command ACK within 5 s |
| Offline detection | Flag the room offline within 15 s of the last received sample |
| Public deployment | HTTPS dashboard, WSS device transport, authenticated broker, per-device credentials |

## 1.4 Scope and constraints

In scope: one hardware room (`room01`, Phòng 101) with a real ESP32 and one or
more simulated rooms sharing the same backend, the same REST API and the same
dashboard. Out of scope: room air conditioning, fire safety, certificates of
calibration for the sensors, mobile applications, and multi-building scale
beyond a single manager scope.

Constraints the team accepted up front:

- The device is mains powered. Battery operation would change the sensor duty
  cycle and the whole communication budget (Chapter 2.5 in the course).
- The CO₂ sensor is a consumer module without a calibration certificate. The
  system treats its absolute value as approximate and its trends as useful.
- The VPS is a single Ubuntu instance. High availability is explicitly out of
  scope, and the report treats the single backend as a known limitation.
- The physical room is shared, so radar ground truth labels are not available.
  Presence accuracy is evaluated on a synthetic model, not on the real room.

## 1.5 Expected benefit

The course asks for a quantified benefit, so the team fixed a simple model and
then tested it. Occupants emit about 0.0045 L/s per person of CO₂. A 180 m³
room with the fan off exchanges about 0.5 ACH. In that model, 35 people
occupying the room continuously would push the steady state toward roughly
6,700 ppm, and the simulated 2 h trace with a threshold-only policy peaked at
2,827 ppm (recirculation scenario, seed 473501, class size 35) because
occupancy is intermittent and the fan turns on above 1,000 ppm. The field
profile recorded a P95 of 1,566 ppm over 60.35 h, according to
`evaluation/results/do-that-vps.json`. A field percentile and a simulated
peak cannot establish a treatment effect. Pre-ventilation cannot fix every
case, but it can lower the entry concentration when the modelled initial level
is high. The simulated trials in Chapter 5 show median entry CO₂ reductions of
53.6 ppm in the low-exchange scenario and 200.6 ppm in the high-exchange
scenario, with median fan runtime increasing by 6.8 to 9.8 minutes per 2 h session.
The report treats these as a model result, not a field measurement.

## 1.6 Link to course concepts

Chapter 1 defines an IoT system as an object plus connectivity plus data, and
describes the collect, transfer, analyze, act loop. This project maps onto it
directly: sensors collect, MQTT transfers, SQLite and the scheduler analyze, and
the fan relay acts. Two Chapter 1 ideas shaped the design more than any other:

- The architecture must justify itself before the parts are chosen. The team
  settled the four-layer design and the protocol per hop first, and only then
  picked an ESP32 and a consumer CO₂ module.
- Economics: the project tracks a CapEx/OpEx split and a five-year TCO in
  Chapter 6, because a self-hosted VPS moves cost from an obvious subscription
  to a less obvious operations burden, and Chapter 1 warns that OpEx is
  systematically underestimated.

# 2. Requirements analysis

## 2.1 Method

Requirements were written as verifiable statements with a test method, not as
a feature wish list. Each functional requirement (FR) names an observable
behaviour and each non-functional requirement (NFR) names a number with a unit
and a verification method. The tables below summarise the requirements. The
full tables with verification methods appear in Appendix A.

## 2.2 Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| FR1 | Measure temperature, humidity, CO₂ and presence every 5 s | Must |
| FR2 | Report CO₂ sensor state as `ok`, `warmup`, `uart_error` or `out_of_range` | Must |
| FR3 | Keep the fan under local hysteresis control when the network is down | Must |
| FR4 | Switch between automatic and manual fan mode, and manual on/off | Must |
| FR5 | Store thresholds and the fan schedule on the device in NVS | Must |
| FR6 | Buffer up to 1,024 samples in RAM during outages and replay them after reconnect | Must |
| FR7 | Publish telemetry over MQTT QoS 1 with a unique `sample_id` per sample | Must |
| FR8 | Apply a remote command only when it matches the device ID and is not expired | Must |
| FR9 | Send an ACK (`applied` or `rejected`) for each command processed with a valid ID and matching target | Must |
| FR10 | Sync fan windows from the backend with a monotonic revision number, max 32 windows | Must |
| FR11 | Schedule pre-ventilation from the timetable for the next 24 h | Must |
| FR11a | Switch temperature profiles after the configured vacancy delay while preserving CO₂ requests | Must |
| FR12 | Provide live monitoring, fan control, history, thresholds and timetable access by role | Must |
| FR12a | Allow managers to maintain lecturer accounts in the dashboard | Should |
| FR13 | Limit manager actions to their buildings and lecturers to their assigned rooms | Must |
| FR14 | Keep 7 days of history and delete older records | Must |
| FR15 | Update firmware remotely from a signed package and roll back automatically when the trial boot fails | Should |

Must denotes the minimum classroom workflow. Should denotes implemented
extensions that the core demonstration can run without. Room authorisation
applies in both cases.

## 2.3 Non-functional requirements

| ID | Requirement | Target | Verified by |
|---|---|---|---|
| NFR1 | Display latency: new sample visible on the dashboard within 10 s | 10 s, 20 of 20 trials | `evaluation/results/benchmark-cuoi-ky.csv` (NFR1 rows) |
| NFR2a | Display the application ACK within 5 s | 5 s, 10 of 10 trials | `evaluation/results/benchmark-cuoi-ky.csv` (NFR2 rows) |
| NFR2b | Confirm the requested fan state in fresh telemetry | 10 of 10 matches during the 12 s observation window after ACK | `evaluation/check_hardware_browser.mjs`, `do-tre-quat-muc-h.json` |
| NFR3 | Offline detection within 15 s of the last received sample | 15 s to visible status | `evaluation/results/do-tre-offline-thiet-bi-that.json` |
| NFR4 | Retention and query bounds | 7 days kept, max 600 points per query | `tests/test_receiver.py`, `evaluation/results/ket-qua-chay.json` |
| NFR5 | Authorisation isolation | Lecturer cannot read or write another room | [room-isolation HTTP test](tests/test_project.py#L208) |

The targets trace back to the course acceptance-criterion rule: an alert must
reach the operator within a stated time, not "quickly". The team fixed 10 s,
5 s and 15 s before writing firmware so the numbers could be tested on
hardware rather than argued about.

## 2.4 Use cases

| Use case | Actor | Flow | Failure handling |
|---|---|---|---|
| UC1 Monitor a room | Lecturer or manager | Sign in, choose room, see live values, connection status, alarm | Offline label appears if no sample in 15 s |
| UC2 Override the fan | Lecturer | Switch to manual, click fan on/off, see command status pending then applied or rejected | Rejected commands show the reason (for example "Switch to manual mode first") |
| UC3 Change thresholds | Manager | Open the threshold card, edit values, save; command synced to device | Invalid values rejected with 400 |
| UC4 Schedule a class and its ventilation | Manager | Add or edit a timetable entry, see timetable windows and lead time | Manager can restore an existing exception |
| UC5 Manage lecturer accounts | Manager | Create, edit, disable lecturers, assign rooms | Password change or room change revokes open sessions |
| UC6 Recover from an outage | System | Device buffers, replays after reconnect, receiver stores replayed samples at capture time | Replay never replaces live state |

## 2.5 Constraints and assumptions

- The device has mains power and 2.4 GHz Wi-Fi with internet access.
- The VPS has a public IPv4 address and a DNS name under the group's domain.
- Room sensor positions are not fixed for the whole trial period, which is a
  stated limitation of the presence data.
- One physical room only; additional rooms are simulated.

# 3. System design

## 3.1 Four-layer architecture

The architecture follows the four-layer model from the course, and each hop
names its transport and application protocol. The same diagram appears in
Appendix C with annotations about what was built versus reused.

```mermaid
flowchart LR
    subgraph L1["1. Device layer"]
        S["DHT22 · CO₂ UART"] --> E["ESP32 · thresholds · NVS · RAM buffer"]
        R["LD2420 OT2"] -->|GPIO32| E
        E -->|GPIO26| A["Fan relay"]
        E -->|GPIO25| AL["Alarm LED"]
        E -->|GPIO23| OL["Green occupancy LED"]
    end
    subgraph L2["2. Network layer"]
        W["Wi-Fi 2.4 GHz · LAN · Internet"]
    end
    subgraph L3["3. Server layer, Ubuntu VPS"]
        N["Nginx · TLS 443"]
        M["Mosquitto · MQTT"]
        P["Python backend · REST · receiver · scheduler"]
        D[("SQLite per room · accounts")]
        N <-->|"WSS → 127.0.0.1:18885"| M
        N <-->|"HTTP → 127.0.0.1:18081"| P
        M <-->|"MQTT → 127.0.0.1:18884"| P
        P <-->|"SQL"| D
    end
    subgraph L4["4. Application layer"]
        B["Dashboard web · manager · lecturer"]
    end
    E <-->|"MQTT over WSS /mqtt"| N
    E <-->|"Wi-Fi"| W
    W <--> N
    B <-->|"HTTPS · REST/JSON"| N
```

Hop table:

| Hop | Transport | Application protocol | Why |
|---|---|---|---|
| Device → server | Wi-Fi → Internet → TLS on 443 | MQTT 3.1.1 over WebSocket (WSS) | Standard client/door, single public port, works through the same Nginx entry point |
| Server internal | Loopback TCP | MQTT | Backend and broker stay on the same host, no public exposure |
| Dashboard → server | TLS on 443 | HTTPS REST/JSON | Browser-friendly, stateless request/response, simple caching headers |
| Device internal | GPIO and UART | Proprietary sensor frames | DHT22 one-wire, CO₂ UART 9600 8N1, radar digital output |
| Server internal storage | File I/O | SQL (SQLite) | Single-process backend, per-room files |

The installed radar reports a digital presence signal. The ESP32 drives
the green indicator locally and transmits a held presence flag. The backend
uses that flag for monitoring and history. A separate timer on the ESP32
selects the temperature thresholds. Automatic control combines temperature,
CO₂ and schedule requests. Manual commands take priority.

## 3.2 Hardware selection

Selection criteria were connectivity, GPIO/UART availability, power and cost
(Chapter 2.1). The team chose an ESP32 dev module for the four reasons the
course lists: Wi-Fi built in, enough pins for three sensors plus three outputs,
5 V/3.3 V power from the classroom, and a low unit price. The alternatives were
a Raspberry Pi Zero (more capable, but heavier power budget and slower boot
after outage) and an ESP8266 (cheaper, but fewer pins and no hardware
security features the team wanted for future TLS work).

| Sensor | Decisive spec | Why chosen | Alternative rejected |
|---|---|---|---|
| DHT22 | Range -40 to 80 °C, 0 to 100 percent RH, one-wire | Common, cheap, adequate resolution, single-pin wiring | BME280 (more expensive, needs I2C and extra pins) |
| MH-Z19 or C8 CO₂ module | 0 to 5,000 ppm, UART 9600 8N1, warm-up 180 s | Measures the quantity that actually drives the problem, not an approximation | VOC or eCO₂ sensors (indirect, uncalibrated for CO₂) |
| LD2420 mmWave radar | Digital presence output with hold timer | Detects presence without images, privacy friendly | PIR (false triggers) or camera (privacy risk) |
| Relay module | Opto-isolated, 5 V coil, active level configurable | Standard fan control, simple state model | Solid-state relay (more expensive for this load) |
| ESP32 dev module | Wi-Fi 2.4 GHz, 34 GPIO, 3.3 V logic, USB power | Fits all sensors, TLS capable, low cost | See alternatives above |

Full BOM with unit prices and quantities is in Appendix B.

## 3.3 Protocol and platform rationale

The team evaluated the candidates explicitly rather than defaulting to MQTT.

| Option | Verdict | Reason |
|---|---|---|
| MQTT QoS 1 over WSS | Chosen | At-least-once delivery fits telemetry deduplication via `sample_id`; QoS 2 would give exactly-once semantics but costs two extra round trips per message, and a unique-index dedup is cheaper; QoS 0 would lose messages during Wi-Fi hiccups |
| CoAP | Rejected | Device would need a matching server and a UDP path; the group already runs Nginx and TLS; MQTT client libraries on ESP32 are mature |
| AMQP | Rejected | Heavier than needed for 3 topics per room |
| HTTP polling from the device | Rejected | Polling every 5 s wastes connections and makes the device the master of the cycle; MQTT is broker-driven |
| MQTT over plain TCP | Rejected for the public hop | Credentials would cross the internet; WSS reuses the Nginx TLS entry point |
| MQTT over plain TCP on loopback | Chosen for the internal hop | Loopback traffic never leaves the host; TLS would complicate the internal configuration without a threat model |

Two MQTT semantics shaped the data model. QoS 1 is at least once, so the
device assigns every sample a `sample_id` (boot id plus sequence) and the
receiver uses a unique index to reject duplicates. PUBACK only tells the
sender that the broker received the message, so the device also treats the
ESP-IDF `MQTT_EVENT_PUBLISHED` as the broker-level confirmation and keeps a
retry timer for cases where the broker ACK is lost.

Lab 9 demonstrated ThingsBoard provisioning, telemetry and LED control.
For this submission we recommend keeping the existing backend. A platform
migration would require retesting room permissions, command outcomes,
delayed samples and schedule revisions. The team accepts responsibility
for operating these services and can revisit the choice if onboarding
devices across buildings becomes a major workload. The companion
[assignment and backend guide](report/Assignments_and_IoT_Backend.md) links all
nine labs to the implementation and explains this trade-off.

## 3.4 Edge versus cloud split

The design puts decision-making at the edge for the same reasons Chapter 3.4
argues: the device must keep acting while the network is down, and a 5 s loop
with three sensors is trivially cheap locally. The cloud keeps history, cross
room views and timetable scheduling, which need more memory and more state
than the ESP32 can hold. The split is explicit:

| Concern | Where | Why |
|---|---|---|
| Sensor reading, filtering, hysteresis, alarm | Device | Local and immediate, survives network loss |
| Schedule execution | Device | Loaded from NVS, runs without the server |
| Offline buffering | Device RAM, 1,024 samples | About 85 minutes of 5 s samples |
| History, retention, scheduling | Server | Needs durable storage and a richer model |
| Timetable editing, accounts | Server | Multi-user concern |

## 3.5 Data design

Storage is one SQLite file per room (`room.sqlite` for `room01`, `room-<id>.sqlite`
for any other room) plus `accounts.sqlite` for sessions and lecturer accounts.
Raw readings, including presence, expire after seven days. The revised
planner no longer creates or writes the old half-hour presence table.
During upgrades, legacy counts age out on a 28-day rolling basis as
readings arrive. The full schema and the index-to-query mapping are in Appendix E. The two
decisions that dominate the design are these:

- Time is stored as Unix seconds in UTC, and the receiver derives an
  `observed` time from `measured_at` and `sample_age_ms` for replayed samples
  so history stays aligned with when the measurement was actually taken.
- History queries are sampled to at most 600 points, which keeps chart payload
  size bounded and the browser responsive.

## 3.6 API design

The REST surface is small and role-aware. The full endpoint table is in
Appendix F. Design choices worth noting:

- Every query accepts a `room` parameter and the server re-checks access
  rather than trusting the client.
- Commands are queued and then delivered, so the API returns `202` with a
  command ID and the dashboard polls `/api/state` for the status.
- Mutations require a JSON body of at most 4,096 bytes and an `Origin` header
  matching the public origin on the VPS deployment.

## 3.7 Security design

The security design follows the lifecycle view from Chapter 4 and the
twelve-item checklist in Section 4.5.5. Appendix J records the evidence per
checklist item and Chapter 6.5 maps the result onto OWASP IoT Top 10, ETSI
EN 303 645 and NIST IR 8259A. This section explains the design itself: what
the system protects, against whom, and why the controls sit where they do.

### 3.7.1 Security goals and threat model

The system has four assets worth protecting. Occupancy history is personal
data. Fan control has a physical effect in a shared room, so an unauthorised
command is a safety as well as a security problem. Accounts and sessions
gate every action. The monitoring pipeline itself must stay available, or
the room loses its alarm and its history.

| Trust boundary | Adversary and action | Design response |
|---|---|---|
| Internet to Nginx | Unauthenticated API probing, credential stuffing, oversized bodies, login brute force | Only 80 and 443 are public; TLS 1.2/1.3; login rate limit at Nginx plus a backend limiter; 4 KiB body cap |
| Nginx to loopback services | Anything that bypasses the front door | Broker listeners and the backend bind to 127.0.0.1 only; Nginx is the single entry point |
| School Wi-Fi to device | Passive observer reading telemetry or credentials, or injecting broker frames | WSS with server certificate verification; per-device username and password; no plain-text hop to the internet |
| Device to backend | Compromised or counterfeit device publishing false data, writing another room's topics, or flooding | Per-device MQTT ACL; receiver revalidates topic, device ID and source; payload size and range checks; dedup by `sample_id` |
| User to API | A lecturer acting outside their assignment, or a stale command firing later | Authorisation rechecked per request; command carries ID, target and 5 s expiry; device ACKs applied or rejected |
| Operator to VPS | Misconfiguration exposing secrets or listeners | Write-once provisioning, root-owned files, systemd sandboxing, documented firewall task |

Three risks are accepted and stated rather than hidden: physical tamper with
the device enclosure, compromise of the VPS root account, and radio jamming.
None of them is addressed by application code, and Chapter 6.3 lists the
first two in the limitations table.

### 3.7.2 Controls by layer

| Layer | Control | Where implemented |
|---|---|---|
| Device | Wi-Fi and MQTT credentials live outside git in `wifi_config.h`; the fallback network credentials must be set as a pair or compilation fails | `wifi_config.example.h`, `wifi_profiles.h` |
| Device | `WiFi.persistent(false)` keeps credentials out of NVS flash | `wifi_profiles.h` |
| Device | TLS server verification pinned to `G11_MQTT_CA_CERT`; no verification-disabling call in the tree | `telemetry.h`, `clock_sync.h` |
| Device | Command checks: 32 hexadecimal ID, exact `target`, expiry inside `now` to `now + 15` s, valid clock required before anything applies | `telemetry.h::apply` |
| Device | Input validation of thresholds and schedule: ordering of ON and OFF pairs, vacant thresholds at or above occupied ones, vacancy wait 5 to 1800 s, at most 32 windows, integers below 2^53 | `telemetry.h::applyConfig`, `applySchedule` |
| Device | Fail-safe relay boot: the pin is parked at the OFF level before it becomes an output, so a reset cannot glitch the fan | `control.h::begin` |
| Transport | MQTT over WSS at `/mqtt`, HTTPS for the dashboard, TLS 1.2/1.3 with Let's Encrypt certificates and a renewal hook that reloads Nginx, no anonymous broker listener, `persistence false`, `retain_available false`, `max_packet_size 8192` | Nginx and Mosquitto configs |
| Server ingress | `client_max_body_size 4k`; login limit 10 requests per minute with `burst=10` and a JSON 429; `X-Real-IP` trusted only from loopback | `nginx-https.conf` |
| Application | Scrypt hashes (n=2^14, r=8, p=1), 32-byte session tokens stored only as SHA-256, session fingerprint binding role, rooms and password hash, 8 h lifetime, revocation on any account change, dummy hash for unknown users so timing does not reveal valid names | `access.py` |
| Application | Session cookie `HttpOnly` and `SameSite=Strict`, upgraded to `Secure` with the `__Host-` prefix on the VPS | `access.py::session_cookie` |
| Application | Origin check on every mutation, authorisation rechecked per request, and a capability check that returns 409 for dual-threshold config until the device reports `vacancy_seconds` | `server.py` |
| Data | Unique index on `(source, sample_id)`, replay stored at capture time and never replacing live state, 7-day retention deletion on every write, session expiry cleanup | `storage.py`, `receiver.py` |
| Operations | Dedicated non-login users, `UMask=0077`, `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `StateDirectory` mode 0700 | systemd units |
| Operations | Write-once provisioning under `umask 077`, secrets at `bootstrap.json` 0600, `site.json` 0640, passwd and ACL files 0400, automatic WSS listener rollback if the broker fails to restart | `provision.py`, `install.sh` |

### 3.7.3 Defense in depth

No single control is trusted alone. Each rule below is enforced at two or
more independent points, so one misconfiguration does not open the system.
The diagram shows the three inbound paths and the checkpoints each one must
pass; the table after it states the same controls in words.

```mermaid
flowchart LR
    subgraph P1["Telemetry up: untrusted device frame"]
        direction LR
        T1["Mosquitto ACL<br/>device writes own 3 topics"] --> T2["Receiver<br/>topic + device + source<br/>ranges, co2_status, profile"] --> T3[("SQLite<br/>unique source + sample_id<br/>replay at capture time")]
    end
    subgraph P2["Command down: expiry and target"]
        direction LR
        C1["Backend<br/>authz per room<br/>expires_at = now + 5 s"] --> C2["ESP32<br/>valid clock, window now to now + 15 s<br/>target and value checks"] --> C3["ACK applied or rejected<br/>one update per command"]
    end
    subgraph P3["Browser request: session and scope"]
        direction LR
        U1["Nginx<br/>TLS 1.2/1.3, login 10 per min<br/>body max 4k"] --> U2["Backend<br/>session + origin check<br/>room authorization"]
    end
```

| Rule | First enforcement | Second enforcement |
|---|---|---|
| Topic isolation | Mosquitto ACL: one device writes only its own telemetry and ACK, reads only its own command topic | Receiver revalidates topic against `device_id` and `source` from `site.json` before storing |
| Payload size | Nginx `client_max_body_size 4k` | Backend body limit 4,096 bytes; receiver drops envelopes over 32 KiB and payloads over 4 KiB |
| Login abuse | Nginx 10 requests per minute per IP, JSON 429 | Backend 15 failures per 60 s per IP and account |
| Command freshness | Server stamps `expires_at = now + 5` s and marks the row `timeout` without an ACK | Device requires a valid clock, rejects anything outside `now` to `now + 15` s, and updates only one pending, timed-out or failed row |
| Cross-site requests | `SameSite=Strict` cookie | Server compares the `Origin` header with the public origin on every mutation |
| Replay and stale data | Broker forbids retained messages | Receiver drops retained and stale frames; buffered replay lands at capture time and never becomes live state |
| Threshold configuration | `common.validate_config` checks ordering, ranges and the vacancy fields | Firmware revalidates in `applyConfig` and refuses to save on failure |
| Clock trust | SNTP plus HTTPS `Date` fallback | Device rejects every command with `Waiting for NTP` until the clock is valid, which also blocks expiry-window bypass |

### 3.7.4 Input validation surface

The receiver treats every inbound frame as hostile. A frame is stored only
if all of the following hold; otherwise it is dropped with a log line and
the receiver keeps running.

- Envelope is a JSON object on a `g11/<room>/telemetry` or `/ack` topic with
  a matching room, and the payload is at most 4 KiB.
- `device_id` and `source` match the room configuration.
- Temperature, humidity and CO₂ are numbers inside -40 to 80 °C, 0 to 100
  percent and 0 to 5000 ppm, or null.
- `occupied` and `sensor_error` are booleans; on hardware, `co2_status` is
  one of `ok`, `warmup`, `uart_error`, `out_of_range` and `ok` exactly when
  `co2` is not null.
- Control state, when present, is a valid mode, fan boolean, alarm boolean
  and config; config passes the threshold, alarm and vacancy rules.
- New profile fields, when present, are valid: `profile` is `occupied` or
  `vacant`, `fan_reason` is one of `idle`, `temperature`, `co2`,
  `schedule`, `manual`, and `vacancy_remaining_s` is an integer from 0 to
  1800.
- `sample_id` is 1 to 64 characters, `schedule_revision` is below 2^53,
  `measured_at` is a plausible epoch, and buffered samples carry an age
  below 7 days.

The device applies the same discipline to inbound commands before acting:
it parses with cJSON, ignores an invalid ID or mismatched target, and
validates the value domain for each command type. The server mirrors the
capability check so a manager cannot send dual-threshold config to a device
that has not advertised support.

### 3.7.5 Secrets and credentials

- `firmware/sensor_console/wifi_config.h` and generated `ota_config.h` stay outside
  Git. The device and private build artifacts contain Wi-Fi, MQTT and
  firmware download credentials. Protect signed packages like credentials.
  The operator keeps the ECDSA signing key off the VPS. The download service
  checks a device-specific bearer token against a SHA-256 digest.
- On the VPS, `provision.py` creates `bootstrap.json` (root 0600,
  write-once), `site.json` (root:iot-g11 0640) and the Mosquitto passwd and
  ACL files (0400). Re-running `stage` never regenerates them.
- Nothing in the repository is a credential. The demo accounts published in
  `README.md` exist only for the local demo and are never deployed.
- Session tokens are 32 random bytes, sent as a cookie and stored only as a
  SHA-256 hash, so a database leak does not expose live sessions.

### 3.7.6 Residual gaps

The signed OTA path still needs a controlled rollback drill. Other gaps include no
mutual TLS on the device hop, no admin-action audit log, and no formal legal
basis statement for occupancy data. Appendix J records the state and the
remaining work for each item, and Chapter 7.3 puts rollback testing, mTLS and the
audit log on the roadmap.

## 3.8 Deployment design

The VPS deployment is a two-phase script: `stage` installs everything with
HTTP-only Nginx and an ACME webroot, and `publish` obtains the certificate,
enables the WSS listener and installs the HTTPS vhost. A thin wrapper,
`deploy/ubuntu/bootstrap.sh`, chains the two phases so a fresh VPS is
rebuilt with one command (`sudo bash deploy/ubuntu/bootstrap.sh`), which is
the wording the marking rubric uses; the wrapper also degrades safely to the
staged HTTP-only state when `publish` cannot reach Let's Encrypt yet. The
design keeps only ports 80 and 443 public; the broker listeners and the
backend bind to loopback. Full details are in Appendix K. The team justified
the scripted install instead of Docker Compose: the VPS is already managed
with `apt`, systemd and Nginx, the script pins those versions rather than
adding an image layer, and the deployment is reproducible from a fresh
Ubuntu instance without an image registry. A Compose file remains future
work if the system is handed to an operator who prefers containers.

# 4. Implementation

## 4.1 Firmware (ESP32)

Source: `firmware/sensor_console/sensor_console.ino` plus `control.h`,
`telemetry.h` and `clock_sync.h`. The sketch is a single loop that never
blocks on network I/O, which keeps the 5 s sampling cycle accurate even when
the MQTT client is reconnecting.

Key implementation points:

- Sampling: `DHT.readTemperature` and `readHumidity` are called every 5 s. The
  CO₂ module is read once per cycle with a 1.5 s timeout; the firmware
  auto-detects the MH-Z19 request/response frame and the C8 broadcast frame by
  header bytes and checksum, and discards queued C8 frames so the sample is
  always current.
- Warm-up: the first 180 s after boot report `co2_status: warmup` with
  `co2: null`, because NDIR modules need to reach thermal stability.
- Presence. The [main loop](firmware/sensor_console/sensor_console.ino#L118)
  reads LD2420 OT2 on GPIO32 on the installed sample (default GPIO33).
  GPIO23 stays high while OT2 is high. After detection drops, the LED starts
  a dark half-cycle and toggles every 500 ms during the three-second hold.
  A new detection immediately restores steady light. If the hold expires,
  the LED goes dark and `occupied` becomes false. The five-second telemetry
  interval can miss an entire hold cycle.
- Control. Temperature and CO₂ latch independently. A missing input preserves
  only its own request. The occupied temperature profile applies at startup
  and on detection. The vacant profile applies after 120 s without OT2 HIGH
  by default. A manager can choose 5 to 1800 seconds. Factory ON/OFF pairs
  are 30/28 °C and 35/33 °C. Upgrades preserve the stored occupied pair.
  The two profiles share CO₂ limits (default 1,000/800 ppm). A saved window
  can also request the fan. Only the manual request applies in manual mode.
  The alarm operates separately. See the [controller guide](report/Occupancy_and_Ventilation.md).
- Commands: a FreeRTOS queue of size 4 holds incoming command JSON. Each
  command is parsed with cJSON. The ESP32 ignores an invalid ID or a
  mismatched target. For a valid ID and target it returns an application ACK
  with the result. The server issues a five-second expiry. The firmware
  checks that the clock is valid and rejects expired timestamps or timestamps
  more than 15 seconds ahead of its clock.
- Telemetry: samples are queued in a 1,024-entry ring. On connection the
  client prefers the freshest sample, then replays the oldest. Buffered
  samples carry `measured_at` and `sample_age_ms` and are marked
  `buffered: true`. Samples older than 7 days are dropped. QoS 1 with a
  20 s retry timer.
- Clock: SNTP starts on IP acquisition. If the SNTP server is unreachable and
  the deployment sets `G11_CLOCK_HTTPS_URL` plus a CA certificate, the
  firmware reads the HTTPS `Date` header as a fallback source.
- Signed updates ([ota.h](firmware/sensor_console/ota.h)): from 60 s after
  boot and then every 5 minutes while MQTT is connected, the device requests
  `GET /api/firmware/<device>` over HTTPS with its per-device Bearer token
  and an `X-G11-Release` floor. It verifies the ECDSA P-256 signature over
  the release header before writing the inactive slot, verifies the streamed
  SHA-256 digest, records the attempted version in NVS so a rolled-back
  release cannot loop, and boots the new slot. The build requires a
  rollback-enabled bootloader. During the trial boot it reports
  `ota_trial: true`, confirms the slot only after 30 s with MQTT
  connectivity and a telemetry PUBACK, and calls
  `mark_app_invalid_rollback_and_reboot` if 180 s pass without
  confirmation. Live telemetry carries `firmware_version`, `ota_trial` and,
  from release 4, `wifi_profile`. HTTP 200 alone proves nothing; only
  `ota_trial: false` on a later sample confirms an installation.

## 4.2 Backend

Source: `backend/server.py`, `backend/receiver.py`, `backend/storage.py`,
`backend/planning.py`, `backend/scheduler.py`, `backend/commands.py`,
`backend/access.py`, plus `common.py`. The backend is a single Python process
that starts a receiver thread, a scheduler thread and an HTTP server bound to
loopback.

- Receiver: subscribes to `g11/+/telemetry` and `g11/+/ack` over MQTT. Every
  frame is validated for size (at most 4 KiB), measurement ranges, the
  topic/device/source triple against the room configuration, and timing. A
  replayed sample must carry a valid `sample_id`, `sample_age_ms` within the
  7-day limit, and a `measured_at` no later than the receive time plus a
  10 s clock allowance.
- Storage: SQLite in WAL mode. Retention deletion runs on every insert by
  removing rows older than 7 days. The unique index
  `readings(source, sample_id)` rejects duplicates. The `latest` query picks
  the newest live (non-buffered) sample.
- Planning reads classes in the next 24 hours. The lead is 15 minutes
  above either occupied ON threshold, 10 minutes above either OFF threshold
  otherwise, and 5 minutes in the remaining cases. Recurring occupancy
  estimates were retired on 24 December. The `predictions` API field name
  remains for compatibility and now contains timetable entries only.
- Scheduler: every 2 s per room, computes windows, merges overlapping
  intervals, and sends a schedule command with a revision larger than what
  the device reported. It skips the send when the device already reported the
  same revision, or when a previous command is still pending.
- Commands: `queue_command` writes a pending row, `deliver` publishes it and
  marks `send_failed` on broker failure, and the ACK path updates the row.
  The API exposes the last 10 commands.
- Firmware distribution ([firmware.py](backend/firmware.py)): one
  read-only endpoint, `GET /api/firmware/<device>`. The request must carry a
  `Bearer` token whose SHA-256 matches a stored hash, compared with
  `hmac.compare_digest`, and the device ID must belong to a configured
  hardware room. The endpoint returns 204 when the reported release is
  current, otherwise streams one staged package from
  `/etc/iot-g11/firmware`. The signing key, download token and package stay
  on the release workstation and the VPS; only the token hash reaches the
  server.
- Access: scrypt password hashes, SQLite sessions with a fingerprint derived
  from role, rooms and password hash, so an account change invalidates open
  sessions. Rate limiting is in-process and the Nginx layer adds a second
  limit.

## 4.3 Dashboard

Source: `web/index.html`, `web/app.js`, `web/style.css`. Pure HTML, CSS and
JavaScript, in Vietnamese. The dashboard groups the room workflow into four views.

- **Overview** shows readings, presence, alerts, fan controls and command
  results. Updated firmware reports the active temperature pair through
  `profile` and `config`, the remaining vacancy delay and one primary fan
  reason. Older devices retain the single-profile interface.
- **History** loads charts on demand with 1, 6, 24 and 168 hour ranges.
- **Schedule** shows timetable windows and lets managers edit classes and
  restore existing exceptions. Custom windows and cancellation remain available
  through the manager API for compatibility.
- **Settings** groups thresholds, account management and a collapsed test
  section for simulated rooms. Only managers have access.

## 4.4 Deployment artifacts

Source: `deploy/ubuntu/`. The install script, systemd units, Nginx configs,
Mosquitto configs, provisioning script and certificate renewal hook are all
committed. The provisioning script creates bootstrap and site secrets with
`umask 077`, write-once semantics, and keeps device credentials in
`bootstrap.json` which is root-readable only. The full runbook is in
Appendix K.

## 4.5 Key sequence diagrams

Telemetry with buffering and deduplication:

```mermaid
sequenceDiagram
    participant ESP as ESP32
    participant Broker as Mosquitto
    participant Rx as Receiver
    participant DB as SQLite
    participant UI as Dashboard
    ESP->>Broker: telemetry (sample_id, measured_at)
    Broker->>Rx: MQTT QoS 1 frame
    Rx->>Rx: validate size, ranges, topic/device/source
    Rx->>DB: INSERT ... ON CONFLICT DO NOTHING
    alt duplicate sample_id
        DB-->>Rx: 0 rows inserted
        Rx-->>Broker: nothing stored
    else new sample
        DB-->>Rx: 1 row inserted
        Rx->>UI: cache updated, /api/state shows new reading
    end
    Note over ESP,Broker: Wi-Fi outage: samples queue in RAM (max 1024)
    ESP->>Broker: buffered sample (measured_at, sample_age_ms)
    Rx->>DB: stored at observed capture time, not used for live state
```

Command with expiry and ACK:

```mermaid
sequenceDiagram
    participant UI as Dashboard
    participant API as Backend
    participant Broker as Mosquitto
    participant ESP as ESP32
    UI->>API: POST /api/commands (mode, fan, ...)
    API->>API: authz, validate, queue pending row
    API->>Broker: publish g11/<room>/command (id, target, expires_at)
    API-->>UI: 202 {id, status pending}
    Broker->>ESP: command
    ESP->>ESP: target check, expiry check, apply
    ESP->>Broker: ack {id, status applied}
    Broker->>API: ack frame
    API->>API: update command row
    UI->>API: GET /api/state (polls)
    API-->>UI: command status applied
```

The [scheduler](backend/scheduler.py#L24) checks the latest schedule command
and the revision reported by the device. A pending command defers publication.
For unchanged windows, it also allows time for telemetry to catch up after an
ACK and limits retries after failure. The [ACK](firmware/sensor_console/telemetry.h#L284)
identifies the command. [Telemetry](firmware/sensor_console/telemetry.h#L328)
carries the schedule revision.

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant DB as SQLite
    participant B as Broker
    participant ESP as ESP32
    participant R as Receiver
    S->>DB: Read classes, last command and latest telemetry
    S->>S: Compute and merge fan windows
    alt Command pending
        Note over S: Wait for the result
    else Update required and retry allowed
        S->>DB: Queue command with increasing revision
        S->>B: Publish schedule
        B->>ESP: Deliver command
        ESP->>ESP: Validate and save to NVS if accepted
        ESP->>B: ACK with command ID and status
        B->>R: Forward ACK
        R->>DB: Update command result
        ESP->>B: Telemetry with schedule_revision
        B->>R: Forward telemetry
        R->>DB: Store reported revision with the reading
    else Schedule already current or within grace period
        Note over S: Skip this cycle
    end
```

## 4.6 Representative code excerpts

The [ESP32 controller](firmware/sensor_console/control.h#L111) tracks
temperature and CO₂ demand independently. Each flag keeps its previous value
between thresholds or while its reading is invalid. Vacancy changes only the
temperature thresholds. The simulator uses [FanController](common.py#L57).
The older single-flag function `automatic()` remains a simulation baseline.

```cpp
  if (isfinite(temperature)) {
    if (temperature > (vacant ? config.vacantOn : config.tempOn)) thermalDemand = true;
    else if (temperature < (vacant ? config.vacantOff : config.tempOff)) thermalDemand = false;
  }
  if (co2 >= 0) {
    if (co2 > config.co2On) co2Demand = true;
    else if (co2 < config.co2Off) co2Demand = false;
  }
  // Schedule evaluation omitted.
  fan = manualMode ? manualFan : thermalDemand || co2Demand || scheduled;
  digitalWrite(RELAY_PIN, fan ? RELAY_ON : RELAY_OFF);
```

Deduplication at the storage layer (source `backend/storage.py`):

```sql
CREATE UNIQUE INDEX IF NOT EXISTS reading_sample ON readings(
    json_extract(payload, '$.source'), json_extract(payload, '$.sample_id')
) WHERE json_extract(payload, '$.sample_id') IS NOT NULL;
```

Receiver validation of the topic/device/source triple (source
`backend/receiver.py`):

```python
if (not isinstance(payload, dict) or payload.get('device_id') != room.device_id
        or payload.get('source') != room.source):
    raise ValueError('Device does not match its room and source')
```

Command expiry and target check on the device (source
`firmware/sensor_console/telemetry.h`):

```cpp
const int64_t now = control::clockTime();
if (!now) return "Waiting for NTP";
if (!number(cJSON_GetObjectItemCaseSensitive(command, "expires_at"), now, now + 15, expires)) {
    return "Command expired or clock out of sync";
}
```

# 5. Testing and results

## 5.1 Test plan

The test plan has three levels, matching the course guidance for a clear test
plan and reproducible results.

| Level | What is tested | How | Evidence |
|---|---|---|---|
| Unit | Threshold and hysteresis rules, timetable, scrypt and session logic | Python unittest, isolated inputs | `tests/test_project.py`, `tests/test_access.py` |
| Integration | Receiver validation, deduplication, replay timing, end-to-end HTTP flows, schedule sync | Python unittest with in-process broker commands and temporary SQLite | `tests/test_receiver.py`, `tests/test_project.py` |
| Adverse and field | Latency on real hardware and browser, offline detection, malformed payloads, 7-day load, broker outage | Scripts in `evaluation/`, results in `evaluation/results/` | Files listed below |

The full unit plus integration suite passes on this machine:

```sh
python3 -m unittest discover -s tests -v
```

The original run passed 17 tests in 81.974 s. On 25 December the suite
passed 25 tests in 82.282 s, including host tests for C++ profile selection
and settings migration, Wi-Fi fallback profile switching, and the signed OTA
package and download endpoint. The browser
test separately exercised heat-only arrival and vacancy in the simulator.

The [post-upload live sample](evaluation/results/occupancy-profile-20261224.json)
records five room01 readings in automatic mode during CO₂ warm-up. The node
reported the occupied profile and an idle relay. The operator's stored
26/24 °C pair survived the upgrade. The vacant pair was 35/33 °C with a
120-second timer. These observations confirm configuration and connectivity.
The physical vacancy transition and airflow remain unverified.

## 5.2 Unit and integration results

| Test | What it proves |
|---|---|
| `test_hysteresis_and_missing_sensor` | Reproduces the retired single-latch benchmark baseline |
| `test_control_and_upgrade` | Checks C++ profile changes, manual priority, schedule execution and legacy NVS migration using hardware stubs |
| `test_occupancy_profiles` | Checks Python demand hysteresis, vacancy timing, re-entry and configuration validation |
| `test_bad_threshold` | Invalid threshold pairs are rejected (`temp_off >= temp_on`, `co2_off >= co2_on`) |
| `test_manager_scope_across_buildings` | Managers see all rooms in their buildings, lecturers only their assigned rooms |
| `test_prediction_and_hysteresis_with_independent_input` | Legacy counts cannot generate windows without a class. The timetable and cancellation still control windows. |
| `test_managed_account_http` | Lecturer account creation, editing, disabling, and session revocation through HTTP |
| `test_full_flow` | End-to-end: scenario command, threshold behaviour, manual mode, sensor error, invalid config, config sync, history queries with bad ranges, offline and recovery |
| `test_permissions_and_room_isolation` | Anonymous requests get 401, lecturer cannot touch another room, config requires manager, logout invalidates the session |
| `test_schedule_edit_execute_cancel_restore_and_delete` | Timetable edit triggers a schedule command; cancel, restore, custom window and delete all change the device schedule |
| `test_persists_multiline_telemetry_once_and_reads_it_after_reopen` | Storage survives restart and keeps WAL consistency |
| `test_filters_invalid_retained_and_stale_samples` | Retained and stale frames are dropped |
| `test_skips_oversized_envelope_and_continues` | Oversized envelopes are skipped without killing the receiver |
| `test_replay_uses_capture_time_without_replacing_live_state` | Replayed samples land at capture time and do not overwrite the live reading |
| `test_queued_delivery_uses_device_time_and_rejects_invalid_timing` | `sample_age_ms` is validated and inconsistent timing is rejected |
| `test_ack_updates_only_matching_command_once` | An ACK updates exactly one matching command |
| `test_reopens_legacy_database_and_limits_history_points` | Legacy databases migrate and history stays capped at 600 points |
| `test_occupancy_history_preserves_hidden_transitions_and_gaps` | Presence history does not invent transitions during gaps |
| `test_sessions_persist_and_are_revoked_by_account_changes` | Sessions survive restart and are revoked on account change |

## 5.3 Hardware benchmark results

All numbers below come from a real ESP32 in a room, a real VPS over HTTPS/WSS
and a Firefox browser, measured with `evaluation/check_hardware_browser.mjs`.
The raw rows are in `evaluation/results/benchmark-cuoi-ky.csv` and the source
JSON files cited per requirement.

The browser test used the following measurement rules:

- **Display latency.** Firefox watched the dashboard update and checked that the visible temperature matched the new sample. A trial series required 20 consecutive sequence numbers from one boot, valid capture and receipt timestamps, and a reported sample age of at most 1.5 s. For each sample the test subtracted the ESP32 capture time from the browser update time, corrected for clock offset. To estimate that offset it made five state requests and used the server time minus the browser midpoint for the request with the shortest round trip.
- **Fan command latency.** The test recorded the original mode and fan state, selected manual mode, and sent ten alternating fan commands. It timed each dashboard click until the application ACK appeared, then checked for a new sample ID reporting the requested fan state. The 5 s threshold applies to the click-to-ACK interval. The script checked telemetry separately and restored the original operating mode.
- **Offline detection.** Firefox observed one transition to offline and the subsequent return to online. The test subtracted the VPS receipt time of the last sample from the clock-corrected time when the offline label appeared. Recovery was timed between the two visible status changes.

### NFR1: display latency (20 trials)

| Metric | Result |
|---|---|
| Trials within the 10 s target | 20/20 (`displayed_in_target`) |
| Capture to VPS (median / P95 / max) | 1.258 s / 1.901 s / 1.903 s |
| Capture to DOM (median / P95 / max) | 2.232 s / 2.262 s / 2.262 s |
| VPS to DOM (median / P95 / max) | 0.762 s / 1.008 s / 1.009 s |
| Min capture to DOM | 1.232 s |

Source: `evaluation/results/do-tre-hien-thi-thiet-bi-that.json` (started
2026-12-16T14:00:23Z) and the NFR1 rows of
`evaluation/results/benchmark-cuoi-ky.csv`. The chart `benchmark-cuoi-ky.png`
visualises the same rows.

### NFR2: fan command ACK (10 trials)

| Metric                                      | Result                      |
| ------------------------------------------- | --------------------------- |
| Commands applied                            | 10/10                       |
| Command latency (median / P95 / max)        | 1.448 s / 2.396 s / 2.396 s |
| Command latency (min)                       | 1.418 s                     |
| Fresh telemetry matched the requested state | 10/10                       |
| ACK to telemetry observation (max)          | 4.075 s                     |

Source: `evaluation/results/do-tre-quat-muc-h.json` (started
2026-12-16T16:03:03Z) and the NFR2 rows of
`evaluation/results/benchmark-cuoi-ky.csv`. The five-second deadline ends when the dashboard displays the ACK.
All ten commands also produced matching fresh telemetry. Adding `seconds`
and `ack_to_telemetry_observed_s` per trial gives an approximate click-to-
confirmation time. Eight trials finished within five seconds. Trials 2 and 10
took 5.522 and 5.526 s. These are observations of the device-reported state,
not independent measurements of fan rotation or airflow.

### NFR3: offline detection

| Metric | Result |
|---|---|
| Time from last received sample to offline shown | 14.973 s |
| Time from offline shown to online again | 20.039 s |

Source: `evaluation/results/do-tre-offline-thiet-bi-that.json`. The single hardware transition was 27 ms inside the original target.
The local simulation exceeded it at 15.5294 s (`do-tre-demo-local.json`).
The backend uses a 15 s freshness threshold. The dashboard polls once per
second and sets a local expiry timer from server timestamps. Browser scheduling
and clock differences can affect the displayed transition. For a future test,
record backend expiry and browser display separately, with a proposed 16 s
display budget. The original benchmark retains its 15 s criterion.

## 5.4 Field data profile

`evaluation/results/do-that-vps.json` profiles a live run against the VPS
(`data_origin: measured`).

| Metric | Value |
|---|---|
| First and last sample | 2026-12-12T18:01:13+07:00 to 2026-12-15T06:22:26+07:00 |
| Span | 60.35 h with gaps |
| Samples | 35,107 |
| Samples with all three measurements valid | 34,455 (98.14 percent) |
| Backfilled samples | 10,651 |
| Boots | 7 |
| Expected sequence received | 33,476 / 35,189 (95.13 percent) |
| Capture gaps over 15 s | 342 |
| Live receipt gaps over 15 s | 1,467 |
| Sensor error samples | 200 |
| CO₂ statuses | warmup 454, ok 34,468, uart_error 185 |
| CO₂ above 1,000 ppm | 3,489 (10.12 percent of valid CO₂ readings) |
| Temperature below 0 °C | 1 (single -12.3 °C outlier) |
| Presence detected | 35,106 of 35,107 |
| Capture to SQLite latency (median / P95) | 1.356 s / 3.34 s |

Commands observed in the same window: 1 `fan` applied, 1 `mode` applied,
1 `schedule` applied, 6 `schedule` pending, and 210 `schedule` rejected with
the reason `Waiting for NTP`. That rejection count is the clearest single
lesson in this report: before the device clock is valid, every schedule
command is wasted. The fix (Chapter 6 lessons) is to hold schedule delivery
until the clock is ready.

The chart `evaluation/results/do-that-theo-gio.png` shows the hourly field
profile.

A separate read-only check on 21 December found 45 h 12 min 55 s of live
receipts from one ESP32 boot. Appendix I.2 gives the selection rule, query
and result for this later window.

## 5.5 Simulation comparison

The team ran simulations to answer questions the hardware cannot answer in a
semester: what happens with many class sizes, and how does pre-ventilation
compare with threshold-only control. All synthetic numbers below are labelled
`data_origin: synthetic` in the source files.

### Archived presence comparison (synthetic, 8 weeks, 336 slots)

| Method | Accuracy | Precision | Recall | F1 |
|---|---|---|---|---|
| Timetable only | 0.9256 | 0.8077 | 0.8630 | 0.8344 |
| Timetable + history | 0.9494 | 0.8256 | 0.9726 | 0.8931 |

Source: `evaluation/results/du-doan-hien-dien-kiem-tra.csv`. The retired
history model improved simulated recall at a small precision cost. These
numbers do not establish classroom prediction accuracy. The current planner
uses only the timetable. The original ventilation and outage studies below
also predate dual profiles and cannot establish their energy benefit.

### Storage load (synthetic 7 days)

| Metric | Result |
|---|---|
| Records | 120,960 |
| Step | 5 s |
| Batch insert | 0.764 s |
| Chart points returned | 600 |
| History query times | 295.01, 291.89, 294.68, 291.29, 297.92 ms |
| Median | 294.68 ms |
| Database size | 34,041,856 bytes |

Source: `evaluation/results/ket-qua-chay.json` (`storage` block) and
`tai-sqlite-7-ngay.csv.gz`.

### Offline 10 minutes (synthetic model)

| Metric | Result |
|---|---|
| Seconds offline | 600 |
| Max queued samples | 120 |
| Replayed samples | 120 |

Source: `evaluation/results/ket-qua-chay.json` (`offline` block) and
`evaluation/results/kich-ban-offline-10-phut.csv`. The model keeps the saved
windows and thresholds active during the outage, matching the firmware
behaviour. The team did not run a 10-minute offline test on real hardware, so
this remains a model result.

### Ventilation trials (synthetic, 120 trials)

The model calibrated its CO₂ dynamics from the measured field profile
(`temp_center_c` 25.4, `rh_center_pct` 71.8, `co2_p50` 656, `co2_p95` 1566,
noise and missing-probability from the real adjacent-delta statistics), then
compared threshold-only control with threshold plus pre-ventilation across
4 scenarios (recirculation, low, medium, high exchange), 3 class sizes
(20, 35, 50) and 5 seeds.

| Scenario | Trials where proactive improved entry CO₂ | Median entry CO₂ change | Median fan runtime change | Median empty-fan runtime change |
|---|---|---|---|---|
| Recirculation | 0/15 | no change | 0 | 0 |
| Low exchange | 9/15 | -53.6 ppm | +6.8 min | +7.0 min |
| Medium exchange | 12/15 | -133.4 ppm | +8.4 min | +11.0 min |
| High exchange | 12/15 | -200.6 ppm | +9.8 min | +15.0 min |

Source: `evaluation/results/ket-qua-thong-gio.csv` and
`mo-phong-thong-gio.csv.gz`. The comparison chart is
`evaluation/results/mo-phong-so-sanh.png`. The 120 runs form 60 matched pairs. When switching the fan on did
not increase outdoor air exchange, neither policy improved entry CO₂ relative
to the other. In the three outdoor-air scenarios the median additional fan
runtime ranged from 6.8 to 9.8 minutes. These results quantify a modelled
trade-off. A room trial needs measured airflow and comparable occupancy.

## 5.6 Adverse scenarios

| Scenario | Evidence type | Result or remaining check |
|---|---|---|
| Network loss for 10 minutes | Synthetic model | 120 samples queued and replayed in `kich-ban-offline-10-phut.csv` |
| Broker outage for 27 s | Hardware test recorded in the project log | Four samples replayed after reconnect. See Appendix H and the historical NFR5 note in `evaluation/render_report.py`. NFR5 in this report refers to room isolation. |
| Malformed messages | Receiver tests | Run `python3 -m unittest discover -s tests -p test_receiver.py` to check validation and subsequent processing. |
| Seven-day database workload | SQLite benchmark with synthetic rows | 120,960 records, batch insert 0.764 s, median history query 294.68 ms. This measures database capacity. |

Two system tests remain open. During a backend restart, record local fan
state, missed samples and recovery time, then compare the restored schedule
revision with the device. For a traffic spike, increase the simulated publish
rate in steps and record offered load, delivered samples, duplicates and
display latency at each step. The broker outage and database batch insert
do not establish the results of these tests.

## 5.7 Circuit and lab verification

`evaluation/results/ket-qua-kiem-tra-mach-cuoi-ky.json` records a guided
circuit test on the physical sample.

| Item | Result |
|---|---|
| Guided relay on | 1.925 s |
| Guided relay off | 1.370 s |
| Relay trigger level | HIGH |
| Relay contact type | NO |
| Guided high-level on | 2.073 s |
| Guided high-level off | 2.004 s |
| Radar gate | 1 |
| Radar hold | 15 s |
| Tests passed | 16 |

A physical observer confirmed in that session that the fan spins when the
API sends On and stops when it sends Off. The blade start time was not
measured with a stopwatch, which is stated here as a measurement gap.

The green occupancy indicator was added after this benchmark. The recorded
gate and hold describe that earlier test. They do not establish the current
radar configuration, detection radius or seated-occupant reliability. See
[the hardware test protocol](report/Occupancy_and_Ventilation.md#4-hardware-test-protocol)
for the pending measurements.

## 5.8 What failed and how it was diagnosed

A short list of the most instructive faults, with the full log in Appendix H.

1. Schedule commands rejected with `Waiting for NTP` before the device clock
   was valid. Diagnosed from the `command_rejections` field in
   `do-that-vps.json`. Fix: the firmware returns `Waiting for NTP` and the
   scheduler treats a rejected schedule as non-terminal, so it retries. The
   remaining improvement is to delay the first schedule delivery until the
   clock is valid.
2. CO₂ warm-up and UART errors. The 454 warm-up and 185 `uart_error` samples
   in the field profile are not data corruption, they are the sensor states
   the design chose to expose rather than hide.
3. One temperature outlier of -12.3 °C. The DHT22 occasionally reports an
   invalid frame; the receiver's range check (-40 to 80) accepted it, so it
   passed into history. The fix is a tighter plausibility check for a
   classroom, or cross-checking with the neighbouring samples.
4. Relay polarity mismatch on the real sample. The default firmware assumes
   an active-low relay. The real module was active-high, so
   `G11_RELAY_ACTIVE_HIGH 1` was needed. Diagnosed by watching the LED and
   fan with the serial monitor.
5. Presence pin mismatch. The sample wired the radar to GPIO32 while the
   firmware default is GPIO33. Fixed by `G11_PRESENCE_PIN 32` in
   `wifi_config.h` on that sample.
6. Local demo offline detection at 15.5294 s. Slightly above the 15 s target
   because the dashboard polls every 1 s. Accepted for the local demo; the
   hardware benchmark met the target.

## 5.9 Signed OTA trials on hardware (24 to 25 December 2026)

The first USB bootstrap installed release 1. Releases 3 and 4 were then
installed over the air from the VPS through the signed update path described
in section 4.1 and Appendix J.8. The record
(`evaluation/results/ota-20261225.json`, `data_origin: hardware`) lists the
first live sample per observed version and trial state:

| Observed at (UTC) | `firmware_version` | `ota_trial` | `wifi_profile` | Reading |
|---|---:|---|---|---|
| 2026-12-24 20:29:03 | 1 | null | null | USB bootstrap, fields absent from this release |
| 2026-12-24 20:34:39 | 3 | true | null | New slot booting in the pending-verify window |
| 2026-12-24 20:34:51 | 3 | false | null | Trial confirmed: MQTT connectivity plus a telemetry PUBACK |
| 2026-12-24 20:37:37 | 4 | true | 1 | Second signed update; `wifi_profile` reporting starts here |
| 2026-12-24 20:38:02 | 4 | false | 1 | Trial confirmed again |

The room stayed in automatic mode and the reported `schedule_revision` did
not change across either update, so the trial window did not disturb the
stored schedule. Package generation and download are covered by
`tests/test_ota.py`; the signing key and token never leave the release
workstation, and only the token hash reaches the VPS.

Stated honestly: the rollback path (a trial boot that fails and rolls back
automatically) is implemented and exercised by the bootloader contract, but
the team has not yet run a controlled drill that forces a failing trial and
records the return to the previous release. Release 2 was attempted during
testing and never appeared in live telemetry; a serial reset happened in the
same window, so that attempt cannot serve as evidence either way. Secure
Boot and flash encryption remain disabled, so the signature check is
application-level, not hardware-rooted.

# 6. Evaluation

## 6.1 Objectives versus achieved

| Objective                                              | Target                                        | Achieved                                                                | Evidence                                                                            |
| ------------------------------------------------------ | --------------------------------------------- | ----------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| Measure temperature, humidity, CO₂, presence every 5 s | 5 s cycle, errors reported as `co2_status`    | Met                                                                     | `do-that-vps.json` field profile, `co2_statuses`                                    |
| Local control survives network loss                    | Thresholds and schedule execute offline       | Met (model and short hardware outage)                                   | `kich-ban-offline-10-phut.csv`, 27 s broker replay                                  |
| Remote control safe                                    | ID, target, 5 s expiry, ACK                   | Met                                                                     | `telemetry.h`, `receiver.py`, NFR2 results                                          |
| NFR4 History bounded                                   | 7 days, 600 points                            | Met                                                                     | `storage.py`, `test_reopens_legacy_database_and_limits_history_points`              |
| Vacancy profiles                                       | Timer and independent requests                | Verified in host and browser tests. Physical coverage pending.          | `tests/test_firmware_control.py`, `evaluation/check_dashboard.py`                   |
| Pre-ventilation                                        | 5/10/15 min lead                              | Met on synthetic data                                                   | `ket-qua-thong-gio.csv`                                                             |
| NFR1 display latency                                   | 10 s                                          | Met (20/20)                                                             | `benchmark-cuoi-ky.csv`                                                             |
| NFR2a command ACK                                      | 5 s                                           | Met (10/10)                                                             | `benchmark-cuoi-ky.csv`                                                             |
| NFR2b fresh fan state                                  | Match within the observation window           | Met (10/10)                                                             | `do-tre-quat-muc-h.json`                                                            |
| NFR5 room isolation                                    | Deny unassigned rooms                         | Passed HTTP test                                                        | `test_permissions_and_room_isolation`                                               |
| NFR3 offline detection                                 | 15 s                                          | Hardware 14.973 s (one transition), simulator 15.5294 s (miss)          | `do-tre-offline-thiet-bi-that.json`                                                 |
| Public deployment                                      | HTTPS, WSS, authenticated broker              | Met                                                                     | `deploy/ubuntu/`, README runbook                                                    |
| Signed OTA                                             | Signed package, rollback on failed trial boot | Met on hardware for releases 3 and 4; controlled rollback drill pending | `evaluation/results/ota-20261225.json`, Appendix J.8, section 5.9                   |
| 7-day trial                                            | Continuous live run                           | Not met                                                                 | 45 h 12 min 55 s of continuous live delivery verified on 21 December (Appendix I.2) |

## 6.2 Strengths

- The four-layer architecture is explicit and every hop names its protocol.
- The device keeps acting when the network is down, which is the behaviour
  that distinguishes an IoT product from a remote-controlled demo.
- The command model is safe by construction: an expired or misrouted command
  is rejected on the device, not just filtered at the server.
- Deduplication by `sample_id` makes QoS 1 safe to use.
- The report separates measured, simulated and modelled data throughout.
- The security design covers the lifecycle, not just a login screen.
- The deployment is reproducible from a fresh Ubuntu instance.

## 6.3 Limitations

| Limitation | Impact | Mitigation available |
|---|---|---|
| Outdoor air exchange unmeasured | Fan actuation alone cannot establish a CO₂ reduction | Measure outdoor airflow and compare matched classes |
| OTA trial requires broker access | A network outage may roll back a working build | Update during a maintenance window and check trial status |
| No mutual TLS on the device hop | Device identity rests on username and password | Add client certificates |
| Single VPS, single backend process | No failover | Document restart recovery; HA is future work |
| 7-day continuous live trial not completed | Field evidence includes a 60.35 h profile with gaps and a separate 45 h continuous delivery interval | Run the full 7-day trial |
| Intermittent LD2420 detection reported | Prolonged missed presence can select vacant limits too soon | Compare timed OT2 transitions with independently observed occupancy (Appendix H.11) |
| No ground-truth presence labels | Presence accuracy is synthetic only | Label a recorded session manually |
| No sensor calibration reference | Absolute CO₂ values are approximate | Cross-check with a reference meter |
| Admin action audit logging incomplete | Manager actions are not logged in an immutable store | Add an audit table |
| Privacy basis for occupancy data incomplete | Occupancy is personal data under the 2025 Vietnamese law on personal data protection | Add consent notices and a deletion path |
| Domain and room IDs fixed in deploy scripts | Re-deployment to another domain needs edits | Parameterise in a future revision |
| No automated firewall configuration | Operator must open ports manually | Document or script in future work |

## 6.4 Cost and TCO

Costs are in VND and are estimates the group must verify against actual
receipts before submission. The component prices follow typical Vietnamese
retail levels in 2026, the VPS and maintenance rates are assumptions, and the
sensitivity scenarios exist to show how the answer moves when those
assumptions move. Chapter 1 warns that OpEx is systematically underestimated,
so the table states both.

### CapEx (initial investment, one hardware room)

| Item                                         | Estimated cost (VND) |
| -------------------------------------------- | -------------------- |
| ESP32 dev module                             | 120,000              |
| DHT22                                        | 90,000               |
| MH-Z19/C8 CO₂ module                         | 320,000              |
| LD2420 mmWave radar                          | 110,000              |
| Relay module                                 | 35,000               |
| Alarm LED, resistors, wires, cable           | 60,000               |
| Enclosure and mounting                       | 50,000               |
| 5 V power supply                             | 60,000               |
| Green occupancy LED and series resistor      | Price pending        |
| Hardware subtotal before occupancy indicator | 845,000              |

The cost scenarios below retain the original estimate. Add the verified
indicator cost per node when updating the bill of materials.

The VPS and the dashboard are software CapEx of zero for this project because
the team uses free tiers and open-source components, but the operations cost
below is the real price. The detailed per-component list is in Appendix B and
uses the same numbers.

### OpEx (annual operating cost)

| Item | Estimated annual cost (VND) |
|---|---|
| VPS rental (small Ubuntu instance) | 2,400,000 |
| Domain (one year) | 300,000 |
| Electricity for the device (5 W, 24/7) | 130,000 |
| Maintenance time (2 h/month at 150,000/h) | 3,600,000 |
| Certificate renewal | 0 (Let's Encrypt) |
| Total OpEx | 6,430,000 |

Five-year TCO: 845,000 + 5 × 6,430,000 = 32,995,000 VND, of which OpEx is
97.4 percent. This matches the Chapter 1 warning that OpEx dominates in
self-hosted systems.

### Sensitivity scenarios

The arithmetic is stated so the group can plug in their own numbers.

| Scenario | Assumptions | Five-year TCO | Note |
|---|---|---|---|
| Base | 1 room, VPS 2,400,000/year, maintenance 2 h/month | 845,000 + 5 × 6,430,000 = 32,995,000 VND | OpEx 97.4 percent of the total |
| Scale to 10 rooms | 11 devices, same VPS, maintenance 4 h/month, electricity for 11 devices: OpEx 2,400,000 + 300,000 + 1,430,000 + 7,200,000 = 11,330,000/year | 11 × 845,000 + 5 × 11,330,000 = 65,945,000 VND | Hardware CapEx grows linearly, maintenance is the dominant OpEx term |
| Managed cloud instead of VPS | Cloud IoT service plus managed database at 3,000,000 VND/month, maintenance 1 h/month: OpEx 36,000,000 + 300,000 + 130,000 + 1,800,000 = 38,230,000/year | 845,000 + 5 × 38,230,000 = 191,995,000 VND | Cost moves from maintenance to subscription; this is what the Chapter 1 CapEx/OpEx trade-off looks like in practice |

## 6.5 Security audit

The audit compares the implementation against the course frameworks. Appendix
J contains the full twelve-item checklist with evidence.

| Framework | Coverage | Notes |
|---|---|---|
| OWASP IoT Top 10 (2018) | I1 credentials: per-device MQTT passwords, no defaults; I2 insecure services: only 80/443 public, listeners loopback; I3 interfaces: REST authorization checked per query; I5 update mechanism: signed OTA verified on hardware, controlled rollback drill pending; I6 personal data: gap documented | The open items are the rollback drill and personal data |
| ETSI EN 303 645 | 5.1 no universal defaults: met; 5.3 software update: met for the signed path, controlled rollback drill pending; 5.4 secure parameter storage: met (root-protected write-once files); 5.5 secure communication: met (TLS); 5.6 minimized attack surface: met; 5.8 personal data: gap; 5.9 resilience: met; 5.13 input validation: met | Personal data remains the open ETSI provision |
| NIST IR 8259A | Device identification: device IDs and per-device credentials; configuration: thresholds via commands with expiry; data protection: TLS, retention; logical access: ACLs and roles; software update: signed OTA with version floor and rollback protection, drill pending; cybersecurity state awareness: partial (no audit log) | Audit logging remains the missing capability |
| Vietnam 2025 Law on Personal Data Protection | Occupancy data is personal data; the system has no consent notice, no deletion request path, and no explicit legal basis statement | Documented as a gap, not as compliance |

## 6.6 Lessons learned

- Design the four layers and the protocol per hop before choosing parts. The
  team spent one evening on the hop table and it settled every later
  argument.
- A requirement is only real when it has a number and a test method. The
  10 s, 5 s and 15 s targets made the hardware benchmark meaningful.
- QoS 1 is at least once, so the `sample_id` deduplication is not optional.
- PUBACK is not an application ACK. The device needed a separate ACK topic
  with its own status and error string.
- Clock discipline is a real engineering problem. The `Waiting for NTP`
  rejections in the field data are the visible cost of ignoring it.
- Storing the capture time, not the receive time, is what keeps history
  meaningful after an outage.
- The security checklist from Chapter 4 is a checklist for a reason: the
  team found three gaps (rollback testing, audit logging, privacy basis) that the
  design had not consciously considered until the checklist forced the
  question.
- Handover is a deliverable, not a courtesy. Writing the runbook in Appendix
  K exposed two ambiguities in the deployment script that had to be fixed.

# 7. Conclusion and future work

## 7.1 Summary

The group built and deployed a four-layer IoT system for classroom
environment monitoring and proactive ventilation. The system measures four
quantities per room every 5 s, keeps the fan under local control that
survives network loss, protects remote control with IDs, targets and expiry,
deduplicates telemetry, stores seven days of history per room and plans
pre-ventilation from the timetable.
The device, backend and dashboard were all built by the group, and the
deployment was automated with a two-step script on a real VPS.

The measured evidence supports the three headline non-functional targets.
The archived simulation compares planning policies. The revised vacancy
timer still needs independent classroom validation.

## 7.2 Individual and team learning statements

Each member should personalise the statement below in their own words before
submission. The course expects a statement of what each member learned, not a
generic list.

- Bùi Tiến Dũng (device lead). Expected topics: sensor selection criteria,
  hysteresis with the occupied and vacant profiles, radar hold and vacancy
  timing, CO₂ UART frame detection, NVS persistence across reboots, relay
  polarity and fail-safe boot.
- Nguyễn Thị Hải Linh (backend and interface lead). Expected topics: SQLite
  schema and index-to-query mapping, deduplication under QoS 1, timetable
  windows with 5/10/15 minute leads, scheduler idempotence, receiver input
  validation, charting with a 600-point cap and the four-view dashboard.
- Nguyễn Gia Khánh (deployment, operations and security lead). Expected
  topics: two-stage VPS install and write-once provisioning, Nginx TLS and
  the WSS entry point, Mosquitto per-device ACLs, systemd hardening, backup
  and restore, certificate renewal, and the remaining gaps (rollback testing, mTLS,
  audit logging).

## 7.3 Roadmap

The [occupancy controller](report/Occupancy_and_Ventilation.md#3-occupancy-aware-controller)
uses a 120 s default vacancy delay. Compare it against 300 s using the same
seated-occupant traces before selecting a deployment-specific setting.

| Item | Priority | Rationale |
|---|---|---|
| Measure radar dropouts | High | Establish seated coverage and false detections with the fan on and off before using presence to change fan settings |
| Evaluate occupancy-dependent control | High | Measure empty-room fan runtime and false vacancies under identical timetable windows. |
| OTA recovery testing | High | Exercise failed trial boots, interrupted transfers and recovery by USB |
| Mutual TLS on the device hop | High | Strengthens device identity beyond credentials |
| Complete the 7-day continuous trial | High | Converts modelled reliability into measured reliability |
| Admin action audit log | Medium | Supports accountability and the handover checklist |
| Privacy notices and deletion path | High | Required by the 2025 Vietnamese personal data law |
| Docker Compose or parameterised install | Medium | Easier rebuild for another team |
| Mobile UI | Low | Convenience, not a requirement |
| Sensor calibration against a reference meter | Medium | Improves absolute CO₂ accuracy |
| Multi-building scaling study | Medium | Tests the single-VPS assumption before it breaks |

# 8. Teamwork and project management

## 8.1 Role allocation by architecture layer

The course reference allocation for a team of four (Chapter 5.6.1) packs into
three roles here. Nguyễn Gia Khánh owns the VPS, so the deployment and
security layer is his; the interface work shares the backend layer with
Nguyễn Thị Hải Linh; Bùi Tiến Dũng owns the device layer end to end.

| Member | Primary scope | Secondary scope | Deliverables owned |
|---|---|---|---|
| Bùi Tiến Dũng | Device layer: sensors, wiring, firmware, energy | Hardware evidence: circuit test, overnight logs, radar and relay tuning | BOM (B), pin table (D), firmware sources, `ket-qua-kiem-tra-mach-cuoi-ky.json` |
| Nguyễn Thị Hải Linh | Backend layer: server, database, API, planning, tests | Interface layer: dashboard views, screenshots, demo script; simulation scripts | Schema (E), endpoints (F), tests, `web/`, `generate_scenarios.py`, `check_dashboard.py` |
| Nguyễn Gia Khánh | Deployment and operations on the VPS he owns: install, TLS, broker ACLs, systemd, backup, trial hosting | Security dossier and its framework mapping | `deploy/ubuntu/`, Appendix J and K, Nginx and Mosquitto configs, live-receipt trial on the VPS |

Every member must still be able to answer questions on any part, which is
why the fault log in Appendix H is written from the point of view of the
person who diagnosed the issue. For the defense: Khánh presents the VPS and
security items (slide 19 and backup slide D), Linh presents backend and
dashboard items, and Dũng presents device and wiring items.

## 8.2 Git workflow and work log

The repository history shows four commits, all by one author in this working
copy:

- `719dd6f` 2026-11-12 hello
- `724d9cb` 2026-12-18 complete the system and update operations documentation
- `ec60891` 2026-12-18 document architecture and IoT communication design
- `8976ea0` 2026-12-19 new doc

Commit authorship alone does not attribute work to members, so the work log
below carries the per-member evidence. Each row should list the date range,
the files or evidence the member produced, and one sentence on what they
learned.

| Member | Period | Work items and evidence | Notes |
|---|---|---|---|
| Bùi Tiến Dũng | TO FILL | TO FILL (firmware files, circuit test, wiring photos) | |
| Nguyễn Thị Hải Linh | TO FILL | TO FILL (backend and web files, tests, simulation results) | |
| Nguyễn Gia Khánh | TO FILL | TO FILL (deploy scripts, VPS logs, certificate and trial records) | |

## 8.3 Meetings

Meeting minutes are not stored in this repository. The team should attach or
link the minutes before submission.

## 8.4 Risk register

| Risk | Likelihood | Impact | Mitigation applied | Remaining |
|---|---|---|---|---|
| Hardware arrives late or breaks | Medium | High | Wokwi models for sensors; simulator for all other rooms | Keep a spare ESP32 |
| CO₂ sensor misreads | Medium | Medium | `co2_status` values, receiver validation, model calibration from real data | Reference meter |
| Network outage during demo | Medium | Medium | Local demo mode, device buffering, offline label | N/A |
| Secrets leak into git | Low | High | `.gitignore` covers `data/`, `wifi_config.h`, `.env`, logs; secrets live in `bootstrap.json` on the VPS | Keep the rule |
| VPS misconfiguration | Medium | Medium | Two-step install script with rollback of the WSS listener on restart failure | Parameterise the domain |
| Time overrun near submission | High | High | Ten-step plan with per-step acceptance criteria; two checkpoints | Stay on the reference schedule |

## 8.5 Peer assessment

Peer assessment results are not recorded in this repository. The table in the
front matter is the place to fill them in.

# 9. References

Course materials:

1. IT4735E IoT and Applications, Chapter 1, IoT foundations and economics.
   Course slides, SoICT, HUST, 2026.
2. IT4735E IoT and Applications, Chapter 2, IoT architecture, sensing,
   protocols, data and edge computing. Course slides, SoICT, HUST, 2026.
3. IT4735E IoT and Applications, Chapter 3, Building IoT systems (device,
   network, service, deployment). Course slides, SoICT, HUST, 2026.
4. IT4735E IoT and Applications, Chapter 4, Security and lifecycle management.
   Course slides, SoICT, HUST, 2026.
5. IT4735E IoT and Applications, Chapter 5, IoT project and assessment.
   Course slides, SoICT, HUST, 2026.

Standards and specifications:

6. OASIS. MQTT Version 3.1.1. OASIS Standard, 2014.
7. IETF RFC 6455. The WebSocket Protocol, 2011.
8. SQLite. SQLite documentation, https://sqlite.org/docs.html.
9. IETF RFC 8446. The Transport Layer Security (TLS) Protocol Version 1.3,
   2018.

Security and privacy:

10. OWASP Internet of Things Top 10, 2018.
11. ETSI EN 303 645 V3.1.3 (2024-09). Cyber Security for Consumer Internet of
    Things: Baseline Requirements.
12. NIST IR 8259A. Foundational Cybersecurity Activities for IoT Device
    Manufacturers, 2020.
13. Vietnam. Law on Personal Data Protection, 2025.

Environmental guidance:

14. ASHRAE. Ventilation for Acceptable Indoor Air Quality (Standard 62.1).
    American Society of Heating, Refrigerating and Air-Conditioning Engineers.

Software and libraries:

15. Espressif. ESP-IDF MQTT client and Arduino ESP32 core 4.0.0
    documentation.
16. Adafruit. DHT sensor library documentation.
17. Mosquitto. MQTT broker documentation, https://mosquitto.org/.
18. Nginx. HTTP and WebSocket proxying documentation,
    https://nginx.org/en/docs/.
19. Let's Encrypt. Certificate documentation, https://letsencrypt.org/.

Project artifacts:

20. Group 11 repository. `README.md` for the system overview and deployment
    runbook.
21. Group 11 repository. `evaluation/` scripts and `evaluation/results/`
    datasets cited throughout this report.

---

# Appendix A: Requirements tables

Full requirement tables with verification methods. The chapter 2 tables give
the summary; this appendix is the acceptance reference.

## A.1 Functional requirements

| ID | Requirement | Verification method | Evidence |
|---|---|---|---|
| FR1 | Measure temperature, humidity, CO₂ and presence every 5 s | Read a stream of 20 samples and confirm the timestamp spacing is 5 s ± 2 s | `evaluation/results/do-that-vps.json` (capture_interval_s p50 5.201) |
| FR2 | Report CO₂ state as `ok`, `warmup`, `uart_error`, `out_of_range` | Boot the device and inspect the first 200 samples; confirm warm-up then transitions | `do-that-vps.json` (`co2_statuses` warmup 454, ok 34,468, uart_error 185) |
| FR3 | Keep the fan under local hysteresis control offline | Set the room offline (unplug Wi-Fi), force a high threshold, and observe the fan | `tests/test_project.py::test_hysteresis_and_missing_sensor`, 27 s broker replay (`evaluation/render_report.py` NFR5 note) |
| FR4 | Switch auto or manual, manual on and off | Send `mode` and `fan` commands; check ACK and telemetry | `evaluation/results/do-tre-quat-muc-h.json` |
| FR5 | Store thresholds and schedule in NVS | Reboot the device with the broker offline and confirm the threshold and window survive | `firmware/sensor_console/control.h::begin` |
| FR6 | Buffer up to 1,024 samples and replay | Force a network outage, reconnect, verify the receiver stores replayed samples at capture time | `tests/test_receiver.py::test_replay_uses_capture_time_without_replacing_live_state` |
| FR7 | Publish telemetry QoS 1 with unique `sample_id` | Subscribe to the topic, capture two boots, confirm no duplicate `sample_id` | `do-that-vps.json` (`modern_sequence_received`) |
| FR8 | Apply a command only for the correct target and unexpired | Send a command with a wrong `target` or `expires_at` in the past; expect rejection | `telemetry.h::apply`, `tests/test_receiver.py::test_ack_updates_only_matching_command_once` |
| FR9 | Acknowledge processed commands with a valid ID and matching target | Compare the returned ID and application status with the request | `telemetry.h::pollCommand`, fan trials in `benchmark-cuoi-ky.csv` |
| FR10 | Sync fan windows with a monotonic revision, max 32 windows | Edit a timetable, observe a schedule command with a higher revision; add 33 windows and confirm the limit | `tests/test_project.py::test_schedule_edit_execute_cancel_restore_and_delete` |
| FR11 | Plan from classes in the next 24 h | POST a timetable entry and GET `/api/plan`; confirm the window appears | `tests/test_project.py::test_prediction_and_hysteresis_with_independent_input` |
| FR11a | Occupancy-dependent thermal control | Exercise detection, timeout, re-entry, missing CO₂ and schedule priority | `tests/test_firmware_control.py`, `tests/test_project.py::test_occupancy_profiles` |
| FR12 | Dashboard monitoring, control, history, thresholds and timetable | Run the simulator browser test and Appendix G walkthrough | `evaluation/check_dashboard.py` |
| FR12a | Manage lecturer accounts | Verify manager operations and session revocation | `tests/test_project.py::test_managed_account_http` |
| FR13 | Manager per building, lecturer per room | Try to access another room as a lecturer; expect 403 | `tests/test_project.py::test_permissions_and_room_isolation` |
| FR14 | Keep 7 days and delete older | Insert synthetic 7-day data, query, confirm the count and the deletion | `tests/test_receiver.py::test_reopens_legacy_database_and_limits_history_points`, `ket-qua-chay.json` storage block |
| FR15 | Update firmware from a signed package with automatic rollback | Publish a signed release, watch `firmware_version` rise and `ota_trial` return to false on live telemetry | `evaluation/results/ota-20261225.json`, Appendix J.8, `tests/test_ota.py` |

## A.2 Non-functional requirements

| ID | Requirement | Target | Verification method | Evidence | Code references |
|---|---|---|---|---|---|
| NFR1 | New sample visible on the dashboard within 10 s | 10 s, 20/20 | Browser automation measures capture to DOM | `benchmark-cuoi-ky.csv` NFR1: 20/20, max 2.262 s | [Dashboard rendering](web/app.js#L124), [display test](evaluation/check_hardware_browser.mjs#L106) |
| NFR2a | Display command ACK within 5 s | 5 s, 10/10 | Browser automation measures click to label | `benchmark-cuoi-ky.csv` NFR2: 10/10, max 2.396 s | [Firmware ACK](firmware/sensor_console/telemetry.h#L272), [backend ACK update](backend/storage.py#L83), [command test](evaluation/check_hardware_browser.mjs#L221) |
| NFR2b | Verify fresh telemetry after ACK | 10/10 matches | Observe a changed sample ID and requested fan value for up to 12 s | `do-tre-quat-muc-h.json` | `evaluation/check_hardware_browser.mjs` |
| NFR3 | Offline detection within 15 s | 15 s | Browser automation measures last received to offline shown | `do-tre-offline-thiet-bi-that.json`: 14.973 s | [Online check](backend/storage.py#L30), [dashboard refresh timer](web/app.js#L242), [offline test](evaluation/check_hardware_browser.mjs#L166) |
| NFR4 | Retention 7 days, history max 600 points | 7 days, 600 | Storage tests and synthetic 7-day load | `tests/test_receiver.py`, `ket-qua-chay.json` | [Retention deletion](backend/storage.py#L74), [history sampling](backend/storage.py#L111), [history test](tests/test_receiver.py#L120) |
| NFR5 | Authorisation isolation between rooms | No cross-room access | HTTP tests attempt cross-room operations | [room-isolation HTTP test](tests/test_project.py#L208) | [Room selection](backend/server.py#L73), [command access check](backend/server.py#L191) |

## A.3 Use cases (full)

| Use case | Precondition | Main flow | Postcondition | Exceptions |
|---|---|---|---|---|
| UC1 Monitor a room | User signed in, room assigned | Open the room, see live metrics, online status, alarm state | None | Offline label after 15 s without samples |
| UC2 Override the fan | Room online and in firmware mode | Switch to manual, click fan on/off, see pending then applied | Fan state matches | Command rejected if not in manual mode |
| UC3 Change thresholds | Manager role | Open threshold card, edit, save | Command queued, device applies | Invalid values return 400 |
| UC4 Schedule a class | Manager role | Add timetable entry, see fan window and lead time | Windows synced | Restore an existing exception |
| UC5 Manage lecturer accounts | Manager role | Create, edit, disable, assign rooms | Account updated, sessions revoked | Password shorter than 12 characters rejected |
| UC6 Recover from an outage | Device buffering | Reconnect, replay buffered samples | History stays aligned to capture time | Samples older than 7 days are dropped |

# Appendix B: Bill of materials

Prices are indicative Vietnamese retail prices at 2026 levels, in VND. The
decisive spec column records the property that drove the choice.

| Component | Decisive specification | Qty | Unit price | Line total | Reason for choice |
|---|---|---|---|---|---|
| ESP32 Dev Module | Wi-Fi 2.4 GHz, 34 GPIO, 3.3 V, USB 5 V | 1 | 120,000 | 120,000 | Built-in Wi-Fi, enough pins for three sensors and three outputs, mature Arduino core |
| DHT22 | -40 to 80 °C, 0 to 100 percent RH, one-wire | 1 | 90,000 | 90,000 | Cheap, adequate resolution, single GPIO |
| CO₂ module MH-Z19 or C8 | 0 to 5,000 ppm, UART 9600 8N1, 180 s warm-up | 1 | 320,000 | 320,000 | Direct CO₂ measurement, the quantity that drives the problem |
| LD2420 mmWave radar | Digital presence output with configurable gate and hold | 1 | 110,000 | 110,000 | Presence without images, privacy friendly, works through clothing |
| Relay module | Opto-isolated, 5 V coil, NO contact, configurable trigger level | 1 | 35,000 | 35,000 | Standard fan control, simple state model |
| Alarm LED | 5 mm LED, 330 ohm resistor | 1 | 10,000 | 10,000 | Visible alarm in the room |
| Green occupancy LED | GPIO23, 220 to 330 ohm series resistor | 1 set | Pending | Pending | Shows detection and the software hold locally |
| Dupont wires, protoboard | Mixed lengths | 1 set | 30,000 | 30,000 | Wiring |
| Enclosure and mounting | Printed or ABS box, wall mount | 1 | 50,000 | 50,000 | Field installation |
| 5 V 2 A power supply | Wall adapter, USB or barrel | 1 | 60,000 | 60,000 | Device power |
| Micro USB cable | Data capable | 1 | 20,000 | 20,000 | Firmware flashing |
| **Hardware subtotal before occupancy indicator** | | | | **845,000** | |
| VPS Ubuntu (existing) | 1 vCPU, 1 GB RAM, 25 GB SSD | 1 | 0 (project) | 0 | Software CapEx only; the rental appears in OpEx |
| Ubuntu, Nginx, Mosquitto, Python | Ubuntu 24.04, Nginx, Mosquitto 2.x, Python 3.10+ | 1 | 0 (open source) | 0 | Free and reproducible |

# Appendix C: Architecture diagram

The diagram below is the as-built architecture. Labels note what the team
built versus reused.

```mermaid
flowchart TB
    subgraph L1["Layer 1: device (built by the team)"]
        direction LR
        S1["DHT22 (built-in library, Adafruit)"] --- E1["ESP32 (built firmware)"]
        S2["CO₂ UART module (built parser)"] --- E1
        S3["LD2420 OT2"] -->|GPIO32| E1
        E1 -->|GPIO26| A1["Relay module (built logic)"]
        E1 -->|GPIO25| A2["Alarm LED"]
        E1 -->|GPIO23| A3["Green occupancy LED"]
    end
    subgraph L2["Layer 2: network (existing infrastructure)"]
        W["Wi-Fi 2.4 GHz AP<br/>Internet"]
    end
    subgraph L3["Layer 3: server (built config and scripts, reused software)"]
        N["Nginx (reused)<br/>TLS 1.2/1.3, ACME, rate limit"]
        M["Mosquitto (reused)<br/>ACL and passwd files (built)"]
        P["Backend Python (built)<br/>REST, receiver, scheduler"]
        D[("SQLite (reused)<br/>schema (built)")]
        N -->|"WSS to 127.0.0.1:18885"| M
        N -->|"HTTP to 127.0.0.1:18081"| P
        P <-->|"MQTT to 127.0.0.1:18884"| M
        P <-->|"SQL"| D
    end
    subgraph L4["Layer 4: application (built)"]
        B["Dashboard web (built)"]
    end
    E1 <-->|"MQTT over WSS /mqtt, TLS"| N
    E1 <-->|"Wi-Fi"| W
    W <--> N
    B <-->|"HTTPS REST/JSON"| N
```

Built versus reused summary:

| Component | Status | Notes |
|---|---|---|
| Firmware | Built | `firmware/sensor_console/*`, about 800 lines |
| Backend | Built | `backend/*.py`, ~1,000 lines, stdlib only |
| Dashboard | Built | `web/*`, ~1,300 lines, pure HTML/CSS/JS |
| Deployment scripts | Built | `deploy/ubuntu/*` |
| Nginx, Mosquitto, SQLite, Python | Reused | Configuration and glue written by the team |
| MQTT broker security | Built | passwd and ACL files generated by `provision.py` |

# Appendix D: Wiring diagram and pin table

The wiring below matches the physical sample in Phòng 101. The repository
default differs in two places, so both rows are listed.

| Component | Repository default | Installed sample | Note |
|---|---|---|---|
| DHT22 data | GPIO27 | GPIO27 | One-wire, 10k pull-up |
| CO₂ UART RX | GPIO16 | GPIO16 | 9600 8N1 |
| CO₂ UART TX | GPIO17 | GPIO17 | 9600 8N1 |
| LD2420 output | GPIO33 | GPIO32 (`G11_PRESENCE_PIN 32`) | Input pull-down |
| Relay control | GPIO26, active LOW | GPIO26, active HIGH (`G11_RELAY_ACTIVE_HIGH 1`) | Relay module triggers on HIGH |
| Relay contact | Normally open | Normally open | Verified in `ket-qua-kiem-tra-mach-cuoi-ky.json` |
| Alarm LED | GPIO25 | GPIO25 | Digital output, 330 ohm series resistor |
| Green occupancy LED | GPIO23 | GPIO23 | Active high, 220 to 330 ohm series resistor. Visual verification pending. |

[Wokwi diagram](firmware/wokwi-sensors/diagram.json) uses the installed pin
assignments. Run `python3 firmware/wokwi-sensors/export.py /tmp/g11-wokwi-demo`
with a new output directory to prepare the sketch, libraries list, diagram and
two custom chips for Wokwi. The export omits private Wi-Fi and OTA settings.
The simulator builds the `.chip.c` files separately from the Arduino sketch.

Set the LD2420 presence slider to 1 for a steady green LED, then to 0 for
three seconds of blinking before it goes dark. The fan uses its own vacancy
timer. Raise simulated CO₂ to 1400 ppm to request ventilation even in a vacant
room. The blue LED represents the relay load and the red LED shows the alarm.
The slider simulates the OT2 signal only. It cannot measure radar range.

Wiring diagram (including the occupancy indicator):

```mermaid
flowchart LR
    subgraph ESP32
        P27["GPIO27"]
        P16["GPIO16 (RX)"]
        P17["GPIO17 (TX)"]
        P32["GPIO32"]
        P26["GPIO26"]
        P25["GPIO25"]
        P23["GPIO23"]
        G["GND"]
        V3["3V3"]
        V5["5V"]
    end
    DHT["DHT22<br/>data, VCC, GND"] --- P27
    DHT --- V3
    DHT --- G
    CO2["CO₂ module<br/>TX, RX, VCC, GND"] ---|"TX → RX"| P16
    CO2 ---|"RX → TX"| P17
    CO2 --- V5
    CO2 --- G
    RADAR["LD2420<br/>OT2 out, VCC, GND"] --- P32
    RADAR --- V5
    RADAR --- G
    RELAY["Relay module<br/>IN, VCC, GND, NO, COM"] --- P26
    RELAY --- V5
    RELAY --- G
    RELAY --- FAN["Classroom fan"]
    LED1["Alarm LED<br/>+ 330 ohm"] --- P25
    LED1 --- G
    P23 --- LED2["Green occupancy LED + series resistor"]
    LED2 --- G
```

Photographs of the installed sample are not stored in this repository and
must be added by the group before submission.

# Appendix E: Database schema

The [eight-table ER diagram](report/Database_Schema.mmd) separates per-room storage from shared accounts. Dashed lines show application-level associations. SQLite does not enforce these links as foreign keys.

Each configured room has one SQLite file in `DATA_DIR`. All rooms share `accounts.sqlite`. The two-room demo therefore uses three files.

## E.1 Per-room schema

```sql
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS readings(
    id INTEGER PRIMARY KEY,
    received REAL,          -- when the backend accepted the frame
    payload TEXT,           -- JSON telemetry, verbatim
    observed REAL           -- capture time for buffered samples, else NULL
);
CREATE INDEX IF NOT EXISTS readings_time ON readings(received);
CREATE INDEX IF NOT EXISTS readings_device_time ON readings(
    json_extract(payload, '$.source'),
    json_extract(payload, '$.device_id'),
    received
);
CREATE UNIQUE INDEX IF NOT EXISTS reading_sample ON readings(
    json_extract(payload, '$.source'),
    json_extract(payload, '$.sample_id')
) WHERE json_extract(payload, '$.sample_id') IS NOT NULL;
CREATE INDEX IF NOT EXISTS readings_observed_time
    ON readings(coalesce(observed, received));

CREATE TABLE IF NOT EXISTS commands(
    id TEXT PRIMARY KEY,
    created REAL,
    payload TEXT,
    status TEXT,            -- pending, applied, rejected, timeout, send_failed
    response TEXT
);

CREATE TABLE IF NOT EXISTS timetable(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    start INTEGER NOT NULL, -- Unix seconds, UTC
    end INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS plan_overrides(
    source TEXT NOT NULL,
    key TEXT NOT NULL,      -- class-<id>
    expires INTEGER NOT NULL,
    start INTEGER,          -- NULL means cancelled
    end INTEGER,
    PRIMARY KEY(source, key)
);
CREATE TABLE IF NOT EXISTS plan_leads(
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    start INTEGER NOT NULL,
    seconds INTEGER NOT NULL,
    PRIMARY KEY(source, key, start)
);
CREATE TABLE IF NOT EXISTS schedule_commands(
    source TEXT NOT NULL,
    revision INTEGER NOT NULL,
    id TEXT NOT NULL,
    PRIMARY KEY(source, revision)
);
```

## E.2 Accounts schema

```sql
CREATE TABLE IF NOT EXISTS lecturers(
    name TEXT PRIMARY KEY,
    rooms TEXT NOT NULL,          -- JSON array of room ids
    password_hash TEXT NOT NULL,  -- salt:hash, scrypt
    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1))
);
CREATE TABLE IF NOT EXISTS sessions(
    token_hash TEXT PRIMARY KEY,  -- sha256 of the cookie token
    username TEXT NOT NULL,
    fingerprint TEXT NOT NULL,    -- sha256 of role, rooms, password hash
    expires REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(username);
CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires);
```

## E.3 Index to query mapping

| Index | Serves which query | Why it matters |
|---|---|---|
| `readings(received)` | Retention deletion by time | Keeps the delete scan bounded |
| `readings(source, device_id, received)` | `/api/state` latest reading, receiver filtering | Picks the newest live sample for a room |
| `readings(source, sample_id)` (unique) | Deduplication on insert | Rejects a QoS 1 duplicate without a table scan |
| `readings(coalesce(observed, received))` | `/api/history` range scan | Makes history bounded by capture time |
| `sessions(token_hash)` (primary key) | Cookie authentication | One indexed lookup per request |
| `sessions(username)`, `sessions(expires)` | Revocation and expiry cleanup | Deletes stale sessions efficiently |

# Appendix F: API endpoint list

All paths are relative to the dashboard origin. Authentication uses the
session cookie unless noted. All mutating requests require a JSON body of at
most 4,096 bytes and an `Origin` header matching the public origin on the VPS.

| Method | Path | Parameters | Success | Errors | Permission |
|---|---|---|---|---|---|
| GET | `/api/firmware/<device>` | Headers: `Authorization: Bearer <token>`, `X-G11-Release: <n>` | 200 signed package; 204 when already current (`Cache-Control: no-store`) | 404 | device token only; device ID must map to a configured hardware room |
| GET | `/` | none | 200 HTML | - | public |
| GET | `/app.js`, `/style.css` | none | 200 JS/CSS | - | public |
| POST | `/api/login` | JSON `{username, password}` | 200, sets cookie | 401, 429 | public, rate limited |
| POST | `/api/logout` | none | 200, clears cookie | - | public |
| GET | `/api/rooms` | none | 200 overview | 401 | signed in |
| GET | `/api/state` | `room` | 200 state, commands | 401, 403 | signed in with room access |
| GET | `/api/history` | `hours` or `start`, `end`, `room` | 200 samples array | 401, 403, 400 | signed in with room access |
| GET | `/api/plan` | `room` | 200 timetable, class entries in `predictions`, windows, sync | 401, 403 | signed in with room access |
| GET | `/api/firmware/<device_id>` | Bearer token and `X-G11-Release` | 200 private package or 204 current | 404 unavailable | Hardware device through VPS proxy |
| POST | `/api/commands` | JSON `{type, value}` | 202 `{id, status: pending}` | 401, 403, 400, 409, 503 | signed in with room access; `config` and `scenario` need manager |
| GET | `/api/accounts` | none | 200 rooms and lecturer accounts | 401, 403 | manager |
| POST | `/api/accounts` | JSON lecturer payload | 201 account | 400, 403, 409 | manager |
| PUT | `/api/accounts/<name>` | JSON lecturer payload | 200 account | 400, 403, 404 | manager |
| POST | `/api/timetable` | JSON `{title, start, end}` | 201 `{id}` | 400, 403 | manager |
| PUT | `/api/timetable/<id>` | JSON `{title, start, end}` | 200 `{id}` | 400, 403, 404 | manager |
| DELETE | `/api/timetable/<id>` | none | 200 `{id}` | 403, 404 | manager |
| PUT | `/api/plan/<key>` | JSON `{action: cancel\|custom\|restore, start?, end?}` | 200 `{key}` | 400, 403, 404 | manager |

Postman collection: not included in the repository. The group should export
one from the endpoint list above before submission. The executable HTTP test
coverage exists in `tests/test_project.py` (cookie handling, error codes,
permission checks), so the endpoint behaviour is covered by code.

# Appendix G: Interface screenshots and demo script

## G.1 Local simulator screenshots

The browser test `evaluation/check_dashboard.py` captured these views on
24 December 2026 using a temporary database. All readings, commands and
class entries here are simulated. No hardware timings come from these images.

![Sign-in form](report/screens/login.png)

Figure G.1. Sign-in form.

![Manager overview of two simulated rooms](report/screens/rooms.png)

Figure G.2. Manager overview of two simulated rooms.

![Automatic control and current measurements](report/screens/live.png)

Figure G.3. Automatic control and current measurements.

![Manual control and recent command results](report/screens/manual.png)

Figure G.4. Manual control and recent command results.

![Short simulator history with chart controls](report/screens/history.png)

Figure G.5. Short simulator history with chart controls.

![Class timetable and proposed fan window](report/screens/schedule.png)

Figure G.6. Class timetable and proposed fan window.

![Manager settings for control and alarms](report/screens/thresholds.png)

Figure G.7. Manager settings for control and alarms.

![Lecturer administration in the demo building](report/screens/accounts.png)

Figure G.8. Lecturer administration in the demo building.

The revised simulator includes a heat-only scenario. To isolate occupancy,
use automatic mode with no active window and set the simulator delay to
five seconds. At 32 °C and low CO₂, compare the occupied and vacant fan
states, then restore the normal scenario and the 120 s setting.

## G.2 Demo script

The demo runs locally, needs no VPS or board, and takes about five minutes
for the full script. The two-minute defense demo is the first eight steps.

```sh
python3 run.py
# open http://127.0.0.1:8080
# sign in as the demo manager `quanly` (published demo credentials, see docs/Runbook_vi.md)
```

Preparation: run `run.py` a few minutes early, keep a class entry scheduled
roughly 30 minutes ahead in the day, avoid an active fan window, and label
everything as a local simulation. Keep the Appendix G.1 screenshots open as
the fallback if the browser demo stalls.

### Core flow (the two-minute defense demo)

1. **Overview.** Show the building table with `room01` and `room02` online,
   then open Phòng 101 and point at the live metrics and connection badge.
2. **Manual control with acknowledgment.** Switch to **Thủ công**, press
   **Bật quạt**, and read the command status aloud as it moves from pending
   to applied; the next telemetry sample must show the fan on. This is
   NFR2a and NFR2b happening in front of the audience.
3. **Threshold sync.** In **Cài đặt**, change CO₂ on from 1,000 to 900 ppm
   and CO₂ off from 800 to 700 ppm and save. The recent-commands table shows
   the `config` command applied, and telemetry now carries the new
   thresholds, proving thresholds live on the device.
4. **Back to automatic.** The fan turns off because the simulated CO₂ near
   650 ppm is below the new off threshold.
5. **Threshold rule.** In **Cài đặt → Kịch bản thử nghiệm**, choose
   **Vượt ngưỡng**: temperature and CO₂ rise together and the fan turns on
   from the threshold rule alone.
6. **Recovery.** Choose **Bình thường**: the fan turns off because no
   scheduled window is active.
7. **Schedule and proactive ventilation.** In **Lịch học và quạt**, add a
   class starting in five to eight minutes. Show the predicted window with
   its 5, 10 or 15 minute lead time and the sync status changing to applied.
   Delete the demo class afterwards.
8. **Manager settings.** Show the threshold card and the lecturer account
   management view.

### Extended beats (backup video, or when the panel asks for more)

| Beat | Steps | What it demonstrates | Report |
|---|---|---|---|
| Network loss | **Kịch bản thử nghiệm → Mất mạng 25 giây** | Offline label after about 15 s, replay after reconnect, room online again | H.7, I.2 |
| CO₂ sensor failure | **Kịch bản thử nghiệm → Lỗi CO₂** | `co2: null` with an error status while the temperature request still works | H.2 |
| Lecturer permissions | Sign out, sign in as the demo lecturer | Only the assigned room is visible; settings and timetable views are hidden; a config command is refused with 403 | NFR5 |
| History charts | **Lịch sử** with the 1, 6, 24 and 168 hour ranges | 600-point cap, zoom and pan | NFR4 |
| Schedule exception | In **Lịch học**, restore a cancelled exception | The UI restores it; customising and cancelling stay in the manager API | 4.3 |
| Rejected command | With automatic mode active, send **Bật quạt** | ACK `rejected` with the reason, for example "Switch to manual mode first" | Section 4.5 |

Notes: describe all readings as synthetic and use the recorded hardware
results for timing claims. The Vượt ngưỡng scenario raises temperature and
CO₂ together, so it cannot isolate the CO₂ effect. Use the local simulator
if the VPS or board is unavailable.

Backup video: record the core flow once, then each extended beat, as a
screen recording with voice over, and store it outside this repository.

# Appendix H: Fault log and lessons learned

Each entry records what was observed, what the team concluded, what was
changed, and which course concept it illustrates. Entries marked
"reconstructed" were not logged at the time and were written after the fact
from the evidence files.

## H.1 Schedule commands rejected before the clock is valid

| Field | Detail |
|---|---|
| Symptom | 210 schedule commands with status `rejected` and error `Waiting for NTP` in the VPS database |
| When | During the 60.35 h field profile window, 2026-12-12 to 2026-12-15 |
| Diagnosis | The device boots without a valid clock. `control::clockTime()` returns 0 until SNTP or the HTTPS Date header succeeds. The firmware rejects any command that requires an expiry check until then. The scheduler keeps publishing. |
| Fix | The scheduler treats a rejected schedule as non-terminal and retries. The device returns `Waiting for NTP` as an explicit error string. |
| Remaining improvement | Delay the first schedule delivery until the device reports a valid clock, or include a clock status in the telemetry payload so the scheduler can wait deliberately. |
| Lesson | Time discipline is a distributed-systems concern, not a convenience. The course Chapter 3.3 material covers SNTP; the team learned it from the data. |
| Course concept | Chapter 3.3 clock synchronisation; Chapter 4 lifecycle. |

## H.2 CO₂ warm-up and UART errors are normal, not faults

| Field | Detail |
|---|---|
| Symptom | 454 `warmup` and 185 `uart_error` samples in the field profile |
| When | First 3 minutes after each of 7 boots, plus intermittent UART noise |
| Diagnosis | NDIR CO₂ modules need thermal stability. UART noise produces invalid checksums. The firmware distinguishes these states instead of reporting 0 ppm. |
| Fix | `co2_status` values, receiver validation, and the dashboard showing `co2: null` rather than a fake number. |
| Lesson | Sensor failure modes are part of the data model. Hiding them makes the data unusable for prediction. |
| Course concept | Chapter 2.1 sensor selection criteria and failure modes. |

## H.3 One temperature outlier of -12.3 °C

| Field | Detail |
|---|---|
| Symptom | A single temperature sample at -12.3 °C in a 60.35 h record |
| When | During the field profile window |
| Diagnosis | DHT22 occasionally returns an invalid frame. The receiver range check (-40 to 80) accepts it, so it enters history. |
| Fix | Not yet applied. Options: a tighter classroom plausibility window, or cross-checking with the neighbouring sample before accepting. |
| Lesson | A valid range is not a valid value. Plausibility depends on the environment. |
| Course concept | Chapter 2.4 data quality; Chapter 3.3 validation. |

## H.4 Relay polarity mismatch on the real sample

| Field | Detail |
|---|---|
| Symptom | Fan behaved inverted compared with the local demo |
| When | First hardware test in Phòng 101 |
| Diagnosis | The repository default is `G11_RELAY_ACTIVE_HIGH 0` (active LOW). The installed relay module triggers on HIGH. |
| Fix | `G11_RELAY_ACTIVE_HIGH 1` in `wifi_config.h` on that sample. Documented in Appendix D. |
| Lesson | As-built documentation differs from the reference design. Handover must record the deviation. |
| Course concept | Chapter 2.1 wiring; Chapter 5.7.5 handover dossier. |

## H.5 Presence pin mismatch on the real sample

| Field | Detail |
|---|---|
| Symptom | No presence detected on the physical sample |
| When | First hardware test in Phòng 101 |
| Diagnosis | The radar output was wired to GPIO32 but the firmware default is GPIO33. |
| Fix | `G11_PRESENCE_PIN 32` in `wifi_config.h` on that sample. |
| Lesson | Pin tables must match the physical wiring, not the other way round. |
| Course concept | Chapter 5.3.1 part 4 (wiring diagram and pin table). |

## H.6 Local demo offline detection at 15.5294 s

| Field | Detail |
|---|---|
| Symptom | Offline label appears at 15.53 s in the local simulator, slightly above the 15 s target |
| When | Local demo timing measurement (`do-tre-demo-local.json`) |
| Diagnosis | The current dashboard polls every second and schedules a local timer. The timing record alone cannot isolate the source of the delay. |
| Fix | Open. Repeat transitions while logging backend expiry and browser timer execution separately. |
| Lesson | Measure the backend decision and the visible transition independently. |
| Course concept | Chapter 3.2 polling versus event-driven design. |

## H.7 Missing sequence samples and capture gaps

| Field | Detail |
|---|---|
| Symptom | 1,713 of 35,189 expected sequence numbers absent (4.87 percent); 342 capture gaps over 15 s; 1,467 live receipt gaps over 15 s |
| When | During the field profile window |
| Diagnosis | Wi-Fi outages, router reboots and VPS restarts. The device buffers and replays, so the 10,651 backfilled samples recover most of the loss. |
| Fix | Buffering and replay, plus `sample_id` deduplication so the replay does not duplicate. |
| Lesson | At-least-once delivery plus a replay window is the practical answer to intermittent loss. |
| Course concept | Chapter 2.3 MQTT QoS; Chapter 3.3 buffering. |

## H.8 Broker outage replay on hardware (27 s)

| Field | Detail |
|---|---|
| Symptom | Broker stopped, device kept sampling, broker restarted, device replayed |
| When | 13 December 2026, during hardware testing (`evaluation/render_report.py` NFR5 evidence note, and the retired `evaluation/results/bao-cao-ket-qua.md` in git history) |
| Diagnosis | The outage was too short to empty the 1,024 sample buffer, but it replayed 4 samples and proved the replay path end to end. |
| Fix | Already designed; validated. |
| Lesson | A short outage is a cheap test. Test the replay path before the long outage. |
| Course concept | Chapter 2.3 QoS 1; Chapter 3.3 resilience. |

## H.9 Mosquitto WSS listener rollback on restart failure

| Field | Detail |
|---|---|
| Symptom | If the WSS listener could not start (for example a port conflict or a config typo), the whole broker failed |
| When | During deployment testing |
| Diagnosis | The `install.sh publish` step could leave the system without a working broker. |
| Fix | The script disables the listener (`esp32.conf.disabled`), restarts the broker safely, and stops before touching the HTTPS vhost. Documented in README and Appendix K. |
| Lesson | Automate rollback, not just install. |
| Course concept | Chapter 3.5 deployment and rollback. |

## H.10 Write-once provisioning avoids accidental secret rotation

| Field | Detail |
|---|---|
| Symptom | Re-running `install.sh stage` could regenerate passwords and break existing devices |
| When | During deployment testing |
| Diagnosis | Random secrets are convenient for a first install but dangerous when reused. |
| Fix | `write_once` in `provision.py` uses an atomic hardlink and refuses to overwrite an existing file. Rotation is a deliberate manual procedure. |
| Lesson | Idempotency must protect secrets, not just files. |
| Course concept | Chapter 4.4 key protection. |

## H.11 Intermittent presence while the classroom is occupied

| Field | Detail |
|---|---|
| Observation | The operator reported inconsistent detection while people were present. No independently labelled trace is available. |
| Impact | Brief LOW intervals may escape the dashboard sampling cycle. Longer gaps may cause a false vacancy after the configured delay. |
| Diagnosis | Open. Compare seating position, stillness, enclosure and fan operation. The digital output alone cannot distinguish vacancy from all hardware faults. |
| Change made | The GPIO23 LED distinguishes direct detection, the three-second hold and clearance. Visual verification remains pending. |
| Next test | Record arrival, seated dropouts, departure and empty-room false detections using the [trial record](report/Occupancy_and_Ventilation.md#4-hardware-test-protocol). |
| Lesson | Measure the sensor's behavior before coupling the signal to a physical control decision. |
| Course concept | Chapter 2.1 sensor selection and Chapter 2.5 edge processing. |

# Appendix I: Trial operation log

The course asks for a seven-day continuous trial with three reliability
indicators. The team has not completed that trial. This appendix records what
was actually measured and what remains open, rather than presenting an
incomplete trial as finished.

## I.1 Status of the seven-day trial

| Course requirement | Status | Evidence |
|---|---|---|
| Seven-day continuous run, no intervention unless something fails | Not completed | The 21 December check verified 45 h 12 min 55 s of continuous live delivery (I.2) |
| Operations log with four entries per day | Partially maintained | Capture and command statistics in `do-that-vps.json`; no per-day narrative log |
| Delivery rate | Computable for the measured window | See I.2 |
| Longest continuous run without intervention | Unverified | Receipt timestamps establish delivery continuity. An operator log is needed to establish interventions. |
| Manual interventions | Not tracked formally | See I.4 |

## I.2 Measured field window (60.35 h)

Source: `evaluation/results/do-that-vps.json`, `data_origin: measured`.

| Metric | Value |
|---|---|
| Window | 2026-12-12T18:01:13+07:00 to 2026-12-15T06:22:26+07:00 |
| Span | 60.35 h with gaps |
| Samples | 35,107 |
| Samples with all three measurements valid | 34,455 (98.14 percent) |
| Backfilled samples | 10,651 |
| Boots | 7 |
| Expected sequence numbers received | 33,476 of 35,189 (95.13 percent) |
| Capture gaps over 15 s | 342 |
| Live receipt gaps over 15 s | 1,467 |
| CO₂ statuses | warmup 454, ok 34,468, uart_error 185 |
| Presence detected | 35,106 of 35,107 |
| Capture to SQLite latency | median 1.356 s, P95 3.34 s |

Interpretation:

- For samples with a valid boot/sequence ID and an integer sample age, the profiler counts distinct sequence numbers per boot. Its denominator is the sum of each boot's observed sequence range (last minus first plus one). It reports 33,476 / 35,189, or 95.13 percent. Loss before the first or after the last observed sequence of a boot is outside this estimate. [ID and age filter](evaluation/profile_measurements.py#L62), [numerator and denominator](evaluation/profile_measurements.py#L108).
- The 1,467 live receipt gaps over 15 s do not all mean data loss: many are
  explained by the 10,651 backfilled samples that arrived later at their
  capture time.
- The field profile contains seven distinct boot IDs. Identifying the cause of a reset requires a device or operator log.
- This is not a seven-day trial. It is 60.35 h spread over 2.5 days with
  gaps, and it included deliberate test commands.

### Follow-up test for at least 24 hours of continuous hardware delivery

On 21 December 2026 at 08:18:28 Vietnam time (UTC+7), the team checked the
retained `room01` database on the VPS using read-only access. The test asked
whether live samples arrived for at least 24 hours from a single ESP32 boot,
with at most 15 s between receipts. This gap limit corresponds to three
nominal 5 s sampling periods.

1. Select readings for `esp32-room01-01` with payload source `hardware` and `observed IS NULL`. The latter excludes buffered samples replayed after reconnection. Use the VPS receipt clock throughout.
2. Sort by receipt time and split the series wherever adjacent receipts are more than 15 s apart. For each interval subtract the first receipt time from the last. Select the longest interval in the retained data.
3. Count its rows, validate each `sample_id` against the firmware format of eight hexadecimal boot digits, a hyphen and eight hexadecimal sequence digits, and count distinct boot prefixes. Verify that every row has a valid ID, exactly one boot prefix appears, and the interval lasts at least 86,400 s.

The ESP32 generates the boot prefix at startup and publishes it with each sample's sequence number. The receiver assigns an observation timestamp to buffered or sufficiently delayed telemetry. The trial query selects rows with a null observation timestamp, splits on receipt gaps and counts boot prefixes in the longest interval. [Firmware startup](firmware/sensor_console/telemetry.h#L133), [sample format](firmware/sensor_console/telemetry.h#L313), [receiver timing rule](backend/receiver.py#L56), [trial query](evaluation/live_receipt_run.sql#L2).

| First live receipt (UTC+7) | Last live receipt (UTC+7) | Duration | Live rows with valid IDs | Boot IDs | Largest internal gap |
|---|---|---|---|---|---|
| 19 Dec 2026 10:56:42 | 21 Dec 2026 08:09:37 | 45 h 12 min 55 s | 32,556 of 32,556 | 1 | 7.250 s |

The interval meets the 24-hour delivery criterion. The 15 s allowance can
include a missed sampling period. Establishing operator interventions requires
a timestamped operations log.

To repeat the calculation from the repository root with a consistent room
database snapshot and the SQLite CLI, run:

```sh
sqlite3 -readonly -header -column /path/to/room.sqlite < evaluation/live_receipt_run.sql
```

The query reports UTC. The rolling seven-day retention policy changes the
available rows over time. The [recorded aggregate](evaluation/results/live-receipt-run-20261221.json)
preserves the figures from the December check.

## I.3 Modelled 7-day storage load

Source: `evaluation/results/ket-qua-chay.json` (`storage` block),
`data_origin: local_storage_test_synthetic_input`.

| Metric | Value |
|---|---|
| Records | 120,960 |
| Step | 5 s |
| Window | 2026-02-02T00:00 to 2026-02-09T00:00 (+07:00) |
| Batch insert | 0.764 s |
| Chart points returned | 600 |
| History query times | 295.01, 291.89, 294.68, 291.29, 297.92 ms |
| Median | 294.68 ms |
| Database size | 34,041,856 bytes |

This answers a different question from the live trial: can the storage layer
hold and query a full week at the intended rate. It does not answer the
operational question of whether the device and network stay up for seven
days.

## I.4 Manual interventions

The manual intervention count is the number of times a person acts to restore or maintain service during the trial. For the 45-hour interval the count is **unknown**. The following code explains which events leave evidence.

| Event | How to count it | Code evidence |
|---|---|---|
| Wi-Fi reconnects and the ESP32 resumes publishing queued samples | Zero manual interventions when recovery is automatic | [Wi-Fi auto-reconnect](firmware/sensor_console/telemetry.h#L143), [MQTT retry and replay](firmware/sensor_console/telemetry.h#L345) |
| systemd restarts a failed backend or broker | Zero when systemd performs the restart automatically | [Backend restart policy](deploy/ubuntu/iot-g11.service#L27), [broker restart policy](deploy/ubuntu/iot-g11-mqtt.service#L11) |
| A person issues a dashboard command | Count it only if the operator records that it was a recovery action. Routine fan changes and scheduled tests serve other purposes. | [HTTP handler passes the account name](backend/server.py#L257), [command record stores the actor and creation time](backend/commands.py#L11) |
| A person power-cycles or reflashes the ESP32 to recover service | Count one documented recovery action. A new boot ID alone gives neither the cause nor the actor. | [Boot ID generation](firmware/sensor_console/telemetry.h#L134), [telemetry record](firmware/sensor_console/telemetry.h#L313) |

The project has no dedicated intervention counter. To measure it during the seven-day trial, record the timestamp, operator, action and reason for each recovery in the operations log. Count the documented actions within the trial window.

## I.5 What a complete trial would need

1. A room with the device installed and untouched for seven days.
2. A cron job or script that records the delivery rate daily.
3. A log of every connectivity loss with its time and duration.
4. A log of every manual intervention.
5. A note of any abnormal behaviour.

# Appendix J: Security dossier

Each item from the Chapter 4 Section 4.5.5 checklist with status, reason and
evidence. "Done" requires evidence, not intention.

## J.1 All default passwords changed on every component

**Status: done**

- Devices use per-device MQTT credentials generated by `provision.py`.
- The Mosquitto broker uses generated password files, not the package
  default.
- The dashboard initial passwords come from `bootstrap.json`, written once
  with `umask 077` and readable only by root. The README instructs the owner
  to change them after first login.
- The local demo uses the published demo accounts from `README.md`
  (`quanly` / `quanly-demo`, `giangvien` / `giangvien-demo`); these are
  demo-only and never deployed.

Evidence: `deploy/ubuntu/provision.py`, `backend/access.py` (scrypt hashing,
12 to 256 character policy), README runbook.

## J.2 Each device has its own identity, no shared token or key

**Status: done**

- Each room maps to one `device_id` and one MQTT username. The ACL generated
  per device allows exactly three topics for that room.

```text
user esp32-room01-01
  topic write g11/room01/telemetry
  topic write g11/room01/ack
  topic read  g11/room01/command
```

Evidence: `deploy/ubuntu/provision.py`, `deploy/ubuntu/install.sh`.

## J.3 Encryption enabled on all data channels, no unencrypted public port

**Status: done with a documented exception**

- Public hop: TLS 1.2/1.3 at Nginx, Let's Encrypt certificate, renewal hook.
- Device hop: MQTT over WSS through Nginx `/mqtt`, so the device never sees a
  plain-text channel to the internet.
- Internal hop: MQTT over plain TCP on loopback. Loopback traffic never
  leaves the host, so the team accepted plain TCP for the internal hop.
- Backend HTTP: loopback only.
- Local LAN demo listener: anonymous and unencrypted by design, documented as
  trusted-LAN only.

Evidence: `deploy/ubuntu/nginx-https.conf`, `deploy/ubuntu/mqtt-local.conf`,
`deploy/ubuntu/mqtt-websocket.conf`, README.

## J.4 Devices verify the server certificate

**Status: done**

- The firmware sets `config.broker.verification.certificate` from
  `G11_MQTT_CA_CERT` (ISRG Root X1 PEM). There is no verification-disabling
  call in the source tree.
- The HTTPS clock fallback also uses the same CA bundle.

Evidence: `firmware/sensor_console/telemetry.h` (broker verification),
`firmware/sensor_console/clock_sync.h` (`esp_http_client` with
`cert_pem`). Grep for `skip_cert_common_name_check` or `esp_mqtt_client_...`
with disabled verification returns nothing in `firmware/`.

## J.5 No secrets left in source code or repository

**Status: done**

- `.gitignore` covers `data/`, `wifi_config.h`, `.env`, `*.log`.
- The repository contains `wifi_config.example.h` with placeholders only.
- Secrets on the VPS live in `bootstrap.json` (root 0600), `site.json`
  (root:iot-g11 0640), and Mosquitto passwd and ACL files (0400).
- The repository does not contain any password, token or private key. The
  demo accounts in `README.md` are published demo credentials, not secrets.

Evidence: `.gitignore`, `git grep` for password and secret patterns returns
only documentation and code that reads configuration.

## J.6 API has authentication and authorisation, cross-unit access denied

**Status: done**

- Every API endpoint except login, logout and static files requires a valid
  session cookie.
- A lecturer can only access rooms in their assigned list; a manager only
  rooms in their buildings. The server re-checks access on every request.
- The test [room-isolation HTTP test](tests/test_project.py#L208) exercises 401 for
  anonymous requests and 403 for cross-room access, including `config`
  (manager only) and timetable edits.

Evidence: `backend/server.py` (`selected_room`, `control`),
`backend/access.py` (`Sessions.account`, `save_lecturer`),
`tests/test_project.py::test_permissions_and_room_isolation`.

## J.7 All unneeded ports and network services closed

**Status: done with an operator task**

- Public ports: 80 and 443 only. The broker listeners and backend bind to
  loopback.
- The install script does not configure a firewall. The README instructs the
  operator to close everything except 80, 443 and the SSH management port
  using `ufw` or the provider security group.
- The demo listener is opt-in with `--esp32-lan` and is documented as
  trusted-LAN only.

Evidence: `deploy/ubuntu/nginx-https.conf`, `deploy/ubuntu/mqtt-local.conf`,
`deploy/ubuntu/mqtt-websocket.conf`, README Step 4.

## J.8 Remote firmware update with signature verification and rollback plan

**Status for the physical node remains partial pending a controlled rollback test.**

The operator signs the device ID, increasing release number and SHA-256
image digest with ECDSA P-256 using [ota.py](firmware/ota.py). SSH
publication replaces one private package atomically. The device requests it
over HTTPS with a per-device token. [The endpoint](backend/firmware.py)
serves only hardware IDs. The simulator and dashboard do not distribute releases.

[The updater](firmware/sensor_console/ota.h) checks the signature before
writing the inactive slot, verifies the streamed digest and requires the
ESP-IDF image check before selecting that slot. NVS records the attempted
version to avoid repeated installation after rollback. During the trial
boot the firmware waits at least 30 seconds for MQTT connectivity and a
telemetry PUBACK. This confirms broker receipt only. If the check has not
passed at 180 seconds, it requests rollback. A reset before confirmation
also allows the [ESP-IDF bootloader](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/system/ota.html)
to select the previous valid slot. Use USB recovery if neither slot boots.
The signature check runs in application code. It does not establish hardware
Secure Boot, flash encryption or hardware anti-rollback.

On 25 December 2026 (Vietnam time), the [hardware receipt record](evaluation/results/ota-20261225.json)
shows releases 3 and 4 progressing from trial to confirmed. Release 4 used
Wi-Fi profile 1 and retained automatic mode and the same schedule revision.
Release 2 was attempted but never observed in live telemetry. A serial
reset occurred during testing, so its outcome cannot establish a controlled
rollback.

See the [operator procedure](docs/Runbook_vi.md#cập-nhật-firmware-từ-xa-ota) and
[package and download tests](tests/test_ota.py). A controlled failure
test should record the previous release, forced failure and return to service.

## J.9 Asset inventory with location, firmware version, certificate dates

**Status: partially done**

- Room and device IDs exist in `site.json` and `bootstrap.json`.
- Live telemetry records `firmware_version` on OTA-enabled builds. The radar module records its
  own version in `data/esp32-room01-01/ld2420-truoc-chinh-20261216.json`
  (`firmware v1.6.1`).
- Certificate issue and expiry dates are not recorded in the repository;
  they live in the Let's Encrypt renewal config on the VPS.
- Location: Phòng 101 for the physical sample.

Reason: the team did not create an inventory file. The remaining work is a
small JSON or CSV with one row per device plus the certificate metadata, and
a script to refresh it.

## J.10 Access and admin actions logged, logs protected from deletion

**Status: not done**

- Nginx writes access and error logs, and journald keeps systemd logs for
  the two services. These are host-level logs.
- The backend does not record admin actions (account changes, threshold
  changes, timetable edits) in an application-level audit table.
- Logs are not immutable or write-once.

Reason: application-level audit logging was cut during implementation. The
remaining work is an `audit` table in `accounts.sqlite` plus a retention
policy, and writing the journal to a protected location.

## J.11 Data retention periods and a deletion mechanism on expiry

**Status: done**

- Retention is 7 days per room. The receiver deletes older rows on every
  insert.
- Sessions expire after 8 h and are cleaned on login.
- New presence samples share the seven-day readings policy. No new
  half-hour aggregates are stored. For upgraded databases, `legacy_cleanup`
  prunes remaining counts beyond 28 days on incoming writes.

Evidence: `backend/storage.py` and `backend/access.py`.

## J.12 Legal basis for data collection, consent mechanism and deletion path

**Status: not done**

- Presence is recorded per room in the seven-day measurement history.
  Document the applicable privacy basis and review legacy aggregates.
- There is no consent notice in the dashboard, no documented legal basis,
  and no path for a data subject to request deletion.

Reason: the team documented the gap rather than claiming compliance. The
remaining work is a short privacy notice in the dashboard, a documented
legal basis (legitimate interest of the building operator, or consent), and
a data subject request procedure.

## J.13 Summary table

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Default passwords changed | Done | `provision.py`, `access.py` |
| 2 | Per-device identity | Done | `provision.py` ACLs |
| 3 | Encryption on all channels | Done, internal loopback TCP accepted | Nginx and Mosquitto configs |
| 4 | Devices verify server certificate | Done | `telemetry.h`, `clock_sync.h` |
| 5 | No secrets in repository | Done | `.gitignore`, `wifi_config.example.h` |
| 6 | API authentication and authorisation | Done | `server.py`, tests |
| 7 | Unneeded ports closed | Done, firewall is operator task | Nginx and Mosquitto configs, README |
| 8 | Remote update with signature and rollback | Partial | J.8, controlled rollback drill pending |
| 9 | Asset inventory | Partially done | `bootstrap.json`, radar JSON |
| 10 | Access and admin logging | Not done | No audit table |
| 11 | Retention and deletion | Done | `storage.py`, `access.py`, `planning.py` |
| 12 | Legal basis and consent | Not done | No privacy notice |

# Appendix K: Handover dossier

The handover test is: another team must rebuild the system from this dossier
without asking a question. The dossier below is written for that reader.

## K.1 Instructions to rebuild the system

### K.1.1 Local demo (two commands)

Requirements: Python 3.10 or newer, `mosquitto`, `mosquitto_pub`,
`mosquitto_sub` on the PATH.

```sh
git clone <repository-url> iot-g11 && cd iot-g11
python3 run.py
```

Open `http://127.0.0.1:8080`. Use the local demo accounts listed in the root README. Two simulated rooms run by
default. Ports: HTTP 8080, MQTT 18883. Optional flags:
`--web-port`, `--mqtt-port`, `--no-simulator`, `--site-config`,
`--broker-config`, `--esp32-lan <LAN-IP>`.

### K.1.2 Hardware room (ESP32)

1. Copy `firmware/sensor_console/wifi_config.example.h` to
   `firmware/sensor_console/wifi_config.h` (git ignored).
2. Fill in the Wi-Fi SSID and password, the MQTT URI, the MQTT username and
   password, and, if the URI is `wss://`, the CA certificate PEM.
3. Set `G11_ROOM_ID` and `G11_DEVICE_ID` to match the room in `site.json`.
4. Set `G11_PRESENCE_PIN` if the radar output is not on GPIO33, and
   `G11_RELAY_ACTIVE_HIGH 1` if the relay module triggers on HIGH.
5. Compile with the Arduino ESP32 core 4.0.0, board ESP32 Dev Module,
   library DHT sensor library (Adafruit). Flash by USB. Serial monitor at
   115200.
6. Run the backend with `--esp32-lan <laptop-LAN-IP> --no-simulator` on a
   trusted test LAN. The local listener is anonymous with a topic ACL, so
   never expose it to the internet.
7. For signed updates on this device, create the private key directory once
   with `python3 firmware/ota.py <keys> init`, run
   `python3 firmware/ota.py <keys> configure <device> <version>` before the
   first USB flash to generate `ota_config.h`, and copy the token hash to
   `/etc/iot-g11/firmware/<device>.sha256` on the VPS. Keep the key
   directory, token, `ota_config.h`, binaries and build directories private;
   never commit or share them. See the [operator
   procedure](docs/Runbook_vi.md#cập-nhật-firmware-từ-xa-ota).

### K.1.3 VPS (Ubuntu)

Prerequisites: root on an Ubuntu VPS, DNS A record for the domain pointing
at the VPS. The domain is fixed as `iot.handsomeinformaticsclub.xyz` in the
deploy scripts; change it consistently in `install.sh`, `provision.py` and
the Nginx templates before running.

One-command rebuild (satisfies the rubric's "rebuild with one command"):

```sh
sudo bash deploy/ubuntu/bootstrap.sh
```

The wrapper calls `stage` then `publish` and is safe to re-run: provisioning
keeps existing secrets, certbot keeps a valid certificate, and data is never
touched. If `publish` fails (usually DNS not pointing at the VPS yet, or
port 80 blocked), the system stays in the staged HTTP-only state, the
backend and broker keep running, and the script prints the retry command:

```sh
sudo bash /opt/iot-g11/deploy/ubuntu/install.sh publish
```

The two steps inside the wrapper, if an operator needs them separately:
`stage` installs packages, users, code, write-once secrets, systemd units
and the HTTP-only ACME vhost; `publish` obtains the certificate, installs
the renewal hook, enables the WSS listener (with rollback on broker restart
failure) and installs the HTTPS vhost.

Then configure the ESP32 per K.1.2 with `wss://<domain>/mqtt` and the
credentials from `/etc/iot-g11/bootstrap.json`. Verify:

```sh
systemctl status iot-g11 iot-g11-mqtt nginx
curl -I https://iot.handsomeinformaticsclub.xyz/
```

Only ports 80 and 443 (and 22 for administration) should be public. Close
everything else with `ufw` or the provider security group.

## K.2 Architecture and wiring diagrams

See Appendix C for the architecture and Appendix D for the wiring. Both
match what was installed. The wiring includes the two deviations from the
repository default (presence pin GPIO32, relay active HIGH).

## K.3 Asset inventory

Asset owners follow the role allocation in Section 8.1: Bùi Tiến Dũng owns
the device assets, Nguyễn Gia Khánh owns the VPS and its services, and
Nguyễn Thị Hải Linh owns the backend code that runs there.

| Asset | ID | Location | Firmware version | Installed | Owner | Notes |
|---|---|---|---|---|---|---|
| ESP32 + DHT22 + CO₂ + LD2420 | `esp32-room01-01` | Phòng 101 | Release 4 | Firmware 2026-12-25, original assembly date TO FILL | Bùi Tiến Dũng | Physical sample |
| Relay module (active HIGH, NO) | part of `esp32-room01-01` | Phòng 101 | n/a | same | Bùi Tiến Dũng | Trigger level documented |
| VPS Ubuntu | iot.handsomeinformaticsclub.xyz | VPS provider | n/a | 2026-12 (TO FILL) | Nguyễn Gia Khánh | Nginx, Mosquitto, backend |
| Mosquitto broker | `iot-g11-mqtt.service` | VPS | n/a | same | Nguyễn Gia Khánh | Two listeners, loopback only |
| Backend | `iot-g11.service` | VPS | n/a | same | Nguyễn Gia Khánh (host), Nguyễn Thị Hải Linh (code) | Loopback HTTP 18081 |
| Certificate | Let's Encrypt for the domain | VPS | n/a | see renewal config | Nguyễn Gia Khánh | Renewal hook reloads Nginx |

Certificate issue and expiry dates are visible with:

```sh
sudo certbot certificates
```

## K.4 Operator guide (non-programmer)

The operator does not need to write code. Daily and weekly tasks:

| Task | How | Frequency |
|---|---|---|
| Check the dashboard | Open the browser, sign in, look at the overview | Daily |
| Check presence | Steady green means OT2 is high. Blinking means the ESP32 is holding the last detection. If the LED goes dark while people remain, record the seat, time and fan state. | When detection seems inconsistent |
| Change a threshold | Open Cài đặt, edit the threshold card, save | As needed |
| Edit the timetable | Open Lịch học và quạt, edit the class, save | As needed |
| Manage lecturer accounts | Open Cài đặt and expand Tài khoản giảng viên | As needed |
| Restart the backend after a config change | `sudo systemctl restart iot-g11` | After editing `site.json` |
| Check logs | `journalctl -u iot-g11 -f`, `journalctl -u iot-g11-mqtt -f` | When something looks wrong |
| Back up the data | `sqlite3 /var/lib/iot-g11/room.sqlite ".backup /path/backup.sqlite"` (repeat for each room and accounts) | Weekly |
| Renew the certificate | Automatic via `certbot.timer` | Monthly check |
| Upgrade the code | Copy new source to the VPS, back up SQLite, run `install.sh stage` again | When a new version is ready |

## K.5 Troubleshooting guide

| Symptom | Possible cause | How to fix |
|---|---|---|
| Room shows offline on the dashboard | Device or network down; broker down; wrong credentials | Check `journalctl -u iot-g11-mqtt`; check the device serial output; ping the VPS |
| Fan does not turn on from the dashboard | Device offline; wrong mode; expired command | Check the online badge; switch to manual; resend |
| Command shows timeout | Device did not ACK within 5 s | Check the device serial output; check the clock is valid (`Waiting for NTP` means the clock is not ready) |
| Schedule commands rejected with `Waiting for NTP` | Device clock not synchronised | Wait for SNTP, or configure `G11_CLOCK_HTTPS_URL` and the CA |
| CO₂ shows null | Sensor warming up (180 s) or UART error | Wait 3 minutes after boot; check the UART wiring |
| Presence always CLEAR | Radar output not on the configured pin; radar not powered | Check the pin table in Appendix D; check the serial output |
| Fan behaves inverted | Relay polarity mismatch | Set `G11_RELAY_ACTIVE_HIGH` correctly |
| Dashboard returns 403 on every action | Origin header mismatch | Set `IOT_PUBLIC_ORIGIN` to the actual HTTPS origin |
| Login blocked after several attempts | Rate limit (15 failures in 60 s per IP and account, 10 requests/min at Nginx) | Wait one minute |
| Cannot reach the dashboard | Nginx down; certificate expired; port closed | `systemctl status nginx`, `sudo certbot certificates`, check the firewall |
| History shows gaps | Device was offline; retention deleted old rows | Check the online badge; retention is 7 days by design |

## K.6 Security dossier

See Appendix J. It is part of this dossier.

# Appendix L: Teamwork and peer assessment

## L.1 Role allocation

The team split work by architecture layer, following the Chapter 5.6.1
reference allocation packed into three roles. Each member owns a deliverable
and must be able to present it.

| Member | Role | Scope | Deliverables |
|---|---|---|---|
| Bùi Tiến Dũng | Device lead | Hardware, wiring, firmware, energy, sensor testing | BOM, pin table, firmware sources, circuit and radar test records |
| Nguyễn Thị Hải Linh | Backend and interface lead | Server, database, API, planning, tests, dashboard, simulation | Schema, endpoint list, tests, dashboard views, screenshots, demo script |
| Nguyễn Gia Khánh | Deployment, operations and security lead (VPS owner) | VPS install, TLS, broker ACLs, systemd, provisioning, backup, trial hosting, audit | Install scripts, Nginx and Mosquitto configs, security dossier, handover runbook |

## L.2 Peer assessment

Peer assessment is not recorded in this repository. The table below is the
form to fill in. Each member should rate the others on contribution,
communication and reliability on a 1 to 5 scale, and the average feeds the
teamwork criterion in the rubric.

| Member | Contribution (1-5) | Communication (1-5) | Reliability (1-5) | Average | Comments |
|---|---|---|---|---|---|
| Bùi Tiến Dũng (202416167) | | | | | |
| Nguyễn Gia Khánh (202416803) | | | | | |
| Nguyễn Thị Hải Linh (202416263) | | | | | |

## L.3 Git evidence

The repository history has four commits, all attributed to one author in this
working copy. The team should verify the actual per-member commits and
include the short hashes here.

| Commit | Date | Summary |
|---|---|---|
| `719dd6f` | 2026-11-12 | hello |
| `724d9cb` | 2026-12-18 | complete the system and update operations documentation |
| `ec60891` | 2026-12-18 | document architecture and IoT communication design |
| `8976ea0` | 2026-12-19 | new doc |

Evaluation evidence files record their own capture time and data origin,
which supports the contribution story: the benchmark scripts, simulation
model and field profile were all produced inside the team and are traceable.

## L.4 Risk register

See Chapter 8 section 8.4.

## L.5 Self-assessment against the rubric

The team should fill this in before submission. The weights are from the
course rubric.

| Criterion | Weight | Self-assessment | Evidence |
|---|---|---|---|
| Defining the problem | 10 percent | TO FILL | Chapter 1 |
| Analysis and system design | 25 percent | TO FILL | Chapters 2 and 3, Appendices A to F |
| Building the system | 35 percent | TO FILL | Chapter 4, Appendices D to G |
| Testing | 10 percent | TO FILL | Chapter 5, Appendix H |
| Report and presentation | 15 percent | TO FILL | This report |
| Teamwork | 5 percent | TO FILL | Appendix L |
