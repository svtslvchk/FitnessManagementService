"""Аналитика посещений и расписания. Подставляемые идентификаторы берутся только из внутренних списков допустимых значений."""
_FROM = "(CAST(CAST(:date_from AS date) AS timestamp) AT TIME ZONE 'UTC')"
_TO = "(CAST(CAST(:date_to AS date) AS timestamp) AT TIME ZONE 'UTC')"
_FILTER = '''(CAST(:trainer_id AS uuid) IS NULL OR trainer_id=CAST(:trainer_id AS uuid))
 AND (CAST(:room_id AS bigint) IS NULL OR room_id=CAST(:room_id AS bigint))
 AND (CAST(:class_type_id AS bigint) IS NULL OR class_type_id=CAST(:class_type_id AS bigint))'''


def _period(column):
    return f'{column} >= {_FROM} AND {column} < {_TO} AND {_FILTER}'


def _buckets(grain):
    if grain not in ('day','week','month'):
        raise ValueError('Invalid grain')
    return f'''SELECT generate_series(date_trunc('{grain}', CAST(CAST(:date_from AS date) AS timestamp)),
        date_trunc('{grain}', CAST(CAST(:date_to AS date)-1 AS timestamp)), interval '1 {grain}')::date AS period'''


_SESSION_METRICS = '''count(*) AS sessions,
    count(*) FILTER (WHERE status='completed') AS completed_sessions,
    coalesce(sum(scheduled_minutes),0) AS scheduled_minutes,
    coalesce(sum(reserved),0) AS reserved, coalesce(sum(capacity),0) AS capacity,
    coalesce(sum(attended),0) AS visits,
    round(avg(attended) FILTER (WHERE status='completed'),2) AS average_attendance,
    round(100.0 * sum(attended) FILTER (WHERE status='completed') /
        nullif(sum(capacity) FILTER (WHERE status='completed'),0),2) AS attendance_percent,
    round(100.0 * sum(reserved)/nullif(sum(capacity),0),2) AS reservation_percent'''
_BOOKING_METRICS = '''count(*) AS bookings,
    count(*) FILTER (WHERE status='booked') AS booked,
    count(*) FILTER (WHERE status='attended') AS attended,
    count(*) FILTER (WHERE status='no_show') AS no_show,
    count(*) FILTER (WHERE status='cancelled') AS cancelled,
    count(*) FILTER (WHERE status='cancelled_by_club') AS cancelled_by_club,
    round(100.0 * count(*) FILTER (WHERE status IN ('cancelled','cancelled_by_club'))/nullif(count(*),0),2) AS cancellation_percent,
    round(100.0 * count(*) FILTER (WHERE status='no_show')/nullif(count(*),0),2) AS no_show_percent'''


class AttendanceAnalyticsQueries:
    async def attendance_timeline(self, date_from, date_to, grain, **filters):
        buckets = _buckets(grain)
        return await self._rows(f'''WITH buckets AS ({buckets}), counts AS (
            SELECT date_trunc('{grain}', checked_in_at AT TIME ZONE 'UTC')::date AS period,
            count(*) AS visits, count(DISTINCT user_id) AS unique_clients
            FROM public.c_analytics_visit_facts WHERE {_period('checked_in_at')} GROUP BY 1)
            SELECT b.period, coalesce(c.visits,0) AS visits, coalesce(c.unique_clients,0) AS unique_clients
            FROM buckets b LEFT JOIN counts c USING(period) ORDER BY b.period''',
            date_from=date_from,date_to=date_to,**filters)

    async def attendance_clients(self, date_from, date_to, user_id, limit, offset, **filters):
        return await self._rows(f'''WITH counts AS (SELECT user_id,count(*) AS visits
            FROM public.c_analytics_visit_facts WHERE {_period('checked_in_at')}
            AND (CAST(:user_id AS uuid) IS NULL OR user_id=CAST(:user_id AS uuid)) GROUP BY user_id)
            SELECT c.user_id,u.full_name,c.visits FROM counts c JOIN public.users u ON u.id=c.user_id
            ORDER BY c.visits DESC,c.user_id LIMIT :limit OFFSET :offset''',date_from=date_from,date_to=date_to,
            user_id=user_id,limit=limit,offset=offset,**filters)

    async def attendance_slots(self, date_from, date_to, **filters):
        return await self._rows(f'''SELECT extract(isodow FROM checked_in_at AT TIME ZONE 'UTC')::int AS weekday,
            extract(hour FROM checked_in_at AT TIME ZONE 'UTC')::int AS hour,count(*) AS visits
            FROM public.c_analytics_visit_facts WHERE {_period('checked_in_at')}
            GROUP BY 1,2 ORDER BY visits DESC,weekday,hour''',date_from=date_from,date_to=date_to,**filters)

    async def session_groups(self, date_from, date_to, dimension, **filters):
        # Группировка по допустимым измерениям; названия получаются после агрегации без размножения строк.
        key, table, pk, name, metric = {
            'trainer': ('trainer_id','users','id','full_name','visits'),
            'room': ('room_id','rooms','id','name','reservation_percent'),
            'class_type': ('class_type_id','class_types','id','name','visits'),
        }[dimension]
        return await self._rows(f'''WITH grouped AS (SELECT {key} AS entity_id,{_SESSION_METRICS}
            FROM public.c_analytics_session_facts WHERE status<>'cancelled' AND {_period('starts_at')} GROUP BY {key}),
            ranked AS (SELECT g.*,dense_rank() OVER (ORDER BY {metric} DESC NULLS LAST) AS rank FROM grouped g)
            SELECT r.*,d.{name} AS name FROM ranked r JOIN public.{table} d ON d.{pk}=r.entity_id
            ORDER BY rank,entity_id''',date_from=date_from,date_to=date_to,**filters)

    async def schedule_slots(self, date_from, date_to, **filters):
        return await self._rows(f'''SELECT extract(isodow FROM starts_at AT TIME ZONE 'UTC')::int AS weekday,
            extract(hour FROM starts_at AT TIME ZONE 'UTC')::int AS hour,{_SESSION_METRICS}
            FROM public.c_analytics_session_facts WHERE status<>'cancelled' AND {_period('starts_at')}
            GROUP BY 1,2 ORDER BY reservation_percent DESC NULLS LAST,weekday,hour''',date_from=date_from,date_to=date_to,**filters)

    async def session_fill(self, date_from, date_to, limit, offset, **filters):
        return await self._rows(f'''SELECT session_id,starts_at,status,trainer_id,room_id,class_type_id,
            capacity,reserved,attended,round(100.0*reserved/capacity,2) AS reservation_percent,
            CASE WHEN status='completed' THEN round(100.0*attended/capacity,2) END AS attendance_percent
            FROM public.c_analytics_session_facts WHERE status<>'cancelled' AND {_period('starts_at')}
            ORDER BY starts_at,session_id LIMIT :limit OFFSET :offset''',date_from=date_from,date_to=date_to,
            limit=limit,offset=offset,**filters)

    async def booking_summary(self, date_from, date_to, **filters):
        return await self._one(f'''SELECT {_BOOKING_METRICS} FROM public.c_analytics_booking_facts
            WHERE {_period('booked_at')}''',date_from=date_from,date_to=date_to,**filters)

    async def booking_timeline(self, date_from, date_to, grain, **filters):
        buckets = _buckets(grain)
        return await self._rows(f'''WITH buckets AS ({buckets}),counts AS (
            SELECT date_trunc('{grain}',booked_at AT TIME ZONE 'UTC')::date AS period,{_BOOKING_METRICS}
            FROM public.c_analytics_booking_facts WHERE {_period('booked_at')} GROUP BY 1)
            SELECT b.period,coalesce(c.bookings,0) AS bookings,coalesce(c.booked,0) AS booked,
            coalesce(c.attended,0) AS attended,coalesce(c.no_show,0) AS no_show,
            coalesce(c.cancelled,0) AS cancelled,coalesce(c.cancelled_by_club,0) AS cancelled_by_club,
            c.cancellation_percent,c.no_show_percent FROM buckets b LEFT JOIN counts c USING(period) ORDER BY b.period''',
            date_from=date_from,date_to=date_to,**filters)

    async def usage_summary(self,date_from,date_to,**filters):
        return await self._one(f'''SELECT count(*) FILTER (WHERE reason='check_in' AND delta=-1) AS check_in_debits,
            count(*) FILTER (WHERE reason='no_show' AND delta=-1) AS no_show_debits,
            count(*) FILTER (WHERE delta=-1) AS debits,count(*) FILTER (WHERE delta=1) AS compensations,
            -coalesce(sum(delta),0) AS net_visits_used FROM public.c_analytics_usage_facts WHERE {_period('created_at')}''',
            date_from=date_from,date_to=date_to,**filters)

    async def attendance_summary(self, date_from, date_to, **filters):
        return await self._one(f"""SELECT {_SESSION_METRICS}
            FROM public.c_analytics_session_facts WHERE status<>'cancelled' AND {_period('starts_at')}""",
            date_from=date_from, date_to=date_to, **filters)

    async def booking_outcomes(self, date_from, date_to, grain, **filters):
        buckets = _buckets(grain)
        return await self._rows(f"""WITH buckets AS ({buckets}), events AS (
            SELECT cancelled_at AS event_at, 'cancellation' AS event_kind
            FROM public.c_analytics_booking_facts WHERE status IN ('cancelled','cancelled_by_club')
            AND {_period('cancelled_at')}
            UNION ALL
            SELECT ends_at AS event_at, 'no_show' AS event_kind
            FROM public.c_analytics_booking_facts WHERE status='no_show' AND {_period('ends_at')}
        ), counts AS (SELECT date_trunc('{grain}',event_at AT TIME ZONE 'UTC')::date AS period,
            count(*) FILTER (WHERE event_kind='cancellation') AS cancellations,
            count(*) FILTER (WHERE event_kind='no_show') AS no_shows FROM events GROUP BY 1)
        SELECT b.period, coalesce(c.cancellations,0) AS cancellations, coalesce(c.no_shows,0) AS no_shows
        FROM buckets b LEFT JOIN counts c USING(period) ORDER BY b.period""",
        date_from=date_from,date_to=date_to,**filters)
