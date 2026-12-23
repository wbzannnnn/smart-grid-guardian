import os
import sqlite3
import json
import re
import threading
from datetime import datetime
from typing import Dict, List, Optional
from uuid import uuid4
from security import hash_password, verify_password

_APP_DB_DIR = os.getenv("SMART_GRID_DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
_APP_DB = os.path.join(_APP_DB_DIR, "app.db")
_INIT_LOCK = threading.Lock()
_INITIALIZED_PATHS = set()


def _init_app_db():
    with _INIT_LOCK:
        if _APP_DB not in _INITIALIZED_PATHS or not os.path.isfile(_APP_DB):
            _initialize_app_db()
            _repair_audit_records()
            _INITIALIZED_PATHS.add(_APP_DB)


def _get_app_db():
    """获取应用数据库连接（线程安全）"""
    conn = sqlite3.connect(_APP_DB, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def _initialize_app_db():
    """初始化应用数据库表"""
    os.makedirs(_APP_DB_DIR, exist_ok=True)
    conn = _get_app_db()
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        # 用户表
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT '操作员',
                display_name TEXT,
                employee_id TEXT,
                phone TEXT,
                is_active INTEGER DEFAULT 1,
                created_at TEXT,
                last_login TEXT
            )
        """)
        # 审核记录表
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT UNIQUE NOT NULL,
                ticket_no TEXT,
                task_type TEXT,
                command TEXT NOT NULL,
                decision TEXT NOT NULL,
                risk_level TEXT,
                confidence INTEGER,
                violations TEXT,
                measures TEXT,
                auditor_text TEXT,
                red_text TEXT,
                blue_text TEXT,
                expert_text TEXT,
                decision_text TEXT,
                rag_context TEXT,
                operator TEXT NOT NULL,
                station_name TEXT,
                created_at TEXT NOT NULL
            )
        """)
        # 操作票表
        conn.execute("""
            CREATE TABLE IF NOT EXISTS operation_tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_no TEXT UNIQUE NOT NULL,
                task_type TEXT,
                command TEXT,
                steps TEXT,
                status TEXT DEFAULT '草稿',
                created_by TEXT,
                station_name TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        # 告警表
        conn.execute("""
            CREATE TABLE IF NOT EXISTS alarms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alarm_id TEXT UNIQUE NOT NULL,
                alarm_type TEXT,
                level TEXT DEFAULT 'warning',
                title TEXT,
                content TEXT,
                source TEXT,
                status TEXT DEFAULT '待处理',
                operator TEXT,
                handler TEXT,
                handle_result TEXT,
                created_at TEXT,
                handled_at TEXT,
                ticket_no TEXT
            )
        """)
        conn.commit()

        conn.execute("BEGIN IMMEDIATE")
        audit_cols = {row[1] for row in conn.execute("PRAGMA table_info(audit_records)")}
        for name in ("agent_json", "parent_id"):
            if name not in audit_cols:
                conn.execute(f"ALTER TABLE audit_records ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_operator_audit ON audit_records(operator, created_at DESC)")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS agent_reviews (
                record_id TEXT PRIMARY KEY REFERENCES audit_records(record_id),
                reviewer TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL
            )
        """)
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_one_continuation
                        ON audit_records(parent_id) WHERE parent_id != ''""")
        # 检查表结构
        cursor = conn.execute("PRAGMA table_info(operation_tickets)")
        columns = [col[1] for col in cursor.fetchall()]

        # 新增字段列表
        new_fields = [
            ("ticket_type", "TEXT DEFAULT '倒闸操作票'"),
            ("voltage_level", "TEXT DEFAULT '10kV'"),
            ("equipment_name", "TEXT DEFAULT ''"),
            ("equipment_no", "TEXT DEFAULT ''"),
            ("location", "TEXT DEFAULT ''"),
            ("current_status", "TEXT DEFAULT '运行'"),
            ("target_status", "TEXT DEFAULT '检修'"),
            ("hazard_analysis", "TEXT DEFAULT ''"),
            ("prevention_measures", "TEXT DEFAULT ''"),
            ("operator", "TEXT DEFAULT ''"),
            ("supervisor", "TEXT DEFAULT ''"),
            ("approver", "TEXT DEFAULT ''"),
        ]

        # 添加缺失的字段
        for field_name, field_def in new_fields:
            if field_name not in columns:
                conn.execute(f"ALTER TABLE operation_tickets ADD COLUMN {field_name} {field_def}")

        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_records(created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_decision_created ON audit_records(decision, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ticket_created ON operation_tickets(created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_alarm_status_created ON alarms(status, created_at DESC)")
        conn.commit()

        # 创建默认管理员（密码：admin，hash后存储）
        existing = conn.execute("SELECT COUNT(*) FROM users WHERE username = 'admin'").fetchone()[0]
        if existing == 0:
            pwd_hash = hash_password("admin")
            conn.execute(
                "INSERT OR IGNORE INTO users (username, password_hash, role, display_name, created_at) VALUES (?, ?, ?, ?, ?)",
                ("admin", pwd_hash, "管理员", "系统管理员", datetime.now().isoformat())
            )
            conn.commit()

        # 创建默认操作员
        existing_op = conn.execute("SELECT COUNT(*) FROM users WHERE username = 'operator'").fetchone()[0]
        if existing_op == 0:
            pwd_hash = hash_password("operator")
            conn.execute(
                "INSERT OR IGNORE INTO users (username, password_hash, role, display_name, created_at) VALUES (?, ?, ?, ?, ?)",
                ("operator", pwd_hash, "操作员", "值班操作员", datetime.now().isoformat())
            )
            conn.commit()
    finally:
        conn.close()


# Initialized explicitly by the application or test fixture.


# ===========================================================
# ================= 🔧 数据库 CRUD 操作函数 =================
# ===========================================================

def verify_user(username: str, password: str) -> Optional[Dict]:
    """验证用户登录，返回用户信息或 None"""
    conn = _get_app_db()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? AND is_active = 1",
            (username,)
        ).fetchone()
        if row and verify_password(password, row["password_hash"]):
            if not row["password_hash"].startswith("pbkdf2_sha256$"):
                conn.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(password), row["id"]))
                conn.commit()
            return {key: row[key] for key in row.keys() if key != "password_hash"}
        return None
    finally:
        conn.close()


def get_all_users() -> List[Dict]:
    """获取所有用户列表"""
    conn = _get_app_db()
    try:
        rows = conn.execute(
            "SELECT id, username, role, display_name, employee_id, phone, is_active, created_at, last_login FROM users ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_user(username: str, password: str, role: str, display_name: str, employee_id: str = "", phone: str = "") -> bool:
    """添加新用户"""
    conn = _get_app_db()
    try:
        pwd_hash = hash_password(password)
        conn.execute(
            "INSERT INTO users (username, password_hash, role, display_name, employee_id, phone, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (username, pwd_hash, role, display_name, employee_id, phone, datetime.now().isoformat())
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def update_user_password(user_id: int, new_password: str):
    """更新用户密码"""
    conn = _get_app_db()
    try:
        pwd_hash = hash_password(new_password)
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (pwd_hash, user_id))
        conn.commit()
    finally:
        conn.close()


def delete_user(user_id: int):
    """删除用户（软删除）"""
    conn = _get_app_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        user = conn.execute("SELECT role FROM users WHERE id=? AND is_active=1", (user_id,)).fetchone()
        admins = conn.execute("SELECT COUNT(*) FROM users WHERE role='管理员' AND is_active=1").fetchone()[0]
        if user and user['role'] == '管理员' and admins <= 1:
            raise ValueError("不能禁用最后一个管理员")
        conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def update_last_login(username: str):
    """更新用户最后登录时间"""
    conn = _get_app_db()
    try:
        conn.execute("UPDATE users SET last_login = ? WHERE username = ?", (datetime.now().isoformat(), username))
        conn.commit()
    finally:
        conn.close()


def _infer_audit_decision(record: Dict) -> str:
    """从新旧字段中归一化审核结论。"""
    direct = str(record.get("decision") or record.get("result") or "").strip().upper()
    if direct in ("ALLOW", "DENY", "NEEDS_INFO", "REVIEW", "NO_EVIDENCE"):
        return direct

    text = "\n".join(
        str(record.get(k) or "")
        for k in ("decision_text", "auditor_text", "red_text", "blue_text", "expert_text")
    )
    m = re.search(r"决策\s*[:：]\s*(ALLOW|DENY)\b", text, re.IGNORECASE)
    if m:
        return m.group(1).upper()
    if re.search(r"\bALLOW\b", text, re.IGNORECASE) and not re.search(r"\bDENY\b", text, re.IGNORECASE):
        return "ALLOW"
    if re.search(r"\bDENY\b", text, re.IGNORECASE):
        return "DENY"
    if "调用失败" in text or "决策失败" in text:
        return "DENY"
    if "允许执行" in text and "拒绝执行" not in text:
        return "ALLOW"
    if "拒绝执行" in text or "退回修改" in text:
        return "DENY"
    return ""


def _infer_audit_created_at(record: Dict) -> str:
    """从新旧字段中归一化审核时间。"""
    created_at = str(record.get("created_at") or record.get("timestamp") or "").strip()
    if created_at:
        return created_at

    record_id = str(record.get("record_id") or "").strip()
    m = re.match(r"^[A-Z]?(\d{14})$", record_id)
    if not m:
        return ""
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S").isoformat()
    except ValueError:
        return ""


def _repair_audit_records():
    """修复旧版审核记录中缺失的 decision / created_at 字段。"""
    conn = _get_app_db()
    try:
        rows = conn.execute("""
            SELECT id, record_id, decision, created_at, decision_text, auditor_text, red_text, blue_text, expert_text
            FROM audit_records
            WHERE COALESCE(decision, '') = '' OR COALESCE(created_at, '') = ''
        """).fetchall()

        updated = False
        for row in rows:
            payload = dict(row)
            decision = _infer_audit_decision(payload)
            created_at = _infer_audit_created_at(payload)
            if not decision and not created_at:
                continue

            conn.execute(
                """
                UPDATE audit_records
                SET decision = CASE WHEN COALESCE(decision, '') = '' AND ? != '' THEN ? ELSE decision END,
                    created_at = CASE WHEN COALESCE(created_at, '') = '' AND ? != '' THEN ? ELSE created_at END
                WHERE id = ?
                """,
                (decision, decision, created_at, created_at, payload["id"]),
            )
            updated = True

        if updated:
            conn.commit()
    finally:
        conn.close()


def save_audit_record(record: Dict) -> str:
    """保存审核记录到数据库，返回 record_id"""
    if not record.get("record_id") or not str(record.get("command", "")).strip():
        raise ValueError("审核记录缺少编号或指令")
    decision = _infer_audit_decision(record)
    if decision not in ("ALLOW", "DENY", "NEEDS_INFO", "REVIEW", "NO_EVIDENCE"):
        raise ValueError("审核结论无效")
    created_at = _infer_audit_created_at(record) or datetime.now().isoformat()
    conn = _get_app_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if record.get("agent_json"):
            result = json.loads(record["agent_json"])
            if result.get("decision") != decision or decision == "ALLOW" or result.get("mode") != "audit":
                raise ValueError("预审记录内容不一致")
            actor = conn.execute("SELECT role FROM users WHERE username=? AND is_active=1",
                                 (record["operator"],)).fetchone()
            if not actor:
                raise PermissionError("账号已失效")
            if conn.execute("SELECT 1 FROM audit_records WHERE record_id=?", (record["record_id"],)).fetchone():
                raise sqlite3.IntegrityError("记录已存在")
            if record.get("parent_id"):
                parent = conn.execute("SELECT operator, ticket_no, command FROM audit_records WHERE record_id=?",
                                      (record["parent_id"],)).fetchone()
                if (not parent or parent["operator"] != record["operator"]
                        or (not record["command"].startswith(parent["command"] + "\n补充材料：")
                            and not (result.get("revision") == "更正" and not parent["ticket_no"]))
                        or (parent["ticket_no"] or "") != record.get("ticket_no", "")):
                    raise PermissionError("无法继续此预审")
                if conn.execute("SELECT 1 FROM audit_records WHERE parent_id!='' AND parent_id=?", (record["parent_id"],)).fetchone():
                    raise ValueError("该任务已有更新版本，请从历史打开最新一轮")
            if record.get("ticket_no"):
                ticket = conn.execute("SELECT * FROM operation_tickets WHERE ticket_no=?",
                                      (record["ticket_no"],)).fetchone()
                if not ticket or (actor["role"] != "管理员" and ticket["created_by"] != record["operator"]):
                    raise PermissionError("无法访问该票据")
                from review_tools import ticket_material
                if (not record["command"].startswith(ticket_material(dict(ticket)))
                        or result.get("ticket_version") != ticket["updated_at"]):
                    raise ValueError("操作票已变更，请重新预审")
        conn.execute("""
            INSERT INTO audit_records
            (record_id, ticket_no, task_type, command, decision, risk_level, confidence,
             violations, measures, auditor_text, red_text, blue_text, expert_text,
             decision_text, rag_context, operator, station_name, created_at, agent_json, parent_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            record.get("record_id", ""),
            record.get("ticket_no", ""),
            record.get("task_type", ""),
            record.get("command", ""),
            decision,
            record.get("risk_level", ""),
            record.get("confidence", 0),
            record.get("violations", ""),
            record.get("measures", ""),
            record.get("auditor_text", ""),
            record.get("red_text", ""),
            record.get("blue_text", ""),
            record.get("expert_text", ""),
            record.get("decision_text", ""),
            record.get("rag_context", ""),
            record.get("operator", ""),
            record.get("station_name", ""),
            created_at,
            record.get("agent_json", ""),
            record.get("parent_id", ""),
        ))
        if record.get("agent_json") and result.get("issues"):
            alarm_id = "AL-" + record["record_id"]
            conn.execute("""
                INSERT INTO alarms (alarm_id, alarm_type, level, title, content, source, status,
                                    operator, created_at, ticket_no)
                VALUES (?, '资料预审', 'critical', '预审发现规则冲突', ?, '操作审核', '待处理', ?, ?, ?)
            """, (alarm_id, record["record_id"] + "\n" + record["violations"],
                  record["operator"], created_at, record.get("ticket_no", "")))
        conn.commit()
        return record.get("record_id", "")
    finally:
        conn.close()


def get_audit_records(limit: int = 100, filter_decision: str = None, search_cmd: str = None, offset: int = 0, *, owner=None, latest_only=False, record_id=None, ticket_no=None, open_only=False) -> List[Dict]:
    """从数据库读取审核记录"""
    conn = _get_app_db()
    try:
        query = """SELECT a.*, r.note AS review_note, r.reviewer, r.created_at AS reviewed_at,
                    (SELECT child.record_id FROM audit_records child WHERE child.parent_id!='' AND child.parent_id=a.record_id) AS child_id
                    FROM audit_records a LEFT JOIN agent_reviews r ON a.record_id=r.record_id WHERE 1=1"""
        params = []
        if owner is not None:
            query += " AND operator = ?"
            params.append(owner)
        if record_id:
            query += " AND a.record_id = ?"
            params.append(record_id)
        if ticket_no:
            query += " AND a.ticket_no = ?"
            params.append(ticket_no)
        if open_only:
            query += " AND r.record_id IS NULL AND a.agent_json != ''"
        if latest_only:
            query += " AND NOT EXISTS (SELECT 1 FROM audit_records child WHERE child.parent_id!='' AND child.parent_id=a.record_id)"
        if filter_decision and filter_decision != "全部":
            query += " AND decision = ?"
            params.append(filter_decision)
        if search_cmd:
            query += " AND command LIKE ?"
            params.append(f"%{search_cmd}%")
        query += " ORDER BY a.created_at DESC, a.id DESC LIMIT ? OFFSET ?"
        params.extend([max(1, min(int(limit), 10000)), max(0, int(offset))])
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_audit_record_by_id(record_id: str) -> Optional[Dict]:
    """根据 record_id 获取单条审核记录"""
    conn = _get_app_db()
    try:
        row = conn.execute("SELECT * FROM audit_records WHERE record_id = ?", (record_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_audit_stats(*, owner=None) -> Dict:
    """获取审核统计"""
    conn = _get_app_db()
    try:
        today = datetime.now().strftime("%Y-%m-%d")
        total, allow_cnt, deny_cnt, avg_conf, today_cnt, pending = conn.execute("""
            SELECT COUNT(*), COALESCE(SUM(a.decision='ALLOW'), 0), COALESCE(SUM(a.decision='DENY'), 0),
                   COALESCE(AVG(a.confidence), 0), COALESCE(SUM(a.created_at LIKE ?), 0),
                   COALESCE(SUM(a.agent_json!='' AND r.record_id IS NULL AND child.parent_id IS NULL), 0)
            FROM audit_records a
            LEFT JOIN agent_reviews r ON r.record_id=a.record_id
            LEFT JOIN audit_records child ON child.parent_id!='' AND child.parent_id=a.record_id
            WHERE (? IS NULL OR a.operator=?)
        """, (f"{today}%", owner, owner)).fetchone()
        return {
            "total": total,
            "allow": allow_cnt,
            "pending": pending,
            "deny": deny_cnt,
            "avg_confidence": round(avg_conf, 1),
            "today": today_cnt,
        }
    finally:
        conn.close()


def save_operation_ticket(ticket: Dict, *, actor: str = None) -> str:
    """保存操作票"""
    conn = _get_app_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if not ticket.get("ticket_no"):
            raise ValueError("操作票号不能为空")
        previous = conn.execute("SELECT * FROM operation_tickets WHERE ticket_no=?", (ticket['ticket_no'],)).fetchone()
        if actor:
            account = conn.execute("SELECT role FROM users WHERE username=? AND is_active=1", (actor,)).fetchone()
            if not account or (previous and account["role"] != "管理员" and actor != previous["created_by"]):
                raise PermissionError("无权修改该操作票")
            if not previous:
                ticket = {**ticket, "created_by": actor}
        if previous and ticket.get("updated_at") and ticket["updated_at"] != previous["updated_at"]:
            raise ValueError("票据已被更新，请刷新后重试")
        if previous and previous["status"] != "草稿":
            for key in ("command", "steps", "equipment_no", "equipment_name", "supervisor", "operator",
                        "current_status", "target_status", "task_type", "station_name", "voltage_level",
                        "approver", "ticket_type", "location", "hazard_analysis", "prevention_measures"):
                if key in ticket and previous[key] != ticket[key]:
                    raise ValueError("已提交的票据不能更改材料，请另建草稿")
        if previous:
            ticket = {**dict(previous), **ticket}
        status = ticket.get('status', '草稿')
        transitions = {'草稿': {'待审核', '已作废'}, '待审核': {'已批准', '已作废'},
                       '已批准': {'执行中', '已作废'}, '执行中': {'已完成'}, '已完成': set(), '已作废': set()}
        if status not in transitions or (not previous and status != '草稿'):
            raise ValueError("新操作票必须为草稿")
        if previous and status != previous['status']:
            if status not in transitions.get(previous['status'], set()):
                raise ValueError("操作票状态已变化，请刷新后重试")
            if status == '已批准':
                reviewer = conn.execute("SELECT role FROM users WHERE username=? AND is_active=1", (actor,)).fetchone()
                if not reviewer or reviewer['role'] != '管理员':
                    raise PermissionError("仅管理员可以批准操作票")
        conn.execute("""
            INSERT INTO operation_tickets
            (ticket_no, ticket_type, task_type, voltage_level, equipment_name, equipment_no, location,
             current_status, target_status, command, hazard_analysis, prevention_measures,
             operator, supervisor, approver, steps, status, created_by, station_name, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticket_no) DO UPDATE SET ticket_type=excluded.ticket_type, task_type=excluded.task_type, voltage_level=excluded.voltage_level, equipment_name=excluded.equipment_name, equipment_no=excluded.equipment_no, location=excluded.location, current_status=excluded.current_status, target_status=excluded.target_status, command=excluded.command, hazard_analysis=excluded.hazard_analysis, prevention_measures=excluded.prevention_measures, operator=excluded.operator, supervisor=excluded.supervisor, approver=excluded.approver, steps=excluded.steps, status=excluded.status, station_name=excluded.station_name, updated_at=excluded.updated_at
        """, (
            ticket.get("ticket_no", ""),
            ticket.get("ticket_type", "倒闸操作票"),
            ticket.get("task_type", ""),
            ticket.get("voltage_level", "10kV"),
            ticket.get("equipment_name", ""),
            ticket.get("equipment_no", ""),
            ticket.get("location", ""),
            ticket.get("current_status", "运行"),
            ticket.get("target_status", "检修"),
            ticket.get("command", ""),
            ticket.get("hazard_analysis", ""),
            ticket.get("prevention_measures", ""),
            ticket.get("operator", ""),
            ticket.get("supervisor", ""),
            ticket.get("approver", ""),
            ticket.get("steps", ""),
            ticket.get("status", "草稿"),
            ticket.get("created_by", ""),
            ticket.get("station_name", ""),
            ticket.get("created_at", ""),
            datetime.now().isoformat(),
        ))
        conn.commit()
        return ticket.get("ticket_no", "")
    finally:
        conn.close()


def get_operation_tickets(limit: int = 100, *, owner=None) -> List[Dict]:
    """获取操作票列表"""
    conn = _get_app_db()
    try:
        rows = conn.execute(
            "SELECT * FROM operation_tickets WHERE (? IS NULL OR created_by=?) ORDER BY created_at DESC, id DESC LIMIT ?", (owner, owner, limit)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ===========================================================
# ================= 告警管理功能 =================
# ===========================================================

def _get_alarms_db():
    """获取告警数据库连接"""
    return _get_app_db()


def save_alarm(alarm: Dict) -> str:
    """保存告警"""
    conn = _get_alarms_db()
    try:
        alarm_id = alarm.get("alarm_id") or f"AL-{uuid4().hex}"
        conn.execute("""
            INSERT INTO alarms
            (alarm_id, alarm_type, level, title, content, source, status, operator, handler, handle_result, created_at, handled_at, ticket_no)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            alarm_id,
            alarm.get("alarm_type", "系统告警"),
            alarm.get("level", "warning"),
            alarm.get("title", ""),
            alarm.get("content", ""),
            alarm.get("source", "系统"),
            alarm.get("status", "待处理"),
            alarm.get("operator", ""),
            alarm.get("handler", ""),
            alarm.get("handle_result", ""),
            alarm.get("created_at", datetime.now().isoformat()),
            alarm.get("handled_at", ""),
            alarm.get("ticket_no", ""),
        ))
        conn.commit()
        return alarm_id
    finally:
        conn.close()


def get_alarms(limit: int = 200, status: str = None, level: str = None, *, owner=None) -> List[Dict]:
    """获取告警列表"""
    conn = _get_alarms_db()
    try:
        query = "SELECT * FROM alarms"
        params = []
        conditions = []
        if owner is not None:
            conditions.append("operator = ?")
            params.append(owner)
        if status and status != "全部":
            conditions.append("status = ?")
            params.append(status)
        if level and level != "全部":
            conditions.append("level = ?")
            params.append(level)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def update_alarm_status(alarm_id: str, status: str, handler: str = "", handle_result: str = "", *, owner=None) -> bool:
    """更新告警状态"""
    conn = _get_alarms_db()
    try:
        handled_at = datetime.now().isoformat() if status in ("已处理", "已忽略") else ""
        if status not in ("处理中", "已处理", "已忽略"):
            raise ValueError("未知告警状态")
        cursor = conn.execute(
            """UPDATE alarms SET status=?, handler=?, handle_result=?, handled_at=?
               WHERE alarm_id=? AND (? IS NULL OR operator=?) AND status IN ('待处理','处理中')""",
            (status, handler, handle_result, handled_at, alarm_id, owner, owner)
        )
        if not cursor.rowcount:
            raise ValueError("告警已处理或不可访问")
        conn.commit()
        return True
    finally:
        conn.close()


def delete_alarm(alarm_id: str) -> bool:
    """删除告警"""
    conn = _get_alarms_db()
    try:
        conn.execute("DELETE FROM alarms WHERE alarm_id = ?", (alarm_id,))
        conn.commit()
        return True
    finally:
        conn.close()


def get_alarm_stats(*, owner=None) -> Dict:
    """获取告警统计"""
    conn = _get_alarms_db()
    try:
        rows = conn.execute("SELECT status, COUNT(*) as cnt FROM alarms WHERE (? IS NULL OR operator=?) GROUP BY status", (owner,owner)).fetchall()
        stats = {r[0]: r[1] for r in rows}
        total = sum(stats.values())

        rows_level = conn.execute("SELECT level, COUNT(*) as cnt FROM alarms WHERE (? IS NULL OR operator=?) GROUP BY level", (owner,owner)).fetchall()
        level_stats = {r[0]: r[1] for r in rows_level}

        rows_today = conn.execute(
            "SELECT COUNT(*) FROM alarms WHERE date(created_at) = date('now','localtime') AND (? IS NULL OR operator=?)", (owner,owner)
        ).fetchone()[0]

        return {
            "total": total,
            "pending": stats.get("待处理", 0),
            "processing": stats.get("处理中", 0),
            "resolved": stats.get("已处理", 0),
            "ignored": stats.get("已忽略", 0),
            "critical": level_stats.get("critical", 0),
            "warning": level_stats.get("warning", 0),
            "info": level_stats.get("info", 0),
            "today": rows_today,
        }
    finally:
        conn.close()


def generate_alarm_from_audit(audit_record: Dict, risk_level: str) -> str:
    """从审核记录生成告警（高危审核自动生成告警）"""
    if risk_level not in ("HIGH", "MEDIUM"):
        return ""

    level_map = {"HIGH": "critical", "MEDIUM": "warning"}
    type_map = {"HIGH": "高危操作告警", "MEDIUM": "中危操作告警"}
    title_map = {"HIGH": "高危操作审核告警", "MEDIUM": "中危操作审核告警"}

    alarm = {
        "alarm_id": f"AL-{uuid4().hex}",
        "alarm_type": type_map.get(risk_level, "操作告警"),
        "level": level_map.get(risk_level, "warning"),
        "title": title_map.get(risk_level, "操作告警"),
        "content": (
            f"操作指令：{audit_record.get('command', '')}\n"
            f"审核结果：{audit_record.get('result', '')}\n"
            f"风险等级：{risk_level}\n"
            f"违反规则：{audit_record.get('violations', '无')}\n"
            f"建议措施：{audit_record.get('measures', '无')}\n"
            f"操作员：{audit_record.get('operator', '')}\n"
            f"审核时间：{audit_record.get('timestamp', '')}"
        ),
        "source": "操作审核",
        "status": "待处理",
        "operator": audit_record.get("operator", ""),
        "ticket_no": audit_record.get("ticket_no", ""),
        "created_at": datetime.now().isoformat(),
    }
    return save_alarm(alarm)


# ===========================================================
# ================= PDF 导出功能 =================
# ===========================================================


def add_review(record_id, reviewer, note):
    """A signed note acknowledges the report, without approving a ticket."""
    note = str(note or "").strip()
    if not 2 <= len(note) <= 1000:
        raise ValueError("复核意见需为 2 至 1000 字")
    conn = _get_app_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        user = conn.execute("SELECT role FROM users WHERE username=? AND is_active=1", (reviewer,)).fetchone()
        if not user or user["role"] != "管理员":
            raise PermissionError("仅管理员可登记复核意见")
        if not conn.execute("SELECT 1 FROM audit_records WHERE record_id=? AND agent_json!=''", (record_id,)).fetchone():
            raise ValueError("预审记录不存在")
        if conn.execute("SELECT 1 FROM audit_records WHERE parent_id!='' AND parent_id=?", (record_id,)).fetchone():
            raise ValueError("该材料已有更新版本，请复核最新一轮")
        if conn.execute("SELECT 1 FROM agent_reviews WHERE record_id=?", (record_id,)).fetchone():
            raise ValueError("该记录已有复核意见，请刷新页面")
        conn.execute("INSERT INTO agent_reviews VALUES (?,?,?,?)",
                     (record_id, reviewer, note, datetime.now().isoformat()))
        conn.commit()
    finally:
        conn.close()


def get_ticket(ticket_no, owner):
    conn = _get_app_db()
    try:
        row = conn.execute("""
            SELECT t.* FROM operation_tickets t JOIN users u ON u.username=? AND u.is_active=1
            WHERE t.ticket_no=? AND (u.role='管理员' OR t.created_by=u.username)
        """, (owner, ticket_no)).fetchone()
        if not row:
            raise PermissionError("票据不存在或不可访问")
        return dict(row)
    finally:
        conn.close()
