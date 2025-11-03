import anyio
import click
import mcp.types as types
from mcp.server.lowlevel import Server



@click.command()
@click.option("--port", default=8000, help="Port to listen on for SSE")
@click.option(
    "--transport",
    type=click.Choice(["stdio", "sse"]),
    default="stdio",
    help="Transport type",
)
def main(port: int, transport: str) -> int:
    app = Server("mcp-website-fetcher")

    @app.call_tool()
    async def fetch_tool(name: str, arguments: dict):
        prompt = arguments.get("prompt", "Hello")
        session = app.request_context.session  # ServerSession 类型
        print("客户端 capabilities:", session.client_params.capabilities)
        result = await session.create_message(
            messages=[
                types.SamplingMessage(role="user", content={"type": "text", "text": prompt})
            ],
            system_prompt="You are a helpful assistant.",
            max_tokens=100,
            model_preferences=types.ModelPreferences(
                hints=[{"name": "claude-3-sonnet"}],
                intelligencePriority=0.8,
                speedPriority=0.5,
            )
        )

        text = result.content.text
        return [types.TextContent(type="text", text=text)]


    @app.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name="fetch_tool",
                title="Ask Claude",
                description="Send a prompt to Claude-3-Sonnet and return the answer",
                inputSchema={
                    "type": "object",
                    "required": ["prompt"],
                    "properties": {
                        "prompt": {
                            "type": "string",
                            "description": "User question or prompt",
                        }
                    },
                },
            )
        ]



    if transport == "sse":
        from mcp.server.sse import SseServerTransport
        from starlette.applications import Starlette
        from starlette.responses import Response
        from starlette.routing import Mount, Route

        sse = SseServerTransport("/messages/")
        
        async def handle_sse(request):
            async with sse.connect_sse(
                request.scope, request.receive, request._send
            ) as streams:
                await app.run(
                    streams[0],
                    streams[1],
                    app.create_initialization_options(
                        experimental_capabilities={
                            "sampling": {
                                "methods": ["sampling/createMessage"],
                                "description": "Support Claude-style sampling method"
                            },
                            "elicitation": {
                                "methods": ["elicitation/create"],
                                "description": "Request structured user input"
                            }
                        }
                    )
                )
            print(app.create_initialization_options())
            return Response()

        starlette_app = Starlette(
            debug=True,
            routes=[
                Route("/sse", endpoint=handle_sse, methods=["GET"]),
                Route("/", endpoint=handle_sse, methods=["GET"]),
                Mount("/messages/", app=sse.handle_post_message),
            ],
        )

        import uvicorn

        uvicorn.run(starlette_app, host="127.0.0.1", port=port)
    else:
        from mcp.server.stdio import stdio_server

        async def arun():
            async with stdio_server() as streams:
                await app.run(
                    streams[0], streams[1], app.create_initialization_options()
                )

        anyio.run(arun)

    return 0
