from typing import Any, Callable, Dict, Optional
from contextlib import asynccontextmanager
from common import db_repository as dbRepo
from fastapi import FastAPI, HTTPException
from common import db_repository as dbRepo
from dataclasses import dataclass, field
from pydantic import BaseModel, Field
from tools import core
import httpx
import os

localRegistryBaseUrl = os.getenv("REGISTRY_BASE_URL", "http://127.0.0.1:8000")

ToolHandler = Callable[..., Dict[str, Any]]

@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    handler: ToolHandler
    input_schema: Dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}, "additionalProperties": False}
    )
    inject_connection: bool = True


CORE_TOOL_SPECS: Dict[str, ToolSpec] = {
    "test_connection": ToolSpec(
        name="test_connection",
        title="Test Connection",
        description="Test the database connection and return basic server information.",
        handler=core.test_connection,
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
    "list_tables": ToolSpec(
        name="list_tables",
        title="List Tables",
        description="List all tables in the connected database.",
        handler=core.list_tables,
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
    "get_table_information": ToolSpec(
        name="get_table_information",
        title="Get Table Details",
        description="Get detailed structure, constraints, and indexes for one or more tables.",
        handler=core.get_table_information,
        input_schema={
            "type": "object",
            "properties": {
                "tableNames": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ],
                    "description": "Comma-separated table names or a list of table names (optional schema prefix).",
                },
                "schemaName": {
                    "type": "string",
                    "default": "dbo",
                    "description": "Default schema when table names do not include a schema prefix.",
                },
            },
            "required": ["tableNames"],
            "additionalProperties": False,
        },
    ),
    "get_stored_procedure": ToolSpec(
        name="get_stored_procedure",
        title="Get Stored Procedure Definition",
        description="Get the stored procedure definition from catalog views.",
        handler=core.get_stored_procedure,
        input_schema={
            "type": "object",
            "properties": {
                "schemaName": {
                    "type": "string",
                    "default": "dbo",
                    "description": "Schema name of the stored procedure.",
                },
                "procedureName": {
                    "type": "string",
                    "description": "Name of the stored procedure.",
                },
            },
            "required": ["procedureName"],
            "additionalProperties": False,
        },
    ),
}


class ToolCallPayload(BaseModel):
    arguments: Dict[str, Any] = Field(default_factory=dict)


class RpcPayload(BaseModel):
    jsonrpc: str = "2.0"
    id: Optional[Any] = None
    method: str
    params: Dict[str, Any] = Field(default_factory=dict)


@asynccontextmanager
async def registryLifespan(appInstance: FastAPI):
    dbRepo.load_environment()
    yield


app = FastAPI(
    title="MSSQL MCP Tool Registry",
    version="1.0.0",
    lifespan=registryLifespan,
)


def _rpc_error(rpc_id: Optional[Any], code: int, message: str, data: Any = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": rpc_id, "error": err}


@app.get("/tools")
def listRegistryTools() -> Dict[str, Any]:
    return {
        "tools": [
            {
                "name": spec.name,
                "title": spec.title,
                "description": spec.description,
                "inputSchema": spec.input_schema,
                "endpoint": f"{localRegistryBaseUrl}/tools/{spec.name}/call",
            }
            for spec in CORE_TOOL_SPECS.values()
        ]
    }


@app.post("/tools/{toolName}/call")
def callRegistryTool(toolName: str, payloadBody: ToolCallPayload) -> Dict[str, Any]:
    spec = CORE_TOOL_SPECS.get(toolName)
    if not spec:
        raise HTTPException(status_code=404, detail=f"Unknown tool: {toolName}")

    callArgs = dict(payloadBody.arguments)
    connObj = None
    if spec.inject_connection and "connectionObj" not in callArgs:
        connObj = dbRepo.get_connection()
        callArgs["connectionObj"] = connObj

    try:
        return spec.handler(**callArgs)
    except TypeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid tool arguments: {exc}") from exc
    finally:
        if connObj is not None:
            dbRepo.dispose_connection(connObj)


@app.post("/mcp")
def registryRpcEndpoint(rpcBody: RpcPayload) -> Dict[str, Any]:
    if rpcBody.method == "tools/list":
        return {"jsonrpc": "2.0", "id": rpcBody.id, "result": listRegistryTools()}

    if rpcBody.method == "tools/call":
        toolName = rpcBody.params.get("name", "")
        if toolName not in CORE_TOOL_SPECS:
            return _rpc_error(rpcBody.id, -32601, f"Unknown tool: {toolName}")

        rawArgs = rpcBody.params.get("arguments", {})
        if not isinstance(rawArgs, dict):
            return _rpc_error(rpcBody.id, -32602, "Invalid params: arguments must be an object")

        try:
            callResult = callRegistryTool(toolName, ToolCallPayload(arguments=rawArgs))
            return {"jsonrpc": "2.0", "id": rpcBody.id, "result": callResult}
        except HTTPException as exc:
            code = -32601 if exc.status_code == 404 else -32602
            return _rpc_error(rpcBody.id, code, str(exc.detail))
        except Exception as exc:
            return _rpc_error(rpcBody.id, -32000, f"Tool execution failed: {exc}")

    return _rpc_error(rpcBody.id, -32601, f"Unsupported method: {rpcBody.method}")


def attachMcpProxyTools(mcpServer: Any, baseUrl: str = localRegistryBaseUrl) -> None:
    for spec in CORE_TOOL_SPECS.values():
        async def _proxyTool(_toolKey: str = spec.name, **toolArgs: Any) -> Dict[str, Any]:
            async with httpx.AsyncClient(timeout=30.0) as httpClient:
                responseObj = await httpClient.post(
                    f"{baseUrl.rstrip('/')}/tools/{_toolKey}/call",
                    json={"arguments": toolArgs},
                )
                responseObj.raise_for_status()
                return responseObj.json()

        _proxyTool.__name__ = spec.name
        _proxyTool.__doc__ = spec.description
        mcpServer.tool(name=spec.name, description=spec.description)(_proxyTool)
