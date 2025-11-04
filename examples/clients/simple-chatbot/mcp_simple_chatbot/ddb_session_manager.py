import dolphindb as ddb
import uuid
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
import json
import logging
import time

class DDBSessionManager:
    """DolphinDB 会话管理器"""
    
    def __init__(
        self, 
        host: str = "localhost", 
        port: int = 8848, 
        username: str = "admin", 
        password: str = "123456"
    ):
        """初始化 DDB 连接"""
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.conn = None
        self._connect()
    
    def _connect(self):
        """建立连接"""
        try:
            self.conn = ddb.session()
            self.conn.connect(self.host, self.port, self.username, self.password)
            logging.info(f"Connected to DolphinDB at {self.host}:{self.port}")
            self._ensure_tables_exist()
        except Exception as e:
            logging.error(f"Failed to connect to DolphinDB: {e}")
            raise
    
    def _ensure_connection(self):
        """确保连接可用，如果断开则重连"""
        try:
            # 简单测试连接是否有效
            self.conn.run("1+1")
        except Exception as e:
            logging.warning(f"Connection lost, reconnecting: {e}")
            try:
                self._connect()
            except Exception as reconnect_error:
                logging.error(f"Reconnection failed: {reconnect_error}")
                raise
    
    def _ensure_tables_exist(self):
        """确保必要的表存在"""
        try:
            # 创建数据库和表（如果不存在）
            script = """
            // 创建会话数据库
            dbPath = "dfs://chatbot_sessions"
            if(!existsDatabase(dbPath)){
                db = database(dbPath, VALUE, 2023.01.01..2030.12.31)
                schema_sessions = table(
                    1:0,
                    `session_id`create_time`last_access_time`user_id`status,
                    [STRING, TIMESTAMP, TIMESTAMP, STRING, STRING]
                )
                db.createPartitionedTable(schema_sessions, `sessions, `create_time)
            }
            
            // 创建消息数据库
            dbPath2 = "dfs://chatbot_messages"
            if(!existsDatabase(dbPath2)){
                db2 = database(dbPath2, VALUE, 2023.01.01..2030.12.31)
                schema_messages = table(
                    1:0,
                    `message_id`session_id`timestamp`role`content`tool_calls,
                    [STRING, STRING, TIMESTAMP, STRING, STRING, STRING]
                )
                db2.createPartitionedTable(schema_messages, `messages, `timestamp)
            }
            """
            self.conn.run(script)
            logging.info("DDB tables verified/created")
        except Exception as e:
            logging.warning(f"Table creation check: {e}")
    
    def create_session(self, user_id: str = "anonymous") -> str:
        """创建新会话"""
        self._ensure_connection()  # ← 添加连接检查
        
        session_id = str(uuid.uuid4())
        now = datetime.now()
        
        script = f"""
        session_data = table(
            ["{session_id}"] as session_id,
            [timestamp({int(now.timestamp() * 1000)})] as create_time,
            [timestamp({int(now.timestamp() * 1000)})] as last_access_time,
            ["{user_id}"] as user_id,
            ["active"] as status
        )
        loadTable("dfs://chatbot_sessions", "sessions").append!(session_data)
        """
        
        try:
            self.conn.run(script)
            logging.info(f"Created session: {session_id}")
            return session_id
        except Exception as e:
            logging.error(f"Failed to create session: {e}")
            raise
    
    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        """获取会话信息"""
        self._ensure_connection()  # ← 添加连接检查
        
        script = f"""
        sessions = loadTable("dfs://chatbot_sessions", "sessions")
        select * from sessions where session_id="{session_id}"
        """
        
        try:
            result = self.conn.run(script)
            if result is None or len(result) == 0:
                return None
            
            return {
                "session_id": result["session_id"][0],
                "create_time": result["create_time"][0],
                "last_access_time": result["last_access_time"][0],
                "user_id": result["user_id"][0],
                "status": result["status"][0]
            }
        except Exception as e:
            logging.error(f"Failed to get session: {e}")
            return None
    
    def update_session_access_time(self, session_id: str):
        """更新会话最后访问时间"""
        self._ensure_connection()  # ← 添加连接检查
        
        now = datetime.now()
        
        script = f"""
        sessions = loadTable("dfs://chatbot_sessions", "sessions")
        update sessions set last_access_time=timestamp({int(now.timestamp() * 1000)}) 
        where session_id="{session_id}"
        """
        
        try:
            self.conn.run(script)
        except Exception as e:
            logging.error(f"Failed to update session access time: {e}")
    
    def add_message(
        self, 
        session_id: str, 
        role: str, 
        content: str,
        tool_calls: Optional[List[Dict]] = None
    ):
        """添加一条消息到会话历史"""
        self._ensure_connection()  # ← 添加连接检查
        
        message_id = str(uuid.uuid4())
        now = datetime.now()
        tool_calls_json = json.dumps(tool_calls, ensure_ascii=False) if tool_calls else ""
        
        # 转义字符串中的引号和换行符
        content_escaped = content.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
        tool_calls_escaped = tool_calls_json.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
        
        script = f"""
        message_data = table(
            ["{message_id}"] as message_id,
            ["{session_id}"] as session_id,
            [timestamp({int(now.timestamp() * 1000)})] as timestamp,
            ["{role}"] as role,
            ["{content_escaped}"] as content,
            ["{tool_calls_escaped}"] as tool_calls
        )
        loadTable("dfs://chatbot_messages", "messages").append!(message_data)
        """
        
        try:
            self.conn.run(script)
            logging.debug(f"Added message to session {session_id}")
        except Exception as e:
            logging.error(f"Failed to add message: {e}")
            raise
    
    def get_session_history(
        self, 
        session_id: str, 
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """获取会话历史（最近 N 条）"""
        self._ensure_connection()  # ← 添加连接检查
        
        script = f"""
        messages = loadTable("dfs://chatbot_messages", "messages")
        select message_id, role, content, tool_calls, timestamp 
        from messages 
        where session_id="{session_id}" 
        order by timestamp desc 
        limit {limit}
        """
        
        try:
            result = self.conn.run(script)
            
            if result is None or len(result) == 0:
                return []
            
            # 转换为 LLM 格式的消息列表（倒序，因为查询是 desc）
            history = []
            for i in range(len(result) - 1, -1, -1):  # 倒序遍历
                msg = {
                    "role": result["role"][i],
                    "content": result["content"][i]
                }
                
                # 如果有 tool_calls，添加到消息中
                if result["tool_calls"][i]:
                    try:
                        msg["tool_calls"] = json.loads(result["tool_calls"][i])
                    except:
                        pass
                
                history.append(msg)
            
            return history
            
        except Exception as e:
            logging.error(f"Failed to get session history: {e}")
            return []
    
    def close(self):
        """关闭 DDB 连接"""
        try:
            if self.conn:
                self.conn.close()
                logging.info("DolphinDB connection closed")
        except Exception as e:
            logging.error(f"Error closing DDB connection: {e}")