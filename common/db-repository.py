from typing import Any, Dict, List, Optional
from pathlib import Path
import logging
import pyodbc
import os
import sys

def ResolveConfig() -> Path:
    override = os.getenv("ENV_FILE")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        exeDir = Path(sys.executable).resolve().parent / ".env"
        if exeDir.exists():
            return exeDir
        meipassEnv = Path(getattr(sys, "_MEIPASS", exeDir.parent)) / ".env"
        if meipassEnv.exists():
            return meipassEnv
        return exeDir
    return Path(__file__).resolve().parent.parent / ".env" 

logger = logging.getLogger(__name__)

try:
    from dotenv import load_dotenv
    load_dotenv(ResolveConfig())
except ImportError:
    pass


def BuildConnectionString(server: str, database: str, driver: str, port: str) -> str:
    serverInstance = f"{server},{port}" if port else server
    parts = [
        f"DRIVER={driver}",
        f"SERVER={serverInstance}",
        f"DATABASE={database}",
        "Trusted_Connection=yes",
    ]
    return ";".join(parts) + ";"


def GetConnection() -> pyodbc.Connection:
    conn = BuildConnectionString(
        os.getenv("MSSQL_SERVER_HOSTNAME"),
        os.getenv("MSSQL_DATABASE"),
        os.getenv("MSSQL_DRIVER"),
        os.getenv("MSSQL_PORT") 
    )
    try:
        return pyodbc.connect(conn, timeout=30, autocommit=True)
    except pyodbc.Error as err:
        raise ConnectionError(f"Failed to connect SQL Server: {err}") from err


def DisposeConnection(connection: pyodbc.Connection) -> None:
    try:
        connection.close()
    except pyodbc.Error as err:
        logger.warning("Error while closing SQL connection: %s", err)