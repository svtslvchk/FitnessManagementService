-- Отчёты для демонстрации PostgreSQL. Скрипт ничего не изменяет.
\set ON_ERROR_STOP on
BEGIN READ ONLY;
SET LOCAL TIME ZONE 'UTC';

-- При необходимости задайте date_from и date_to через psql -v.
\if :{?date_from}
\else
SELECT COALESCE(min(d), CURRENT_DATE)::date AS date_from
FROM (
    SELECT (created_at AT TIME ZONE 'UTC')::date AS d FROM payments
    UNION ALL SELECT (starts_at AT TIME ZONE 'UTC')::date FROM class_sessions
    UNION ALL SELECT (checked_in_at AT TIME ZONE 'UTC')::date FROM visits
) AS dates \gset
\endif
\if :{?date_to}
\else
SELECT (COALESCE(max(d), CURRENT_DATE) + 1)::date AS date_to
FROM (
    SELECT (created_at AT TIME ZONE 'UTC')::date AS d FROM payments
    UNION ALL SELECT (starts_at AT TIME ZONE 'UTC')::date FROM class_sessions
    UNION ALL SELECT (checked_in_at AT TIME ZONE 'UTC')::date FROM visits
) AS dates \gset
\endif
\echo Период: :date_from — :date_to (конец не включается)

\echo Q1. Клиенты с действующим абонементом
SELECT count(*) AS clients,
       count(*) FILTER (WHERE u.is_active) AS active_accounts,
       count(*) FILTER (WHERE u.is_active AND EXISTS (
           SELECT 1 FROM c_analytics_memberships m
           WHERE m.user_id = u.id AND m.in_period
             AND m.status IN ('active', 'frozen')
       )) AS clients_with_live_membership
FROM users u
WHERE u.role = 'client';

\echo Q2. Статусы абонементов
WITH statuses(status) AS (
    VALUES ('active'), ('frozen'), ('expired'), ('exhausted'), ('cancelled')
), totals AS (
    SELECT status, count(*) AS total
    FROM c_analytics_memberships GROUP BY status
)
SELECT s.status, COALESCE(t.total, 0) AS total
FROM statuses s LEFT JOIN totals t USING (status)
ORDER BY s.status;

\echo Q3. Сравнение выручки за одинаковые по длине периоды
WITH bounds AS (
    SELECT :'date_from'::date AS lo, :'date_to'::date AS hi
), periods AS (
    SELECT 'current' AS period, lo, hi FROM bounds
    UNION ALL
    SELECT 'previous', lo - (hi - lo), lo FROM bounds
), totals AS (
    SELECT periods.period,
           count(f.payment_id) FILTER (WHERE operation = 'purchase') AS purchases,
           COALESCE(sum(amount) FILTER (WHERE operation = 'purchase'), 0) AS gross_revenue,
           COALESCE(sum(amount) FILTER (WHERE operation = 'refund'), 0) AS refunds,
           COALESCE(sum(net_amount), 0) AS net_revenue
    FROM periods LEFT JOIN c_analytics_financial_events f
      ON f.event_date >= periods.lo AND f.event_date < periods.hi
    GROUP BY periods.period
)
SELECT c.purchases, c.gross_revenue, c.refunds, c.net_revenue,
       p.net_revenue AS previous_net_revenue,
       c.net_revenue - p.net_revenue AS revenue_change
FROM totals c CROSS JOIN totals p
WHERE c.period = 'current' AND p.period = 'previous';

\echo Q4. Выручка по месяцам
WITH months AS (
    SELECT generate_series(date_trunc('month', :'date_from'::date::timestamp),
                           date_trunc('month', (:'date_to'::date - 1)::timestamp),
                           interval '1 month')::date AS month
), totals AS (
    SELECT date_trunc('month', event_date::timestamp)::date AS month,
           count(*) FILTER (WHERE operation = 'purchase') AS purchases,
           COALESCE(sum(net_amount), 0) AS net_revenue
    FROM c_analytics_financial_events
    WHERE event_date >= :'date_from'::date AND event_date < :'date_to'::date
    GROUP BY 1
)
SELECT m.month, COALESCE(t.purchases, 0) AS purchases,
       COALESCE(t.net_revenue, 0) AS net_revenue
FROM months m LEFT JOIN totals t USING (month)
ORDER BY m.month;

\echo Q5. Популярность тарифов
WITH totals AS (
    SELECT plan_id, count(*) FILTER (WHERE operation = 'purchase') AS purchases,
           sum(net_amount) AS net_revenue
    FROM c_analytics_financial_events
    WHERE event_date >= :'date_from'::date AND event_date < :'date_to'::date
    GROUP BY plan_id
)
SELECT p.name, COALESCE(t.purchases, 0) AS purchases,
       COALESCE(t.net_revenue, 0) AS net_revenue,
       dense_rank() OVER (ORDER BY COALESCE(t.purchases, 0) DESC) AS popularity_rank
FROM membership_plans p LEFT JOIN totals t ON p.id = t.plan_id
ORDER BY popularity_rank, p.id;

\echo Q6. Первые и повторные покупки
SELECT count(*) FILTER (WHERE purchase_number = 1) AS first_purchases,
       count(*) FILTER (WHERE purchase_number > 1) AS repeat_purchases,
       count(DISTINCT user_id) AS unique_buyers
FROM c_analytics_purchases
WHERE event_date >= :'date_from'::date AND event_date < :'date_to'::date;

\echo Q7. Посещаемость по тренерам
WITH grouped AS (
    SELECT trainer_id, count(*) AS sessions, sum(attended) AS visits,
           round(avg(attended) FILTER (WHERE status = 'completed'), 2) AS average_attendance,
           round(100.0 * sum(attended) FILTER (WHERE status = 'completed')
               / NULLIF(sum(capacity) FILTER (WHERE status = 'completed'), 0), 2)
               AS attendance_percent
    FROM c_analytics_session_facts
    WHERE status <> 'cancelled'
      AND starts_at >= :'date_from'::date AND starts_at < :'date_to'::date
    GROUP BY trainer_id
)
SELECT u.full_name, g.sessions, g.visits, g.average_attendance, g.attendance_percent,
       dense_rank() OVER (ORDER BY g.visits DESC) AS rank
FROM grouped g JOIN users u ON u.id = g.trainer_id
ORDER BY rank, g.trainer_id;

\echo Q8. Клиенты с двумя и более посещениями
SELECT u.id, u.full_name, count(*) AS visits
FROM c_analytics_visit_facts v JOIN users u ON u.id = v.user_id
WHERE v.checked_in_at >= :'date_from'::date AND v.checked_in_at < :'date_to'::date
GROUP BY u.id, u.full_name
HAVING count(*) >= 2
ORDER BY visits DESC, u.id
LIMIT 20;

COMMIT;
