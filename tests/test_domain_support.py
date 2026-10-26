"""Shared helpers for the domain tests: a local fake WHOIS server (asyncio TCP) and data factories.

Imported by the other tests/test_domain*.py modules; it contains no tests itself.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import DomainStatus, InvoiceKind, ProductKind, ServiceStatus
from app.db.models import DomainOrder, DomainTld, Invoice, Service, User
from app.services import whois
from app.texts import common
from app.texts import domain as texts

FREE = 'No match for "{q}".\r\n>>> Last update of whois database: 2026-10-23T08:00:00Z <<<\r\n\r\nNOTICE: legal text\r\n'
TAKEN = (
    "   Domain Name: TAKEN.COM\r\n"
    "   Registry Domain ID: 123456_DOMAIN_COM-VRSN\r\n"
    "   Registrar WHOIS Server: whois.example-registrar.com\r\n"
    "   Creation Date: 2001-02-03T04:05:06Z\r\n"
    "   Registry Expiry Date: 2030-01-15T04:05:06Z\r\n"
    "   Registrar: Example Registrar, Inc.\r\n"
    "   Name Server: NS1.TAKEN.COM\r\n"
    "   Name Server: NS2.TAKEN.COM\r\n"
    ">>> Last update of whois database: 2026-10-23T08:00:00Z <<<\r\n"
)
TAKEN_IR = "% This is the IRNIC Whois server.\ndomain:\t\ttaken.ir\nnserver:\tns1.taken.ir\nexpire-date:\t2027-03-01\n"


class FakeWhois:
    """Answers WHOIS queries from a dict; unknown queries get a "No match" (free) answer."""

    def __init__(self) -> None:
        self.responses: dict[str, str] = {
            "taken.com": TAKEN,
            "weird.com": "Hello, this is not a WHOIS answer\r\n",
            "limited.com": "WHOIS LIMIT EXCEEDED - SEE WWW.PIR.ORG/WHOIS FOR DETAILS\r\n",
            "ir": "% IANA WHOIS server\nrefer:        127.0.0.1\n\ndomain:       IR\nwhois:        127.0.0.1\n",
            "free.ir": "%ERROR:101: no entries found\n",
            "taken.ir": TAKEN_IR,
        }
        self.hang: set[str] = {"slow.com"}
        self.queries: list[str] = []
        self.server: asyncio.base_events.Server | None = None
        self.port = 0

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = (await reader.readline()).decode("utf-8").strip()
            self.queries.append(line)
            if line in self.hang:
                await asyncio.sleep(3)
            answer = self.responses.get(line, FREE.format(q=line.upper()))
            writer.write(answer.encode("utf-8"))
            await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            writer.close()

    async def start(self) -> None:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    def client(self, **kwargs) -> whois.WhoisClient:
        options = {
            "servers": {"com": "127.0.0.1", "net": "127.0.0.1"},
            "iana_server": "127.0.0.1",
            "port": self.port,
            "timeout": 1.0,
            "rdap": False,  # the WHOIS-path tests never touch the network; RDAP / DNS have their own tests
            "doh_resolvers": (),
        }
        options.update(kwargs)
        return whois.WhoisClient(**options)


@pytest.fixture
async def fake_whois():
    server = FakeWhois()
    await server.start()
    whois.set_client(server.client())
    yield server
    whois.set_client(None)
    await server.stop()


# ------------------------------------------------------------------------------------------ data


async def make_tld(
    session: AsyncSession, tld: str = "com", register: int = 400_000, renew: int = 450_000, active: bool = True
) -> DomainTld:
    row = DomainTld(tld=tld, register_price=register, renew_price=renew, is_active=active)
    session.add(row)
    await session.commit()
    return row


async def make_domain(
    session: AsyncSession,
    user_id: int,
    domain: str = "mine.com",
    *,
    status: DomainStatus = DomainStatus.ACTIVE,
    service_status: ServiceStatus = ServiceStatus.ACTIVE,
    years: int = 1,
    expires_at: datetime | None = None,
    nameservers: list[str] | None = None,
    requested: list[str] | None = None,
    reminders: list[int] | None = None,
) -> Service:
    if expires_at is None and service_status != ServiceStatus.PENDING:
        expires_at = datetime.now(timezone.utc) + timedelta(days=200)
    service = Service(
        user_id=user_id,
        kind=ProductKind.DOMAIN.value,
        title=domain,
        status=service_status.value,
        price=400_000,
        expires_at=expires_at,
        reminders_sent=reminders or [],
    )
    session.add(service)
    await session.flush()
    session.add(
        DomainOrder(
            service_id=service.id,
            domain=domain,
            years=years,
            status=status.value,
            nameservers=nameservers or [],
            requested_nameservers=requested or [],
        )
    )
    await session.commit()
    return service


async def balance(session: AsyncSession, user_id: int) -> int:
    session.expire_all()
    return (await session.execute(select(User.balance).where(User.id == user_id))).scalar_one()


async def load(session: AsyncSession, service_id: int) -> tuple[Service, DomainOrder]:
    session.expire_all()
    service = (await session.execute(select(Service).where(Service.id == service_id))).scalar_one()
    order = (await session.execute(select(DomainOrder).where(DomainOrder.service_id == service_id))).scalar_one()
    return service, order


async def domain_services(session: AsyncSession) -> list[Service]:
    session.expire_all()
    return list((await session.execute(select(Service).where(Service.kind == "domain").order_by(Service.id))).scalars())


async def invoice_count(session: AsyncSession, kind: InvoiceKind) -> int:
    return (
        await session.execute(select(func.count()).select_from(Invoice).where(Invoice.kind == kind.value))
    ).scalar_one()


async def open_search(tg) -> None:
    await tg.send("/start")
    await tg.click(common.BTN_BUY_DOMAIN)
    await tg.click(texts.BTN_SEARCH)


async def place_order(tg, domain: str = "free.com", years: int = 1) -> None:
    await open_search(tg)
    await tg.send(domain)
    await tg.click(f"{years} ساله")
    await tg.click(texts.BTN_PAY)
