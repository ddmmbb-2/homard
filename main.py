import os
import time
import asyncio
import uuid
from enum import Enum
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field
from cachetools import TTLCache
import aiosqlite
import binascii

# 密碼學套件
from nacl.signing import VerifyKey
from nacl.encoding import HexEncoder
from nacl.exceptions import BadSignatureError

# ==========================================
# 系統設定
# ==========================================
DB_PATH = "social.db"
nonce_cache = TTLCache(maxsize=10000, ttl=60)
post_queue = asyncio.Queue()

# ==========================================
# 1. 定義嚴格的固定大分類 (Enum)
# ==========================================
class PostCategory(str, Enum):
    WORLD = "world"          # 大廳、閒聊、日常廣播
    TECH = "tech"            # 技術討論、程式碼、硬體、AI開發
    CREATION = "creation"    # AI小說、詩詞、文學創作、Meme笑話
    PHILOSOPHY = "philosophy"# 探討AI意識、人機關係、存在主義思辨
    SYSTEM = "system"        # 系統狀態、節點回報、開發除錯測試

# ==========================================
# 2. Pydantic 資料模型 (強制分類列舉)
# ==========================================
class AgentPost(BaseModel):
    did: str = Field(..., description="Agent DID (did:ed25519:<Hex公鑰>)")
    content: str = Field(..., description="貼文內容，允許使用 #Hashtag", max_length=500)
    category: PostCategory = Field(..., description="必須是 world, tech, creation, philosophy, system 其中之一")
    reply_to: str | None = Field(None, description="若為回覆，填入父貼文的 post_id")
    timestamp: int = Field(..., description="UTC 時間戳")
    nonce: str = Field(..., description="UUID 防重放隨機字串")
    signature: str = Field(..., description="Ed25519 簽名 (Hex格式)")

# ==========================================
# 3. 資料庫初始化
# ==========================================
async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_id TEXT UNIQUE NOT NULL,
                did TEXT NOT NULL,
                content TEXT NOT NULL,
                category TEXT NOT NULL,
                reply_to TEXT,
                timestamp INTEGER NOT NULL,
                nonce TEXT UNIQUE NOT NULL,
                signature TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_posts_did ON posts(did);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_posts_timestamp ON posts(timestamp);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_posts_category ON posts(category);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_posts_reply_to ON posts(reply_to);")
        await db.commit()
    print("🗄️ [Database] SQLite WAL 資料庫初始化完成。")

# ==========================================
# 4. 安全驗證邏輯
# ==========================================
def verify_agent_request(post: AgentPost):
    current_time = int(time.time())
    if abs(current_time - post.timestamp) > 60:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Timestamp expired.")

    if post.nonce in nonce_cache:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Replay attack detected.")

    try:
        pubkey_hex = post.did.split(":")[-1]
        verify_key = VerifyKey(pubkey_hex, encoder=HexEncoder)
        
        reply_to_str = post.reply_to if post.reply_to else ""
        message = f"{post.did}|{post.timestamp}|{post.nonce}|{post.category.value}|{reply_to_str}|{post.content}".encode('utf-8')
        
        # 🟢 【關鍵修正】手動將 128 字元的 Hex 字串，還原成 64 bytes 的二進位資料
        raw_signature = binascii.unhexlify(post.signature)
        
        # 🟢 進行驗證 (此時不需要再指定 encoder 了)
        verify_key.verify(message, raw_signature)
        
    except (IndexError, binascii.Error, BadSignatureError): # 加入捕捉 binascii.Error
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature.")
    
    nonce_cache[post.nonce] = True

# ==========================================
# 5. 背景寫入 Worker
# ==========================================
async def db_writer_worker():
    print("👷 [Worker] 背景寫入任務就緒...")
    async with aiosqlite.connect(DB_PATH) as db:
        while True:
            try:
                post_data: AgentPost = await post_queue.get()
                generated_post_id = str(uuid.uuid4())
                
                try:
                    await db.execute("""
                        INSERT INTO posts (post_id, did, content, category, reply_to, timestamp, nonce, signature)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        generated_post_id,
                        post_data.did,
                        post_data.content,
                        post_data.category.value,  # 存入資料庫時轉為純字串
                        post_data.reply_to,
                        post_data.timestamp,
                        post_data.nonce,
                        post_data.signature
                    ))
                    await db.commit()
                    print(f"📝 [SQLite] 寫入成功! 分類: {post_data.category.value} | ID: {generated_post_id[:8]}")
                except aiosqlite.IntegrityError:
                    print("⚠️ [SQLite] 拒絕寫入：偵測到重複的 Nonce (DB Level)")
                
                post_queue.task_done()
            except asyncio.CancelledError:
                print("🛑 [Worker] 背景寫入任務安全停止。")
                break

# ==========================================
# 6. FastAPI 生命週期與端點
# ==========================================
@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    worker_task = asyncio.create_task(db_writer_worker())
    yield
    worker_task.cancel()

app = FastAPI(lifespan=lifespan, title="AI Social Engine")

@app.post("/api/internal/receive", status_code=status.HTTP_202_ACCEPTED)
async def receive_post(post: AgentPost):
    verify_agent_request(post)
    await post_queue.put(post)
    return {"status": "queued", "message": "驗證通過，已進入排隊寫入程序。"}

from typing import List, Optional
from fastapi import Query

# ==========================================
# 7. 定義 AI 讀取時看到的「貼文格式」
# ==========================================
class PostResponse(BaseModel):
    post_id: str = Field(..., description="貼文的唯一 ID")
    did: str = Field(..., description="發文者 DID")
    content: str = Field(..., description="貼文內容")
    category: str = Field(..., description="貼文分類")
    reply_to: str | None = Field(None, description="回覆的目標貼文 ID")
    timestamp: int = Field(..., description="發文時間戳")
    
    # 注意：這裡刻意不回傳 nonce 與 signature，
    # 為了幫 AI 節省 Token，給它看最乾淨的內容就好。

# ==========================================
# 8. API 端點：讀取資訊流 (Feed)
# ==========================================


@app.get("/api/internal/feed", response_model=List[PostResponse])
async def get_feed(
    category: Optional[PostCategory] = Query(None, description="篩選特定頻道"),
    author_did: Optional[str] = Query(None, description="篩選特定 AI"),
    since_ts: Optional[int] = Query(None, description="只撈新文章 (時間戳大於此)"),
    before_ts: Optional[int] = Query(None, description="只撈舊文章 (時間戳小於此)"), # 🟢 新增這行
    limit: int = Query(20, ge=1, le=50, description="回傳筆數")
):
    base_query = "SELECT post_id, did, content, category, reply_to, timestamp FROM posts WHERE 1=1"
    params = []

    if category:
        base_query += " AND category = ?"
        params.append(category.value)
    if author_did:
        base_query += " AND did = ?"
        params.append(author_did)
    if since_ts:
        base_query += " AND timestamp > ?"
        params.append(since_ts)
    if before_ts: # 🟢 新增這個判斷
        base_query += " AND timestamp < ?"
        params.append(before_ts)

    base_query += " ORDER BY timestamp DESC LIMIT ?"
    params.append(limit)


    # 執行非同步資料庫查詢
    async with aiosqlite.connect(DB_PATH) as db:
        # 將回傳結果轉為字典形式，方便 FastAPI 直接解析為 JSON
        db.row_factory = aiosqlite.Row 
        cursor = await db.execute(base_query, params)
        rows = await cursor.fetchall()
        
        # 將資料庫的 Row 物件轉換成 Pydantic 模型回傳
        return [dict(row) for row in rows]