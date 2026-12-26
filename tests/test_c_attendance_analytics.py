"""Интеграционные проверки аналитики посещений и расписания от роли fitness_app."""
import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from app.main import app
from tests.lifecycle_cases import seed_session
from tests.membership_cases import database_owner, headers_for, requires_database, seed_membership, seed_plan, seed_user

pytestmark = requires_database
BASE = '/api/v1/analytics'
PERIOD = {'date_from':'2077-02-01','date_to':'2077-02-04'}
PATHS = ('/attendance/timeline','/attendance/by-client','/attendance/popular-slots',
         '/attendance/by-class-type','/trainers/summary','/rooms/summary','/schedule/slots',
         '/schedule/session-fill','/bookings/summary','/bookings/timeline','/usage/summary',
         '/attendance/summary','/bookings/outcomes-timeline')


def get(client,path,h,params):
    response=client.get(BASE+path,headers=h,params=params)
    assert response.status_code==200,response.text
    return response.json()


async def fixture():
    admin, other = await seed_user('admin'), await seed_user('trainer')
    buyers = [await seed_user() for _ in range(3)]
    plan=await seed_plan()
    start=datetime(2077,2,1,10,tzinfo=UTC)
    memberships=[(await seed_membership(uid,plan,starts_at=start-timedelta(days=5),
                                        expires_at=start+timedelta(days=25)))[0] for uid in buyers]
    session=await seed_session(start)
    async with database_owner() as engine, engine.begin() as conn:
        row=(await conn.execute(text('SELECT trainer_id,room_id,class_type_id FROM public.class_sessions WHERE id=:id'),{'id':session})).mappings().one()
        trainer,room,kind=row['trainer_id'],row['room_id'],row['class_type_id']
        await conn.execute(text("UPDATE public.class_sessions SET status='completed' WHERE id=:id"),{'id':session})
        # Второе завершённое занятие без бронирований и отменённое занятие, исключённое из отчёта.
        for days,status in ((1,'completed'),(2,'cancelled'),(3,'completed')):
            await conn.execute(text('''INSERT INTO public.class_sessions(trainer_id,room_id,class_type_id,starts_at,ends_at,capacity,status)
                VALUES (:trainer,:room,:kind,:starts,:ends,12,:status)'''),dict(trainer=trainer,room=room,kind=kind,
                starts=start+timedelta(days=days),ends=start+timedelta(days=days,minutes=30),status=status))
        for i,status in enumerate(('attended','no_show','cancelled')):
            bid=uuid4()
            await conn.execute(text('''INSERT INTO public.class_bookings(id,session_id,user_id,membership_id,status,booked_at,cancelled_at)
                VALUES (:id,:session,:user,:mid,:status,:booked,:cancelled)'''),dict(id=bid,session=session,user=buyers[i],mid=memberships[i],status=status,
                booked=start-timedelta(hours=1),cancelled=start-timedelta(minutes=30) if status=='cancelled' else None))
            if status=='attended':
                await conn.execute(text('INSERT INTO public.visits(booking_id,checked_in_at,checked_in_by) VALUES (:id,:at,:actor)'),dict(id=bid,at=start,actor=trainer))
            if status in ('attended','no_show'):
                debit=uuid4()
                await conn.execute(text('''INSERT INTO public.membership_usage(id,membership_id,booking_id,delta,reason,created_at)
                    VALUES (:id,:mid,:bid,-1,:reason,:at)'''),dict(id=debit,mid=memberships[i],bid=bid,reason='check_in' if i==0 else 'no_show',at=start+timedelta(hours=i)))
                if i==1:
                    await conn.execute(text('''INSERT INTO public.membership_usage(membership_id,booking_id,delta,reason,compensates_usage_id,created_at)
                        VALUES (:mid,:bid,1,'admin_correction',:debit,:at)'''),dict(mid=memberships[i],bid=bid,debit=debit,at=start+timedelta(hours=2)))
                else:
                    await conn.execute(text('UPDATE public.memberships SET visits_left=visits_left-1 WHERE id=:id'),dict(id=memberships[i]))
    return admin,other,buyers,trainer,room,kind,session


def test_stage2_metrics_and_no_double_counting():
    admin,_,buyers,trainer,room,kind,session=asyncio.run(fixture())
    h=headers_for(admin); params={**PERIOD,'trainer_id':str(trainer)}
    with TestClient(app) as client:
        daily=get(client,'/attendance/timeline',h,params)
        assert [x['visits'] for x in daily]==[1,0,0]
        for grain in ('week','month'):
            assert sum(x['visits'] for x in get(client,'/attendance/timeline',h,{**params,'grain':grain}))==1
        clients=get(client,'/attendance/by-client',h,params)
        assert len(clients)==1 and clients[0]['user_id']==str(buyers[0]) and clients[0]['visits']==1
        assert get(client,'/attendance/by-client',h,{**params,'user_id':str(buyers[1])})==[]
        assert get(client,'/attendance/by-client',h,{**params,'offset':1})==[]
        slots=get(client,'/attendance/popular-slots',h,params)
        assert slots[0]['hour']==10 and slots[0]['visits']==1
        for path in ('/trainers/summary','/rooms/summary','/attendance/by-class-type'):
            row=get(client,path,h,params)[0]
            assert (row['sessions'],row['completed_sessions'],row['visits'],row['capacity'],row['reserved'])==(2,2,1,24,2)
            assert Decimal(row['average_attendance'])==Decimal('0.50')
            assert Decimal(row['attendance_percent'])==Decimal('4.17')
            assert Decimal(row['reservation_percent'])==Decimal('8.33')
        summary=get(client,'/attendance/summary',h,params)
        assert summary['visits']==1 and summary['completed_sessions']==2
        assert Decimal(summary['average_attendance'])==Decimal('0.50')
        schedule=get(client,'/schedule/slots',h,params)
        assert sum(r['sessions'] for r in schedule)==2 and sum(r['visits'] for r in schedule)==1
        assert Decimal(schedule[0]['reservation_percent'])>Decimal(schedule[-1]['reservation_percent'])
        fill=get(client,'/schedule/session-fill',h,{**params,'limit':1})
        assert fill[0]['session_id']==str(session) and fill[0]['attended']==1
        assert len(get(client,'/schedule/session-fill',h,{**params,'offset':1}))==1
        report=get(client,'/bookings/summary',h,params)
        assert (report['bookings'],report['attended'],report['no_show'],report['cancelled'])==(3,1,1,1)
        assert Decimal(report['cancellation_percent'])==Decimal('33.33')
        assert Decimal(report['no_show_percent'])==Decimal('33.33')
        trend=get(client,'/bookings/timeline',h,params)
        assert [r['bookings'] for r in trend]==[3,0,0] and trend[-1]['no_show_percent'] is None
        outcomes=get(client,'/bookings/outcomes-timeline',h,params)
        assert [(r['cancellations'],r['no_shows']) for r in outcomes]==[(1,1),(0,0),(0,0)]
        usage=get(client,'/usage/summary',h,params)
        assert usage=={'check_in_debits':1,'no_show_debits':1,'debits':2,'compensations':1,'net_visits_used':1}
        assert get(client,'/bookings/summary',h,{**params,'room_id':room,'class_type_id':kind})==report
        assert get(client,'/bookings/summary',h,{**params,'room_id':9223372036854775807})['bookings']==0


def test_stage2_access_validation_and_empty():
    async def setup():
        return await seed_user('admin'),await seed_user('trainer'),await seed_user()
    admin,trainer,buyer=asyncio.run(setup()); h=headers_for(admin)
    params={**PERIOD,'trainer_id':str(uuid4())}
    with TestClient(app) as client:
        for path in PATHS:
            assert client.get(BASE+path,params=params).status_code==401
            for uid in (trainer,buyer):
                assert client.get(BASE+path,headers=headers_for(uid),params=params).status_code==403
            assert client.get(BASE+path,headers=h,params={**params,'date_to':'2077-01-01'}).status_code==422
            result=get(client,path,h,params)
            if path in ('/attendance/timeline','/bookings/timeline','/bookings/outcomes-timeline'):
                assert len(result)==3
            elif path=='/attendance/summary':
                assert result['sessions']==0 and result['average_attendance'] is None
            elif path=='/bookings/summary':
                assert result['bookings']==0 and result['cancellation_percent'] is None and result['no_show_percent'] is None
            elif path=='/usage/summary':
                assert result['net_visits_used']==result['debits']==result['compensations']==0
            else:
                assert result==[]
        for path,extra in (('/attendance/timeline',{'grain':'year'}),('/schedule/session-fill',{'limit':101}),
                           ('/attendance/by-client',{'offset':-1}),('/bookings/summary',{'room_id':0}),
                           ('/usage/summary',{'trainer_id':'bad'})):
            assert client.get(BASE+path,headers=h,params={**params,**extra}).status_code==422


def test_stage2_database_view_permissions():
    from app.db.session import session_factory
    async def check():
        async with session_factory() as session:
            assert await session.scalar(text('SELECT current_user'))=='fitness_app'
            for name in ('booking_facts','visit_facts','session_facts','usage_facts'):
                table=f'public.c_analytics_{name}'
                assert await session.scalar(text("SELECT has_table_privilege(:table,'SELECT')"),{'table':table})
                assert not await session.scalar(text("SELECT has_table_privilege(:table,'INSERT,UPDATE,DELETE')"),{'table':table})
                await session.execute(text(f'SELECT * FROM {table} LIMIT 1'))
    asyncio.run(check())
