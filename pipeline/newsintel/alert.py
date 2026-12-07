"""Email of the scheduled pipeline (Data Contract v1.4, section 8.4; alerts 2026-11-09, redesigned 2026-11-20).

Two kinds of email, so that a normal week sends one and a week that needed a person sends two:

- A blocking alert, sent at once, only when the week's Power BI file cannot be built without a person: the weekly
  package fails, the LLM extraction or Step 4 fails, or no daily collection run has finished for two days
  (articles may then be lost). Everything else waits for the summary.
- One weekly summary (newsintel/summary.py) when Step 4 has finished: what was built and delivered, the week's numbers,
  and every warning of the week in plain words. Its subject says whether a person must act.

Mail goes through Gmail SMTP with an app password that the owner saves in a file outside the project
(`password_file`, default ~/.newsintel_smtp_password); the password never appears in the project, in a log or in an
email. An email with the same key is never sent twice: `state/alerts_sent.csv` keeps one row per key. An email that
cannot be sent never stops a job; the reason is printed into the job's log and recorded.
"""
import smtplib
import ssl
import socket
from email.message import EmailMessage
from pathlib import Path

from .common import append_table, now_utc, read_table


class AlertedFailure(RuntimeError):
    """A failure whose email alert has already been sent (or recorded): run.py sends no second one."""


def send_alert(cfg, key, subject, body, dry_run=False):
    """Send one email unless an email with the same key was already sent. Returns True when sent.

    With dry_run the email is printed and nothing is sent or recorded.
    """
    settings = cfg.raw.get("alerts", {})
    full_subject = f"[News pipeline] {subject}"
    footer = (f"\n\nComputer: {socket.gethostname()}\nTime (UTC): {now_utc():%Y-%m-%d %H:%M}\nLogs: {cfg.logs_dir}\n\n"
              "Sent automatically by pipeline/run.py; no reply is read.")
    if dry_run:
        print(f"----- email (dry run, not sent)\nSubject: {full_subject}\n\n{body}{footer}\n----- end of email")
        return False
    log_path = cfg.state_dir / "alerts_sent.csv"
    sent = read_table(log_path)
    if len(sent) and "key" in sent and ((sent.key == key) & (sent.status == "SENT")).any():
        print(f"Email {key!r} already sent; not repeated.")
        return False
    status, detail = "NOT_SENT", ""
    recipients = [r for r in settings.get("recipients", []) if r]
    sender = settings.get("smtp_user", "")
    password_file = Path(settings.get("password_file", "~/.newsintel_smtp_password")).expanduser()
    if not settings.get("enabled", False):
        detail = "alerts disabled in config.toml"
    elif not recipients or not sender:
        detail = "smtp_user or recipients missing in config.toml"
    elif not password_file.exists():
        detail = f"password file {password_file} not found"
    else:
        message = EmailMessage()
        message["From"] = sender
        message["To"] = ", ".join(recipients)
        message["Subject"] = full_subject
        message.set_content(body + footer)
        try:
            password = password_file.read_text(encoding="utf-8").strip().replace(" ", "")
            with smtplib.SMTP_SSL(settings.get("smtp_host", "smtp.gmail.com"), int(settings.get("smtp_port", 465)),
                                  context=ssl.create_default_context(), timeout=60) as server:
                server.login(sender, password)
                server.send_message(message)
            status = "SENT"
        except Exception as exc:                     # never let an email stop a job
            detail = f"{type(exc).__name__}: {str(exc)[:200]}"
    print(f"EMAIL {status}: {subject}" + (f" ({detail})" if detail else ""))
    append_table(log_path, [{"key": key, "status": status, "subject": subject, "detail": detail,
                             "recipients": "; ".join(recipients), "at_utc": now_utc().isoformat()}])
    return status == "SENT"
