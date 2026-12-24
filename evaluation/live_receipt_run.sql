-- Run against a retained room.sqlite snapshot with sqlite3 -readonly.
WITH live AS (
    SELECT id, received, json_extract(payload, '$.sample_id') AS sample_id,
           received - lag(received) OVER (ORDER BY received, id) AS gap_s
    FROM readings
    WHERE observed IS NULL
      AND json_extract(payload, '$.source') = 'hardware'
      AND json_extract(payload, '$.device_id') = 'esp32-room01-01'
), labelled AS (
    SELECT *, sum(CASE WHEN gap_s > 15 THEN 1 ELSE 0 END)
                OVER (ORDER BY received, id) AS run_id,
           CASE WHEN length(sample_id) = 17 AND substr(sample_id, 9, 1) = '-'
                     AND substr(sample_id, 1, 8) NOT GLOB '*[^0-9a-f]*'
                     AND substr(sample_id, 10) NOT GLOB '*[^0-9a-f]*'
                THEN substr(sample_id, 1, 8) END AS boot_id
    FROM live
)
SELECT datetime(min(received), 'unixepoch') AS first_utc,
       datetime(max(received), 'unixepoch') AS last_utc,
       round(max(received) - min(received)) AS elapsed_s,
       count(*) AS live_rows, count(boot_id) AS valid_ids,
       count(DISTINCT boot_id) AS boot_ids,
       round(max(CASE WHEN gap_s <= 15 THEN gap_s END), 3) AS max_internal_gap_s
FROM labelled
GROUP BY run_id
ORDER BY max(received) - min(received) DESC, min(received) DESC
LIMIT 1;
