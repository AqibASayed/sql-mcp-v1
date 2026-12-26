import logging
import re
from typing import Any, Dict, List, Optional

from common import response_helpers as r
from tools import sql_validator as qs

logger = logging.getLogger(__name__)

INVALID_OBJECT = re.compile(r"Invalid object name '[^']*(?:\.([A-Za-z0-9_$#]+))?'", re.IGNORECASE)
MISSING_SCHEMA = re.compile(r"Qualify the identifier '([A-Za-z0-9_$#]+)'", re.IGNORECASE)


def resolve_conn(connectionObj: Optional[Any] = None, connectionName: Optional[Any] = None) -> Optional[Any]:
    return connectionObj if connectionObj is not None else connectionName


def extract_missing_tables(errorText: str) -> List[str]:
    candidates: List[str] = []
    matchObj = INVALID_OBJECT.search(errorText)
    if matchObj:
        candidates.append(matchObj.group(1))
    else:
        matchObj = MISSING_SCHEMA.search(errorText)
        if matchObj:
            candidates.append(matchObj.group(1))
    return [candItem for candItem in candidates if candItem]


def suggest_tables(conn: Any, missingTables: List[str]) -> List[str]:
    try:
        realTables = qs.execute_query(
            """
                SELECT TABLE_NAME
                FROM INFORMATION_SCHEMA.TABLES
                WHERE TABLE_TYPE IN ('BASE TABLE', 'VIEW') 
            """,
            conn
        )
    except Exception:
        return []

    realNamesList = [str(rowItem.get("TABLE_NAME", "")) for rowItem in realTables]
    suggestionsList: List[str] = []
    for missingItem in missingTables:
        needle = missingItem.lower()
        stem = needle[:-1] if needle.endswith("s") else needle
        matches = [realName for realName in realNamesList if needle in realName.lower()]
        if not matches:
            matches = [realName for realName in realNamesList if stem and stem in realName.lower()]
        suggestionsList.extend(sorted(matches)[:5])
    return list(dict.fromkeys(suggestionsList))


# Tool : Test connection
def test_connection(connectionObj: Optional[Any] = None, **extraArgs: Any) -> Dict[str, Any]:
    conn = resolve_conn(connectionObj, extraArgs.get("connectionName"))
    try:
        queryResult = qs.execute_query(
            "SELECT @@SERVERNAME AS Hostname, @@VERSION AS Version, DB_NAME() AS [Database]",
            conn,
        )
        return r.okResponse(queryResult)
    except Exception as errorObj:
        logger.exception("Connection failed : %s", errorObj)
        return r.errorResponse(str(errorObj))


# Tool : List all tables in database
def list_tables(connectionObj: Optional[Any] = None, **extraArgs: Any) -> Dict[str, Any]:
    conn = resolve_conn(connectionObj, extraArgs.get("connectionName"))
    try:
        queryResult = qs.execute_query(
            """
            SELECT
                t.TABLE_SCHEMA,
                t.TABLE_NAME,
                t.TABLE_TYPE,
                ISNULL(ep.value, '') AS TABLE_DESCRIPTION
            FROM INFORMATION_SCHEMA.TABLES t
            LEFT JOIN sys.objects st 
                ON st.[name] = t.TABLE_NAME 
                AND SCHEMA_NAME(st.schema_id) = t.TABLE_SCHEMA 
                AND st.type IN ('U','V')
            LEFT JOIN sys.extended_properties ep
                ON ep.major_id = st.object_id
                AND ep.minor_id = 0
                AND ep.[name] = 'MS_Description'
            ORDER BY t.TABLE_NAME
            """,
            conn,
        )
        return r.okResponse(queryResult)
    except Exception as errorObj:
        logger.exception("List tables failed : %s", errorObj)
        return r.errorResponse(str(errorObj))


# Tool : Get information of one or more table
def get_table_information(connectionObj: Optional[Any] = None, tableNames: Any = "", schemaName: str = "dbo", **extraArgs: Any) -> Dict[str, Any]:
    conn = resolve_conn(connectionObj, extraArgs.get("connectionName"))
    try:
        if isinstance(tableNames, (list, tuple)):
            rawNamesList = [str(itemName) for itemName in tableNames]
        else:
            rawNamesList = str(tableNames).split(",")

        tableRefs: List[Dict[str, str]] = []
        seenKeys = set()
        for rawEntry in rawNamesList:
            cleanName = rawEntry.strip().strip("[]").strip()
            if not cleanName:
                continue

            if "." in cleanName:
                schemaPart, tablePart = cleanName.rsplit(".", 1)
            else:
                schemaPart, tablePart = schemaName, cleanName

            quotedSchema = qs.quote_identifier_part(schemaPart)
            quotedTable = qs.quote_identifier_part(tablePart)
            dedupeKey = (quotedSchema.lower(), quotedTable.lower())
            if dedupeKey not in seenKeys:
                seenKeys.add(dedupeKey)
                tableRefs.append(
                    {
                        "schema": schemaPart,
                        "table": tablePart,
                        "schemaLiteral": qs.sql_string_literal(schemaPart),
                        "tableLiteral": qs.sql_string_literal(tablePart),
                    }
                )

        if not tableRefs:
            return r.errorResponse("No table names provided")

        infoWhereClause = " OR ".join(
            f"(c.TABLE_SCHEMA = {refItem['schemaLiteral']} AND c.TABLE_NAME = {refItem['tableLiteral']})"
            for refItem in tableRefs
        )
        tcWhereClause = " OR ".join(
            f"(tc.TABLE_SCHEMA = {refItem['schemaLiteral']} AND tc.TABLE_NAME = {refItem['tableLiteral']})"
            for refItem in tableRefs
        )
        sysWhereClause = " OR ".join(
            f"(t.name = {refItem['tableLiteral']} AND SCHEMA_NAME(t.schema_id) = {refItem['schemaLiteral']})"
            for refItem in tableRefs
        )
        fkWhereClause = " OR ".join(
            f"(pt.name = {refItem['tableLiteral']} AND SCHEMA_NAME(pt.schema_id) = {refItem['schemaLiteral']})"
            for refItem in tableRefs
        )

        columnsRows = qs.execute_query(
            f"""
            SELECT
                c.TABLE_SCHEMA,
                c.TABLE_NAME,
                c.COLUMN_NAME,
                c.ORDINAL_POSITION,
                c.DATA_TYPE,
                CASE
                    WHEN c.DATA_TYPE IN ('varchar', 'nvarchar', 'char', 'nchar')
                    THEN c.DATA_TYPE + '(' +
                        CASE WHEN c.CHARACTER_MAXIMUM_LENGTH = -1 THEN 'MAX'
                             ELSE CAST(c.CHARACTER_MAXIMUM_LENGTH AS VARCHAR(10)) END + ')'
                    WHEN c.DATA_TYPE IN ('decimal', 'numeric')
                    THEN c.DATA_TYPE + '(' + CAST(c.NUMERIC_PRECISION AS VARCHAR(3)) + ',' + CAST(c.NUMERIC_SCALE AS VARCHAR(3)) + ')'
                    WHEN c.DATA_TYPE IN ('float', 'real') AND c.NUMERIC_PRECISION IS NOT NULL
                    THEN c.DATA_TYPE + '(' + CAST(c.NUMERIC_PRECISION AS VARCHAR(3)) + ')'
                    ELSE c.DATA_TYPE
                END AS FULL_DATA_TYPE,
                c.CHARACTER_MAXIMUM_LENGTH,
                c.NUMERIC_PRECISION,
                c.NUMERIC_SCALE,
                c.IS_NULLABLE,
                c.COLUMN_DEFAULT,
                CASE WHEN sc.is_identity = 1 THEN 'YES' ELSE 'NO' END AS IS_IDENTITY,
                CASE WHEN sc.is_computed = 1 THEN 'YES' ELSE 'NO' END AS IS_COMPUTED,
                ISNULL(cc.definition, '') AS COMPUTED_DEFINITION,
                ISNULL(ep.value, '') AS COLUMN_DESCRIPTION
            FROM INFORMATION_SCHEMA.COLUMNS c
            INNER JOIN sys.objects st ON st.[name] = c.TABLE_NAME AND SCHEMA_NAME(st.schema_id) = c.TABLE_SCHEMA AND st.type IN ('U','V')
            INNER JOIN sys.columns sc ON sc.object_id = st.object_id AND sc.name = c.COLUMN_NAME
            LEFT JOIN sys.computed_columns cc ON cc.object_id = st.object_id AND cc.name = c.COLUMN_NAME
            LEFT JOIN sys.extended_properties ep ON ep.major_id = st.object_id AND ep.minor_id = sc.column_id AND ep.name = 'MS_Description'
            WHERE {infoWhereClause}
            ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION
            """,
            conn,
        )

        pkRows: List[Dict[str, Any]] = []
        try:
            pkRows = qs.execute_query(
                f"""
                SELECT
                    tc.TABLE_SCHEMA,
                    tc.TABLE_NAME,
                    kcu.COLUMN_NAME,
                    tc.CONSTRAINT_NAME,
                    kcu.ORDINAL_POSITION
                FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
                JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
                  ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
                 AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA
                 AND tc.TABLE_NAME = kcu.TABLE_NAME
                WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
                  AND ({tcWhereClause})
                ORDER BY tc.TABLE_NAME, kcu.ORDINAL_POSITION
                """,
                conn,
            )
        except Exception as errorObj:
            logger.warning("Could not retrieve primary key information: %s", errorObj)

        fkRows: List[Dict[str, Any]] = []
        try:
            fkRows = qs.execute_query(
                f"""
                SELECT
                    pt.name AS TABLE_NAME,
                    SCHEMA_NAME(pt.schema_id) AS TABLE_SCHEMA,
                    fk.name AS CONSTRAINT_NAME,
                    COL_NAME(fkc.parent_object_id, fkc.parent_column_id) AS COLUMN_NAME,
                    SCHEMA_NAME(ro.schema_id) AS REFERENCED_TABLE_SCHEMA,
                    ro.name AS REFERENCED_TABLE_NAME,
                    COL_NAME(fkc.referenced_object_id, fkc.referenced_column_id) AS REFERENCED_COLUMN_NAME,
                    fk.delete_referential_action_desc AS DELETE_RULE,
                    fk.update_referential_action_desc AS UPDATE_RULE,
                    fkc.constraint_column_id AS ORDINAL_POSITION
                FROM sys.foreign_keys fk
                INNER JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id
                INNER JOIN sys.tables pt ON fkc.parent_object_id = pt.object_id
                INNER JOIN sys.tables ro ON fkc.referenced_object_id = ro.object_id
                WHERE ({fkWhereClause})
                ORDER BY pt.name, fk.name, fkc.constraint_column_id
                """,
                conn,
            )
        except Exception as errorObj:
            logger.warning("Could not retrieve foreign key information: %s", errorObj)

        checkRows: List[Dict[str, Any]] = []
        try:
            checkRows = qs.execute_query(
                f"""
                SELECT
                    t.name AS TABLE_NAME,
                    SCHEMA_NAME(t.schema_id) AS TABLE_SCHEMA,
                    cc.name AS CONSTRAINT_NAME,
                    cc.definition AS CHECK_CLAUSE,
                    cc.is_disabled AS IS_DISABLED,
                    cc.is_not_trusted AS IS_NOT_TRUSTED
                FROM sys.check_constraints cc
                INNER JOIN sys.tables t ON cc.parent_object_id = t.object_id
                WHERE ({sysWhereClause})
                ORDER BY t.name, cc.name
                """,
                conn,
            )
        except Exception as errorObj:
            logger.warning("Could not retrieve check constraints: %s", errorObj)

        indexRows: List[Dict[str, Any]] = []
        try:
            indexRows = qs.execute_query(
                f"""
                SELECT
                    t.name AS TABLE_NAME,
                    SCHEMA_NAME(t.schema_id) AS TABLE_SCHEMA,
                    i.name AS INDEX_NAME,
                    i.type_desc AS INDEX_TYPE,
                    i.is_unique AS IS_UNIQUE,
                    i.is_primary_key AS IS_PRIMARY_KEY,
                    i.is_unique_constraint AS IS_UNIQUE_CONSTRAINT,
                    i.fill_factor AS FILL_FACTOR,
                    STUFF((
                        SELECT ', ' + c.name + CASE WHEN ic.is_descending_key = 1 THEN ' DESC' ELSE ' ASC' END
                        FROM sys.index_columns ic
                        INNER JOIN sys.columns c ON ic.object_id = c.object_id AND ic.column_id = c.column_id
                        WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0
                        ORDER BY ic.key_ordinal
                        FOR XML PATH('')
                    ), 1, 2, '') AS KEY_COLUMNS,
                    STUFF((
                        SELECT ', ' + c.name
                        FROM sys.index_columns ic
                        INNER JOIN sys.columns c ON ic.object_id = c.object_id AND ic.column_id = c.column_id
                        WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 1
                        ORDER BY ic.index_column_id
                        FOR XML PATH('')
                    ), 1, 2, '') AS INCLUDED_COLUMNS
                FROM sys.indexes i
                INNER JOIN sys.tables t ON i.object_id = t.object_id
                WHERE ({sysWhereClause})
                  AND i.type > 0
                ORDER BY t.name, i.is_primary_key DESC, i.is_unique DESC, i.name
                """,
                conn,
            )
        except Exception as errorObj:
            logger.warning("Could not retrieve index information: %s", errorObj)

        groupedColumns: Dict[str, List[Dict[str, Any]]] = {}
        for rowItem in columnsRows:
            tableKey = f"{rowItem.get('TABLE_SCHEMA', '')}.{rowItem.get('TABLE_NAME', '')}"
            groupedColumns.setdefault(tableKey, []).append(rowItem)

        groupedPks: Dict[str, List[Dict[str, Any]]] = {}
        for rowItem in pkRows:
            tableKey = f"{rowItem.get('TABLE_SCHEMA', '')}.{rowItem.get('TABLE_NAME', '')}"
            groupedPks.setdefault(tableKey, []).append(rowItem)

        groupedFks: Dict[str, List[Dict[str, Any]]] = {}
        for rowItem in fkRows:
            tableKey = f"{rowItem.get('TABLE_SCHEMA', '')}.{rowItem.get('TABLE_NAME', '')}"
            groupedFks.setdefault(tableKey, []).append(rowItem)

        groupedChecks: Dict[str, List[Dict[str, Any]]] = {}
        for rowItem in checkRows:
            tableKey = f"{rowItem.get('TABLE_SCHEMA', '')}.{rowItem.get('TABLE_NAME', '')}"
            groupedChecks.setdefault(tableKey, []).append(rowItem)

        groupedIndexes: Dict[str, List[Dict[str, Any]]] = {}
        for rowItem in indexRows:
            tableKey = f"{rowItem.get('TABLE_SCHEMA', '')}.{rowItem.get('TABLE_NAME', '')}"
            groupedIndexes.setdefault(tableKey, []).append(rowItem)

        requestedKeys = [f"{refItem['schema']}.{refItem['table']}" for refItem in tableRefs]
        foundTables: Dict[str, Dict[str, Any]] = {}
        for tableKey in requestedKeys:
            foundTables[tableKey] = {
                "columns": groupedColumns.get(tableKey, []),
                "primaryKeys": groupedPks.get(tableKey, []),
                "foreignKeys": groupedFks.get(tableKey, []),
                "checkConstraints": groupedChecks.get(tableKey, []),
                "indexes": groupedIndexes.get(tableKey, []),
            }

        missingTables = [tableKey for tableKey, tableData in foundTables.items() if not tableData["columns"]]
        responsePayload: Dict[str, Any] = {"tables": foundTables}
        if missingTables:
            responsePayload["notFound"] = missingTables

        return r.okResponse(responsePayload)
    except Exception as errorObj:
        logger.exception("Error getting table details: tableNames=%s", tableNames)
        return r.errorResponse(f"Error getting table details: {errorObj}")


# Tool: Execute a read-Only custom query 
def execute_query(connectionObj: Optional[Any] = None, query: str = "", **extraArgs: Any) -> Dict[str, Any]:
    conn = resolve_conn(connectionObj, extraArgs.get("connectionName"))
    if not isinstance(query, str) or not query.strip():
        return r.errorResponse("A SQL query is required")
    try:
        rowList = qs.execute_query(query, conn)
        return r.okResponse(
            {
                "rowCount": len(rowList),
                "rows": rowList
            }
        )
    except ValueError as errObj:
        logger.warning("Query rejected by validator: %s", errObj)
        return r.errorResponse(f"QUERY_REJECTED: {errObj}")
    except Exception as err:
        errText = str(err)
        missingTables = extract_missing_tables(errText)
        if missingTables:
            suggestionsList = suggest_tables(conn, missingTables)
            suggestionText = f" | suggested tables: {', '.join(suggestionsList)}" if suggestionsList else ""
            logger.warning("Query failed on missing table(s) %s: %s", missingTables, errObj)
            return r.errorResponse(
                f"TABLE_NOT_FOUND: the query references a table that does not exists in this database. "
                f"Rewrite the query with the real table names, then retry. {suggestionText}"
            )
        logger.exception("Query execution failed: %s", err)
        return r.errorResponse(f"QUERY_EXECUTION_FAILED: {errText}")


# Tool: Get stored procedure definition
def get_stored_procedure(connectionObj: Optional[Any] = None, schemaName: str = "dbo", procedureName: str = "", **extraArgs: Any) -> Dict[str, Any]:
    conn = resolve_conn(connectionObj, extraArgs.get("connectionName"))
    cleanProcedure = str(procedureName).strip().strip("[]").strip()
    cleanSchema = (schemaName or "dbo").strip().strip("[]").strip()
    if not cleanProcedure:
        return r.errorResponse("A procedure name is required")
    try:
        qs.quote_identifier_part(cleanSchema)
        qs.quote_identifier_part(cleanProcedure)
        procRows = qs.execute_query(
            f"""
            SELECT
                SCHEMA_NAME(p.schema_id) AS schemaName,
                p.name AS procedureName,
                ISNULL(m.definition, '') AS definitionText
            FROM sys.procedures p
            LEFT JOIN sys.sql_modules m ON m.object_id = p.object_id
            WHERE SCHEMA_NAME(p.schema_id) = {qs.sql_string_literal(cleanSchema)}
              AND p.name = {qs.sql_string_literal(cleanProcedure)}
            """,
            conn,
        )
        if not procRows:
            return r.errorResponse(f"PROCEDURE_NOT_FOUND: {cleanSchema}.{cleanProcedure}")

        definitionText = procRows[0].get("definitionText", "")
        return r.okResponse(
            {
                "schema": cleanSchema,
                "procedure": cleanProcedure,
                "length": len(definitionText),
                "definition": definitionText,
            }
        )
    except ValueError as errorObj:
        logger.warning("Invalid stored procedure identifier: %s.%s | %s", cleanSchema, cleanProcedure, errorObj)
        return r.errorResponse(f"Invalid schema or procedure name: {errorObj}")
    except Exception as errorObj:
        logger.exception("Error getting stored procedure: %s.%s", cleanSchema, cleanProcedure)
        return r.errorResponse(f"Error getting stored procedure definition: {errorObj}")


# Tool: Compact overview of the whole database schema
def get_database_schema(connectionObj: Optional[Any] = None, **extraArgs: Any) -> Dict[str, Any]:
    conn = resolve_conn(connectionObj, extraArgs.get("connectionName"))
    try:
        rowList = qs.execute_query(
            """
            SELECT 
                c.TABLE_SCHEMA,
                c.TABLE_NAME,
                t.TABLE_TYPE,
                c.COLUMN_NAME,
                c.ORDINAL_POSITION,
                CASE
                    WHEN c.DATA_TYPE IN ('VARCHAR', 'NVARCHAR', 'CHAR', 'NCHAR') 
                    THEN c.DATA_TYPE + '(' +
                        CASE WHEN c.CHARACTER_MAXIMUM_LENGTH = -1 THEN 'MAX'
                             ELSE CAST(c.CHARACTER_MAXIMUM_LENGTH AS VARCHAR(10)) END + ')'
                    WHEN c.DATA_TYPE IN ('DECIMAL', 'NUMERIC')
                    THEN c.DATA_TYPE + '(' + CAST(c.NUMERIC_PRECISION AS VARCHAR(3)) + ',' + CAST(c.NUMERIC_SCALE AS VARCHAR(3)) + ')'
                    WHEN c.DATA_TYPE IN ('FLOAT', 'REAL') AND c.NUMERIC_PRECISION IS NOT NULL
                    THEN c.DATA_TYPE + '(' + CAST(c.NUMERIC_PRECISION AS VARCHAR(3)) + ')'
                    ELSE c.DATA_TYPE
                END AS FULL_DATA_TYPE,
                c.IS_NULLABLE,
                CASE WHEN pk.COLUMN_NAME IS NOT NULL THEN 1 ELSE 0 END AS IS_PRIMARY_KEY,
                fk.REFERENCED_TABLE_SCHEMA,
                fk.REFERENCED_TABLE_NAME,
                fk.REFERENCED_COLUMN_NAME
            FROM INFORMATION_SCHEMA.COLUMNS c
            INNER JOIN INFORMATION_SCHEMA.TABLES t
                ON t.TABLE_SCHEMA = c.TABLE_SCHEMA
                AND t.TABLE_NAME = c.TABLE_SCHEMA
                AND t.TABLE_TYPE IN ('BASE TABLE', 'VIEW')
            LEFT JOIN (
                SELECT kcu.TABLE_SCHEMA, kcu.TABLE_NAME, kcu.COLUMN_NAME
                FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
                JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
                    ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
                    AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA
                    AND tc.TABLE_NAME = kcu.TABLE_NAME
                WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
            ) pk
                ON pk.TABLE_SCHEMA = c.TABLE_SCHEMA
                AND pk.TABLE_NAME = c.TABLE_NAME
                AND pk.COLUMN_NAME = c.COLUMN_NAME
            LEFT JOIN (
                SELECT
                    SCHEMA_NAME(pt.schema_id) AS TABLE_SCHEMA,
                    pt.[name] AS TABLE_NAME,
                    COL_NAME(fkc.parent_object_id, fkc.parent_column_id) AS COLUMN_NAME,
                    SCHEMA_NAME(ro.schema_id) AS REFERENCED_TABLE_SCHEMA,
                    ro.[name] AS REFERENCED_TABLE_NAME,
                    COL_NAME(fkc.referenced_object_id, fkc.referenced_column_id) AS REFERENCED_COLUMN_NAME
                FROM sys.foreign_keys fk
                INNER JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id
                INNER JOIN sys.tables pt ON fkc.parent_object_id = pt.object_id
                INNER JOIN sys.tables ro ON fkc.referenced_object_id = ro.object_id 
            ) fk
                ON fk.TABLE_SCHEMA = c.TABLE_SCHEMA
                AND fk.TABLE_NAME = c.TABLE_NAME
                AND fk.COLUMN_NAME = c.COLUMN_NAME
            ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION
            """,
            conn,
        )

        schemaTables: Dict[str, Dict[str, Any]] = {}
        for rowItem in rowList:
            tableKey = f"{rowList.get('TABLE_SCHEMA', '')}.{rowItem.get('TABLE_NAME', '')}"
            tableEntry = schemaTables.setdefault(
                tableKey,
                {
                    "type": rowItem.get("TABLE_TYPE", ""),
                    "column": [],
                },
            )
            tableEntry["columns"].append(
                {
                    "name": rowItem.get("COLUMN_NAME"),
                    "type": rowItem.get("FULL_DATA_TYPE"),
                    "nullable": rowItem.get("IS_NULLABLE") == "YES",
                    "isPrimaryKey": bool(rowItem.get("IS_PRIMARY_KEY")),
                    "references": (
                        {
                            "table": f"{rowItem.get('REFERENCED_TABLE_SCHEMA')}.{rowItem.get('REFERENCED_TABLE_NAME')}",
                            "column": rowItem.get("REFERENCED_COLUMN_NAME"),
                        }
                        if rowItem.get("REFERENCED_TABLE_NAME")
                        else None
                    ),
                }
            )

        return r.okResponse(
            {
                "tableCount": len(schemaTables),
                "tables": schemaTables,
            }
        )
    
    except Exception as err:
        logger.exception("Error building database schema overview: %s", err)
        return r.errorResponse(f"Error building database schema overview: {err}")