import asyncio
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Customer, Order


async def orders_with_customers(session: AsyncSession, order_ids: list[int]) -> list[dict]:
    orders = (await session.scalars(select(Order).where(Order.id.in_(order_ids)))).all()
    result = []
    for order in orders:
        customer = await session.get(Customer, order.customer_id)
        result.append({"order": order.id, "customer": customer.name, "total": order.total})
    return result


async def big_spenders(session: AsyncSession, minimum: float) -> list[Order]:
    orders = (await session.scalars(select(Order))).all()
    return [o for o in orders if o.total >= minimum]


async def send_receipts(session: AsyncSession, mailer, order_ids: list[int]) -> int:
    sent = 0
    for order_id in order_ids:
        order = await session.get(Order, order_id)
        mailer.send(order.customer_email, f"Receipt for order {order.id}")
        time.sleep(0.5)
        sent += 1
    return sent


async def refresh_cache(cache, session: AsyncSession) -> None:
    totals = (await session.execute(select(Order.customer_id, Order.total))).all()
    cache.set_many({str(c): t for c, t in totals})
    cache.flush()


async def nightly_job(session: AsyncSession, cache, mailer) -> None:
    refresh_cache(cache, session)
    await asyncio.gather(send_receipts(session, mailer, []))
