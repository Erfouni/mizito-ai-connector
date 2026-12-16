"""Offline checks for the helpers (no Mizito account needed): uv run python tests/test_offline.py"""
import io
import json
import sys
import tempfile
import zipfile
from datetime import date, timedelta
from pathlib import Path

import httpx
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from check_login import save_env  # noqa: E402
from mizito.app import (  # noqa: E402
    ToolError, alarm_options, gregorian_to_jalali, iso, jalali, jalali_to_gregorian, parse_when,
)
from mizito.files import extract_text  # noqa: E402
from mizito_client import (  # noqa: E402
    MizitoAuthError, MizitoClient, MizitoCodeRequired, hash_password, login_username, to_ascii_digits,
)


def test_calendar_round_trip() -> None:
    day = date(1990, 1, 1)
    while day < date(2060, 1, 1):
        jy, jm, jd = gregorian_to_jalali(day.year, day.month, day.day)
        assert jalali_to_gregorian(jy, jm, jd) == (day.year, day.month, day.day), day
        day += timedelta(days=1)
    assert gregorian_to_jalali(2026, 3, 21) == (1405, 1, 1)  # Nowruz 1405
    assert gregorian_to_jalali(2026, 10, 1) == (1405, 7, 9)


def test_parse_when() -> None:
    assert iso("2026-10-01T14:30") == "2026-10-01T11:00:00.000Z"  # Tehran is UTC+03:30
    assert iso("1405/07/09 14:30") == "2026-10-01T11:00:00.000Z"
    assert iso("۱۴۰۵/۰۷/۰۹ ۱۴:۳۰") == "2026-10-01T11:00:00.000Z"  # Persian digits
    assert iso("2026-10-01T14:30:00+03:30") == "2026-10-01T11:00:00.000Z"
    assert iso("2026-10-01T11:00:00Z") == "2026-10-01T11:00:00.000Z"
    assert iso("1405-07-09") == "2026-10-01T05:30:00.000Z"  # date only = 09:00 Tehran
    assert iso(None) is None and iso("") is None
    for bad in ("tomorrow", "1405/13/01", "2026-02-30"):
        try:
            parse_when(bad)
        except ToolError:
            continue
        raise AssertionError(f"accepted {bad!r}")
    # Esfand 30 exists only in a leap year: a common year's 12/30 is rejected
    # instead of sliding into the next year (#7).
    for bad in ("1405/12/30", "۱۴۰۵/۱۲/۳۰", "1405/12/30 10:00"):
        try:
            parse_when(bad)
        except ToolError:
            continue
        raise AssertionError(f"accepted {bad!r}")
    assert iso("1403/12/30") == "2025-03-20T05:30:00.000Z"
    assert iso("۱۴۰۳/۱۲/۳۰") == iso("1403/12/30")
    assert iso("1403/12/30 10:00") == "2025-03-20T06:30:00.000Z"
    assert jalali("2025-03-20T05:30:00.000Z") == "1403/12/30 09:00"
    assert jalali("2026-10-01T11:00:00.000Z") == "1405/07/09 14:30"
    assert jalali(1790621492000) is not None and jalali("garbage") is None


def test_alarm_options() -> None:
    once = alarm_options("1405/07/09 08:00")
    assert once == {"date": "2026-10-01T04:30:00.000Z", "time": "08:00", "repeat_type": "none",
                    "has_custom_repeat": False, "repeat_options": {}}
    weekly = alarm_options("1405/07/09 08:00", "weekly", ["sat", "mon"], until="1405/12/29")
    assert weekly["repeat_type"] == "weekly" and weekly["has_custom_repeat"]
    assert weekly["repeat_options"]["week_days"] == {"0": True, "1": False, "2": True, "3": False,
                                                    "4": False, "5": False, "6": False}
    assert weekly["repeat_options"]["repeat_until_type"] == "limit_date"
    monthly = alarm_options("1405/07/01 10:00", "monthly", day_of_month="last", times=6)
    assert monthly["repeat_options"] == {"monthly_interval": 1, "special_day_in_month": "lastDay",
                                         "repeat_until_type": "limit_days", "repeat_until_days": 6}
    first_sat = alarm_options("1405/07/01 10:00", "monthly_first_weekday", ["sat"])
    assert first_sat["repeat_type"] == "firstMonthly" and first_sat["repeat_options"]["day_of_week"] == 0
    assert alarm_options("1405/07/01", "daily")["repeat_type"] == "daily"
    for kwargs in ({"repeat": "hourly"}, {"repeat": "monthly_first_weekday"}, {"repeat": "weekly", "weekdays": ["xyz"]}):
        try:
            alarm_options("1405/07/01", **kwargs)
        except ToolError:
            continue
        raise AssertionError(kwargs)


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


def test_extract_text() -> None:
    docx = _zip({"word/document.xml": '<w:document><w:body><w:p><w:r><w:t>سلام</w:t></w:r></w:p>'
                                      '<w:p><w:r><w:t>دنیا &amp; ما</w:t></w:r></w:p></w:body></w:document>'})
    assert extract_text("a.docx", None, docx) == ("docx", "سلام\nدنیا & ما\n")
    endnoted = _zip({
        "word/document.xml": '<w:document><w:body><w:p><w:r><w:t>Main claim</w:t></w:r></w:p></w:body></w:document>',
        "word/endnotes.xml": '<w:endnotes><w:endnote><w:p><w:r><w:t>Important supporting source</w:t></w:r></w:p>'
                             '</w:endnote></w:endnotes>'})
    assert extract_text("notes.docx", None, endnoted) == (
        "docx", "Main claim\n\nImportant supporting source\n")
    xlsx = _zip({
        "xl/workbook.xml": '<workbook><sheets><sheet name="فروش" sheetId="1"/></sheets></workbook>',
        "xl/sharedStrings.xml": "<sst><si><t>کالا</t></si><si><t>تعداد</t></si></sst>",
        "xl/worksheets/sheet1.xml": '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
                                    '<c r="B1" t="s"><v>1</v></c></row><row r="2"><c r="A2" t="inlineStr"><is><t>میز</t></is></c>'
                                    '<c r="B2"><v>4</v></c></row></sheetData></worksheet>'})
    assert extract_text("b.xlsx", None, xlsx) == ("xlsx", "[فروش]\nکالا\tتعداد\nمیز\t4")
    reordered_xlsx = _zip({
        "xl/workbook.xml": '<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Costs" r:id="rId2"/><sheet name="Sales" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": '<worksheet><sheetData><row><c r="A1"><v>100</v></c></row></sheetData></worksheet>',
        "xl/worksheets/sheet2.xml": '<worksheet><sheetData><row><c r="A1"><v>40</v></c></row></sheetData></worksheet>',
    })
    assert extract_text("reordered.xlsx", None, reordered_xlsx) == ("xlsx", "[Costs]\n40\n\n[Sales]\n100")
    for targets, sheet_order, expected in (
        (("worksheets/sheet1.xml", "/xl/worksheets/sheet2.xml"),
         '<sheet name="Sales" r:id="rId1"/><sheet name="Costs" r:id="rId2"/>', "[Sales]\n100\n\n[Costs]\n40"),
        (("worksheets/sheet1.xml", "/xl/worksheets/sheet2.xml"),
         '<sheet name="Costs" r:id="rId2"/><sheet name="Sales" r:id="rId1"/>', "[Costs]\n40\n\n[Sales]\n100"),
        (("/xl/worksheets/sheet1.xml", "/xl/worksheets/sheet2.xml"),
         '<sheet name="Costs" r:id="rId2"/><sheet name="Sales" r:id="rId1"/>', "[Costs]\n40\n\n[Sales]\n100"),
        (("./worksheets/sheet1.xml", "worksheets/../worksheets/sheet2.xml"),
         '<sheet name="Costs" r:id="rId2"/><sheet name="Sales" r:id="rId1"/>', "[Costs]\n40\n\n[Sales]\n100"),
    ):
        target_xlsx = _zip({
            "xl/workbook.xml": '<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                               f'<sheets>{sheet_order}</sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships>'
                                        f'<Relationship Id="rId1" Target="{targets[0]}"/>'
                                        f'<Relationship Id="rId2" Target="{targets[1]}"/></Relationships>',
            "xl/worksheets/sheet1.xml": '<worksheet><sheetData><row><c r="A1"><v>100</v></c></row></sheetData></worksheet>',
            "xl/worksheets/sheet2.xml": '<worksheet><sheetData><row><c r="A1"><v>40</v></c></row></sheetData></worksheet>',
        })
        assert extract_text("targets.xlsx", None, target_xlsx) == ("xlsx", expected), (targets, sheet_order)
    pptx = _zip({"ppt/slides/slide2.xml": "<p:sld><a:p><a:r><a:t>دوم</a:t></a:r></a:p></p:sld>",
                 "ppt/slides/slide1.xml": "<p:sld><a:p><a:r><a:t>اول</a:t></a:r></a:p></p:sld>"})
    assert extract_text("c.pptx", None, pptx) == ("pptx", "[slide 1]\nاول\n\n\n[slide 2]\nدوم\n")
    assert extract_text("d.txt", None, "متن".encode("cp1256")) == ("text", "متن")
    assert extract_text("e.csv", None, "a,b\n1,2".encode("utf-8-sig")) == ("text", "a,b\n1,2")
    assert extract_text("f.html", "text/html", "<p>سلام</p><br>دنیا".encode()) == ("text", "سلام\n\nدنیا")
    assert extract_text("g.jpg", "image/jpeg", b"\xff\xd8")[0] == "image"
    assert extract_text("h.bin", None, b"\x00\x01")[0] == "binary"


def test_pptx_presentation_order() -> None:
    parts = {
        "ppt/presentation.xml": '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                                '<p:sldIdLst><p:sldId id="257" r:id="rId8"/><p:sldId id="256" r:id="rId5"/>'
                                '</p:sldIdLst></p:presentation>',
        "ppt/_rels/presentation.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                           '<Relationship Id="rId5" Target="slides/slide1.xml"/>'
                                           '<Relationship Target="/ppt/slides/slide2.xml" Id="rId8"/>'
                                           '</Relationships>',
        "ppt/slides/slide1.xml": "<p:sld><a:p><a:r><a:t>Details</a:t></a:r></a:p></p:sld>",
        "ppt/slides/slide2.xml": "<p:sld><a:p><a:r><a:t>Overview</a:t></a:r></a:p></p:sld>",
    }
    result = extract_text("reordered.pptx", None, _zip(parts))
    assert result == ("pptx", "[slide 1]\nOverview\n\n\n[slide 2]\nDetails\n"), result

    # An unresolved relationship must not cause the other slide to disappear.
    incomplete = {
        **parts,
        "ppt/_rels/presentation.xml.rels": '<Relationships><Relationship Id="rId8" Target="slides/slide2.xml"/></Relationships>',
    }
    result = extract_text("incomplete.pptx", None, _zip(incomplete))
    assert result == ("pptx", "[slide 1]\nDetails\n\n\n[slide 2]\nOverview\n"), result

    # Metadata with an unsupported or unknown XML encoding must fall back to filename order.
    for part in ("ppt/presentation.xml", "ppt/_rels/presentation.xml.rels"):
        for encoding in ("UTF-7", "no-such-codec"):
            bad_encoding = {**parts, part: f'<?xml version="1.0" encoding="{encoding}"?><root/>'}
            result = extract_text("bad-encoding.pptx", None, _zip(bad_encoding))
            assert result == ("pptx", "[slide 1]\nDetails\n\n\n[slide 2]\nOverview\n"), (part, encoding, result)

    # Corrupted ordering-metadata ZIP members must fall back to filename order when slides are intact.
    for part in ("ppt/presentation.xml", "ppt/_rels/presentation.xml.rels"):
        bad_crc = bytearray(_zip(parts))
        idx = bad_crc.index(parts[part].encode())
        bad_crc[idx] ^= 0xFF
        result = extract_text("bad-crc.pptx", None, bytes(bad_crc))
        assert result == ("pptx", "[slide 1]\nDetails\n\n\n[slide 2]\nOverview\n"), (part, result)


def test_soft_line_breaks() -> None:
    docx = _zip({"word/document.xml": '<w:document><w:body><w:p><w:r><w:t>first</w:t></w:r>'
                                      '<w:r><w:br/></w:r><w:r><w:t>second</w:t></w:r>'
                                      '<w:r><w:br w:type="text"><w:rPr/></w:br></w:r>'
                                      '<w:r><w:t>third</w:t></w:r></w:p></w:body></w:document>'})
    pptx = _zip({"ppt/slides/slide1.xml": '<p:sld><a:p><a:r><a:t>first</a:t></a:r>'
                                           '<a:br/><a:br a:dirty="0"><a:rPr/></a:br>'
                                           '<a:r><a:t>second</a:t></a:r></a:p></p:sld>'})
    assert extract_text("breaks.docx", None, docx) == ("docx", "first\nsecond\nthird\n")
    assert extract_text("breaks.pptx", None, pptx) == ("pptx", "[slide 1]\nfirst\n\nsecond\n")
    from mizito.files import _xml_text
    assert _xml_text('<w:br>keep</a:br>tail', r"</w:p>") == "keeptail"
    assert _xml_text('<a:br>keep</w:br>tail', r"</a:p>") == "keeptail"
    assert _xml_text('<w:p><w:r><w:t>one</w:t></w:r><w:r><w:cr/></w:r><w:r><w:t>two</w:t></w:r></w:p>',
                     r"</w:p>") == "one\ntwo\n"
    assert _xml_text('<w:p><w:r><w:t>one</w:t></w:r><w:r><w:cr></w:cr></w:r><w:r><w:t>two</w:t></w:r></w:p>',
                     r"</w:p>") == "one\ntwo\n"
    docx_cr = _zip({"word/document.xml": '<w:document><w:body><w:p><w:r><w:t>alpha</w:t></w:r>'
                                         '<w:r><w:cr></w:cr></w:r><w:r><w:t>beta</w:t></w:r>'
                                         '<w:r><w:cr/></w:r><w:r><w:t>gamma</w:t></w:r></w:p></w:body></w:document>'})
    assert extract_text("cr.docx", None, docx_cr) == ("docx", "alpha\nbeta\ngamma\n")


def test_xlsx_self_closing_cells_and_rows() -> None:
    # Excel writes <c r="B2" s="1"/> for a styled empty cell and <row r="3" .../> for an empty row with a height.
    # Neither may swallow the element after it.
    shared = "".join(f"<si><t>{s}</t></si>" for s in ("Task", "Owner", "Note", "Desk", "Fix the drawer", "Chair"))
    sheet = ('<worksheet><sheetData>'
             '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c></row>'
             '<row r="2"><c r="A2" t="s"><v>3</v></c><c r="B2" s="1"/><c r="C2" t="s"><v>4</v></c></row>'
             '<row r="3" ht="30" customHeight="1"/>'
             '<row r="4"><c r="A4" t="s"><v>5</v></c><c r="B4" t="s"/><c r="C4"><v>42</v></c></row>'
             '</sheetData></worksheet>')
    xlsx = _zip({"xl/workbook.xml": '<workbook><sheets><sheet name="Data" sheetId="1"/></sheets></workbook>',
                 "xl/sharedStrings.xml": f"<sst>{shared}</sst>",
                 "xl/worksheets/sheet1.xml": sheet})
    assert extract_text("c.xlsx", None, xlsx) == ("xlsx", "[Data]\nTask\tOwner\tNote\nDesk\t\tFix the drawer\n\nChair\t\t42")


def test_login() -> None:
    assert login_username(" ۹۱۲۱۲۳۴۵۶۷ ") == "09121234567"  # as the web form: Persian digits, leading 0
    assert login_username("989121234567") == "+989121234567"
    assert login_username("09121234567") == "09121234567"
    assert login_username("me@example.com") == "me@example.com"
    assert to_ascii_digits("رمز۱۲۳٤") == "رمز1234"

    logins: list[dict] = []
    replies: list[dict] = []

    def mizito(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/capi/session/create":
            logins.append(json.loads(request.content))
            return httpx.Response(200, json=replies.pop(0))
        return httpx.Response(401)  # every other call: the token is not valid

    def client(**kwargs) -> MizitoClient:
        c = MizitoClient(**kwargs)
        c._http = httpx.Client(transport=httpx.MockTransport(mizito))
        return c

    replies.append({"status": 1, "token": "t1"})
    c = client(username="۹۱۲۱۲۳۴۵۶۷", password="pass۱۲")
    c.login()
    assert c.token == "t1"
    assert logins[-1]["username"] == "09121234567" and logins[-1]["password"] == hash_password("pass12")

    for reply, error in (({"status": 7}, MizitoCodeRequired), ({"status": 0}, MizitoAuthError),
                         ({"status": 6}, MizitoAuthError), ({"status": 7, "too_attempts": True}, MizitoAuthError)):
        replies.append(reply)
        try:
            client(username="me@example.com", password="x").login()
        except MizitoAuthError as exc:
            assert type(exc) is error, (reply, exc)
        else:
            raise AssertionError(f"accepted {reply}")

    # A refused password is tried once, not again on every later call (that could lock the account).
    replies.append({"status": 0})
    before = len(logins)
    c = client(token="old", username="me@example.com", password="wrong")
    for _ in range(3):
        try:
            c.call("workspace.userId", {})
        except MizitoAuthError:
            continue
        raise AssertionError("no error")
    assert len(logins) == before + 1


def test_save_env() -> None:
    password = "a'b\\c ${HOME} \"q\" #x\\"  # quotes, backslashes, ${...} and # survive the round trip
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / ".env"
        path.write_text("# comment\nMCP_PORT=8765\nMIZITO_TOKEN='old'\nMIZITO_TOKEN='twice'\n", encoding="utf-8")
        save_env(path, {"MIZITO_TOKEN": "new", "MIZITO_PASSWORD": password})
        text = path.read_text(encoding="utf-8")
        assert text.startswith("# comment\nMCP_PORT=8765\n") and text.count("MIZITO_TOKEN=") == 1, text
        values = dotenv_values(path, interpolate=False)
        assert values == {"MCP_PORT": "8765", "MIZITO_TOKEN": "new", "MIZITO_PASSWORD": password}, values


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
