import asyncio
import json
from main import Configuration, Server, LLMClient, ChatSession

async def batch_process(queries: list[str], output_file: str = "training_data.jsonl"):
    """批量处理查询并保存为训练数据"""
    config = Configuration()
    server_config = config.load_config("servers_config.json")
    servers = [Server(name, srv_config) for name, srv_config in server_config["mcpServers"].items()]
    llm_client = LLMClient(config.llm_api_key)
    chat_session = ChatSession(servers, llm_client)
    
    # 初始化服务器
    for server in servers:
        await server.initialize()
    
    results = []
    
    try:
        for i, query in enumerate(queries, 1):
            print(f"Processing {i}/{len(queries)}: {query}")
            result = await chat_session.process_query(query)
            results.append(result)
            
            # 保存到 JSONL 文件
            with open(output_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(result, ensure_ascii=False) + "\n")
    
    finally:
        await chat_session.cleanup_servers()
    
    return results

if __name__ == "__main__":
    queries = [
        "帮我找涨幅好的股票",
        "查询最近热门的因子",
        # 添加更多查询
    ]
    
    asyncio.run(batch_process(queries))