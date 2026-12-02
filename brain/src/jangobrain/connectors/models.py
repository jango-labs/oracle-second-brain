from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel


class EmailSummary(BaseModel):
    account: str
    uid: str
    mailbox: str = "INBOX"
    message_id: str | None = None
    subject: str = ""
    sender: str = ""
    to: str = ""
    date: datetime | None = None
    snippet: str = ""
    has_attachments: bool = False


class EmailAttachment(BaseModel):
    filename: str
    content_type: str
    size: int


class EmailMessage(EmailSummary):
    body: str = ""
    attachments: list[EmailAttachment] = []
    raw: bytes = b""


class CalendarEvent(BaseModel):
    calendar: str
    uid: str
    title: str
    start: datetime | date
    end: datetime | date | None = None
    all_day: bool = False
    location: str | None = None
    description: str | None = None
    status: str | None = None
    organizer: str | None = None
