"""A local stand-in for Google Sheets `spreadsheets.values.append`, writing CSV files.

Request and response shape from the public Sheets API reference as remembered by the builder,
not captured, not checked against Google (tests/fixtures/sheets/*.meta.json says the same):

  POST /v4/spreadsheets/{spreadsheetId}/values/{range}:append
       ?valueInputOption=RAW|USER_ENTERED (required)
       &insertDataOption=INSERT_ROWS|OVERWRITE &includeValuesInResponse=true|false
  body   {"range": "Leads!A1", "majorDimension": "ROWS", "values": [[...], ...]}
  200    {"spreadsheetId", "tableRange" (only when the sheet had rows), "updates": {
          "spreadsheetId", "updatedRange", "updatedRows", "updatedColumns", "updatedCells",
          "updatedData" (only with includeValuesInResponse=true)}}
  error  {"error": {"code", "message", "status"}}

Each (spreadsheet, sheet) pair is one CSV file `<spreadsheetId>__<sheet>.csv` in the out dir.
GET /v4/spreadsheets/{spreadsheetId}/values/{range} returns the whole sheet (no range maths).
Run: python -m fakes.sheets_api --port <port> --out <dir>
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import threading
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
VALUE_INPUT = {"RAW", "USER_ENTERED"}
INSERT_DATA = {"INSERT_ROWS", "OVERWRITE"}


def column_letter(n: int) -> str:
    """1 -> A, 26 -> Z, 27 -> AA."""
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def error(code: int, message: str, status: str) -> JSONResponse:
    return JSONResponse(
        status_code=code, content={"error": {"code": code, "message": message, "status": status}}
    )


def cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


def create_app(out_dir: Path) -> FastAPI:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    app = FastAPI(title="sheets-fake", docs_url=None, redoc_url=None, openapi_url=None)

    def sheet_file(spreadsheet_id: str, sheet: str) -> Path:
        return out_dir / f"{spreadsheet_id}__{sheet}.csv"

    def read_sheet(path: Path) -> list[list[str]]:
        if not path.is_file():
            return []
        return list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))

    def split_range(target: str) -> tuple[str, str] | None:
        sheet, _, cells = target.partition("!")
        if not NAME.fullmatch(sheet) or (cells and not re.fullmatch(r"[A-Z]{1,3}[0-9]*", cells)):
            return None
        return sheet, cells

    @app.post("/v4/spreadsheets/{spreadsheet_id}/values/{target}")
    async def append(spreadsheet_id: str, target: str, request: Request):
        if not target.endswith(":append"):
            return error(404, "only values:append is implemented by this fake", "NOT_FOUND")
        parsed = split_range(target.removesuffix(":append"))
        if not NAME.fullmatch(spreadsheet_id) or parsed is None:
            return error(400, "Unable to parse range", "INVALID_ARGUMENT")
        sheet, _ = parsed
        q = request.query_params
        if q.get("valueInputOption") not in VALUE_INPUT:
            return error(400, "Invalid valueInputOption", "INVALID_ARGUMENT")
        if q.get("insertDataOption", "INSERT_ROWS") not in INSERT_DATA:
            return error(400, "Invalid insertDataOption", "INVALID_ARGUMENT")
        try:
            body = await request.json()
        except ValueError:
            return error(400, "Invalid JSON payload received.", "INVALID_ARGUMENT")
        if not isinstance(body, dict):
            return error(400, "the body must be a ValueRange object", "INVALID_ARGUMENT")
        if body.get("majorDimension", "ROWS") != "ROWS":
            return error(400, "only majorDimension ROWS is implemented", "INVALID_ARGUMENT")
        values = body.get("values")
        if (
            not isinstance(values, list)
            or not values
            or not all(isinstance(row, list) and row for row in values)
        ):
            return error(400, "values must be a non-empty list of rows", "INVALID_ARGUMENT")
        rows = [[cell(v) for v in row] for row in values]
        width = max(len(row) for row in rows)
        with lock:
            path = sheet_file(spreadsheet_id, sheet)
            existing = read_sheet(path)
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\n").writerows(rows)
            with path.open("a", encoding="utf-8", newline="") as fh:
                fh.write(buf.getvalue())
        first = len(existing) + 1
        last = len(existing) + len(rows)
        updated_range = f"{sheet}!A{first}:{column_letter(width)}{last}"
        updates = {
            "spreadsheetId": spreadsheet_id,
            "updatedRange": updated_range,
            "updatedRows": len(rows),
            "updatedColumns": width,
            "updatedCells": sum(len(row) for row in rows),
        }
        if q.get("includeValuesInResponse") == "true":
            updates["updatedData"] = {
                "range": updated_range,
                "majorDimension": "ROWS",
                "values": rows,
            }
        reply = {"spreadsheetId": spreadsheet_id}
        if existing:
            old_width = max(len(row) for row in existing)
            reply["tableRange"] = f"{sheet}!A1:{column_letter(old_width)}{len(existing)}"
        reply["updates"] = updates
        return reply

    @app.get("/v4/spreadsheets/{spreadsheet_id}/values/{target}")
    def get_values(spreadsheet_id: str, target: str):
        parsed = split_range(target)
        if not NAME.fullmatch(spreadsheet_id) or parsed is None:
            return error(400, "Unable to parse range", "INVALID_ARGUMENT")
        rows = read_sheet(sheet_file(spreadsheet_id, parsed[0]))
        reply = {"range": target, "majorDimension": "ROWS"}
        if rows:
            reply["values"] = rows
        return reply

    return app


def main(argv: list[str] | None = None) -> int:
    import uvicorn

    parser = argparse.ArgumentParser(prog="fakes.sheets_api")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    uvicorn.run(create_app(args.out), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
