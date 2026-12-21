"""Erinnerungen der Familie: einmalig oder wiederkehrend, mit Vorlauf. Die Push-Meldung entsteht beim Abholen (pushes.fetch)."""
import calendar
from datetime import date, datetime, timedelta

MONTHS = {"monthly": 1, "quarterly": 3, "semiannual": 6, "yearly": 12}
REPEAT = {"once": "einmalig", "weekly": "jede Woche", "monthly": "jeden Monat", "quarterly": "alle 3 Monate", "semiannual": "jedes halbe Jahr", "yearly": "jedes Jahr"}
HOUR = 8          # ab dann wird gemeldet
NAG_DAYS = 3      # so oft nach dem Termin, bis es erledigt ist


def following(due: date, repeat: str, day: int) -> date:
    """Nächster Termin. day ist der ursprüngliche Tag, sonst würde aus dem 31. nach dem Februar für immer der 28."""
    if repeat == "weekly":
        return due + timedelta(days=7)
    n = due.year * 12 + due.month - 1 + MONTHS[repeat]
    return date(n // 12, n % 12 + 1, min(day, calendar.monthrange(n // 12, n % 12 + 1)[1]))


def when(due: date, today: date) -> str:
    days = (due - today).days
    if days < 0:
        return "seit gestern überfällig" if days == -1 else f"seit {-days} Tagen überfällig"
    return "heute" if not days else "morgen" if days == 1 else f"in {days} Tagen, am {due:%d.%m.%Y}"


def listing(c, today: date) -> list[dict]:
    out = []
    for r in c.execute("SELECT * FROM reminders WHERE done_at IS NULL ORDER BY due, id"):
        due = date.fromisoformat(r["due"])
        out.append({k: r[k] for k in ("id", "title", "note", "due", "repeat", "lead_days", "last_done")} |
                   {"when": when(due, today), "late": due < today, "now": due - timedelta(days=r["lead_days"]) <= today})
    return out


def add(c, title: str, due: date, repeat="once", lead_days=0, note="") -> int:
    return c.execute("INSERT INTO reminders(title,note,due,day,repeat,lead_days) VALUES (?,?,?,?,?,?)",
                     (title, note, due.isoformat(), due.day, repeat, lead_days)).lastrowid


def done(c, rid: int, today: date) -> dict | None:
    """Erledigt: einmalige verschwinden, wiederkehrende springen auf den nächsten Termin nach heute."""
    r = c.execute("SELECT * FROM reminders WHERE id=? AND done_at IS NULL", (rid,)).fetchone()
    if not r:
        return None
    if r["repeat"] == "once":
        c.execute("UPDATE reminders SET done_at=?, last_done=? WHERE id=?", (today.isoformat(), today.isoformat(), rid))
        return {"next": None}
    due = following(date.fromisoformat(r["due"]), r["repeat"], r["day"])
    while due <= today:
        due = following(due, r["repeat"], r["day"])
    c.execute("UPDATE reminders SET due=?, last_done=? WHERE id=?", (due.isoformat(), today.isoformat(), rid))
    return {"next": due.isoformat()}


def messages(c, now: datetime):
    """Was heute zu melden ist: einmal im Vorlauf, am Tag selbst, danach alle paar Tage. Der Schlüssel verhindert Doppeltes."""
    if now.hour < HOUR:
        return
    today = now.date()
    for r in c.execute("SELECT * FROM reminders WHERE done_at IS NULL").fetchall():
        due = date.fromisoformat(r["due"])
        days = (due - today).days
        if days > r["lead_days"]:
            continue
        stage = "vorher" if days > 0 else f"tag{-days // NAG_DAYS}"
        yield f"erinnerung-{r['id']}-{r['due']}-{stage}", f"⏰ {r['title']}", ". ".join(filter(None, (when(due, today).capitalize(), r["note"])))
