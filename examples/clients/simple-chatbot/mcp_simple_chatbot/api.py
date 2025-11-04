import asyncio
import os
import logging
from fastapi import FastAPI, HTTPException, Header
from pydantic import BaseModel
from typing import Optional
from dotenv import load_dotenv  # ← 添加这行
from main import Configuration, Server, LLMClient, ChatSession
from ddb_session_manager import DDBSessionManager


load_dotenv()

app = FastAPI()
logging.basicConfig(level=logging.INFO)

class QueryRequest(BaseModel):
    query: str
    session_id: Optional[str] = None
    user_id: Optional[str] = "anonymous"

class QueryResponse(BaseModel):
    session_id: str
    input: str
    output: str
    iterations: int
    tool_calls: list
    status: str

chat_session_instance = None
initialization_complete = False
ddb_manager: Optional[DDBSessionManager] = None

async def _wait_for_server_ready(server: Server, max_retries: int = 5, delay_seconds: float = 1.0) -> bool:
    for attempt in range(1, max_retries + 1):
        try:
            tools = await server.list_tools()
            logging.info("Server %s responded to list_tools(): %d tools", server.name, len(tools))
            return True
        except Exception as e:
            logging.warning("Server %s list_tools() attempt %d/%d failed: %s", server.name, attempt, max_retries, e)
            if attempt < max_retries:
                await asyncio.sleep(delay_seconds * attempt)
    logging.error("Server %s did not become ready after %d attempts", server.name, max_retries)
    return False

@app.on_event("startup")
async def startup():
    global chat_session_instance, initialization_complete, ddb_manager

    logging.info("API startup: initializing MCP servers...")
    
    # 初始化 DolphinDB 连接
    try:
        ddb_manager = DDBSessionManager(
            host=os.getenv("DDB_HOST", "localhost"),
            port=int(os.getenv("DDB_PORT", "8848")),
            username=os.getenv("DDB_USER", "admin"),
            password=os.getenv("DDB_PASSWORD", "123456")
        )
        logging.info("DolphinDB session manager initialized")
    except Exception as e:
        logging.error(f"Failed to initialize DDB: {e}")
        raise
    
    # 初始化 MCP servers
    config = Configuration()
    server_config = config.load_config("servers_config.json")
    servers = [Server(name, srv_config) for name, srv_config in server_config["mcpServers"].items()]
    llm_client = LLMClient(config.llm_api_key)
    chat_session_instance = ChatSession(servers, llm_client)

    for server in servers:
        try:
            logging.info("Initializing connection to server: %s", server.name)
            await server.initialize()
            logging.info("Initialized transport for server: %s", server.name)
        except Exception as e:
            logging.error("Failed to initialize transport for server %s: %s", server.name, e)

    all_ok = True
    for server in servers:
        ok = await _wait_for_server_ready(server, max_retries=5, delay_seconds=1.0)
        if not ok:
            logging.warning("Server %s not ready. API will still start but queries may fail for this server.", server.name)
            all_ok = False

    await asyncio.sleep(0.5)
    initialization_complete = True
    logging.info("Initialization complete (some servers may still be degraded). ready=%s", all_ok)

@app.post("/query", response_model=QueryResponse)
async def process_query(request: QueryRequest):
    if not initialization_complete or not chat_session_instance or not ddb_manager:
        raise HTTPException(status_code=503, detail="Service is still initializing, please wait")

    # 获取或创建会话
    session_id = request.session_id
    if not session_id:
        # 创建新会话
        session_id = ddb_manager.create_session(user_id=request.user_id)
        logging.info(f"Created new session: {session_id}")
    else:
        # 验证会话是否存在
        session = ddb_manager.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
        
        # 更新访问时间
        ddb_manager.update_session_access_time(session_id)
    
    # 获取会话历史
    history = ddb_manager.get_session_history(session_id, limit=50)
    
    # 添加用户消息到历史
    ddb_manager.add_message(session_id, "user", request.query)
    
    try:
        # 处理查询
        result = await chat_session_instance.process_query_with_history(
            request.query, 
            history
        )
        
        # 保存助手回复到历史
        ddb_manager.add_message(
            session_id, 
            "assistant", 
            result["output"],
            tool_calls=result.get("tool_calls")
        )
        
    except Exception as e:
        logging.exception("Exception while processing query")
        raise HTTPException(status_code=500, detail=f"Internal processing error: {e}")

    logging.info("process_query returned for session %s", session_id)

    if result is None:
        raise HTTPException(status_code=502, detail="Chat session returned no result")

    try:
        assert "input" in result and "output" in result
    except AssertionError:
        logging.error("Result missing required keys: %s", result)
        raise HTTPException(status_code=502, detail="Invalid response shape from chat session")

    # 返回结果（不包含完整历史，只返回 session_id）
    return {
        "session_id": session_id,
        "input": result["input"],
        "output": result["output"],
        "iterations": result["iterations"],
        "tool_calls": result["tool_calls"],
        "status": result["status"]
    }

@app.get("/tools")
async def list_all_tools():
    if not initialization_complete or not chat_session_instance:
        raise HTTPException(status_code=503, detail="Service initializing")
    data = {}
    for server in chat_session_instance.servers:
        try:
            tools = await server.list_tools()
            data[server.name] = [t.name for t in tools]
        except Exception as e:
            logging.exception("Failed to list tools for server %s", server.name)
            data[server.name] = f"error: {e}"
    return data

@app.get("/session/{session_id}")
async def get_session_info(session_id: str):
    """获取会话信息和历史"""
    if not ddb_manager:
        raise HTTPException(status_code=503, detail="Service not ready")
    
    session = ddb_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    
    history = ddb_manager.get_session_history(session_id)
    
    return {
        "session": session,
        "history": history
    }

@app.delete("/session/{session_id}")
async def delete_session(session_id: str):
    """删除会话（清理历史）"""
    if not ddb_manager:
        raise HTTPException(status_code=503, detail="Service not ready")
    
    # 这里你需要在 DDBSessionManager 中实现 delete_session 方法
    # ddb_manager.delete_session(session_id)
    
    return {"message": f"Session {session_id} deleted"}

@app.on_event("shutdown")
async def shutdown():
    if chat_session_instance:
        await chat_session_instance.cleanup_servers()
    if ddb_manager:
        ddb_manager.close()