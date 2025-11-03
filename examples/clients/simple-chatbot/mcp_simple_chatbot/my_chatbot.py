import asyncio
import json
import logging
import os
import shutil
from contextlib import AsyncExitStack
from typing import Any

import httpx
from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# 统一日志格式
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


class Configuration:
    """配置与环境变量加载封装。负责:
    1. 读取 .env 中的密钥
    2. 提供统一访问接口
    """

    def __init__(self) -> None:
        self.load_env()
        self.api_key = os.getenv("LLM_API_KEY")  # 可扩展：支持多模型 key 映射

    @staticmethod
    def load_env() -> None:
        """加载 .env 文件；若不存在静默跳过。"""
        load_dotenv()

    @staticmethod
    def load_config(file_path: str) -> dict[str, Any]:
        """加载服务器配置 JSON。

        file_path: 配置文件路径
        返回: 解析后的 dict
        抛出:
          - FileNotFoundError
          - JSONDecodeError
        """
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)

    @property
    def llm_api_key(self) -> str:
        """返回 LLM API KEY。若缺失抛异常方便快速失败。"""
        if not self.api_key:
            raise ValueError("LLM_API_KEY not found in environment variables")
        return self.api_key


class Server:
    """单个 MCP 服务器封装。
    负责：
    - 通过 stdio 启动外部进程
    - 建立 ClientSession
    - 列出工具 / 调用工具
    - 生命周期管理（AsyncExitStack 保证有序清理）
    """

    def __init__(self, name: str, config: dict[str, Any]) -> None:
        self.name = name
        self.config = config
        self.stdio_context: Any | None = None  # 保留可调试引用
        self.session: ClientSession | None = None
        self._cleanup_lock: asyncio.Lock = asyncio.Lock()
        self.exit_stack: AsyncExitStack = AsyncExitStack()

    async def initialize(self) -> None:
        """启动外部进程并建立 MCP 会话。
        步骤：
          1. 解析 command（支持 npx 自动寻址）
          2. 构建 StdioServerParameters
          3. 通过 stdio_client 建立 read/write
          4. 创建 ClientSession 并初始化协议
        """
        command = shutil.which("npx") if self.config["command"] == "npx" else self.config["command"]
        if command is None:
            raise ValueError("The command must be a valid string and cannot be None.")

        server_params = StdioServerParameters(
            command=command,
            args=self.config["args"],
            env={**os.environ, **self.config["env"]} if self.config.get("env") else None,
        )
        try:
            # 进入 stdio 传输上下文（读写管道）
            stdio_transport = await self.exit_stack.enter_async_context(stdio_client(server_params))
            read, write = stdio_transport
            # 建立会话（ClientSession 会处理协议握手 / capabilities）
            session = await self.exit_stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            self.session = session
        except Exception as e:
            logging.error(f"Error initializing server {self.name}: {e}")
            await self.cleanup()
            raise

    async def list_tools(self) -> list[Any]:
        """列出服务器可用工具。
        返回统一包装的 Tool 列表，便于下游 prompt 构造。
        """
        if not self.session:
            raise RuntimeError(f"Server {self.name} not initialized")

        tools_response = await self.session.list_tools()
        tools: list[Tool] = []

        # list_tools 可能返回 (type, payload) 形式
        for item in tools_response:
            if isinstance(item, tuple) and item[0] == "tools":
                # 将 SDK 的工具对象映射到本地 Tool
                tools.extend(
                    Tool(tool.name, tool.description, tool.inputSchema, tool.title)
                    for tool in item[1]
                )
        return tools

    async def execute_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        retries: int = 2,
        delay: float = 1.0,
    ) -> Any:
        """调用工具并带有限次重试。

        tool_name: 工具名
        arguments: 参数（直接传 dict，SDK 内部会校验 schema）
        retries: 最大重试次数
        delay: 失败后等待秒数
        返回: SDK 返回的 CallToolResult (含 content 列表)
        """
        if not self.session:
            raise RuntimeError(f"Server {self.name} not initialized")

        attempt = 0
        while attempt < retries:
            try:
                logging.info(f"Executing {tool_name}...")
                # 官方 SDK 规范调用入口
                result = await self.session.call_tool(tool_name, arguments)
                return result
            except Exception as e:
                attempt += 1
                logging.warning(f"Error executing tool: {e}. Attempt {attempt} of {retries}.")
                if attempt < retries:
                    logging.info(f"Retrying in {delay} seconds...")
                    await asyncio.sleep(delay)
                else:
                    logging.error("Max retries reached. Failing.")
                    raise

    async def cleanup(self) -> None:
        """释放资源（进程 / 会话 / 管道）。加锁避免并发重复关闭。"""
        async with self._cleanup_lock:
            try:
                await self.exit_stack.aclose()
                self.session = None
                self.stdio_context = None
            except Exception as e:
                logging.error(f"Error during cleanup of server {self.name}: {e}")


class Tool:
    """工具描述包装，主要为了统一 format_for_llm。
    只保留 LLM 需要的:
      - 名称
      - 可读标题
      - 描述
      - 参数 schema（列出 properties + 必填）
    """

    def __init__(
        self,
        name: str,
        description: str,
        input_schema: dict[str, Any],
        title: str | None = None,
    ) -> None:
        self.name = name
        self.title = title
        self.description = description
        self.input_schema = input_schema

    def format_for_llm(self) -> str:
        """格式化成提示词片段，避免过长；仅列参数名和说明。"""
        args_desc: list[str] = []
        props = self.input_schema.get("properties", {}) if isinstance(self.input_schema, dict) else {}
        required = self.input_schema.get("required", []) if isinstance(self.input_schema, dict) else []

        for param_name, param_info in props.items():
            arg_desc = f"- {param_name}: {param_info.get('description', 'No description')}"
            if param_name in required:
                arg_desc += " (required)"
            args_desc.append(arg_desc)

        output = f"Tool: {self.name}\n"
        if self.title:
            output += f"User-readable title: {self.title}\n"
        output += (
            f"Description: {self.description}\n"
            f"Arguments:\n"
            f"{chr(10).join(args_desc)}\n"
        )
        return output


class LLMClient:
    """最简单 HTTP 调用封装。
    当前使用 Groq 兼容 OpenAI Chat Completions 接口。
    可扩展：
      - 增加流式
      - 增加重试 / 超时
      - 增加模型名称配置
    """

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def get_response(self, messages: list[dict[str, str]]) -> str:
        """调用聊天接口返回文本。
        messages: [{'role':'system'/'user'/'assistant', 'content': str}, ...]
        返回: 模型生成文本；失败时返回错误提示。
        """
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        payload = {
            "messages": messages,
            "model": "meta-llama/llama-4-scout-17b-16e-instruct",
            "temperature": 0.7,
            "max_tokens": 4096,
            "top_p": 1,
            "stream": False,
            "stop": None,
        }

        try:
            with httpx.Client(timeout=30) as client:
                response = client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()
                return data["choices"][0]["message"]["content"]
        except httpx.RequestError as e:
            error_message = f"Error getting LLM response: {str(e)}"
            logging.error(error_message)
            # 如果是 HTTPStatusError，可补充更多上下文
            if isinstance(e, httpx.HTTPStatusError):
                logging.error(f"Status code: {e.response.status_code}")
                logging.error(f"Response details: {e.response.text}")
            return f"I encountered an error: {error_message}. Please try again or rephrase your request."


class ChatSession:
    """聊天编排器：
    逻辑循环：
      1. 构造 system 提示（包含工具说明）
      2. 读取用户输入
      3. 请求 LLM
      4. 若响应是工具调用 JSON → 执行工具 → 把结果作为 system 内容再问 LLM 二次归纳
      5. 否则直接展示回答
    局限：
      - 只支持单工具调用，不支持链式/多工具并发
      - 没有循环上限控制（可加 max_turns）
      - 没有解析失败的容错修正提示
    """

    def __init__(self, servers: list[Server], llm_client: LLMClient) -> None:
        self.servers = servers
        self.llm_client = llm_client

    async def cleanup_servers(self) -> None:
        """统一释放所有服务器。逆序确保依赖安全关闭。"""
        for server in reversed(self.servers):
            try:
                await server.cleanup()
            except Exception as e:
                logging.warning(f"Warning during final cleanup: {e}")

    async def process_llm_response(self, llm_response: str) -> str:
        """解析模型返回，若是工具调用 JSON 则执行。

        返回：
          - 如果是工具调用：执行结果字符串（会被再送回模型总结）
          - 否则：原始 llm_response
        改进点（可后续加）：
          - 多个工具 JSON 支持
          - 更严格 schema 校验
          - 非法 JSON 提示重试
        """
        try:
            tool_call = json.loads(llm_response)
            if isinstance(tool_call, dict) and "tool" in tool_call and "arguments" in tool_call:
                logging.info(f"Executing tool: {tool_call['tool']}")
                logging.info(f"With arguments: {tool_call['arguments']}")

                # 查找拥有该工具的 server
                for server in self.servers:
                    tools = await server.list_tools()
                    if any(tool.name == tool_call["tool"] for tool in tools):
                        try:
                            result = await server.execute_tool(tool_call["tool"], tool_call["arguments"])

                            # 示例：服务器可能返回进度
                            if isinstance(result, dict) and "progress" in result and "total" in result:
                                progress = result["progress"]
                                total = result["total"]
                                percentage = (progress / total) * 100 if total else 0
                                logging.info(f"Progress: {progress}/{total} ({percentage:.1f}%)")

                            return f"Tool execution result: {result}"
                        except Exception as e:
                            error_msg = f"Error executing tool: {str(e)}"
                            logging.error(error_msg)
                            return error_msg

                return f"No server found with tool: {tool_call['tool']}"
            return llm_response
        except json.JSONDecodeError:
            # 不是 JSON，当作普通回答
            return llm_response

    async def start(self) -> None:
        """主循环。
        退出条件：用户输入 quit / exit 或 Ctrl+C。
        """
        try:
            # 初始化所有服务器
            for server in self.servers:
                try:
                    await server.initialize()
                except Exception as e:
                    logging.error(f"Failed to initialize server: {e}")
                    await self.cleanup_servers()
                    return

            # 收集全部工具用于提示词
            all_tools = []
            for server in self.servers:
                tools = await server.list_tools()
                all_tools.extend(tools)

            tools_description = "\n".join(tool.format_for_llm() for tool in all_tools)

            # system 提示：约束工具调用 JSON 结构，减少模型幻觉
            system_message = (
                "You are a helpful assistant with access to these tools:\n\n"
                f"{tools_description}\n"
                "Choose the appropriate tool based on the user's question. "
                "If no tool is needed, reply directly.\n\n"
                "IMPORTANT: When you need to use a tool, you must ONLY respond with "
                "the exact JSON object format below, nothing else:\n"
                "{\n"
                '    \"tool\": \"tool-name\",\n'
                '    \"arguments\": {\n'
                '        \"argument-name\": \"value\"\n'
                "    }\n"
                "}\n\n"
                "After receiving a tool's response:\n"
                "1. Transform the raw data into a natural, conversational response\n"
                "2. Keep responses concise but informative\n"
                "3. Focus on the most relevant information\n"
                "4. Use appropriate context from the user's question\n"
                "5. Avoid simply repeating the raw data\n\n"
                "Please use only the tools that are explicitly defined above."
            )

            messages = [{"role": "system", "content": system_message}]

            while True:
                try:
                    user_input = input("You: ").strip()
                    lower = user_input.lower()
                    if lower in ["quit", "exit"]:
                        logging.info("\nExiting...")
                        break

                    messages.append({"role": "user", "content": user_input})

                    # 第一次向模型询问（可能输出工具 JSON）
                    llm_response = self.llm_client.get_response(messages)
                    logging.info("\nAssistant: %s", llm_response)

                    # 如果是工具调用，执行并再反馈给模型做“自然语言总结”
                    result = await self.process_llm_response(llm_response)

                    if result != llm_response:
                        # 记录模型的“工具调用 JSON”原话
                        messages.append({"role": "assistant", "content": llm_response})
                        # 把执行结果注入 system，让模型把它当作事实材料
                        messages.append({"role": "system", "content": result})

                        # 第二次调用模型：生成最终对话含义总结
                        final_response = self.llm_client.get_response(messages)
                        logging.info("\nFinal response: %s", final_response)
                        messages.append({"role": "assistant", "content": final_response})
                    else:
                        # 非工具调用，直接当回答
                        messages.append({"role": "assistant", "content": llm_response})

                except KeyboardInterrupt:
                    logging.info("\nExiting...")
                    break

        finally:
            await self.cleanup_servers()


async def main() -> None:
    """入口：
    1. 加载配置
    2. 构建 Server 实例
    3. 启动 ChatSession 主循环
    """
    config = Configuration()
    server_config = config.load_config("servers_config.json")
    servers = [
        Server(name, srv_config)
        for name, srv_config in server_config["mcpServers"].items()
    ]
    llm_client = LLMClient(config.llm_api_key)
    chat_session = ChatSession(servers, llm_client)
    await chat_session.start()


if __name__ == "__main__":
    # Windows 下 asyncio.run 即可
    asyncio.run(main())