from mcp.server.mcpserver import MCPServer
from typing import Any, Dict
from common import db_repository as db
from tools import core
import atexit
import logging
import os


mcp = MCPServer(
    name="mssql_server_mcp",
    title="Microsoft SQL Server KONG-MCP",
    description="Microsoft SQL Server MCP tools for database analysis",
    instructions=(
        """
        Mandatory workFlow to answer any question about data:
        1) mssql_test_connection to verify connectivity.
        2) ALWAYS fetch schema BEFORE writing any SQL: call
        mssql_get_database_schema for a compact overview of all tables and
        columns (or mssql_list_tables + mssql_get_table_information for specific tables).
        Never guess table or column names.
        3) Build the SELECT strictly from the real table and column names
        returned by the schema tools, using the reported foreign keys to join tables.
        4) mssql_execute_query to run the generated SELECT. If it is rejected with
        TABLE_NOT_FOUND, re-read the schema overview and rewrite the query using the 
        suggested table names, then retry.
        5) When a question depends on the internal business logic of a stored procedure
        call mssql_get_stored_procedure with the schema and procedure name to read it's definition.
        Only read-only SELECT queries are permitted in mssql_execute_query, no stored procedures
        can be invoked directly.
        """
    )
)

def payload(result: Dict[str, Any]) -> str:
    return result["content"][0]["text"]


@mcp.tool()
def mssql_test_connection() -> str:
    return payload(core.test_connection())

@mcp.tool()
def mssql_list_tables() -> str:
    return payload(core.list_tables())

@mcp.tool()
def mssql_get_table_information(table_name: str, schema: str = "dbo") -> str:
    return payload(core.get_table_information(tableNames=table_name, schemaName=schema))

@mcp.tool()
def mssql_get_stored_procedure(procedure_name: str, schema: str = "dbo") -> str:
    return payload(core.get_stored_procedure(procedureName=procedure_name, schemaName=schema))

@mcp.tool()
def mssql_execute_query(query: str) -> str:
    return payload(core.execute_query(query=query))

@mcp.tool()
def mssql_get_database_schema() -> str:
    return payload(core.get_database_schema())



if __name__ == "__main__":

    log = logging.getLogger(__name__)
    host = os.getenv("MCP_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_PORT", 3000))

    db.load_environment()
    log.info("Starting MSSQL MCP server at http://%s:%d/mcp", host, port)

    def shutdown() -> None:
        try:
            db.close_all_connection()
            log.info("Shutdown complete: all database conections closed...")
        except Exception as ex:
            log.warning("Error during shutdown connection cleanup: %s", ex)

    atexit.register(shutdown)

    try:
        mcp.run(
            transport="streamable-http",
            host=host,
            port=port,
            stateless_http=True
        )
    except KeyboardInterrupt:
        print("\nMCP server stopped")
