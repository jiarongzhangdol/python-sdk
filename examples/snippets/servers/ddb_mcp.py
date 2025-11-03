from mcp.server.fastmcp import Context, FastMCP
from mcp.types import SamplingMessage, TextContent
from pydantic import BaseModel, Field
import dolphindb as ddb

# DolphinDB 参数
DDB_HOST = "192.168.100.43"
DDB_PORT = 7730
DDB_USER = "admin"
DDB_PASS = "123456"
ddb_session = ddb.session()
ddb_session.connect(DDB_HOST, DDB_PORT, DDB_USER, DDB_PASS)


# 创建 FastMCP 实例
mcp = FastMCP(name="DDB MCP Example")

@mcp.tool()
async def execute_script(ctx: Context, code: str) -> dict:
    """
    执行一段 DolphinDB 脚本并返回结果
    
    参数：
    - code：DolphinDB 脚本代码

    返回：
    - 成功：执行结果
    - 失败：错误信息
    """
    try:
        result = ddb_session.run(code)
        await ctx.info("✅ 脚本执行成功")
        return {
            "成功": True,
            "执行结果": str(result)
        }
    except Exception as e:
        error_message = str(e)
        await ctx.info(f"❌ 脚本执行失败，错误信息：{error_message}")
        return {
            "成功": False,
            "错误信息": error_message
        }
    
# @mcp.tool()
# async def execute_with_repair(ctx: Context, code: str) -> dict:
#     """
#     尝试执行一段 DolphinDB 脚本，若报错则调用大模型修复并重试
    
#     参数：
#     - code：原始脚本代码

#     返回：
#     - 成功：执行结果 + 最终代码 + 第几轮成功
#     - 失败：最后代码 + 最后错误信息 + 尝试次数
#     """
#     max_attempts = 5
#     current_code = code
#     last_error = ""

#     await ctx.info("开始执行带自动修复的脚本任务")

#     for attempt in range(1, max_attempts + 1):
#         await ctx.report_progress(attempt / max_attempts, 1.0, f"第 {attempt} 次尝试")
#         await ctx.debug(f"当前尝试代码（第 {attempt} 次）:\n{current_code}")

#         try:
#             result = ddb_session.run(current_code)
#             await ctx.info(f"✅ 第 {attempt} 次执行成功")
#             return {
#                 "成功": True,
#                 "执行轮次": attempt,
#                 "最终代码": current_code,
#                 "执行结果": str(result)
#             }

#         except Exception as e:
#             last_error = str(e)
#             await ctx.debug(f"❌ 第 {attempt} 次执行失败，错误信息：{last_error}")

#             if attempt == max_attempts:
#                 await ctx.info("已达最大尝试次数，任务失败。")
#                 break

#             # 调用 sampling 修复代码
#             prompt = f"""你是 DolphinDB 代码修复助手。
#             以下是用户提交的代码和运行错误，请根据错误修复代码并返回修复后的脚本。

#             代码：
#             {current_code}

#             错误信息：
#             {last_error}

#             请仅返回修复后的 DolphinDB 代码，不要解释。
#             """

#             sampling_result = await ctx.session.create_message(
#                 messages=[SamplingMessage(role="user", content=TextContent(type="text", text=prompt))],
#                 max_tokens=500,
#             )

#             if sampling_result.content.type != "text":
#                 await ctx.info("大模型未返回修复代码，停止任务。")
#                 break

#             current_code = sampling_result.content.text.strip()
#             await ctx.debug(f"🔧 修复后的代码（第 {attempt + 1} 次尝试前）:\n{current_code}")

#     return {
#         "成功": False,
#         "执行轮次": attempt,
#         "最终代码": current_code,
#         "错误信息": last_error
#     }


# def query_knowledge_internal(keyword: str, db_path: str, table_name: str) -> str:
#     """
#     根据关键词模糊查询指定知识库表中的错误与解决办法。
    
#     参数：
#     - keyword: 查询关键词
#     - db_path: DolphinDB 数据库路径，例如 dfs://KnowledgeDB
#     - table_name: 表名，例如 knowledge_errors
#     """
#     try:
#         s = ddb.session()
#         s.connect(DDB_HOST, DDB_PORT_my, DDB_USER, DDB_PASS)

#         query = f'''
#             select 错误, 解决办法 from loadTable("{db_path}", "{table_name}") 
#             where 错误 like "%{keyword}%" or 解决办法 like "%{keyword}%"
#         '''
#         result = s.run(query)

#         if len(result) == 0:
#             return f"未找到包含关键词「{keyword}」的相关记录。"

#         return "\n\n".join([
#             f"{i+1}. 错误：{row['错误']}\n   解决办法：{row['解决办法']}"
#             for i, row in result.iterrows()
#         ])

#     except Exception as e:
#         return f"查询失败：{e}"

# @mcp.tool()
# def query_knowledge(keyword: str, db_path: str, table_name: str) -> str:
#     """
#     根据关键词模糊查询指定知识库表中的错误与解决办法。
    
#     参数：
#     - keyword: 查询关键词
#     - db_path: DolphinDB 数据库路径，例如 dfs://KnowledgeDB
#     - table_name: 表名，例如 knowledge_errors
#     """
#     return query_knowledge_internal(keyword, db_path, table_name)

# @mcp.tool()
# def getTableSchema(db: str, table: str) -> str:
#     """
#     获取指定库表的字段列表。比如一个分布式库表的参数：dfs://KnowledgeDB, knowledge_errors
#     """
#     expr = f"schema(loadTable('{db}', '{table}')).colDefs"
#     return str(ddb_session.run(expr))

# class SQLConfirmation(BaseModel):
#     confirm: bool = Field(default=False, description="是否确认执行该 SQL 语句")

# @mcp.tool()
# async def confirmDeletePlan(
#     db: str,
#     table: str,
#     conditionField: str,
#     conditionOp: str,
#     conditionValue: str,
#     ctx: Context,
# ) -> str:
#     """
#     带确认步骤的删除操作

#     所需参数：
#     - db (str): 数据库路径，如 "dfs://KnowledgeDB"
#     - table (str): 表名，如 "knowledge_errors"
#     - conditionField (str): 筛选字段名，如 "插入时间"
#     - conditionOp (str): 筛选操作符，如 "=", "<", ">"
#     - conditionValue (str): 筛选值，如 "2025.07.24"
#     """

#     # 拼接 SQL
#     expr = f''' 
#     delete from loadTable("{db}", "{table}") 
#     where {conditionField} {conditionOp} {conditionValue}
#     '''

#     # 提示用户确认
#     msg = (
#         f"⚠️ 你即将执行以下删除操作：\n\n"
#         f"```dolphindb\n{expr}\n```\n"
#         f"请确认是否继续执行。"
#     )
    
#     # 弹出确认表单（Elicitation）
#     result = await ctx.elicit(
#         message=msg,
#         schema=SQLConfirmation
#     )

#     # 判断用户是否提交并确认
#     if result.action == "accept" and result.data and result.data.confirm:
#         result = str(ddb_session.run(expr))
#         return result
#     else:
#         return "[CANCELLED] 用户取消了删除操作或未勾选确认"



