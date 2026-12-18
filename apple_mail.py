import email
import email.policy
import html
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse

MAIL_ROOT = Path(os.environ.get("TWIN_MAIL_ROOT", "~/Library/Mail")).expanduser()
SCRIPT_TIMEOUT = 25
APPLE_EVENT_TIMEOUT = 20
LAUNCH_TIMEOUT = 15
CACHE_SECONDS = 60
BODY_LIMIT = 3000
ANSWERED_FLAG = 1 << 2

FDA_NOTE = (
    "Twin can't read Apple Mail's files yet. Open System Settings, go to Privacy & Security, then Full Disk Access, "
    "and turn on Twin (or Terminal or Python if you run Twin from source). Then open the inbox again."
)
NO_MAIL_NOTE = (
    "Apple Mail doesn't have any mail on this Mac yet. Add an account in the Mail app, let it download your mail, "
    "then try again."
)
PERMISSION_NOTE = (
    "Twin isn't allowed to control Mail yet. Open System Settings, go to Privacy & Security, then Automation, "
    "find Twin (or Terminal or Python if you run Twin from source), and turn on Mail."
)
TIMEOUT_NOTE = (
    "Mail took too long to answer. If macOS is asking whether Twin can control Mail, click OK, then try again."
)
NOT_FOUND_NOTE = "I couldn't find that message in your mail anymore."
FAILED_NOTE = "Reading your mail failed: {detail}"

PERMISSION_MARKERS = ("-1743", "not authorized to send apple events", "not allowed to send apple events")
NOT_FOUND_MARKERS = ("-1719", "-1728", "can't get message", "can\u2019t get message")

ROLE_NAMES = {
    "Inbox": ("inbox",),
    "Sent": ("sent", "sent messages", "sent mail", "sent items"),
    "Trash": ("trash", "deleted messages", "deleted items", "bin"),
    "Junk": ("junk", "spam", "junk e-mail", "junk email", "bulk mail"),
    "Archive": ("archive", "archives"),
    "All Mail": ("all mail",),
    "Drafts": ("drafts", "draft"),
}
EMLX_RE = re.compile(r"^(\d+)(?:\.partial)?\.emlx$")

MESSAGE_COLUMNS = """
    m.ROWID, COALESCE(m.subject_prefix, '') || COALESCE(s.subject, ''), a.address, a.comment, m.date_received,
    m.read, m.flagged, m.mailbox, m.conversation_id, su.summary, m.flags, m.automated_conversation,
    m.list_id_hash, m.global_message_id
"""
MESSAGE_FROM = """
    FROM messages m
    LEFT JOIN subjects s ON s.ROWID = m.subject
    LEFT JOIN addresses a ON a.ROWID = m.sender
    LEFT JOIN summaries su ON su.ROWID = m.summary
"""

SELECTED_SCRIPT = """
on run argv
    tell application "Mail"
        with timeout of {timeout} seconds
            set picked to selection
            if picked is {{}} then return ""
            return (id of item 1 of picked) as string
        end timeout
    end tell
end run
"""

REPLY_SCRIPT = """
on run argv
    set target to (item 1 of argv) as integer
    set replyText to item 2 of argv
    tell application "Mail"
        with timeout of {timeout} seconds
            set m to first message of inbox whose id is target
            set r to reply m with opening window
            set content of r to replyText & return & return & (content of r)
        end timeout
    end tell
    return "ok"
end run
"""

SEND_SCRIPT = """
on run argv
    set addresses to item 1 of argv
    set subjectText to item 2 of argv
    set bodyText to item 3 of argv
    set AppleScript's text item delimiters to ","
    set addressList to text items of addresses
    set AppleScript's text item delimiters to ""
    tell application "Mail"
        with timeout of {timeout} seconds
            set msg to make new outgoing message with properties {{subject:subjectText, content:bodyText & return, visible:false}}
            repeat with a in addressList
                tell msg to make new to recipient at end of to recipients with properties {{address:(a as string)}}
            end repeat
            send msg
        end timeout
    end tell
    return "ok"
end run
"""

RUNNING_SCRIPT = 'return application id "com.apple.mail" is running'


class MailError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.message = message


def run_script(script, args=(), timeout=SCRIPT_TIMEOUT):
    source = script.replace("{timeout}", str(APPLE_EVENT_TIMEOUT)).replace("{{", "{").replace("}}", "}")
    try:
        result = subprocess.run(
            ["osascript", "-"] + [str(arg) for arg in args], input=source, capture_output=True, text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise MailError("timeout", TIMEOUT_NOTE)
    except OSError as e:
        raise MailError("failed", FAILED_NOTE.format(detail=e))
    if result.returncode != 0:
        detail = result.stderr.strip()
        lowered = detail.lower()
        if any(marker in lowered for marker in PERMISSION_MARKERS):
            raise MailError("permission", PERMISSION_NOTE)
        if any(marker in lowered for marker in NOT_FOUND_MARKERS):
            raise MailError("not_found", NOT_FOUND_NOTE)
        if "-1712" in lowered:
            raise MailError("timeout", TIMEOUT_NOTE)
        raise MailError("failed", FAILED_NOTE.format(detail=detail[:200] or "unknown error"))
    return result.stdout.rstrip("\n")


def mail_running():
    try:
        return run_script(RUNNING_SCRIPT, timeout=5).strip() == "true"
    except MailError:
        return False


def launch_mail_in_background():
    if mail_running():
        return True
    subprocess.run(["open", "-g", "-j", "-a", "Mail"], check=False, capture_output=True)
    deadline = time.monotonic() + LAUNCH_TIMEOUT
    while time.monotonic() < deadline:
        if mail_running():
            return True
        time.sleep(0.5)
    return False


class _TextExtractor(HTMLParser):
    BLOCKS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "table", "section"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


HTML_RE = re.compile(r"<(html|body|div|p|br|table|span|font)\b", re.I)
WROTE_RE = re.compile(r"^On\b.{0,300}\bwrote:\s*$", re.I | re.S)
ORIGINAL_RE = re.compile(r"^\s*-{2,}\s*(Original Message|Forwarded message)\s*-{2,}\s*$", re.I)
OUTLOOK_FROM_RE = re.compile(r"^\s*From:\s", re.I)
OUTLOOK_NEXT_RE = re.compile(r"^\s*(Sent|Date|To|Subject):\s", re.I)
SIGNATURE_RE = re.compile(r"^\s*(--\s*|Sent from my \w+.*|Get Outlook for .*|Sent from Mail for .*)$", re.I)


def strip_html(text):
    if not HTML_RE.search(text):
        return html.unescape(text)
    parser = _TextExtractor()
    parser.feed(text)
    parser.close()
    return "".join(parser.parts)


def strip_quoted(lines):
    kept = []
    for index, line in enumerate(lines):
        if line.lstrip().startswith(">"):
            continue
        joined = line + " " + (lines[index + 1] if index + 1 < len(lines) else "")
        if line.lstrip().startswith("On ") and (WROTE_RE.match(line.strip()) or WROTE_RE.match(joined.strip())):
            break
        if ORIGINAL_RE.match(line):
            break
        if OUTLOOK_FROM_RE.match(line) and any(OUTLOOK_NEXT_RE.match(nxt) for nxt in lines[index + 1:index + 3]):
            break
        if SIGNATURE_RE.match(line):
            break
        kept.append(line)
    return kept


def clean_body(text, limit=BODY_LIMIT):
    text = strip_html(text or "").replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    lines = [line.rstrip() for line in strip_quoted(text.split("\n"))]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if limit and len(text) > limit:
        cut = text.rfind(" ", 0, limit)
        text = text[:cut if cut > limit * 0.8 else limit].rstrip() + "…"
    return text


def split_sender(sender):
    match = re.match(r'^\s*"?([^"<]*?)"?\s*<([^>]+)>\s*$', sender or "")
    if match:
        name, address = match.group(1).strip(), match.group(2).strip()
        return name or address, address
    sender = (sender or "").strip()
    return sender, sender




def mailbox_role(url):
    path = unquote(urlparse(url or "").path).strip("/")
    name = path.rsplit("/", 1)[-1] if path else (url or "")
    lowered = name.lower()
    for role, names in ROLE_NAMES.items():
        if lowered in names:
            return role, name
    return "Other", name


def version_dir():
    try:
        versions = [p for p in MAIL_ROOT.iterdir() if re.fullmatch(r"V\d+", p.name) and p.is_dir()]
    except PermissionError:
        raise MailError("permission", FDA_NOTE)
    except FileNotFoundError:
        raise MailError("no_mail", NO_MAIL_NOTE)
    except OSError as e:
        raise MailError("failed", FAILED_NOTE.format(detail=e))
    if not versions:
        raise MailError("no_mail", NO_MAIL_NOTE)
    return max(versions, key=lambda p: int(p.name[1:]))


class MailStore:
    def __init__(self):
        self.lock = threading.Lock()
        self.db = None
        self.loaded_at = 0.0
        self.root = None
        self.mailboxes = {}
        self.emlx = {}
        self.emlx_scanned_at = 0.0
        self.total = 0

    def connection(self):
        with self.lock:
            if self.db is not None and time.monotonic() - self.loaded_at < CACHE_SECONDS:
                return self.db
            root = version_dir()
            index = root / "MailData" / "Envelope Index"
            work = tempfile.mkdtemp(prefix="twin-mail-")
            try:
                for suffix in ("", "-wal"):
                    source = Path(str(index) + suffix)
                    if source.exists():
                        shutil.copyfile(source, os.path.join(work, "index" + suffix))
                if not os.path.exists(os.path.join(work, "index")):
                    raise MailError("no_mail", NO_MAIL_NOTE)
                disk = sqlite3.connect(os.path.join(work, "index"))
                memory = sqlite3.connect(":memory:", check_same_thread=False)
                try:
                    disk.backup(memory)
                finally:
                    disk.close()
            except PermissionError:
                raise MailError("permission", FDA_NOTE)
            except sqlite3.Error as e:
                raise MailError("failed", FAILED_NOTE.format(detail=e))
            finally:
                shutil.rmtree(work, ignore_errors=True)
            if self.db is not None:
                self.db.close()
            self.db, self.root, self.loaded_at = memory, root, time.monotonic()
            self.mailboxes = {
                rowid: mailbox_role(url) for rowid, url in memory.execute("SELECT ROWID, url FROM mailboxes")
            }
            self.total = memory.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            return self.db

    def mailbox_ids(self, roles):
        return [rowid for rowid, (role, _) in self.mailboxes.items() if role in roles]

    def to_message(self, row, replied=frozenset()):
        (rowid, subject, address, comment, received, read, flagged, mailbox, conversation, summary, flags,
         automated, list_hash, global_id) = row
        role, mailbox_name = self.mailboxes.get(mailbox, ("Other", ""))
        address = address or ""
        return {
            "id": rowid,
            "subject": (subject or "").strip() or "(no subject)",
            "sender": f"{comment} <{address}>" if comment else address,
            "sender_name": (comment or "").strip() or address,
            "sender_address": address,
            "date": datetime.fromtimestamp(received) if received else None,
            "read": bool(read),
            "flagged": bool(flagged),
            "mailbox": role,
            "mailbox_name": mailbox_name,
            "conversation_id": conversation or 0,
            "snippet": (summary or "").strip(),
            "answered": bool((flags or 0) & ANSWERED_FLAG) or (conversation or 0) in replied,
            "automated": bool(automated),
            "bulk": bool(list_hash),
            "global_id": global_id,
        }

    def query(self, where="", params=(), roles=("Inbox",), count=25):
        db = self.connection()
        if not self.total:
            raise MailError("no_mail", NO_MAIL_NOTE)
        ids = self.mailbox_ids(roles)
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        sql = (f"SELECT {MESSAGE_COLUMNS} {MESSAGE_FROM} WHERE m.deleted = 0 AND m.mailbox IN ({placeholders})"
               f"{' AND ' + where if where else ''} ORDER BY m.date_received DESC LIMIT ?")
        rows = db.execute(sql, list(ids) + list(params) + [int(count)]).fetchall()
        replied = self.replied_conversations()
        return [self.to_message(row, replied) for row in rows]

    def replied_conversations(self):
        db = self.connection()
        ids = self.mailbox_ids(("Sent",))
        if not ids:
            return frozenset()
        placeholders = ",".join("?" * len(ids))
        rows = db.execute(
            f"SELECT DISTINCT conversation_id FROM messages WHERE mailbox IN ({placeholders}) AND conversation_id != 0",
            ids,
        )
        return frozenset(row[0] for row in rows)

    def global_ids(self, roles):
        db = self.connection()
        ids = self.mailbox_ids(roles)
        if not ids:
            return frozenset()
        placeholders = ",".join("?" * len(ids))
        rows = db.execute(
            f"SELECT DISTINCT global_message_id FROM messages WHERE mailbox IN ({placeholders}) AND deleted = 0", ids,
        )
        return frozenset(row[0] for row in rows if row[0])

    def mailbox_summary(self):
        db = self.connection()
        counts = dict(db.execute("SELECT mailbox, COUNT(*) FROM messages WHERE deleted = 0 GROUP BY mailbox"))
        return [(role, name, counts.get(rowid, 0)) for rowid, (role, name) in sorted(self.mailboxes.items())]

    def emlx_path(self, message_id):
        if message_id not in self.emlx and time.monotonic() - self.emlx_scanned_at > CACHE_SECONDS:
            found = {}
            for folder, _, files in os.walk(self.root or version_dir()):
                for name in files:
                    match = EMLX_RE.match(name)
                    if match:
                        key = int(match.group(1))
                        if key not in found or not name.endswith(".partial.emlx"):
                            found[key] = os.path.join(folder, name)
            self.emlx, self.emlx_scanned_at = found, time.monotonic()
        return self.emlx.get(message_id)

    def message(self, message_id, limit=BODY_LIMIT):
        db = self.connection()
        row = db.execute(f"SELECT {MESSAGE_COLUMNS} {MESSAGE_FROM} WHERE m.ROWID = ?", (int(message_id),)).fetchone()
        if row is None:
            raise MailError("not_found", NOT_FOUND_NOTE)
        message = self.to_message(row, self.replied_conversations())
        message["to"] = [
            address for (address,) in db.execute(
                "SELECT a.address FROM recipients r JOIN addresses a ON a.ROWID = r.address "
                "WHERE r.message = ? AND r.type = 0 ORDER BY r.position", (int(message_id),),
            )
        ]
        path = self.emlx_path(int(message_id))
        text = read_emlx_text(path) if path else None
        message["body"] = clean_body(text if text is not None else message["snippet"], limit)
        return message


def read_emlx_text(path):
    try:
        with open(path, "rb") as handle:
            length = int(handle.readline().strip() or 0)
            raw = handle.read(length)
    except PermissionError:
        raise MailError("permission", FDA_NOTE)
    except (OSError, ValueError):
        return None
    parsed = email.message_from_bytes(raw, policy=email.policy.default)
    part = parsed.get_body(preferencelist=("plain", "html"))
    if part is None:
        return None
    try:
        return part.get_content()
    except (LookupError, ValueError):
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", "replace")


STORE = MailStore()


def like(value):
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def list_recent(count=25, unread_only=False, mailboxes=("Inbox",)):
    return STORE.query("m.read = 0" if unread_only else "", (), mailboxes, count)


def search(text="", sender="", since=None, until=None, count=50, mailboxes=("Inbox",)):
    clauses, params = [], []
    if text:
        clauses.append(
            "(s.subject LIKE ? ESCAPE '\\' OR a.address LIKE ? ESCAPE '\\' OR a.comment LIKE ? ESCAPE '\\' "
            "OR su.summary LIKE ? ESCAPE '\\')"
        )
        params += [like(text)] * 4
    if sender:
        clauses.append("(a.address LIKE ? ESCAPE '\\' OR a.comment LIKE ? ESCAPE '\\')")
        params += [like(sender)] * 2
    if since:
        clauses.append("m.date_received >= ?")
        params.append(datetime(since.year, since.month, since.day).timestamp())
    if until:
        clauses.append("m.date_received < ?")
        params.append(datetime(until.year, until.month, until.day).timestamp() + 86400)
    return STORE.query(" AND ".join(clauses), params, mailboxes, count)


def get_message(message_id, limit=BODY_LIMIT):
    return STORE.message(message_id, limit)


def get_selected():
    if not mail_running():
        return None
    picked = run_script(SELECTED_SCRIPT).strip()
    return get_message(int(picked)) if picked.isdigit() else None


def create_reply_draft(message_id, body):
    if not launch_mail_in_background():
        raise MailError("failed", FAILED_NOTE.format(detail="Mail didn't start"))
    return run_script(REPLY_SCRIPT, (int(message_id), body)) == "ok"


def send_message(to, subject, body):
    if not launch_mail_in_background():
        raise MailError("failed", FAILED_NOTE.format(detail="Mail didn't start"))
    addresses = ",".join(to) if isinstance(to, (list, tuple)) else to
    return run_script(SEND_SCRIPT, (addresses, subject, body)) == "ok"
