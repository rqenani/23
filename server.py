
import os
import sqlite3
from typing import Optional, Dict, List
from fastapi import FastAPI, HTTPException, Depends, Request, WebSocket, WebSocketDisconnect, Query, Response
from fastapi.responses import HTMLResponse, FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from datetime import datetime, timedelta
import jwt, bcrypt, csv, io

JWT_SECRET = os.getenv("JWT_SECRET", "super-secret-change-me")
DB_PATH = os.getenv("SQLITE_PATH", "chat.db")

app = FastAPI(title="Qenani Chat API", version="4.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

static_dir = os.path.join(os.path.dirname(__file__), "static")
if os.path.isdir(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

@app.get("/", response_class=HTMLResponse)
def root():
    return FileResponse(os.path.join(static_dir, "login.html"))

@app.get("/chat", response_class=HTMLResponse)
def chat():
    return FileResponse(os.path.join(static_dir, "chat.html"))

# ---------- DB ----------
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = db()
    cur = conn.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS users(
        username TEXT PRIMARY KEY,
        password_hash BLOB NOT NULL,
        display_name TEXT,
        is_admin INTEGER DEFAULT 0,
        is_super INTEGER DEFAULT 0,
        is_blocked INTEGER DEFAULT 0,
        last_seen TEXT
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS messages(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender TEXT NOT NULL,
        receiver TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL,
        read_at TEXT
    )""")
    conn.commit()
    conn.close()
init_db()

# ---------- Models ----------
class SignupIn(BaseModel):
    username: str
    password: str
    display_name: Optional[str] = None

class LoginIn(BaseModel):
    username: str
    password: str

class MsgIn(BaseModel):
    receiver: str
    content: str

class CreateUserIn(BaseModel):
    username: str
    password: str

class BlockUserIn(BaseModel):
    username: str
    block: bool

class SetRoleIn(BaseModel):
    username: str
    role: str  # 'user' | 'admin' | 'super'

# ---------- Auth helpers ----------
def create_token(sub: str) -> str:
    payload = {"sub": sub, "iat": datetime.utcnow(), "exp": datetime.utcnow() + timedelta(days=7)}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid token")

def require_user(request: Request) -> str:
    auth = request.headers.get("Authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = auth.split(" ", 1)[1].strip()
    payload = decode_token(token)
    return payload["sub"]

def is_admin(username: str) -> bool:
    conn = db()
    row = conn.execute("SELECT is_admin FROM users WHERE username=?", (username,)).fetchone()
    conn.close()
    return bool(row and row["is_admin"])

def is_super(username: str) -> bool:
    conn = db()
    row = conn.execute("SELECT is_super FROM users WHERE username=?", (username,)).fetchone()
    conn.close()
    return bool(row and row["is_super"])

def require_admin_user(username: str):
    if not is_admin(username) and not is_super(username):
        raise HTTPException(status_code=403, detail="Admin/Superadmin only")

def require_super_user(username: str):
    if not is_super(username):
        raise HTTPException(status_code=403, detail="Superadmin only")

def now_iso():
    return datetime.utcnow().isoformat()

def get_display_name(username: str) -> str:
    conn = db()
    row = conn.execute("SELECT display_name FROM users WHERE username=?", (username,)).fetchone()
    conn.close()
    return row["display_name"] if row and row["display_name"] else username

# ---------- Superuser init ----------
@app.post("/api/superuser/init")
def superuser_init():
    su = os.getenv("SUPERUSER_USERNAME")
    sp = os.getenv("SUPERUSER_PASSWORD")
    if not su or not sp:
        raise HTTPException(status_code=400, detail="Set SUPERUSER_USERNAME and SUPERUSER_PASSWORD envs first")
    conn = db()
    row = conn.execute("SELECT 1 FROM users WHERE username=?", (su,)).fetchone()
    if row:
        conn.execute("UPDATE users SET is_admin=1, is_super=1 WHERE username=?", (su,))
        conn.commit()
        conn.close()
        return {"ok": True, "msg": "Superuser exists; ensured super flags."}
    pw_hash = bcrypt.hashpw(sp.encode(), bcrypt.gensalt())
    conn.execute("INSERT INTO users(username, password_hash, display_name, is_admin, is_super, is_blocked, last_seen) VALUES(?,?,?,?,?,?,?)",
                 (su, pw_hash, su, 1, 1, 0, now_iso()))
    conn.commit()
    conn.close()
    return {"ok": True, "msg": "Superuser created."}

# ---------- Auth APIs ----------
@app.post("/api/signup")
def api_signup(data: SignupIn):
    if not data.username or not data.password:
        raise HTTPException(status_code=400, detail="Username and password required")
    conn = db()
    if conn.execute("SELECT 1 FROM users WHERE username=?", (data.username,)).fetchone():
        conn.close()
        raise HTTPException(status_code=409, detail="User already exists")
    pw_hash = bcrypt.hashpw(data.password.encode(), bcrypt.gensalt())
    conn.execute("INSERT INTO users(username, password_hash, display_name, last_seen) VALUES(?,?,?,?)",
                 (data.username, pw_hash, data.display_name or data.username, now_iso()))
    conn.commit()
    conn.close()
    token = create_token(data.username)
    return {"token": token, "username": data.username, "display_name": data.display_name or data.username}

@app.post("/api/login")
def api_login(data: LoginIn):
    conn = db()
    row = conn.execute("SELECT username, password_hash, display_name, is_blocked FROM users WHERE username=?", (data.username,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if row["is_blocked"]:
        conn.close()
        raise HTTPException(status_code=403, detail="User is blocked")
    ok = bcrypt.checkpw(data.password.encode(), row["password_hash"] if isinstance(row["password_hash"], (bytes, bytearray)) else bytes(row["password_hash"]))
    if not ok:
        conn.close()
        raise HTTPException(status_code=401, detail="Invalid credentials")
    conn.execute("UPDATE users SET last_seen=? WHERE username=?", (now_iso(), row["username"]))
    conn.commit(); conn.close()
    token = create_token(row["username"])
    return {"token": token, "username": row["username"], "display_name": row["display_name"]}

@app.post("/api/heartbeat")
def api_heartbeat(username: str = Depends(require_user)):
    conn = db()
    conn.execute("UPDATE users SET last_seen=? WHERE username=?", (now_iso(), username))
    conn.commit(); conn.close()
    broadcast({"type":"presence","payload":{"username":username}})
    return {"ok": True}

@app.get("/api/me")
def api_me(username: str = Depends(require_user)):
    return {"username": username, "display_name": get_display_name(username)}

@app.get("/api/users")
def api_users(username: str = Depends(require_user)):
    conn = db()
    rows = conn.execute("SELECT username, display_name, last_seen FROM users ORDER BY username").fetchall()
    users = []
    for r in rows:
        online = False
        if r["last_seen"]:
            try:
                online = (datetime.utcnow() - datetime.fromisoformat(r["last_seen"])) < timedelta(seconds=15)
            except:
                online = False
        users.append({"username": r["username"], "display_name": r["display_name"] or r["username"], "online": online})
    conn.close()
    return {"users": users}

@app.get("/api/messages/global")
def api_messages_global(username: str = Depends(require_user)):
    conn = db()
    rows = conn.execute("SELECT id, sender, receiver, content, created_at, read_at FROM messages WHERE receiver='global' ORDER BY created_at ASC, id ASC").fetchall()
    conn.close()
    return {"messages": [dict(r) for r in rows]}

@app.get("/api/messages/thread")
def api_messages_thread(with_user: str, username: str = Depends(require_user)):
    conn = db()
    rows = conn.execute("""
        SELECT id, sender, receiver, content, created_at, read_at
        FROM messages
        WHERE (sender=? AND receiver=?)
           OR (sender=? AND receiver=?)
        ORDER BY created_at ASC, id ASC
    """, (username, with_user, with_user, username)).fetchall()
    conn.execute("UPDATE messages SET read_at=? WHERE receiver=? AND sender=? AND read_at IS NULL", (now_iso(), username, with_user))
    conn.commit(); conn.close()
    return {"messages": [dict(r) for r in rows]}

@app.get("/api/unread_counts")
def api_unread_counts(username: str = Depends(require_user)):
    conn = db()
    me = conn.execute("SELECT last_seen FROM users WHERE username=?", (username,)).fetchone()
    last_seen = me["last_seen"] if me and me["last_seen"] else None
    counts = {}
    if last_seen:
        c = conn.execute("SELECT COUNT(*) AS c FROM messages WHERE receiver='global' AND created_at>?", (last_seen,)).fetchone()
        counts["global"] = c["c"]
    else:
        counts["global"] = 0
    rows = conn.execute("""
        SELECT sender, COUNT(*) AS c
        FROM messages
        WHERE receiver=? AND read_at IS NULL
        GROUP BY sender
    """, (username,)).fetchall()
    for r in rows:
        counts[r["sender"]] = r["c"]
    conn.close()
    return {"counts": counts}

@app.post("/api/messages")
def api_send_message(data: MsgIn, username: str = Depends(require_user)):
    receiver = data.receiver or "global"
    created = now_iso()
    if receiver != "global":
        conn = db()
        br = conn.execute("SELECT is_blocked FROM users WHERE username=?", (receiver,)).fetchone()
        if not br:
            conn.close()
            raise HTTPException(status_code=404, detail="Receiver not found")
        if br["is_blocked"]:
            conn.close()
            raise HTTPException(status_code=403, detail="Receiver blocked")
        conn.execute("INSERT INTO messages(sender, receiver, content, created_at) VALUES(?,?,?,?)",
                     (username, receiver, data.content, created))
        conn.commit(); conn.close()
    else:
        conn = db()
        conn.execute("INSERT INTO messages(sender, receiver, content, created_at) VALUES(?,?,?,?)",
                     (username, "global", data.content, created))
        conn.commit(); conn.close()
    broadcast({"type":"message","payload":{"sender":username,"receiver":receiver,"content":data.content,"created_at":created}})
    return {"ok": True, "created_at": created}

# ---------- Roles & Admin ----------
@app.get("/api/admin/roles/me")
def api_roles_me(username: str = Depends(require_user)):
    return {"is_admin": is_admin(username), "is_super": is_super(username)}

@app.get("/api/admin/is_admin")
def api_admin_is_admin(username: str = Depends(require_user)):
    return {"is_admin": is_admin(username)}

@app.get("/api/admin/overview")
def api_admin_overview(username: str = Depends(require_user)):
    require_admin_user(username)
    conn = db()
    users = [dict(r) for r in conn.execute("SELECT username, display_name, is_admin, is_super, is_blocked, last_seen FROM users").fetchall()]
    counts = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
    last = [dict(r) for r in conn.execute("SELECT id, sender, receiver, content, created_at FROM messages ORDER BY id DESC LIMIT 50").fetchall()]
    conn.close()
    return {"users": users, "messages_total": counts, "recent_messages": last}

@app.post("/api/admin/create_user")
def api_admin_create_user(data: CreateUserIn, username: str = Depends(require_user)):
    require_admin_user(username)
    if not data.username or not data.password:
        raise HTTPException(status_code=400, detail="username/password required")
    conn = db()
    if conn.execute("SELECT 1 FROM users WHERE username=?", (data.username,)).fetchone():
        conn.close(); raise HTTPException(status_code=409, detail="exists")
    pw_hash = bcrypt.hashpw(data.password.encode(), bcrypt.gensalt())
    conn.execute("INSERT INTO users(username, password_hash, display_name, last_seen) VALUES(?,?,?,?)",
                 (data.username, pw_hash, data.username, now_iso()))
    conn.commit(); conn.close()
    broadcast({"type":"admin","payload":{"action":"create_user","username":data.username}})
    return {"ok": True}

@app.post("/api/admin/block_user")
def api_admin_block_user(data: BlockUserIn, username: str = Depends(require_user)):
    require_admin_user(username)
    conn = db()
    if conn.execute("SELECT 1 FROM users WHERE username=?", (data.username,)).fetchone() is None:
        conn.close(); raise HTTPException(status_code=404, detail="user not found")
    conn.execute("UPDATE users SET is_blocked=? WHERE username=?", (1 if data.block else 0, data.username))
    conn.commit(); conn.close()
    broadcast({"type":"admin","payload":{"action":"block_user","username":data.username,"blocked":data.block}})
    return {"ok": True}

@app.post("/api/admin/set_role")
def api_set_role(data: SetRoleIn, username: str = Depends(require_user)):
    # Only superadmin can set roles
    require_super_user(username)
    role = data.role.strip().lower()
    if role not in ("user","admin","super"):
        raise HTTPException(status_code=400, detail="Invalid role")
    is_admin_val = 1 if role in ("admin","super") else 0
    is_super_val = 1 if role=="super" else 0
    conn = db()
    if conn.execute("SELECT 1 FROM users WHERE username=?", (data.username,)).fetchone() is None:
        conn.close(); raise HTTPException(status_code=404, detail="user not found")
    conn.execute("UPDATE users SET is_admin=?, is_super=? WHERE username=?", (is_admin_val, is_super_val, data.username))
    conn.commit(); conn.close()
    broadcast({"type":"admin","payload":{"action":"set_role","username":data.username,"role":role}})
    return {"ok": True}

@app.get("/api/admin/messages")
def api_admin_messages(sender: Optional[str]=None, receiver: Optional[str]=None,
                       date_from: Optional[str]=None, date_to: Optional[str]=None,
                       limit: int = 200, username: str = Depends(require_user)):
    require_admin_user(username)
    q = "SELECT id, sender, receiver, content, created_at FROM messages WHERE 1=1"
    params: List[str] = []
    if sender:
        q += " AND sender=?"; params.append(sender)
    if receiver:
        q += " AND receiver=?"; params.append(receiver)
    if date_from:
        q += " AND created_at>=?"; params.append(date_from)
    if date_to:
        q += " AND created_at<=?"; params.append(date_to)
    q += " ORDER BY id DESC LIMIT ?"; params.append(limit)
    conn = db()
    rows = conn.execute(q, tuple(params)).fetchall()
    conn.close()
    return {"messages":[dict(r) for r in rows]}

@app.get("/api/admin/export/messages")
def api_export_messages(sender: Optional[str]=None, receiver: Optional[str]=None,
                        date_from: Optional[str]=None, date_to: Optional[str]=None,
                        username: str = Depends(require_user)):
    require_admin_user(username)
    data = api_admin_messages(sender, receiver, date_from, date_to, 100000, username)
    output = io.StringIO(); w = csv.writer(output)
    w.writerow(["id","sender","receiver","content","created_at"])
    for m in data["messages"]:
        w.writerow([m["id"], m["sender"], m["receiver"], m["content"], m["created_at"]])
    output.seek(0)
    headers = {"Content-Disposition": "attachment; filename=messages_export.csv"}
    return StreamingResponse(iter([output.read()]), media_type="text/csv", headers=headers)

@app.get("/api/admin/export/users")
def api_export_users(username: str = Depends(require_user)):
    require_admin_user(username)
    conn = db()
    rows = conn.execute("SELECT username, display_name, is_admin, is_super, is_blocked, last_seen FROM users").fetchall()
    output = io.StringIO(); w = csv.writer(output)
    w.writerow(["username","display_name","is_admin","is_super","is_blocked","last_seen"])
    for r in rows:
        w.writerow([r["username"], r["display_name"], r["is_admin"], r["is_super"], r["is_blocked"], r["last_seen"]])
    conn.close()
    output.seek(0)
    headers = {"Content-Disposition": "attachment; filename=users_export.csv"}
    return StreamingResponse(iter([output.read()]), media_type="text/csv", headers=headers)

@app.delete("/api/admin/message/{msg_id}")
def api_admin_delete_message(msg_id: int, username: str = Depends(require_user)):
    require_admin_user(username)
    conn = db()
    conn.execute("DELETE FROM messages WHERE id=?", (msg_id,))
    conn.commit(); conn.close()
    broadcast({"type":"admin","payload":{"action":"delete_message","id":msg_id}})
    return {"ok": True}

# ---------- WebSocket ----------
clients: Dict[str, List[WebSocket]] = {}

async def ws_register(user: str, ws: WebSocket):
    await ws.accept()
    clients.setdefault(user, []).append(ws)

def ws_unregister(user: str, ws: WebSocket):
    if user in clients and ws in clients[user]:
        clients[user].remove(ws)
    if user in clients and not clients[user]:
        del clients[user]

def broadcast(message: dict):
    for arr in list(clients.values()):
        for ws in list(arr):
            try:
                import anyio
                anyio.from_thread.run(ws.send_json, message)
            except Exception:
                pass

@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket, token: str = Query(...)):
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        username = payload["sub"]
    except Exception:
        await websocket.close(code=4401)
        return
    await ws_register(username, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_unregister(username, websocket)
    except Exception:
        ws_unregister(username, websocket)
