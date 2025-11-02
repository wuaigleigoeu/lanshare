# ==============================================================================
# LAN File Sharer V3.2 - Classroom Management System
# Author: Gemini
# Features: .env config, DB-backed Assignments, Real-time Chat,
#           Student Auth, Auto Attendance, AI Integration via HTTP.
# ==============================================================================

# --- Python Standard Libraries ---
import os
import sys
import socket
import asyncio
import math
import webbrowser
import json
import sqlite3
import uuid
from email.policy import default
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional
from urllib.parse import quote
from collections import deque

# --- GUI for setup ---
import tkinter as tk
from tkinter import filedialog, simpledialog, messagebox

# --- Third-party Libraries ---
import uvicorn
import qrcode
import pandas as pd
import aiofiles
import httpx  # 新增：用于HTTP客户端
from dotenv import load_dotenv
from fastapi import (
    FastAPI, Request, Response, Form, HTTPException, Depends, WebSocket,
    WebSocketDisconnect, status, UploadFile, File
)
from fastapi.responses import RedirectResponse, HTMLResponse, StreamingResponse, JSONResponse, FileResponse
from fastapi.templating import Jinja2Templates
from jose import jwt, JWTError

# Load .env variables
load_dotenv()

# ==============================================================================
# --- 1. CONFIGURATION (from .env) ---
# ==============================================================================
# V3.2: main.py 现在使用 MAIN_HOST 和 MAIN_PORT
HOST = os.getenv("MAIN_HOST", "0.0.0.0")
PORT = int(os.getenv("MAIN_PORT", 8000))
AI_ASSISTANT_URL = f"http://{os.getenv('AI_HOST', '127.0.0.1')}:{os.getenv('AI_PORT', 8001)}"

# Directory Config
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "classroom.db"
HOMEWORK_SUBMISSIONS_DIR = BASE_DIR / "homework_submissions"
SHARE_DIR = BASE_DIR / "shared_files"
ROSTER_DIR = BASE_DIR / "rosters"
ATTENDANCE_DIR = BASE_DIR / "attendance"
CHAT_LOG_DIR = BASE_DIR / "chat_logs"
CONFIG_FILE = BASE_DIR / "config.json"

# Teacher Credentials
TEACHER_USER = os.getenv("TEACHER_NAME", "teacher")
TEACHER_PASS = os.getenv("TEACHER_PASSWD", "admin123")

# Server Config
TOTAL_UPLOAD_MBPS = float(os.getenv("TOTAL_UPLOAD_MBPS", 100.0))
MAX_UPLOAD_SIZE_MB = 3
MAX_UPLOAD_SIZE_BYTES = MAX_UPLOAD_SIZE_MB * 1024 * 1024

# Chat History Config
MAX_HISTORY_IN_MEMORY = int(os.getenv("MAX_HISTORY_IN_MEMORY", 500))
STUDENT_HISTORY_COUNT = int(os.getenv("STUDENT_HISTORY_COUNT", 200))
TEACHER_HISTORY_COUNT = int(os.getenv("TEACHER_HISTORY_COUNT", 500))

# Security
SECRET_KEY = os.getenv("SECRET_KEY") or os.urandom(32).hex()
ALGORITHM = "HS256"

# ==============================================================================
# --- 2. GLOBAL STATE, DB, HTTP CLIENT ---
# ==============================================================================
app = FastAPI()
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# V3.2: 新增一个全局的HTTP客户端
ai_client = httpx.AsyncClient(base_url=AI_ASSISTANT_URL, timeout=120.0)

COURSE_INFO = {
    "class_name": "未设置",
    "course_name": "未设置",
    "roster_path": None,
    "attendance_path": None,
    "chat_log_path": None,
    "students_df": pd.DataFrame(),
}

teacher_ip_lock: Optional[str] = None
active_downloads: Dict[str, asyncio.Event] = {}
attendance_lock = asyncio.Lock()
chat_history: deque = deque(maxlen=MAX_HISTORY_IN_MEMORY)
chat_log_lock = asyncio.Lock()


# V3.2: 不再需要 main.py 里的 AI 队列
# ai_job_queue = asyncio.Queue()

def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_database():
    print("[DB] Initializing database...")
    with get_db_connection() as conn:
        conn.execute('''
                     CREATE TABLE IF NOT EXISTS assignments
                     (
                         id
                         TEXT
                         PRIMARY
                         KEY,
                         title
                         TEXT
                         NOT
                         NULL,
                         status
                         TEXT
                         NOT
                         NULL
                         DEFAULT
                         'new',
                         requirements_md
                         TEXT,
                         rubric_md
                         TEXT,
                         grading_mode
                         TEXT
                         NOT
                         NULL
                         DEFAULT
                         'manual',
                         created_at
                         TEXT
                         NOT
                         NULL
                     )
                     ''')
        conn.execute('''
                     CREATE TABLE IF NOT EXISTS submissions
                     (
                         id
                         INTEGER
                         PRIMARY
                         KEY
                         AUTOINCREMENT,
                         assignment_id
                         TEXT
                         NOT
                         NULL,
                         student_id
                         TEXT
                         NOT
                         NULL,
                         student_name
                         TEXT
                         NOT
                         NULL,
                         status
                         TEXT
                         NOT
                         NULL
                         DEFAULT
                         'submitted',
                         score
                         INTEGER,
                         feedback_md
                         TEXT,
                         submitted_at
                         TEXT
                         NOT
                         NULL,
                         FOREIGN
                         KEY
                     (
                         assignment_id
                     ) REFERENCES assignments
                     (
                         id
                     ) ON DELETE CASCADE,
                         UNIQUE
                     (
                         assignment_id,
                         student_id
                     )
                         )
                     ''')
        conn.execute('''
                     CREATE TABLE IF NOT EXISTS submission_files
                     (
                         id
                         INTEGER
                         PRIMARY
                         KEY
                         AUTOINCREMENT,
                         submission_id
                         INTEGER
                         NOT
                         NULL,
                         original_filename
                         TEXT
                         NOT
                         NULL,
                         stored_path
                         TEXT
                         NOT
                         NULL,
                         FOREIGN
                         KEY
                     (
                         submission_id
                     ) REFERENCES submissions
                     (
                         id
                     ) ON DELETE CASCADE
                         )
                     ''')
        conn.commit()
    print("[DB] Database initialized successfully.")


# ==============================================================================
# --- 3. AI WORKER (Placeholder) ---
# ==============================================================================
# V3.2: 此函数不再需要，AI处理已移至 ai_assistant.py
# async def ai_processor(): ...

# ==============================================================================
# --- 4. HELPER & AUTH FUNCTIONS ---
# ==============================================================================
def get_local_ips() -> List[str]:
    ips = []

    # 方法1：通过连接外部地址获取本机IP
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
        if local_ip and not local_ip.startswith("127."):
            ips.append(local_ip)
        s.close()
    except Exception:
        pass

    # 方法2：通过网络接口获取IP
    if not ips:
        try:
            import platform
            system = platform.system().lower()

            if system == "windows":
                # Windows 系统
                import subprocess
                result = subprocess.run(["ipconfig"], capture_output=True, text=True)
                for line in result.stdout.split('\n'):
                    if "IPv4" in line and ":" in line:
                        ip = line.split(":")[1].strip()
                        if ip and not ip.startswith("127.") and ip.count('.') == 3:
                            ips.append(ip)
            else:
                # Linux/Mac 系统
                import netifaces
                for interface in netifaces.interfaces():
                    addrs = netifaces.ifaddresses(interface)
                    if netifaces.AF_INET in addrs:
                        for link in addrs[netifaces.AF_INET]:
                            ip = link.get('addr', '')
                            if ip and not ip.startswith("127."):
                                ips.append(ip)
        except Exception:
            pass

    # 方法3：回退到原始方法，但增加错误处理
    if not ips:
        try:
            host_name = socket.gethostname()
            # 清理主机名字符串
            if isinstance(host_name, bytes):
                host_name = host_name.decode('utf-8', errors='ignore')
            host_name = host_name.replace('\x00', '').strip()

            if host_name:  # 确保主机名不为空
                for ip in socket.gethostbyname_ex(host_name)[2]:
                    if not ip.startswith("127."):
                        ips.append(ip)
        except Exception:
            pass

    if not ips:
        return ["无法自动检测IP"]

    return sorted(list(set(ips)))


def human_readable_size(size_bytes: int) -> str:
    if size_bytes == 0: return "0B"
    size_name = ("B", "KB", "MB", "GB", "TB");
    i = int(math.floor(math.log(size_bytes, 1024)))
    p = math.pow(1024, i);
    s = round(size_bytes / p, 2);
    return f"{s} {size_name[i]}"


def create_access_token(data: dict) -> str: return jwt.encode(data.copy(), SECRET_KEY, algorithm=ALGORITHM)


def verify_token(token: Optional[str]) -> Optional[dict]:
    if token is None: return None
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        return None


async def get_current_user(request: Request) -> Optional[dict]:
    token = request.cookies.get("access_token")
    return verify_token(token)


# ==============================================================================
# --- 5. DATA HANDLING (Excel/Chat/Files) ---
# ==============================================================================
def load_students_from_roster(roster_path: Path):
    try:
        file_suffix = roster_path.suffix.lower()
        if file_suffix in ['.xlsx', '.xls']:
            df = pd.read_excel(roster_path, header=0)
        elif file_suffix == '.csv':
            df = pd.read_csv(roster_path, encoding='utf-8')
        else:
            raise ValueError(f"不支持的文件类型: {file_suffix}")
        df.columns = df.columns.str.strip()
        if "学号" not in df.columns or "姓名" not in df.columns: raise ValueError("文件必须包含 '学号' 和 '姓名' 两列。")
        df["学号"] = df["学号"].astype(str).str.strip();
        df["姓名"] = df["姓名"].astype(str).str.strip()
        COURSE_INFO["students_df"] = df
    except Exception as e:
        print(f"[ERROR] 读取学生名单失败: {e}", file=sys.stderr)
        COURSE_INFO["students_df"] = pd.DataFrame()


def create_attendance_sheet():
    now = datetime.now()
    date_str = now.strftime("%Y-%m-%d_%H-%M")
    filename = f"签到_{COURSE_INFO['class_name']}_{COURSE_INFO['course_name']}_{date_str}.xlsx"
    COURSE_INFO["attendance_path"] = ATTENDANCE_DIR / filename
    if not COURSE_INFO["students_df"].empty:
        df = COURSE_INFO["students_df"].copy()
        df["签到状态"] = "未签到";
        df["签到时间"] = ""
        try:
            df.to_excel(COURSE_INFO["attendance_path"], index=False)
        except Exception as e:
            print(f"[ERROR] 创建签到表失败: {e}", file=sys.stderr)


async def mark_attendance(student_id: str, name: str):
    if COURSE_INFO.get("attendance_path") is None or COURSE_INFO["students_df"].empty: return
    async with attendance_lock:
        try:
            df = pd.read_excel(COURSE_INFO["attendance_path"])
            idx = df.index[(df["学号"].astype(str) == student_id) & (df["姓名"] == name)].tolist()
            if idx and df.at[idx[0], "签到状态"] == "未签到":
                df.at[idx[0], "签到状态"] = "已签到"
                df.at[idx[0], "签到时间"] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                df.to_excel(COURSE_INFO["attendance_path"], index=False)
        except Exception as e:
            print(f"[ERROR] 更新签到表失败: {e}", file=sys.stderr)


def load_chat_history():
    chat_log_path_str = COURSE_INFO.get("chat_log_path")
    if not chat_log_path_str: return
    log_file = Path(chat_log_path_str)
    if log_file.exists():
        try:
            with open(log_file, 'r', encoding='utf-8') as f:
                for line in f:
                    try:
                        chat_history.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        except Exception as e:
            print(f"[ERROR] 加载聊天记录失败: {e}", file=sys.stderr)


def is_ok_file(file_name):
    except_suffixes = ['.tmp', '.log']  # 示例后缀
    except_start = ['__', '要分享']  # 示例前缀

    # 如果不是以任何例外前缀开头，且不以任何例外后缀结尾，则返回True
    return (not any(file_name.startswith(prefix) for prefix in except_start) and
            not any(file_name.endswith(suffix) for suffix in except_suffixes))


async def save_chat_message(message: dict):
    chat_history.append(message)
    chat_log_path_str = COURSE_INFO.get("chat_log_path")
    if not chat_log_path_str: return
    async with chat_log_lock:
        try:
            with open(chat_log_path_str, 'a', encoding='utf-8') as f:
                f.write(json.dumps(message, ensure_ascii=False) + '\n')
        except Exception as e:
            print(f"[ERROR] 保存聊天记录失败: {e}", file=sys.stderr)


# ==============================================================================
# --- 6. SERVER LIFESPAN & INITIALIZATION ---
# ==============================================================================
def initialize_worker():
    print("[WORKER] 工作进程启动，正在初始化...")
    init_database()
    if not CONFIG_FILE.exists():
        print("[WORKER-ERROR] 找不到配置文件 'config.json'。");
        return
    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        config_data = json.load(f)
    COURSE_INFO.update(config_data)
    log_filename = f"{COURSE_INFO['class_name']}-{COURSE_INFO['course_name']}.log"
    COURSE_INFO["chat_log_path"] = str(CHAT_LOG_DIR / log_filename)
    if COURSE_INFO.get("roster_path"):
        load_students_from_roster(Path(COURSE_INFO["roster_path"]))
        create_attendance_sheet()
        load_chat_history()
        print(f"[WORKER] 成功加载学生名单和 {len(chat_history)} 条聊天记录。")
    else:
        print("[WORKER-ERROR] 配置文件中缺少学生名单路径。")


@app.on_event("startup")
async def startup_event():
    initialize_worker()
    # V3.2: 不再需要启动 ai_processor
    # asyncio.create_task(ai_processor())
    # 启动全局 HTTP 客户端
    await ai_client.__aenter__()


@app.on_event("shutdown")
async def shutdown_event():
    await ai_client.__aexit__(None, None, None)


# ==============================================================================
# --- 7. FastAPI ROUTES (Login, UI, Files, Chat, Submissions) ---
# ==============================================================================
# ... (所有 V3.1 中的路由保持不变, 仅粘贴关键部分) ...
# ... (ConnectionManager, /login, /logout, /app, /assignment/{id}, /download/{file}, /ws) ...
# ... (为简洁起见，此处省略V3.1已有的路由代码) ...
class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}
        self.user_info: Dict[str, dict] = {}

    async def connect(self, websocket: WebSocket, user: dict):
        await websocket.accept()
        client_id = user['id'];
        self.active_connections[client_id] = websocket;
        self.user_info[client_id] = user
        history_count = TEACHER_HISTORY_COUNT if user['role'] == 'teacher' else STUDENT_HISTORY_COUNT
        history_to_send = list(chat_history)[-history_count:]
        if history_to_send: await websocket.send_text(json.dumps({"type": "history", "data": history_to_send}))
        await self.broadcast_user_list()
        await self.broadcast(json.dumps({"type": "system", "message": f"{user['name']} 加入了课堂。"}))

    def disconnect(self, client_id: str) -> Optional[str]:
        if client_id in self.active_connections: del self.active_connections[client_id]
        if client_id in self.user_info: return self.user_info.pop(client_id)['name']
        return None

    async def broadcast(self, message: str):
        for connection in self.active_connections.values(): await connection.send_text(message)

    async def broadcast_user_list(self):
        user_list = [{"name": u["name"], "role": u["role"]} for u in self.user_info.values()]
        user_list.sort(key=lambda x: (x['role'] != 'teacher', x['name']))
        await self.broadcast(json.dumps({"type": "user_list", "data": user_list}))


manager = ConnectionManager()


@app.get("/")
async def root(): return RedirectResponse(url="/student")


@app.get("/student", response_class=HTMLResponse)
async def student_login_page(request: Request): return templates.TemplateResponse("student_login.html",
                                                                                  {"request": request,
                                                                                   "class_name": COURSE_INFO[
                                                                                       "class_name"],
                                                                                   "course_name": COURSE_INFO[
                                                                                       "course_name"]})


@app.get("/teacher", response_class=HTMLResponse)
async def teacher_login_page(request: Request): return templates.TemplateResponse("teacher_login.html",
                                                                                  {"request": request,
                                                                                   "teacher_name": TEACHER_USER})


@app.post("/student/login")
async def handle_student_login(request: Request, name: str = Form(), student_id: str = Form()):
    df = COURSE_INFO["students_df"];
    if df.empty: return templates.TemplateResponse("status.html", {"request": request, "success": False,
                                                                   "message": "错误：学生名单未加载。",
                                                                   "back_url": "/student"})
    sid_c = str(student_id).strip();
    name_c = name.strip()
    match = df[(df["姓名"] == name_c) & (df["学号"] == sid_c)]
    if not match.empty:
        await mark_attendance(sid_c, name_c);
        token_data = {"id": sid_c, "name": name_c, "role": "student"}
        access_token = create_access_token(data=token_data);
        response = RedirectResponse(url="/app", status_code=status.HTTP_303_SEE_OTHER)
        response.set_cookie(key="access_token", value=access_token, httponly=True);
        return response
    else:
        return templates.TemplateResponse("status.html",
                                          {"request": request, "success": False, "message": "登录失败：姓名或学号错误。",
                                           "back_url": "/student"})


@app.post("/teacher/login")
async def handle_teacher_login(request: Request, name: str = Form(), password: str = Form()):
    global teacher_ip_lock;
    ip = request.client.host
    if password == TEACHER_PASS:
        if teacher_ip_lock is None:
            teacher_ip_lock = ip
        elif teacher_ip_lock != ip:
            return templates.TemplateResponse("status.html", {"request": request, "success": False,
                                                              "message": "登录失败：已有另一位教师登录。",
                                                              "back_url": "/teacher"})
        token_data = {"id": f"teacher_{name}", "name": name, "role": "teacher"};
        access_token = create_access_token(data=token_data)
        response = RedirectResponse(url="/app", status_code=status.HTTP_303_SEE_OTHER);
        response.set_cookie(key="access_token", value=access_token, httponly=True);
        return response
    else:
        return templates.TemplateResponse("status.html",
                                          {"request": request, "success": False, "message": "登录失败：密码错误。",
                                           "back_url": "/teacher"})


@app.get("/logout")
async def logout(request: Request):
    response = RedirectResponse(url="/student", status_code=status.HTTP_303_SEE_OTHER);
    response.delete_cookie("access_token");
    return response


@app.get("/app", response_class=HTMLResponse)
async def main_app(request: Request, user: Optional[dict] = Depends(get_current_user)):
    if not user: return RedirectResponse(url="/student")
    files_info = []
    for f in SHARE_DIR.iterdir():
        if f.is_file() and is_ok_file(f.name):
            stat = f.stat()
            files_info.append({"name": f.name, "size": human_readable_size(stat.st_size)})
    with get_db_connection() as conn:
        if user['role'] == 'teacher':
            assignments_cursor = conn.execute("SELECT * FROM assignments ORDER BY created_at DESC");
            assignments = [dict(row) for row in assignments_cursor]
        else:
            assignments_cursor = conn.execute(
                "SELECT * FROM assignments WHERE status != 'new' ORDER BY created_at DESC");
            assignments = []
            for row in assignments_cursor:
                assignment = dict(row)
                submission = conn.execute(
                    "SELECT status, score FROM submissions WHERE assignment_id = ? AND student_id = ?",
                    (assignment['id'], user['id'])).fetchone()
                if submission:
                    assignment['submission_status'] = submission['status']; assignment['submission_score'] = submission[
                        'score']
                else:
                    assignment['submission_status'] = 'unsubmitted'
                assignments.append(assignment)
    return templates.TemplateResponse("main_ui_v3.html",
                                      {"request": request, "user_info": user, "shared_files": files_info,
                                       "assignments": assignments})


# --- Assignment Detail Page (MODIFIED FOR V3.2.1) ---
@app.get("/assignment/{assignment_id}", response_class=HTMLResponse)
async def assignment_detail_page(
    request: Request,
    assignment_id: str,
    user: Optional[dict] = Depends(get_current_user)
):
    if not user: return RedirectResponse(url="/student")

    with get_db_connection() as conn:
        assignment_row = conn.execute("SELECT * FROM assignments WHERE id = ?", (assignment_id,)).fetchone() # Renamed to assignment_row for clarity

    if not assignment_row: raise HTTPException(404, "Assignment not found")

    # FIX: Convert sqlite3.Row to a standard Python dictionary
    assignment = dict(assignment_row)

    # --- Teacher View ---
    if user['role'] == 'teacher':
        # Now passing a dictionary, which |tojson works with
        return templates.TemplateResponse("assignment_detail.html", {
            "request": request,
            "user_info": user,
            "assignment": assignment # Pass the dictionary
        })

    # --- Student View ---
    if assignment['status'] == 'new':
        return templates.TemplateResponse("status.html", {"request": request, "success": False, "message": "该作业尚未发布", "back_url": "/app"})

    with get_db_connection() as conn:
        submission_row = conn.execute("SELECT * FROM submissions WHERE assignment_id = ? AND student_id = ?", (assignment_id, user['id'])).fetchone()
        submission = dict(submission_row) if submission_row else None # Also convert here
        submission_files = []
        if submission:
            files_cursor = conn.execute("SELECT * FROM submission_files WHERE submission_id = ?", (submission['id'],))
            submission_files = [dict(row) for row in files_cursor] # Also convert here

    return templates.TemplateResponse("assignment_student_view.html", {
        "request": request,
        "user_info": user,
        "assignment": assignment, # Pass the dictionary
        "submission": submission, # Pass the dictionary or None
        "submission_files": submission_files, # Pass list of dictionaries
        "max_upload_mb": MAX_UPLOAD_SIZE_MB
    })


@app.get("/download/{filename:path}")
async def download_file(filename: str, user: Optional[dict] = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    file_path = SHARE_DIR / filename
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    if filename.startswith('__'):
        raise HTTPException(status_code=403, detail="此文件无需下载")
    client_id = user['id']
    active_downloads[client_id] = asyncio.Event()
    try:
        num_downloaders = len(active_downloads)
        current_bw_mbps = TOTAL_UPLOAD_MBPS / num_downloaders if num_downloaders > 0 else TOTAL_UPLOAD_MBPS
        headers = {'Content-Disposition': f'attachment; filename*=UTF-8\'\'{quote(filename)}'}
        return StreamingResponse(throttled_file_iterator(file_path, current_bw_mbps),
                                 media_type="application/octet-stream", headers=headers)
    finally:
        if client_id in active_downloads:
            del active_downloads[client_id]


async def throttled_file_iterator(file_path: Path, bw_limit_mbps: float):
    chunk_size = 1024 * 64;
    rate_limit_bytes = bw_limit_mbps * 1024 * 1024
    delay = chunk_size / rate_limit_bytes if rate_limit_bytes > 0 else 0
    with open(file_path, mode="rb") as file:
        while True:
            chunk = file.read(chunk_size)
            if not chunk:
                break
            yield chunk
        if delay > 0:
            await asyncio.sleep(delay)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    token = websocket.cookies.get("access_token")
    user = verify_token(token)
    if user is None: await websocket.close(code=status.WS_1008_POLICY_VIOLATION); return
    await manager.connect(websocket, user)
    try:
        while True:
            data = await websocket.receive_text();
            message_obj = {"type": "chat", "sender": user['name'], "role": user['role'], "message": data,
                           "timestamp": datetime.now().strftime("%H:%M")}
            await save_chat_message(message_obj);
            await manager.broadcast(json.dumps(message_obj))
    except WebSocketDisconnect:
        user_name = manager.disconnect(user['id'])
        if user_name: await manager.broadcast_user_list(); await manager.broadcast(
            json.dumps({"type": "system", "message": f"{user_name} 离开了课堂。"}))


@app.get("/submissions/download/{file_id}", response_class=FileResponse)
async def download_submission_file(file_id: int, user: Optional[dict] = Depends(get_current_user)):
    if not user: raise HTTPException(401, "Not authenticated")
    with get_db_connection() as conn:
        file_info = conn.execute(
            "SELECT sf.*, s.student_id FROM submission_files sf JOIN submissions s ON sf.submission_id = s.id WHERE sf.id = ?",
            (file_id,)).fetchone()
    if not file_info: raise HTTPException(404, "File not found")
    if user['role'] != 'teacher' and file_info['student_id'] != user['id']: raise HTTPException(403,
                                                                                                "Permission denied")
    file_path = Path(file_info['stored_path'])
    if not file_path.exists(): raise HTTPException(404, "File not found on disk")
    return FileResponse(file_path, filename=file_info['original_filename'])


# ==============================================================================
# --- 8. API ROUTES (Homework - Teacher) ---
# ==============================================================================
async def get_teacher_user(user: Optional[dict] = Depends(get_current_user)):
    if not user or user['role'] != 'teacher': raise HTTPException(status_code=403, detail="Permission denied")
    return user


@app.post("/api/assignments", response_class=JSONResponse)
async def create_assignment(request: Request, user: dict = Depends(get_teacher_user)):
    data = await request.json();
    new_id = str(uuid.uuid4());
    created_at = datetime.now().isoformat()
    (HOMEWORK_SUBMISSIONS_DIR / new_id).mkdir(exist_ok=True)
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO assignments (id, title, status, requirements_md, rubric_md, grading_mode, created_at) VALUES (?, ?, 'new', ?, ?, ?, ?)",
            (new_id, data['title'], data['requirements_md'], data['rubric_md'], data['grading_mode'], created_at))
        conn.commit()
    return {"status": "success", "new_assignment_id": new_id}


@app.put("/api/assignments/{assignment_id}", response_class=JSONResponse)
async def update_assignment(assignment_id: str, request: Request, user: dict = Depends(get_teacher_user)):
    data = await request.json()
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE assignments SET title = ?, requirements_md = ?, rubric_md = ?, grading_mode = ?, status = ? WHERE id = ?",
            (data['title'], data['requirements_md'], data['rubric_md'], data['grading_mode'], data['status'],
             assignment_id))
        conn.commit()
    return {"status": "success", "updated_assignment_id": assignment_id}


@app.delete("/api/assignments/{assignment_id}", response_class=JSONResponse)
async def delete_assignment(assignment_id: str, user: dict = Depends(get_teacher_user)):
    with get_db_connection() as conn: conn.execute("DELETE FROM assignments WHERE id = ?",
                                                   (assignment_id,)); conn.commit()
    return {"status": "success", "deleted_assignment_id": assignment_id}


@app.get("/api/assignments/{assignment_id}/submissions", response_class=JSONResponse)
async def get_submissions_for_assignment(assignment_id: str, user: dict = Depends(get_teacher_user)):
    with get_db_connection() as conn:
        submissions_cursor = conn.execute(
            "SELECT * FROM submissions WHERE assignment_id = ? ORDER BY submitted_at DESC", (assignment_id,))
        submissions = [dict(row) for row in submissions_cursor]
    total_submissions = len(submissions)
    graded_submissions = [s for s in submissions if s['status'] == 'graded' and s['score'] is not None]
    average_score = sum(s['score'] for s in graded_submissions) / len(graded_submissions) if graded_submissions else 0
    return {"stats": {"total_submissions": total_submissions, "average_score": round(average_score, 1),
                      "common_mistakes": "N/A"}, "submissions": submissions}


@app.post("/api/submissions/{submission_id}/grade", response_class=JSONResponse)
async def grade_submission(submission_id: int, request: Request, user: dict = Depends(get_teacher_user)):
    data = await request.json()
    with get_db_connection() as conn:
        conn.execute("UPDATE submissions SET status = 'graded', score = ?, feedback_md = ? WHERE id = ?",
                     (data['score'], data['feedback_md'], submission_id))
        conn.commit()
    return {"status": "success", "graded_submission_id": submission_id}


@app.delete("/api/submissions/{submission_id}", response_class=JSONResponse)
async def return_submission(submission_id: int, user: dict = Depends(get_teacher_user)):
    with get_db_connection() as conn: conn.execute("DELETE FROM submissions WHERE id = ?",
                                                   (submission_id,)); conn.commit()
    return {"status": "success", "deleted_submission_id": submission_id}


@app.get("/api/assignments/{assignment_id}/export", response_class=FileResponse)
async def export_grades(assignment_id: str, user: dict = Depends(get_teacher_user)):
    if COURSE_INFO["students_df"].empty: raise HTTPException(status_code=400, detail="Student roster not loaded")
    with get_db_connection() as conn:
        assignment_title = conn.execute("SELECT title FROM assignments WHERE id = ?", (assignment_id,)).fetchone()[
            'title']
        grades_cursor = conn.execute(
            "SELECT student_id, student_name, score, status, feedback_md FROM submissions WHERE assignment_id = ?",
            (assignment_id,))
        grades_df = pd.DataFrame(grades_cursor, columns=['学号', '提交姓名', '分数', '状态', '评语']);
        grades_df['学号'] = grades_df['学号'].astype(str)
    roster_df = COURSE_INFO["students_df"].copy();
    roster_df['学号'] = roster_df['学号'].astype(str)
    final_df = roster_df.merge(grades_df, on='学号', how='left')
    export_filename = f"成绩_{assignment_title}_{datetime.now().strftime('%Y%m%d')}.xlsx"
    export_path = HOMEWORK_SUBMISSIONS_DIR / assignment_id / export_filename
    final_df.to_excel(export_path, index=False)
    return FileResponse(export_path, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        filename=export_filename)


# ==============================================================================
# --- 9. API ROUTES (Homework - Student) ---
# ==============================================================================
@app.post("/api/assignments/{assignment_id}/submit", response_class=JSONResponse)
async def submit_assignment(assignment_id: str, files: List[UploadFile] = File(...),
                            user: dict = Depends(get_current_user)):
    if user['role'] != 'student': raise HTTPException(status_code=403, detail="Only students can submit.")
    with get_db_connection() as conn:
        assignment = conn.execute("SELECT status FROM assignments WHERE id = ?", (assignment_id,)).fetchone()
        if not assignment: raise HTTPException(status_code=404, detail="Assignment not found")
        if assignment['status'] != 'published': raise HTTPException(status_code=400,
                                                                    detail="作业已截止或未发布，无法提交。")
        submission = conn.execute("SELECT id FROM submissions WHERE assignment_id = ? AND student_id = ?",
                                  (assignment_id, user['id'])).fetchone()
        if submission: raise HTTPException(status_code=400, detail="您已经提交过此作业，请勿重复提交。")
        total_size = 0;
        if not files: raise HTTPException(status_code=400, detail="未上传任何文件。")
        for f in files:
            f.file.seek(0, 2);
            file_size = f.file.tell();
            f.file.seek(0)
            if file_size > MAX_UPLOAD_SIZE_BYTES: raise HTTPException(status_code=413,
                                                                      detail=f"文件 '{f.filename}' 超过 {MAX_UPLOAD_SIZE_MB}MB 限制。")
            total_size += file_size
        if total_size > MAX_UPLOAD_SIZE_BYTES: raise HTTPException(status_code=413,
                                                                   detail=f"总文件大小超过 {MAX_UPLOAD_SIZE_MB}MB 限制。")
        try:
            cursor = conn.cursor();
            submitted_at = datetime.now().isoformat()
            cursor.execute(
                "INSERT INTO submissions (assignment_id, student_id, student_name, status, submitted_at) VALUES (?, ?, ?, 'submitted', ?)",
                (assignment_id, user['id'], user['name'], submitted_at))
            submission_id = cursor.lastrowid
            submission_dir = HOMEWORK_SUBMISSIONS_DIR / assignment_id / user['id'];
            submission_dir.mkdir(parents=True, exist_ok=True)
            for f in files:
                original_filename = "".join(c for c in f.filename if c.isalnum() or c in ('.', '_', '-')).strip()
                stored_filename = f"{uuid.uuid4()}_{original_filename}";
                stored_path = submission_dir / stored_filename
                try:
                    async with aiofiles.open(stored_path, 'wb') as out_file:
                        while content := await f.read(1024 * 1024): await out_file.write(content)
                except Exception as e:
                    raise HTTPException(status_code=500, detail=f"Error saving file: {e}")
                finally:
                    await f.close()
                cursor.execute(
                    "INSERT INTO submission_files (submission_id, original_filename, stored_path) VALUES (?, ?, ?)",
                    (submission_id, original_filename, str(stored_path)))
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback(); raise HTTPException(status_code=400, detail="您已经提交过此作业。")
        except Exception as e:
            conn.rollback(); print(f"[ERROR] Submission failed: {e}"); raise HTTPException(status_code=500,
                                                                                           detail=f"Database error during submission: {e}")
    return {"status": "success", "submission_id": submission_id}


# ==============================================================================
# --- 10. API ROUTES (AI Integration - V3.2) ---
# ==============================================================================
@app.post("/api/ai/generate_assignment", response_class=JSONResponse)
async def ai_generate_assignment(request: Request, user: dict = Depends(get_teacher_user)):
    """(V3.2) 向 AI 助手服务请求生成作业"""
    try:
        data = await request.json()
        response = await ai_client.post("/api/ai/generate-assignment", json={"prompt": data.get('prompt')})
        response.raise_for_status()  # 如果 AI 服务返回 4xx 或 5xx，则抛出异常
        return response.json()
    except httpx.ConnectError:
        raise HTTPException(status_code=503, detail="AI 助手服务未运行，请先启动 ai_assistant.py。")
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=e.response.status_code, detail=f"AI 服务错误: {e.response.text}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI 请求失败: {e}")


@app.post("/api/submissions/{submission_id}/regrade", response_class=JSONResponse)
async def ai_regrade_submission(submission_id: int, user: dict = Depends(get_teacher_user)):
    """(V3.2) 向 AI 助手服务提交一个异步批改任务"""
    with get_db_connection() as conn:
        submission = conn.execute("SELECT * FROM submissions WHERE id = ?", (submission_id,)).fetchone()
        if not submission: raise HTTPException(status_code=404, detail="Submission not found")
        if submission['status'] == 'grading': return {"status": "already_grading"}

        assignment = conn.execute("SELECT rubric_md FROM assignments WHERE id = ?",
                                  (submission['assignment_id'],)).fetchone()
        files_cursor = conn.execute("SELECT stored_path FROM submission_files WHERE submission_id = ?",
                                    (submission_id,))
        file_paths = [row['stored_path'] for row in files_cursor]

    if not file_paths:
        raise HTTPException(status_code=400, detail="该学生未提交任何文件，AI无法批改。")

    # 准备要发送给 AI 助手的作业数据
    job_data = {
        "submission_id": submission_id,
        "rubric_md": assignment['rubric_md'],
        "file_paths": file_paths
    }

    try:
        response = await ai_client.post("/api/ai/submit-grading-job", json=job_data)
        response.raise_for_status()

        # 标记为"批改中"
        with get_db_connection() as conn:
            conn.execute("UPDATE submissions SET status = 'grading' WHERE id = ?", (submission_id,))
            conn.commit()

        return response.json()
    except httpx.ConnectError:
        raise HTTPException(status_code=503, detail="AI 助手服务未运行，请先启动 ai_assistant.py。")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI 任务提交失败: {e}")


# --- 新增: AI 回调接口 ---
@app.post("/api/internal/grading-complete", response_class=JSONResponse)
async def handle_ai_grading_callback(request: Request):
    """
    (V3.2) 接收来自 AI 助手的批改结果并更新数据库。
    这应该是一个内部接口，不暴露给学生或教师。
    """
    try:
        data = await request.json()
        submission_id = data['submission_id']

        with get_db_connection() as conn:
            conn.execute(
                "UPDATE submissions SET status = ?, score = ?, feedback_md = ? WHERE id = ?",
                (data['status'], data.get('score'), data.get('feedback_md'), submission_id)
            )
            conn.commit()

        print(f"[CALLBACK] 成功接收并更新 AI 批改结果 (Submission ID: {submission_id})")
        # TODO: 在 V3.3 中，通过 WebSocket 向教师端推送实时更新

        return {"status": "received"}
    except Exception as e:
        print(f"[ERROR] AI 回调处理失败: {e}")
        raise HTTPException(status_code=500, detail="Callback processing failed")


# ==============================================================================
# --- 11. MAIN EXECUTION (GUI & LAUNCHER) ---
# ==============================================================================
def setup_and_run_server():
    root = tk.Tk()
    root.withdraw()
    roster_path_str = filedialog.askopenfilename(initialdir=str(ROSTER_DIR),
                                                 title="请选择班级学生名单文件 (Excel 或 CSV)",
                                                 filetypes=(("Supported Files", "*.xlsx *.xls *.csv"),
                                                            ("All files", "*.*")))
    print('roster_path_str: ', roster_path_str)
    excel_name = roster_path_str.split('/')[-1].split('.')[0]
    if not roster_path_str:
        sys.exit("用户取消操作")
    class_name = simpledialog.askstring("信息", "请输入班级名称:", parent=root, initialvalue=excel_name)
    if not class_name:
        sys.exit("用户取消操作")
    course_name = simpledialog.askstring("信息", "请输入课程名称:", parent=root)
    if not course_name:
        sys.exit("用户取消操作")
    root.destroy()

    config_data = {"roster_path": roster_path_str, "class_name": class_name, "course_name": course_name}
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(config_data, f)

    print("=" * 60);
    print("===      欢迎使用课堂管理平台 V3.2         ===");
    print("=" * 60)
    print(f"\n[+] 班级: {class_name}, 课程: {course_name}")
    print(f"[+] 教师登录账号: {TEACHER_USER} (密码在 .env 文件中配置)")
    print(f"[+] 课堂服务运行于: http://{HOST}:{PORT}")
    print(f"[+] AI 助手服务应运行于: {AI_ASSISTANT_URL}")

    local_ips = get_local_ips()
    if local_ips:
        print("\n[+] 学生端访问地址 (请选择一个在局域网内可用的地址):")
        access_url = ""
        for ip in local_ips: access_url = f"http://{ip}:{PORT}"; print(f"    - {access_url}")
        print("\n[+] 手机或平板可扫描下方二维码访问:");
        qr = qrcode.QRCode(border=2);
        qr.add_data(access_url);
        qr.print_ascii(invert=True)
    else:
        print("\n[-] 警告: 未能检测到有效的局域网IP地址。")
    print(f"\n[+] 服务器正在运行，请勿关闭此窗口...");
    print(f"    按下 CTRL+C 即可停止服务器。");
    print("-" * 60)
    try:
        webbrowser.open_new_tab(f"http://127.0.0.1:{PORT}/teacher")
    except Exception:
        print(f"无法自动打开浏览器, 请手动访问 http://127.0.0.1:{PORT}/teacher")
    try:
        uvicorn.run("main:app", host=HOST, port=PORT, log_level="warning")
    finally:
        if CONFIG_FILE.exists(): CONFIG_FILE.unlink(); print("\n[+] 临时配置文件已清理。")

if __name__ == "__main__":
    for d in [DATA_DIR, HOMEWORK_SUBMISSIONS_DIR, SHARE_DIR, ROSTER_DIR, ATTENDANCE_DIR, CHAT_LOG_DIR]: d.mkdir(exist_ok=True)
    setup_and_run_server()