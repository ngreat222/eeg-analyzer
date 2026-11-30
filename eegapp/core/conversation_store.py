"""Local, project-scoped conversation history. Dataset files and model credentials are independent."""
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4


def new_id():
    return uuid4().hex


def safe_text(value, secrets=()):
    text = str(value)
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[已隐藏]")
    text = re.sub(r"data:[^\s,]*;base64,[a-zA-Z0-9+/=\r\n]+", "[附件内容已省略]", text)
    text = re.sub(r"(?<!\w)(?:sk-|sk_)[A-Za-z0-9_-]{12,}", "[已隐藏]", text)
    return re.sub(r"(?i)(\b(?:bearer\s+|(?:api[_ -]?key|authorization)\s*[:=]\s*[\"']?))[^\s,\"'}]+",
                  r"\1[已隐藏]", text)


class ConversationStore:
    def __init__(self, project_folder):
        self.path = Path(project_folder) / ".biap" / "conversations.sqlite3"

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA secure_delete = ON")
            db.execute("""CREATE TABLE IF NOT EXISTS chats
                (id TEXT PRIMARY KEY, title TEXT NOT NULL, deleted INTEGER NOT NULL,
                 revision INTEGER NOT NULL, payload TEXT NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS current_chat (singleton INTEGER PRIMARY KEY, id TEXT)")
            yield db

    def catalog(self):
        if not self.path.exists():
            return {}, None
        with self.connection() as db:
            rows = db.execute("SELECT id,title,deleted,revision FROM chats ORDER BY rowid").fetchall()
            selected = db.execute("SELECT id FROM current_chat WHERE singleton=1").fetchone()
        return {r["id"]: dict(r) for r in rows}, selected[0] if selected else None

    def select(self, chat_id):
        with self.connection() as db:
            db.execute("INSERT OR REPLACE INTO current_chat VALUES (1,?)", (chat_id,))

    def read(self, chat_id):
        with self.connection() as db:
            row = db.execute("SELECT payload FROM chats WHERE id=? AND deleted=0", (chat_id,)).fetchone()
        if row is None:
            raise ValueError("对话已在其他窗口删除，请重新打开项目。")
        return json.loads(row[0])

    @staticmethod
    def checked(cursor):
        if cursor.rowcount != 1:
            raise ValueError("此对话已在其他窗口修改，请重新打开项目核对。")

    def save(self, entry, payload):
        rev = entry["revision"]
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        with self.connection() as db:
            if rev:
                self.checked(db.execute("UPDATE chats SET title=?,payload=?,revision=revision+1 WHERE id=? AND revision=? AND deleted=0",
                                        (entry["title"], encoded, entry["id"], rev)))
            else:
                db.execute("INSERT INTO chats VALUES (?,?,0,1,?)", (entry["id"], entry["title"], encoded))
        entry["revision"] = rev + 1

    def change(self, entry, title, deleted):
        with self.connection() as db:
            self.checked(db.execute("UPDATE chats SET title=?,deleted=?,revision=revision+1 WHERE id=? AND revision=?",
                                    (title, int(deleted), entry["id"], entry["revision"])))
        entry.update(title=title, deleted=deleted, revision=entry["revision"]+1)

    def purge(self, entry):
        with self.connection() as db:
            self.checked(db.execute("DELETE FROM chats WHERE id=? AND revision=? AND deleted=1",
                                    (entry["id"], entry["revision"])))
