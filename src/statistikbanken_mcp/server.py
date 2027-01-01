"""MCP server: find_tabel, tabelinfo, hent_data, and beregn."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any, Literal, TypeVar

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from statistikbanken_mcp.statbank import StatbankClient, StatbankError, compute_figure

# The server logs at INFO. One line per HTTP call from httpx hides tool errors.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

INSTRUCTIONS = (
    "Tools for Danmarks Statistik (Statistikbanken). "
    "Search with find_tabel, read codes with tabelinfo, then fetch with hent_data. "
    "Search matches some of the words, a few everyday synonyms, and municipality names "
    "from FOLK1A. Population by municipality or age leads with FOLK1A, population "
    "by origin with FOLK1E, registered unemployment with AUS08, personal income "
    "with INDKP105, and crimes reported with STRAF10. A table id in the query "
    "stays first. "
    "arbejdsløshed and ledighed find the Fuldtidsledige tables (AUS). "
    "A hyphenated word also matches the joined and the spaced spelling. "
    "A miss is an error that suggests a broader query. "
    "The table title, description, unit, and period say what a number measures. "
    "If they only partly cover the question, say so. "
    "Values may be codes or labels, for example Silkeborg or København. "
    'sum_from {"ALDER": "80"} totals 80 and older. '
    'sum_range {"ALDER": ["0", "17"]} totals a numeric range. '
    'sum_range {"ALDER": ["25-29", "30-34"]} adds those codes. '
    'On a single-year age variable, ">=80" or "80+" is summed (sum_from) and the '
    "result notes the substitution. On Tid, a range lists periods. "
    "Do not sum a time variable across several places. "
    'For the change over time, pass Tid in values as ">=2015K1". '
    "A values entry may be one code or several codes separated by a comma. "
    "A trailing 0 marked unpublished is a period the API has not published yet. "
    'Omit Tid or pass "(1)" for the latest period. '
    "A projection table (fremskrivning) and a forecast row (prognose) are marked "
    "projection. Say so; do not present them as observed figures. "
    "beregn computes a difference, ratio, percent, percent_difference, per person, "
    "or per km2 from two fetched numbers and returns numerator, denominator, "
    "result, and unit."
)

mcp = MCPServer("statistikbanken", instructions=INSTRUCTIONS)

_client: StatbankClient | None = None
_client_lock = threading.Lock()
T = TypeVar("T")


def get_client() -> StatbankClient:
    global _client
    with _client_lock:
        if _client is None:
            _client = StatbankClient()
        return _client


def set_client(client: StatbankClient | None) -> StatbankClient | None:
    """Replace the client used by the tools. Returns the previous one."""
    global _client
    with _client_lock:
        previous = _client
        _client = client
        return previous


def _guard(fn: Callable[[], T]) -> T:
    try:
        return fn()
    except StatbankError as exc:
        raise ToolError(str(exc)) from exc
    except httpx.HTTPError as exc:
        raise ToolError(
            "Could not reach Statistikbanken (https://api.statbank.dk). Try again."
        ) from exc


@mcp.tool()
def find_tabel(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search Statistikbanken tables by free text.

    Matches table id, title, and variable names. A hit can match some of the
    words rather than every word, and a few everyday synonyms are recognised
    (for example bruttoledighed, arbejdsløshed, ledighed, huspriser, husdyr,
    population, people, indbrud, togpassagerer, gini). A hyphenated word matches
    a title that joins the parts or writes them separately. Danmark, Denmark,
    and Danish are ignored when the query also names a subject.
    Municipality names are matched against FOLK1A areas and returned on that hit
    as matched_values with their codes. Matching is not case-sensitive.
    "befolkning" returns FOLK1A near the top. A short preference list ranks the
    usual table first: population by municipality or age is FOLK1A, population
    by origin is FOLK1E, registered unemployment is AUS08, personal income is
    INDKP105, and crimes reported are STRAF10. A table id in the query stays
    first. `limit` is 1–25 and defaults to 10.
    Each hit has id, title, unit, first_period, latest_period, and variables.
    first_period is the table's earliest published period. A year before it is
    not in that table; use a hit whose first_period covers the year.
    Danish amter were abolished on 1 January 2007 and replaced by regioner and
    kommuner. A query that names an amt includes that note on each hit.
    The title is the
    table's own wording and can be narrower than the query. Read it, then
    tabelinfo, before treating the hit as the answer. If nothing matches, the
    tool returns an error that suggests a broader subject. Variable entries are
    names; hent_data also accepts the labels from tabelinfo.
    """
    return _guard(lambda: get_client().find_tables(query, limit=limit))


@mcp.tool()
def tabelinfo(
    table: str,
    variable: str | None = None,
    values_filter: str | None = None,
) -> dict[str, Any]:
    """Describe one table: its variables and the value codes hent_data accepts.

    Compare title, description, and unit with the question before fetching.
    They say what the table measures. Value labels do too: "Medlemmer" is a
    count of memberships, and "Gennemsnit for personer i gruppen (kr.)" is the
    unit when the table's own unit is "-".
    Long runs of numeric codes are collapsed. On FOLK1A, ALDER has numeric_codes
    from "0" to "125" plus IALT. Time variables are a time_span (first, last,
    count) rather than every period. Other value lists are capped; value_count
    is the full size and values_truncated means the list was cut. Pass
    values_filter to search codes and labels. Several words, separated by a
    comma or a space, match any of them (for example "Esbjerg, Viborg").
    A variable with no match keeps its normal list and says so.     `total`, when
    present, is the code used if that variable is omitted in hent_data.
    Area values are kommuner and regioner. Amter were abolished on 1 January
    2007; a values_filter that names an amt says so.
    eliminable means the variable can be left out. A time variable also accepts
    "(1)" for the latest period and ranges such as ">=2016K3". A table whose
    title is a fremskrivning has projection true.
    """
    return _guard(
        lambda: get_client().table_info(table, variable=variable, values_filter=values_filter)
    )


@mcp.tool()
def hent_data(
    table: str,
    values: dict[str, Any] | None = None,
    sum_from: dict[str, Any] | None = None,
    sum_range: dict[str, Any] | None = None,
    question: str | None = None,
) -> dict[str, Any]:
    """Fetch observations from a Statistikbanken table.

    Variables you omit are set to their total when that is safe, and the choice
    is listed in `defaults`. A top-level total (I alt, Total, Hele landet, code
    TOT or IALT) is filled in even when the variable must be set. A longer label
    that only ends in "i alt" is filled in when the API allows elimination
    ("Mænd og kvinder i alt"). It is not filled in when the variable must be
    set: that label is a subcategory, and the error lists the values. Pass a
    variable only when the question names it. Tid is the same: omitting it uses
    the latest published period, also listed in `defaults`, the same period as
    "(1)" or "seneste". Pass Tid when the question names a period or asks how
    the figures change.

    `values` maps a variable id to codes or labels, matched without case
    sensitivity ("Silkeborg", "København", "kobenhavn"). Each entry may be a
    list, one code ("561"), or several codes separated by a comma
    ("Esbjerg, Viborg"). On an age variable, "80+", ">=80", "80-" and
    "80 og derover" are the sum from that age upward, and "0-17" is the
    closed range. The result notes the substitution. An unknown value names
    the closest labels. For Tid, the error states the available period range.
    A bare year on a quarterly or monthly table is one yearly figure when the
    year is complete: the quarters or months are added when the measure is a
    flow, and averaged when it is a level. The note says which. If the measure
    cannot be told, or the year is missing a period, the periods are listed and
    no yearly figure is invented. "i år", "i fjor", "sidste år", and "sidste
    måned" follow today's calendar. If that period is not published, the error
    names it and the latest period in the table, and does not substitute another
    one. "seneste" is the latest published period. "sidste kvartal", "marts
    2025", "3. kvartal 2025", and "K3 2025" are unchanged. These expressions
    are passed through: "*"
    (every code), "(1)" (latest period), "(-n+4)" (the four latest periods),
    and a range such as ">=2016K3". A range lists matching periods. It does
    not add them together.

    A variable that cannot be omitted and has no total makes the call fail and
    lists the codes to pass.     Pass `question` when a value label is in the
    question (for example Kvinder) and that variable was left unset. The label
    is then selected. A code already passed, including a total, is kept.
    The call still fails, and lists the codes, when a required variable has no
    total and the question does not name one of its labels.

    `sum_from` maps a variable id to a numeric code. Every numeric code from
    that one upward is added into a single figure. {"ALDER": "80"} is everyone
    aged 80 and older, labelled "80+".

    `sum_range` is either two numeric codes, low then high, or a longer list
    of codes to add. {"ALDER": ["0", "17"]} is ages 0 through 17. {"ALDER":
    ["25-29", "30-34"]} adds those bands. {"Tid": ["2023K1", "2023K2",
    "2023K3", "2023K4"]} adds those quarters when the API allows a sum, and
    otherwise adds the published rows, but only when every other variable is
    one plain code. Two periods in sum_range are not a range from the first
    to the second: that call is rejected. So is a time sum combined with
    several values, or with a range such as ">=80", because adding those
    cells would hide rows. For the change over time, pass
    {"Tid": [">=2015K1"]} in values and use sum_from for ages. A values entry
    ">=80" together with sum_from {"ALDER": "80"} is the same sum: the values
    entry is ignored and the result says so. sum_from and sum_range belong
    beside values. If they are placed inside values, they are moved out.
    On a single-year age variable, ">=80" on its own is summed (sum_from)
    and the result notes the substitution. On Tid, a range lists periods.

    The result contains table, title, description, unit, periods, updated,
    source, and rows. Title, description, unit, and period say what the number
    measures. If unit is "-", the selected value labels carry the measurement.
    If those words only partly cover the question, say so. A row with
    unpublished true is a trailing 0: the API uses 0 for a period it has not
    published yet. A row with projection true is a forecast or a fremskrivning,
    not an observed figure. Each row uses variable ids as keys and labels as
    text, plus `value`.
    """
    return _guard(lambda: get_client().fetch(table, values, sum_from, sum_range, question))


@mcp.tool()
def beregn(
    operation: Literal[
        "difference",
        "ratio",
        "percent",
        "percent_difference",
        "per_capita",
        "per_km2",
    ],
    numerator: float,
    denominator: float,
) -> dict[str, Any]:
    """Compute a figure from two numbers that were already fetched.

    operation is one of:
    difference: numerator minus denominator.
    ratio: numerator divided by denominator.
    percent: numerator divided by denominator, times 100.
    percent_difference: (numerator minus denominator) divided by denominator, times 100.
    per_capita: numerator divided by denominator, per person.
    per_km2: numerator divided by denominator, per km2.
    The result has numerator, denominator, result, and unit. Quote that result.
    """
    return _guard(lambda: compute_figure(operation, numerator, denominator))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
