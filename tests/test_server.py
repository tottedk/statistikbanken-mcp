"""The tools as an MCP client sees them, in-process, on recorded responses."""

import asyncio
import json
from pathlib import Path

from mcp import Client
from mcp.types import TextContent

from statistikbanken_mcp import __version__
from statistikbanken_mcp.server import INSTRUCTIONS, hent_data, mcp
from statistikbanken_mcp.web import SYSTEM_PROMPT


def test_client_sees_three_tools_and_a_real_call() -> None:
    asyncio.run(_session())


def test_readme_lists_every_tool_and_version_is_1_0_0() -> None:
    readme = Path("README.md").read_text(encoding="utf-8")

    async def _names() -> list[str]:
        async with Client(mcp) as client:
            listed = await client.list_tools()
            return [tool.name for tool in listed.tools]

    for name in asyncio.run(_names()):
        assert name in readme
    assert __version__ == "1.0.0"


def test_beregn_schema_lists_the_six_operations() -> None:
    async def _schema() -> dict:
        async with Client(mcp) as client:
            listed = await client.list_tools()
            beregn = next(tool for tool in listed.tools if tool.name == "beregn")
            return dict(beregn.input_schema or {})

    schema = asyncio.run(_schema())
    operation = schema["properties"]["operation"]
    assert operation.get("enum") == [
        "difference",
        "ratio",
        "percent",
        "percent_difference",
        "per_capita",
        "per_km2",
    ]


def test_open_ended_age_text_says_single_year_ages_are_summed() -> None:
    old = 'A value like ">=80" returns every code on its own row'
    hent_doc = hent_data.__doc__ or ""
    assert old not in INSTRUCTIONS
    assert old not in hent_doc
    assert old not in SYSTEM_PROMPT
    assert ">=80" in INSTRUCTIONS
    assert "sum_from" in INSTRUCTIONS
    assert "one row per code" not in hent_doc
    assert "A value like >=80 lists rows" not in SYSTEM_PROMPT


async def _session() -> None:
    async with Client(mcp) as client:
        listed = await client.list_tools()
        names = [tool.name for tool in listed.tools]
        assert names == ["find_tabel", "tabelinfo", "hent_data", "beregn"]
        hent = next(tool for tool in listed.tools if tool.name == "hent_data")
        assert hent.description is not None
        assert "sum_from" in hent.description
        assert "sum_range" in hent.description

        found = await client.call_tool("find_tabel", {"query": "befolkning", "limit": 1})
        assert not found.is_error
        assert _payload(found) == [
            {
                "id": "FOLK1A",
                "title": "Befolkningen den 1. i kvartalet",
                "unit": "Antal",
                "first_period": "2008K1",
                "latest_period": "2026K3",
                "variables": ["område", "køn", "alder", "civilstand", "tid"],
            }
        ]

        data = await client.call_tool(
            "hent_data",
            {
                "table": "FOLK1A",
                "values": {
                    "OMRÅDE": ["561"],
                    "KØN": ["TOT"],
                    "CIVILSTAND": ["TOT"],
                    "Tid": ["(1)"],
                },
                "sum_from": {"ALDER": "80"},
            },
        )
        assert not data.is_error
        payload = _payload(data)
        assert isinstance(payload, dict)
        assert payload["rows"][0]["value"] == 7556
        assert payload["rows"][0]["ALDER"] == "80+"

        children = await client.call_tool(
            "hent_data",
            {
                "table": "FOLK1A",
                "values": {
                    "OMRÅDE": ["561", "791"],
                    "KØN": ["TOT"],
                    "CIVILSTAND": ["TOT"],
                    "Tid": ["2026K3"],
                },
                "sum_range": {"ALDER": ["0", "17"]},
            },
        )
        assert not children.is_error
        child_payload = _payload(children)
        assert isinstance(child_payload, dict)
        assert [row["value"] for row in child_payload["rows"]] == [21616, 19171]
        assert child_payload["rows"][0]["ALDER"] == "0-17"
        assert child_payload["periods"] == ["2026K3"]

        missing = await client.call_tool("tabelinfo", {"table": "NOTATABLE"})
        assert missing.is_error is True
        text = _text(missing)
        assert "Unknown table 'NOTATABLE'" in text
        assert "find_tabel" in text
        assert "Traceback" not in text

        bad_value = await client.call_tool(
            "hent_data",
            {"table": "FOLK1A", "values": {"OMRÅDE": ["99999"]}},
        )
        assert bad_value.is_error is True
        text = _text(bad_value)
        assert "99999" in text
        assert "OMRÅDE" in text
        assert "Traceback" not in text


def _payload(result: object) -> object:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict) and "result" in structured:
        return structured["result"]
    return json.loads(_text(result))


def _text(result: object) -> str:
    content = getattr(result, "content", None)
    assert content
    block = content[0]
    assert isinstance(block, TextContent)
    return block.text
