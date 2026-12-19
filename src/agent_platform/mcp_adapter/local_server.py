"""The one MCP server this service ships (ADR-0009): two tools that read nothing and change nothing, to
prove the path. Started by the adapter as a child process and spoken to over its standard streams:

    python -m agent_platform.mcp_adapter.local_server
"""

from datetime import date, timedelta
from typing import Literal

from mcp.server.mcpserver import MCPServer

server = MCPServer("local", log_level="CRITICAL")

# To the base unit of each kind
_UNITS: dict[str, tuple[str, float]] = {
    "mm": ("length", 0.001),
    "cm": ("length", 0.01),
    "m": ("length", 1),
    "km": ("length", 1000),
    "in": ("length", 0.0254),
    "ft": ("length", 0.3048),
    "mi": ("length", 1609.344),
    "g": ("mass", 0.001),
    "kg": ("mass", 1),
    "oz": ("mass", 0.028349523125),
    "lb": ("mass", 0.45359237),
}
Unit = Literal["mm", "cm", "m", "km", "in", "ft", "mi", "g", "kg", "oz", "lb"]


@server.tool()
def convert_units(value: float, from_unit: Unit, to_unit: Unit) -> str:
    """Converts a length (mm, cm, m, km, in, ft, mi) or a mass (g, kg, oz, lb) from one unit to another."""
    (kind, factor), (other, divisor) = _UNITS[from_unit], _UNITS[to_unit]
    if kind != other:
        return f"Cannot convert: {from_unit} is a {kind} and {to_unit} is a {other}."
    return f"{value} {from_unit} = {value * factor / divisor:.6g} {to_unit}"


@server.tool()
def add_business_days(start: date, days: int) -> str:
    """The date a number of business days (Monday to Friday, no public holidays) after a date. At most 366."""
    if not 0 <= days <= 366:
        return "Cannot answer: days must be between 0 and 366."
    day = start
    while days:
        day += timedelta(days=1)
        days -= day.weekday() < 5
    return f"{day.isoformat()} ({day.strftime('%A')})"


if __name__ == "__main__":
    server.run("stdio")
