from contextlib import contextmanager
import logging
import os
from pathlib import Path
import sys
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence

from dotenv import load_dotenv
import pyodbc

logger = logging.getLogger(__name__)

def resolve_config(env_file: Optional[str | Path] = None) -> Path:
    if env_file is not None:
        return Path(env_file)

    override = os.getenv("ENV_FILE")
    if override:
        return Path(override)

    if getattr(sys, "frozen", False):
        exe_env = Path(sys.executable).resolve().parent / ".env"
        if exe_env.exists():
            return exe_env

        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            meipass_env = Path(meipass) / ".env"
            if meipass_env.exists():
                return meipass_env

        return exe_env

    return Path(__file__).resolve().parent.parent / ".env"


def load_environment(env_file: Optional[str | Path] = None) -> Optional[Path]:
    config_path = resolve_config(env_file)
    if config_path.exists():
        load_dotenv(config_path, override=False)
        return config_path
    return None


def build_connection_string(
    server: str,
    database: str,
    driver: str,
    port: Optional[str] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
    extra_params: Optional[str] = None,
) -> str:
    server_instance = f"{server},{port}" if port else server
    parts = [
        f"DRIVER={driver}",
        f"SERVER={server_instance}",
        f"DATABASE={database}",
    ]

    if username:
        parts.append(f"UID={username}")
        parts.append(f"PWD={password or ''}")
    else:
        parts.append("Trusted_Connection=yes")

    if extra_params:
        parts.append(extra_params.strip().rstrip(";"))

    return ";".join(parts) + ";"


def get_required_env(name: str) -> str:
    value = os.getenv(name)
    if not value or not value.strip():
        raise ValueError(f"Missing required environment variable: {name}")
    return value.strip()


def get_connection(
    env_file: Optional[str | Path] = None,
    timeout: int = 30,
    autocommit: bool = True,
) -> pyodbc.Connection:
    load_environment(env_file)

    server = get_required_env("MSSQL_SERVER_HOSTNAME")
    database = get_required_env("MSSQL_DATABASE")
    driver = get_required_env("MSSQL_DRIVER")
    port = (os.getenv("MSSQL_PORT") or "").strip() or None
    username = (os.getenv("MSSQL_USERNAME") or "").strip() or None
    password = os.getenv("MSSQL_PASSWORD")
    extra_params = (os.getenv("MSSQL_EXTRA_PARAMS") or "").strip() or None

    conn_str = build_connection_string(
        server=server,
        database=database,
        driver=driver,
        port=port,
        username=username,
        password=password,
        extra_params=extra_params,
    )

    try:
        return pyodbc.connect(conn_str, timeout=timeout, autocommit=autocommit)
    except pyodbc.Error as err:
        raise ConnectionError(f"Failed to connect to SQL Server: {err}") from err


def dispose_connection(connection: Optional[pyodbc.Connection]) -> None:
    if connection is None:
        return
    try:
        connection.close()
    except pyodbc.Error as err:
        logger.warning("Error while closing SQL connection: %s", err)


def fetch_all(
    query: str,
    connection: Optional[pyodbc.Connection] = None,
    params: Sequence[Any] = (),
    validator: Optional[Callable[[str], None]] = None,
) -> List[Dict[str, Any]]:
    if validator is not None:
        validator(query)

    owns_connection = connection is None
    active_conn = connection if connection is not None else get_connection()
    cursor = None

    try:
        cursor = active_conn.cursor()
        if params:
            cursor.execute(query, params)
        else:
            cursor.execute(query)

        if not cursor.description:
            return []

        columns = [col[0] for col in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except pyodbc.Error as err:
                logger.warning("Error while closing SQL cursor: %s", err)
        if owns_connection:
            dispose_connection(active_conn)